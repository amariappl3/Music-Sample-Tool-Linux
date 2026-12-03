"""tests/test_updates.py: the update engine (ytmusic_cli/updates.py).

Run as your normal account (not root), from the project folder:
    python tests/test_updates.py

Plain script in the tests/test_14_speed.py style: one PASS/FAIL line per
check, exit 0 only if every check passed. No pytest, no fixtures. Uses a
throw-away git repo made in a temp folder, so nothing real is touched.

Checks:
  1. the module never imports the window (ytmusic_gui) at import time
  2. Version ordering (semver, with prerelease before release)
  3. _parse_semver() reads every form the repo uses
  4. check() reads both versions from git, not from the running process
  5. a dirty tree blocks check()
  6. the wrong branch blocks check()
  7. a world-writable package folder blocks check() (group-writable is
     allowed when the group is private to you; see constants._others_can_write)
  8. dry_run never calls install.py
  9. an unreachable remote gives latest=None (not a silent current)
 10. apply_update() on a blocked status returns 2 and does nothing
 11. a real update (local bare remote): fast-forward to the checked commit, run install.py
 12. the commit installed is the one checked, even if the remote moved on since
 13. a HEAD that moved since the check is refused; install.py does not run
 14. a copy with commits the remote lacks is blocked (not a fast-forward)
 15. install.py failing returns 3 and says the code moved and how to finish
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if not (ROOT / "ytmusic_cli").is_dir():
    sys.exit(f"{ROOT} does not hold ytmusic_cli/")
if os.getuid() == 0:
    sys.exit("Run this as your normal account, not root (the ownership check needs it).")
sys.path.insert(0, str(ROOT))

# Yours, not under /tmp: the update gate refuses a folder other accounts can
# change, and /tmp is world-writable, so a repo there is always blocked.
SCRATCH = Path(tempfile.mkdtemp(prefix=".tupd-", dir=ROOT))
RESULTS = []


def check(label: str, ok: bool, detail: str = "") -> None:
    """Print PASS/FAIL for one check and record it."""
    RESULTS.append(bool(ok))
    print(f"  {'PASS' if ok else 'FAIL'}  {label}"
          + (f"  ({detail})" if detail and not ok else ""))


def _make_repo(version: str = "15.0.2") -> Path:
    """A throw-away git repo shaped like the package folder."""
    repo = SCRATCH / "repo"
    if repo.exists():
        shutil.rmtree(repo)
    (repo / "ytmusic_cli").mkdir(parents=True)
    (repo / "ytmusic_cli" / "constants.py").write_text(
        f'__version__ = "{version}_Linux"\n')
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=repo)
    subprocess.check_call(["git", "add", "."], cwd=repo)
    subprocess.check_call(["git", "-c", "user.email=t@e.st", "-c", "user.name=T",
                           "commit", "-qm", "init"], cwd=repo)
    return repo


GIT_ID = ["-c", "user.email=t@e.st", "-c", "user.name=T"]

# A stand-in for install.py: records which version it ran on, next to the repo.
FAKE_INSTALL = (
    "from pathlib import Path\n"
    "import sys\n"
    "here = Path(__file__).resolve().parent\n"
    "text = (here / 'ytmusic_cli' / 'constants.py').read_text()\n"
    "(here.parent / 'installed.txt').write_text(text)\n"
    "sys.exit(int((here / 'install_exit').read_text()) if (here / 'install_exit').exists() else 0)\n"
)


def _head(repo: Path) -> str:
    """The full commit id of HEAD in `repo`."""
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()


def _commit_version(repo: Path, version: str, extra: dict | None = None) -> str:
    """Set constants.py to `version` (plus any `extra` files), commit, return the commit id."""
    (repo / "ytmusic_cli" / "constants.py").write_text(f'__version__ = "{version}_Linux"\n')
    for name, text in (extra or {}).items():
        (repo / name).write_text(text)
    subprocess.check_call(["git", "add", "."], cwd=repo)
    subprocess.check_call(["git", *GIT_ID, "commit", "-qm", version], cwd=repo)
    return _head(repo)


def _make_pair(local: str = "15.0.2", remote: str = "15.0.3",
               install: str = FAKE_INSTALL) -> tuple[Path, Path]:
    """A bare remote at `remote` and a clone of it at `local`; returns (clone, seed).

    `seed` is a second clone used to push new commits to the remote.
    """
    for name in ("remote.git", "seed", "local", "installed.txt"):
        target = SCRATCH / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    bare = SCRATCH / "remote.git"
    subprocess.check_call(["git", "init", "-q", "--bare", "-b", "main", str(bare)])
    seed = SCRATCH / "seed"
    (seed / "ytmusic_cli").mkdir(parents=True)
    subprocess.check_call(["git", "init", "-q", "-b", "main"], cwd=seed)
    subprocess.check_call(["git", "remote", "add", "origin", str(bare)], cwd=seed)
    _commit_version(seed, local, {"install.py": install})
    subprocess.check_call(["git", "push", "-q", "origin", "main"], cwd=seed)
    clone = SCRATCH / "local"
    subprocess.check_call(["git", "clone", "-q", str(bare), str(clone)])
    _commit_version(seed, remote)
    subprocess.check_call(["git", "push", "-q", "origin", "main"], cwd=seed)
    return clone, seed


def _installed() -> str:
    """What the fake install.py recorded, or "" if it never ran."""
    marker = SCRATCH / "installed.txt"
    return marker.read_text() if marker.exists() else ""


try:
    print("1. the update module does not import the window at import time")
    import sys as _sys
    before = set(_sys.modules)
    import ytmusic_cli.updates  # noqa: F401
    loaded = set(_sys.modules) - before
    gui = [m for m in loaded if m.split(".")[0] in ("PySide6", "shiboken6", "ytmusic_gui")]
    check("ytmusic_cli.updates does not load PySide6, shiboken6 or ytmusic_gui",
          not gui, ", ".join(sorted(gui)))

    from ytmusic_cli import updates

    print("2. Version ordering")
    v = updates._parse_semver
    check("1.2.3 < 1.2.4", v("1.2.3") < v("1.2.4"))
    check("1.2.3 < 1.3.0", v("1.2.3") < v("1.3.0"))
    check("1.2.3-rc1 < 1.2.3", v("1.2.3-rc1") < v("1.2.3"))
    check("1.2.3 == 1.2.3", v("1.2.3") == v("1.2.3"))

    print("3. _parse_semver reads every form")
    check("bare 15.0.2", v("15.0.2") is not None)
    check("with suffix 15.0.2_Linux", v("15.0.2_Linux") is not None)
    check("inside a line", v('__version__ = "1.2.3"') is not None)
    check("prerelease 1.2.3-rc1", v("1.2.3-rc1").prerelease == "rc1")
    check("garbage is None", v("not a version") is None)

    print("4. check() reads both versions from git, not the running process")
    repo = _make_repo("3.2.1")
    status = updates.check(repo)
    check("current is the repo's 3.2.1, not this interpreter's version",
          status.current == v("3.2.1"), str(status.current))
    check("check() records the local HEAD", status.head == _head(repo), str(status.head))

    print("5. a dirty tree blocks check()")
    repo = _make_repo()
    (repo / "scratch.txt").write_text("uncommitted\n")
    status = updates.check(repo)
    check("check() reports dirty", status.dirty)
    check("check() names the reason", status.blocked_reason is not None
          and "uncommitted" in status.blocked_reason)

    print("6. the wrong branch blocks check()")
    repo = _make_repo()
    subprocess.check_call(["git", "-c", "user.email=t@e.st", "-c", "user.name=T",
                           "checkout", "-q", "-b", "feature"], cwd=repo)
    status = updates.check(repo)
    check("check() reports branch", status.branch == "feature")
    check("check() names the reason", status.blocked_reason is not None
          and "main" in status.blocked_reason)

    print("7. a world-writable package folder blocks check()")
    repo = _make_repo()
    original = repo.stat().st_mode
    repo.chmod(0o777)
    try:
        status = updates.check(repo)
        check("check() reports the folder problem",
              status.blocked_reason is not None
              and "another account" in status.blocked_reason
              and str(repo.resolve()) in status.blocked_reason,
              status.blocked_reason or "no reason given")
    finally:
        repo.chmod(original)

    print("8. dry_run never calls install.py")
    called = {"n": 0}

    def fake_run(argv, *, cwd, timeout, log):  # noqa: ARG001
        called["n"] += 1
        return 0

    original_run = updates._run
    updates._run = fake_run
    try:
        status = updates.UpdateStatus(
            repo_dir=repo, current=updates._parse_semver("15.0.1"),
            latest=updates._parse_semver("15.0.2"), behind=True,
            branch="main", dirty=False, blocked_reason=None,
            head="a" * 40, target="b" * 40,
        )
        rc = updates.apply_update(status, dry_run=True, log=lambda _l: None)
        check("apply_update(dry_run=True) exits 0", rc == 0)
        check("apply_update(dry_run=True) never called _run()", called["n"] == 0,
              f"called {called['n']} time(s)")
    finally:
        updates._run = original_run

    print("9. an unreachable remote gives latest=None")
    repo = _make_repo()
    # Point origin at a path that does not exist, so git fetch fails fast.
    subprocess.check_call(["git", "remote", "add", "origin",
                           str(SCRATCH / "does-not-exist")], cwd=repo)
    status = updates.check(repo)
    check("check() returns latest=None", status.latest is None)
    check("check() names the reason", status.blocked_reason is not None
          and "remote" in status.blocked_reason.lower(),
          status.blocked_reason or "")

    print("10. apply_update() on a blocked status returns 2 and does nothing")
    blocked = updates.UpdateStatus(
        repo_dir=repo, current=updates._parse_semver("15.0.1"),
        latest=updates._parse_semver("15.0.2"), behind=True,
        branch="main", dirty=False,
        blocked_reason="pretend gate: dirty tree",
    )
    called["n"] = 0
    updates._run = fake_run
    try:
        rc = updates.apply_update(blocked, log=lambda _l: None)
    finally:
        updates._run = original_run
    check("apply_update() returns 2 on a blocked status", rc == 2)
    check("apply_update() ran nothing", called["n"] == 0,
          f"ran {called['n']} thing(s)")

    quiet = lambda _l: None  # noqa: E731
    out: list[str] = []

    print("11. a real update from a local bare remote")
    clone, seed = _make_pair()
    remote_tip = _head(seed)
    status = updates.check(clone)
    check("check() sees 15.0.2 -> 15.0.3", status.current == v("15.0.2")
          and status.latest == v("15.0.3") and status.behind, f"{status.current} -> {status.latest}")
    check("check() is not blocked", status.blocked_reason is None, status.blocked_reason or "")
    check("check() records the remote commit it read", status.target == remote_tip)
    rc = updates.apply_update(status, log=out.append)
    check("apply_update() returns 0", rc == 0, "\n".join(out[-5:]))
    check("the clone is now at the checked commit", _head(clone) == remote_tip)
    check("install.py ran on the new code", "15.0.3" in _installed(), _installed())

    print("12. the commit installed is the one that was checked")
    clone, seed = _make_pair()
    status = updates.check(clone)
    checked = status.target
    _commit_version(seed, "15.0.4")  # the remote moves on after the user said yes
    subprocess.check_call(["git", "push", "-q", "origin", "main"], cwd=seed)
    rc = updates.apply_update(status, log=quiet)
    check("apply_update() returns 0", rc == 0)
    check("the clone is at the checked commit, not the newer one", _head(clone) == checked)
    check("install.py ran on 15.0.3", "15.0.3" in _installed(), _installed())

    print("13. a HEAD that moved since the check is refused")
    clone, seed = _make_pair()
    status = updates.check(clone)
    before = status.head
    (clone / "note.txt").write_text("local work\n")
    subprocess.check_call(["git", "add", "."], cwd=clone)
    subprocess.check_call(["git", *GIT_ID, "commit", "-qm", "local"], cwd=clone)
    moved = _head(clone)
    out.clear()
    rc = updates.apply_update(status, log=out.append)
    check("apply_update() returns 2", rc == 2, "\n".join(out))
    check("the message says the code moved", any("moved since the check" in l for l in out),
          "\n".join(out))
    check("nothing was merged", _head(clone) == moved and moved != before)
    check("install.py did not run", _installed() == "")

    print("14. a copy with commits the remote lacks is blocked")
    # `clone` from 13 has a local commit; the remote is newer and has its own.
    status = updates.check(clone)
    check("check() blocks: not a fast-forward", status.blocked_reason is not None
          and "fast-forward" in status.blocked_reason, status.blocked_reason or "")
    check("apply_update() returns 2", updates.apply_update(status, log=quiet) == 2)

    print("15. install.py failing returns 3 and says how to finish")
    clone, seed = _make_pair()
    (seed / "install_exit").write_text("4")
    status_seed_tip = _commit_version(seed, "15.0.3", {"install_exit": "4"})
    subprocess.check_call(["git", "push", "-q", "origin", "main"], cwd=seed)
    status = updates.check(clone)
    out.clear()
    rc = updates.apply_update(status, log=out.append)
    check("apply_update() returns 3", rc == 3, "\n".join(out[-5:]))
    check("the clone is at the checked commit", _head(clone) == status_seed_tip)
    check("the message names install.py's exit code", any("install.py exited 4" in l for l in out),
          "\n".join(out))
    check("the message says how to finish or go back",
          any("python3 install.py" in l and "git reset --hard" in l for l in out), "\n".join(out))

finally:
    shutil.rmtree(SCRATCH, ignore_errors=True)

print()
if all(RESULTS):
    print(f"ALL {len(RESULTS)} CHECKS PASSED")
else:
    print(f"{RESULTS.count(False)} OF {len(RESULTS)} CHECKS FAILED")
    sys.exit(1)
