"""ytmusic_cli/updates.py: checking for and applying an update from git.

Overview: Beginner Guide, chapter "ytmusic_cli/updates.py".

The single source of truth for updates. Both front ends call in here:
  * cli.py `update` verb          (_cmd_update -> check()/apply_update())
  * the window's Update button    (services.check_updates()/apply_update(),
                                   on a JobRunner thread)

Rules (do not violate; tests/test_updates.py checks them):
  * No ytmusic_gui import. Headless, so CI and the CLI can use it.
  * No silent errors. Every failure raises UpdateBlocked or
    UpdateFailed (subclasses of YTMusicWrapperError, printed cleanly
    by cli.main), or apply_update() returns nonzero.
  * No shell=True. List-form argv only.
  * Fail closed. Refuse to update on a dirty tree, the wrong branch,
    root, a folder other accounts can change, an unreachable remote, or
    a local branch the remote does not contain. Re-check every gate
    immediately before changing anything.
  * Install exactly what was checked. check() fetches once and records
    two commits: the local HEAD and the remote commit it read the new
    version from. apply_update() does not fetch again; it fast-forwards
    to that recorded commit only, and refuses if HEAD moved in between.
  * Stream. apply_update() forwards every line of output through
    log= as it arrives, so the caller can show progress.

Version source: both versions are read from git (`git show
<commit>:ytmusic_cli/constants.py`), never from the running process,
whose modules were imported before the update and do not change.
"""

from __future__ import annotations

import functools
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .constants import YTMusicWrapperError, _others_can_write

#: Branch we pull from. Anything else is refused.
EXPECTED_BRANCH = "main"

#: Remote we pull from.
REMOTE = "origin"

#: Timeouts, in seconds. git fetch can be slow on a bad network; we
#: still bound it so a hung TCP connection cannot wedge the GUI.
FETCH_TIMEOUT = 60
MERGE_TIMEOUT = 120
QUERY_TIMEOUT = 30     # local git questions: rev-parse, status, show
INSTALL_TIMEOUT = 900  # install.py builds a venv; give it 15 minutes.

#: The file whose __version__ line names a commit's version.
VERSION_FILE = "ytmusic_cli/constants.py"

_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:[-+]([0-9A-Za-z.\-]+))?")
_VERSION_LINE_RE = re.compile(r'^__version__\s*=\s*"([^"]+)"', re.M)


# ---------------------------------------------------------------------------
# Typed outcomes (subclasses of YTMusicWrapperError, so cli.main() prints
# them like every other clean error).
# ---------------------------------------------------------------------------

class UpdateError(YTMusicWrapperError):
    """Base class for anything that prevents or breaks an update."""


class UpdateBlocked(UpdateError):
    """A safety gate refused the operation. Not retryable without user action."""


class UpdateFailed(UpdateError):
    """A git or install step did not complete."""


@functools.total_ordering
@dataclass(frozen=True)
class Version:
    """A semantic version. Prerelease sorts before the release."""

    major: int
    minor: int
    patch: int
    prerelease: Optional[str] = None

    def __str__(self) -> str:
        """`1.2.3`, or `1.2.3-rc1` with a prerelease."""
        base = f"{self.major}.{self.minor}.{self.patch}"
        return f"{base}-{self.prerelease}" if self.prerelease else base

    def __lt__(self, other: "Version") -> bool:
        """Order by the three numbers; a prerelease comes before its release."""
        if (self.major, self.minor, self.patch) != (other.major, other.minor, other.patch):
            return (self.major, self.minor, self.patch) < (other.major, other.minor, other.patch)
        if self.prerelease is None:
            return False
        if other.prerelease is None:
            return True
        return self.prerelease < other.prerelease


@dataclass(frozen=True)
class UpdateStatus:
    """The result of check(). Immutable, so it can cross a thread boundary.

    `head` is the local commit seen by check(); `target` is the remote
    commit whose version is `latest`. apply_update() installs `target`
    and nothing else.
    """

    repo_dir: Path
    current: Version
    latest: Optional[Version]
    behind: bool
    branch: str
    dirty: bool
    blocked_reason: Optional[str] = None
    head: Optional[str] = None
    target: Optional[str] = None
    log: tuple[str, ...] = field(default_factory=tuple)


def short(commit: Optional[str]) -> str:
    """The first 12 characters of a commit id, for messages ("?" when unknown)."""
    return commit[:12] if commit else "?"


# ---------------------------------------------------------------------------
# Version reading
# ---------------------------------------------------------------------------

def _parse_semver(text: str) -> Optional[Version]:
    """The first semantic version in `text`, or None."""
    match = _SEMVER_RE.search(text)
    if not match:
        return None
    try:
        return Version(int(match.group(1)), int(match.group(2)),
                       int(match.group(3)), match.group(4))
    except ValueError:
        return None


def _running_version() -> Version:
    """The version of the code in this process (used only when git cannot be read).

    Called by: check().
    """
    from .constants import __version__
    version = _parse_semver(__version__)
    if version is None:
        raise UpdateError(f"constants.__version__ is not a version: {__version__!r}")
    return version


def _version_at(repo_dir: Path, commit: str) -> Optional[Version]:
    """The version named by VERSION_FILE in `commit`, or None if it cannot be read.

    Called by: check().
    """
    try:
        raw = _git_out(repo_dir, "show", f"{commit}:{VERSION_FILE}")
    except UpdateFailed:
        return None
    match = _VERSION_LINE_RE.search(raw)
    return _parse_semver(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# Subprocess helpers
# ---------------------------------------------------------------------------

def _child_env() -> dict[str, str]:
    """The environment for git and install.py: never wait on a password prompt.

    Called by: _run(), _git_out(), _is_ancestor().
    """
    return {**os.environ, "GIT_TERMINAL_PROMPT": "0"}


def _run(argv: list[str], *, cwd: Path, timeout: int,
         log: Callable[[str], None]) -> int:
    """Run `argv` (list form, no shell), stream every line to `log`, return the exit code.

    Raises UpdateFailed on timeout or on a failure to start the program.
    Called by: _git(), apply_update().
    """
    log(f"$ {' '.join(argv)}  (cwd={cwd})")
    try:
        proc = subprocess.Popen(
            argv, cwd=str(cwd), env=_child_env(),
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except (OSError, ValueError) as exc:
        raise UpdateFailed(f"could not start {argv[0]!r}: {exc}") from exc
    stdout = proc.stdout
    if stdout is None:  # cannot happen with stdout=PIPE; checked, not assumed
        proc.kill()
        proc.wait()
        raise UpdateFailed(f"{argv[0]}: no output pipe")
    try:
        for line in stdout:
            log(line.rstrip("\n"))
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise UpdateFailed(f"{argv[0]} timed out after {timeout}s")
    finally:
        stdout.close()


def _git(argv: list[str], *, cwd: Path, timeout: int,
         log: Callable[[str], None]) -> int:
    """Run `git argv` via _run(), streaming its output. Called by: check(), apply_update()."""
    return _run(["git", *argv], cwd=cwd, timeout=timeout, log=log)


def _git_out(repo_dir: Path, *argv: str) -> str:
    """Run a local `git argv` and return its output. Raises UpdateFailed on any failure.

    Called by: _version_at(), _rev(), _git_state().
    """
    try:
        return subprocess.check_output(
            ["git", *argv], cwd=str(repo_dir), env=_child_env(), text=True,
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=QUERY_TIMEOUT,
        )
    except subprocess.CalledProcessError as exc:
        raise UpdateFailed(f"git {argv[0]} exited {exc.returncode}") from exc
    except subprocess.TimeoutExpired as exc:
        raise UpdateFailed(f"git {argv[0]} timed out after {QUERY_TIMEOUT}s") from exc
    except OSError as exc:
        raise UpdateFailed(f"could not start git: {exc}") from exc


def _rev(repo_dir: Path, name: str) -> str:
    """The full commit id `name` points at. Raises UpdateFailed.

    Called by: check(), apply_update(), _recheck_gates(), _describe_failure().
    """
    return _git_out(repo_dir, "rev-parse", "--verify", "--quiet", f"{name}^{{commit}}").strip()


def _is_ancestor(repo_dir: Path, older: str, newer: str) -> bool:
    """True when `newer` contains `older`, so moving to `newer` is a fast-forward.

    Raises UpdateFailed when git cannot answer. Called by: check(), _recheck_gates().
    """
    try:
        done = subprocess.run(
            ["git", "merge-base", "--is-ancestor", older, newer],
            cwd=str(repo_dir), env=_child_env(), stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=QUERY_TIMEOUT,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise UpdateFailed(f"git merge-base failed: {exc}") from exc
    if done.returncode not in (0, 1):
        raise UpdateFailed(f"git merge-base exited {done.returncode}")
    return done.returncode == 0


# ---------------------------------------------------------------------------
# Safety gates
# ---------------------------------------------------------------------------

def _check_not_root() -> None:
    """Refuse to update as root (the installer already refuses sudo).

    Called by: check(), _recheck_gates().
    """
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise UpdateBlocked(
            "refusing to update as root; run as your normal user."
        )


def _check_repo_permissions(repo_dir: Path) -> None:
    """Refuse if the package folder or one of its parents can be changed by another account.

    Walks at most 6 levels up. Uses constants._others_can_write, so a
    group-writable folder whose group is private to you is allowed.
    Called by: check(), _recheck_gates().
    """
    current = repo_dir.resolve()
    for _ in range(6):
        try:
            info = current.stat()
        except OSError as exc:
            raise UpdateBlocked(f"cannot stat {current}: {exc}") from exc
        if _others_can_write(info):
            raise UpdateBlocked(
                f"{current} can be changed by another account; refusing to update."
            )
        if current.parent == current:
            break
        current = current.parent


def _git_state(repo_dir: Path) -> tuple[str, bool]:
    """Return (branch, dirty). Raises UpdateBlocked/UpdateFailed.

    Called by: check(), _recheck_gates().
    """
    if not (repo_dir / ".git").exists():
        raise UpdateBlocked(f"{repo_dir} is not a git checkout; update requires git.")
    if shutil.which("git") is None:
        raise UpdateBlocked("git is not installed or not on PATH.")
    branch = _git_out(repo_dir, "rev-parse", "--abbrev-ref", "HEAD").strip()
    porcelain = _git_out(repo_dir, "status", "--porcelain")
    return branch, bool(porcelain.strip())


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def check(repo_dir: Path,
          log: Optional[Callable[[str], None]] = None) -> UpdateStatus:
    """Inspect the repo and the remote; never touch the working tree (git fetch only).

    `repo_dir` is the package folder (the one holding .git/). Raises
    UpdateError only for unexpected states; a normal "cannot update"
    outcome is in the returned UpdateStatus.blocked_reason.
    Called by: cli._cmd_update(), services.check_updates().
    """
    sink = log or (lambda _line: None)
    lines: list[str] = []

    def _log(line: str) -> None:
        """Keep `line` for UpdateStatus.log and pass it on to the caller's log."""
        lines.append(line)
        sink(line)

    def blocked(reason: str, current: Optional[Version] = None) -> UpdateStatus:
        """A status that refuses with `reason`."""
        return UpdateStatus(repo_dir, current or _running_version(), None, False, "?", False,
                            reason, log=tuple(lines))

    _log(f"checking updates in {repo_dir}")
    try:
        _check_not_root()
        _check_repo_permissions(repo_dir)
        branch, dirty = _git_state(repo_dir)
        head = _rev(repo_dir, "HEAD")
    except UpdateBlocked as exc:
        return blocked(str(exc))
    current = _version_at(repo_dir, head)
    if current is None:
        return blocked(f"could not read the version in {VERSION_FILE} at {short(head)}.")
    _log(f"local version: {current} ({short(head)}); branch: {branch}; dirty: {dirty}")

    latest: Optional[Version] = None
    target: Optional[str] = None
    if _git(["fetch", "--quiet", REMOTE, EXPECTED_BRANCH],
            cwd=repo_dir, timeout=FETCH_TIMEOUT, log=_log) != 0:
        _log(f"warning: git fetch {REMOTE} {EXPECTED_BRANCH} failed")
    else:
        try:
            target = _rev(repo_dir, f"{REMOTE}/{EXPECTED_BRANCH}")
        except UpdateFailed:
            _log(f"warning: no {REMOTE}/{EXPECTED_BRANCH} after the fetch")
        else:
            latest = _version_at(repo_dir, target)
            if latest is None:
                _log(f"warning: could not read the version in {VERSION_FILE} at {short(target)}")
            else:
                _log(f"remote version: {latest} ({short(target)})")
    behind = latest is not None and latest > current

    reason: Optional[str] = None
    if branch != EXPECTED_BRANCH:
        reason = f"on branch {branch!r}, expected {EXPECTED_BRANCH!r}; refusing to update."
    elif dirty:
        reason = "working tree has uncommitted changes; commit or stash before updating."
    elif latest is None or target is None:
        reason = "could not reach the remote to read its version."
    elif behind and not _is_ancestor(repo_dir, head, target):
        reason = (f"this copy has commits that {REMOTE}/{EXPECTED_BRANCH} does not; "
                  "an update would not be a fast-forward. Refusing to update.")

    return UpdateStatus(repo_dir, current, latest, behind, branch, dirty,
                        reason, head=head, target=target, log=tuple(lines))


def _recheck_gates(status: UpdateStatus, head: str, target: str) -> None:
    """Re-run every gate just before changing anything. Raises UpdateBlocked/UpdateFailed.

    Called by: apply_update().
    """
    _check_not_root()
    _check_repo_permissions(status.repo_dir)
    branch, dirty = _git_state(status.repo_dir)
    if branch != EXPECTED_BRANCH:
        raise UpdateBlocked(f"branch changed to {branch!r}")
    if dirty:
        raise UpdateBlocked("the working tree has uncommitted changes now")
    now = _rev(status.repo_dir, "HEAD")
    if now != head:
        raise UpdateBlocked(f"the code moved since the check ({short(head)} -> {short(now)}); "
                            "check again")
    if not _is_ancestor(status.repo_dir, head, target):
        raise UpdateBlocked(f"{short(target)} is not a fast-forward from {short(head)}")


def _describe_failure(status: UpdateStatus, head: str, target: str,
                      log: Callable[[str], None]) -> None:
    """Tell the user where the code is after a failed step, and what to do next.

    Called by: apply_update().
    """
    try:
        now = _rev(status.repo_dir, "HEAD")
    except UpdateFailed:
        log("could not read the current commit; run `git status` before retrying.")
        return
    if now == head:
        log(f"nothing was changed: the code is still {status.current} ({short(head)}).")
    elif now == target:
        log(f"the code is now {status.latest} ({short(target)}), but install.py did not finish. "
            f"Run `python3 install.py` in {status.repo_dir} to finish, or "
            f"`git reset --hard {short(head)}` to go back to {status.current}.")
    else:
        log(f"the code is at an unexpected commit ({short(now)}); "
            f"`git reset --hard {short(head)}` goes back to {status.current}.")


def apply_update(status: UpdateStatus, *,
                 log: Callable[[str], None] = print,
                 dry_run: bool = False) -> int:
    """Install the commit check() recorded. Returns 0 ok, 2 blocked, 3 failed.

    No fetch: the code installed is exactly `status.target`, the commit
    the user was shown. The caller has already confirmed with the user (a
    dialog in the GUI, a prompt in the CLI). Nothing here prompts: a
    library that prompts cannot be tested.
    Called by: cli._cmd_update(), services.apply_update().
    """
    if status.blocked_reason is not None:
        log(f"cannot update: {status.blocked_reason}")
        return 2
    head, target = status.head, status.target
    if status.latest is None or head is None or target is None:
        log("cannot update: the remote version is unknown.")
        return 2
    if not status.behind:
        log(f"already up to date ({status.current}).")
        return 0

    log(f"updating {status.current} ({short(head)}) -> {status.latest} ({short(target)})")
    if dry_run:
        log(f"dry run: would run `git merge --ff-only {short(target)}` then `python3 install.py`.")
        return 0

    try:
        _recheck_gates(status, head, target)
    except UpdateError as exc:
        log(f"refusing to update: {exc}")
        return 2

    try:
        merge_rc = _git(["merge", "--ff-only", "--quiet", target],
                        cwd=status.repo_dir, timeout=MERGE_TIMEOUT, log=log)
        if merge_rc != 0:
            raise UpdateFailed(f"git merge --ff-only exited {merge_rc}")
        landed = _rev(status.repo_dir, "HEAD")
        if landed != target:
            raise UpdateFailed(f"after the merge the code is at {short(landed)}, expected "
                               f"{short(target)}; refusing to run the installer.")
        install_rc = _run([sys.executable, "install.py"],
                          cwd=status.repo_dir, timeout=INSTALL_TIMEOUT, log=log)
        if install_rc != 0:
            raise UpdateFailed(f"install.py exited {install_rc}")
    except UpdateFailed as exc:
        log(f"update failed: {exc}")
        _describe_failure(status, head, target, log)
        return 3

    log(f"updated to {status.latest} ({short(target)}). Restart the app to use it.")
    return 0
