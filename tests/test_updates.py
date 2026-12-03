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
  4. read_local_version() reads ytmusic_cli.services.__version__
  5. a dirty tree blocks check()
  6. the wrong branch blocks check()
  7. a world-writable package folder blocks check() (group-writable is
     allowed when the group is private to you; see constants._others_can_write)
  8. dry_run never calls install.py
  9. an unreachable remote gives latest=None (not a silent current)
 10. apply_update() on a blocked status returns 2 and does nothing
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

    print("4. read_local_version() reads services.__version__")
    from ytmusic_cli import services
    parsed = updates.read_local_version()
    expected = updates._parse_semver(services.__version__)
    check(f"reports {services.__version__}", parsed == expected,
          f"got {parsed}, expected {expected}")

    print("5. a dirty tree blocks check()")
    repo = _make_repo()
    (repo / "scratch.txt").write_text("uncommitted\n")
    status = updates.check(repo)
    check("check() reports dirty", status.dirty)
    check("check() names the reason", status.blocked_reason is not None
          and "uncommitted" in status.blocked_reason)
    check("check() says can_update is False", not status.can_update)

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

finally:
    shutil.rmtree(SCRATCH, ignore_errors=True)

print()
if all(RESULTS):
    print(f"ALL {len(RESULTS)} CHECKS PASSED")
else:
    print(f"{RESULTS.count(False)} OF {len(RESULTS)} CHECKS FAILED")
    sys.exit(1)
