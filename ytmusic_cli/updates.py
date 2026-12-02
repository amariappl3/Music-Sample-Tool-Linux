"""ytmusic_cli/updates.py: checking for and applying an update from git.

Overview: Beginner Guide, chapter "ytmusic_cli/updates.py".

The single source of truth for updates. Both front ends call in here:
  * cli.py `update` verb          (_cmd_update -> check()/apply_update())
  * ytmusic_gui.update_dialog     (on a JobRunner thread)

Rules (do not violate; tests/test_updates.py checks them):
  * No ytmusic_gui import. Headless, so CI and the CLI can use it.
  * No silent errors. Every failure raises UpdateBlocked or
    UpdateFailed (subclasses of YTMusicWrapperError, printed cleanly
    by cli.main), or apply_update() returns nonzero.
  * No shell=True. List-form argv only.
  * Fail closed. Refuse to update on a dirty tree, the wrong branch,
    root, a group/world-writable package folder, or an unreachable
    remote. Re-check every gate immediately before mutating.
  * Stream. apply_update() forwards every line of output through
    log= as it arrives, so the caller can show progress.

Version source: ytmusic_cli.services.__version__ (re-exported from
constants). No file scraping, so tools/bump_version.py's changes are
seen at once.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .constants import (
    _CONTROL_RE, _MAX_INPUT, YTMusicWrapperError, _others_can_write,
)
from .hardening import _trace

#: Branch we pull from. Anything else is refused.
EXPECTED_BRANCH = "main"

#: Remote we pull from.
REMOTE = "origin"

#: Timeouts, in seconds. git fetch can be slow on a bad network; we
#: still bound it so a hung TCP connection cannot wedge the GUI.
FETCH_TIMEOUT = 60
PULL_TIMEOUT = 120
INSTALL_TIMEOUT = 900  # install.py builds a venv; give it 15 minutes.

_SEMVER_RE = re.compile(r"(\d+)\.(\d+)\.(\d+)(?:[-+]([0-9A-Za-z.\-]+))?")


# ---------------------------------------------------------------------------
# Typed outcomes (subclasses of YTMusicWrapperError, so cli.main() prints
# them like every other clean error).
# ---------------------------------------------------------------------------

class UpdateError(YTMusicWrapperError):
    """Base class for anything that prevents or breaks an update."""


class UpdateBlocked(UpdateError):
    """A safety gate refused the operation. Not retryable without user action."""


class UpdateFailed(UpdateError):
    """The update started but did not complete. The tree may be partly updated."""


@dataclass(frozen=True)
class Version:
    """A semantic version. Prerelease sorts before the release."""

    major: int
    minor: int
    patch: int
    prerelease: Optional[str] = None

    def __str__(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        return f"{base}-{self.prerelease}" if self.prerelease else base

    def __lt__(self, other: "Version") -> bool:
        if (self.major, self.minor, self.patch) != (other.major, other.minor, other.patch):
            return (self.major, self.minor, self.patch) < (other.major, other.minor, other.patch)
        if self.prerelease is None and other.prerelease is None:
            return False
        if self.prerelease is None:
            return False
        if other.prerelease is None:
            return True
        return self.prerelease < other.prerelease


@dataclass(frozen=True)
class UpdateStatus:
    """The result of check(). Immutable, so it can cross a thread boundary."""

    repo_dir: Path
    current: Version
    latest: Optional[Version]
    behind: bool
    branch: str
    dirty: bool
    blocked_reason: Optional[str] = None
    log: tuple[str, ...] = field(default_factory=tuple)

    @property
    def can_update(self) -> bool:
        """True when every gate passes and the remote is newer."""
        return (
            self.blocked_reason is None
            and self.latest is not None
            and self.behind
            and not self.dirty
            and self.branch == EXPECTED_BRANCH
        )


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


def read_local_version() -> Version:
    """The installed version, from ytmusic_cli.services.__version__.

    Raises UpdateError if the string is not parseable. No file reads, so
    tools/bump_version.py's changes are seen immediately and no version
    file can disagree with what the code reports.
    """
    from . import services  # local import: services imports many modules
    version = _parse_semver(services.__version__)
    if version is None:
        raise UpdateError(f"services.__version__ is not a version: {services.__version__!r}")
    return version


def _remote_version(repo_dir: Path, log: Callable[[str], None]) -> Optional[Version]:
    """Fetch the remote and read the version from its tip, without touching the tree.

    Returns None when the remote is unreachable (that is not an error; the
    user may be offline) but the caller must see it, so it is None, never
    a silently assumed current version.
    """
    fetch_rc = _run(["git", "fetch", "--tags", "--quiet", REMOTE],
                    cwd=repo_dir, timeout=FETCH_TIMEOUT, log=log)
    if fetch_rc != 0:
        log(f"warning: git fetch {REMOTE} exited {fetch_rc}")
        return None
    try:
        raw = subprocess.check_output(
            ["git", "show", f"{REMOTE}/{EXPECTED_BRANCH}:ytmusic_cli/constants.py"],
            cwd=str(repo_dir), text=True, stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError:
        log("warning: could not read the remote's constants.py")
        return None
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', raw, re.M)
    if not match:
        log("warning: no __version__ line in the remote's constants.py")
        return None
    return _parse_semver(match.group(1))


# ---------------------------------------------------------------------------
# Subprocess helpers
# ---------------------------------------------------------------------------

def _run(argv: list[str], *, cwd: Path, timeout: int,
         log: Callable[[str], None]) -> int:
    """Run `argv` (list form, no shell), stream every line to `log`, return the exit code.

    Raises UpdateFailed on timeout or on a failure to start the program.
    Called by: _remote_version(), _git_state(), apply_update().
    """
    log(f"$ {' '.join(argv)}  (cwd={cwd})")
    try:
        proc = subprocess.Popen(
            argv, cwd=str(cwd),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, bufsize=1,
        )
    except (OSError, ValueError) as exc:
        raise UpdateFailed(f"could not start {argv[0]!r}: {exc}") from exc
    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            log(line.rstrip("\n"))
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()
        raise UpdateFailed(f"{argv[0]} timed out after {timeout}s")
    finally:
        proc.stdout.close()


def _git(argv: list[str], *, cwd: Path, timeout: int,
         log: Callable[[str], None]) -> int:
    """Run `git argv` via _run(). Called by: _remote_version(), _git_state(), apply_update()."""
    return _run(["git", *argv], cwd=cwd, timeout=timeout, log=log)


# ---------------------------------------------------------------------------
# Safety gates
# ---------------------------------------------------------------------------

def _check_not_root() -> None:
    """Refuse to update as root (the installer already refuses sudo).

    Called by: check(), apply_update().
    """
    if hasattr(os, "geteuid") and os.geteuid() == 0:
        raise UpdateBlocked(
            "refusing to update as root; run as your normal user."
        )


def _check_repo_permissions(repo_dir: Path) -> None:
    """Refuse if the package folder (or a parent up to home) is group/world-writable.

    Mirrors the launcher's safeguard: a writable package folder lets a
    malicious actor swap in code between check and pull.
    Called by: check(), apply_update().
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


def _git_state(repo_dir: Path, log: Callable[[str], None]) -> tuple[str, bool]:
    """Return (branch, dirty). Raises UpdateBlocked/UpdateFailed.

    Called by: check(), apply_update().
    """
    if not (repo_dir / ".git").exists():
        raise UpdateBlocked(f"{repo_dir} is not a git checkout; update requires git.")
    if shutil.which("git") is None:
        raise UpdateBlocked("git is not installed or not on PATH.")
    try:
        branch = subprocess.check_output(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            cwd=str(repo_dir), text=True, stderr=subprocess.DEVNULL,
        ).strip()
        porcelain = subprocess.check_output(
            ["git", "status", "--porcelain"],
            cwd=str(repo_dir), text=True, stderr=subprocess.DEVNULL,
        )
    except subprocess.CalledProcessError as exc:
        raise UpdateFailed(f"git inspection failed: {exc}") from exc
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
    log = log or (lambda _line: None)
    lines: list[str] = []

    def _log(line: str) -> None:
        lines.append(line)
        log(line)

    _log(f"checking updates in {repo_dir}")
    current = read_local_version()
    _log(f"local version: {current}")

    try:
        _check_not_root()
        _check_repo_permissions(repo_dir)
    except UpdateBlocked as exc:
        return UpdateStatus(repo_dir, current, None, False, "?", False,
                            str(exc), tuple(lines))

    try:
        branch, dirty = _git_state(repo_dir, _log)
    except UpdateBlocked as exc:
        return UpdateStatus(repo_dir, current, None, False, "?", False,
                            str(exc), tuple(lines))
    _log(f"branch: {branch}; dirty: {dirty}")

    latest = _remote_version(repo_dir, _log)
    if latest is not None:
        _log(f"remote version: {latest}")
    behind = latest is not None and latest > current

    reason: Optional[str] = None
    if branch != EXPECTED_BRANCH:
        reason = f"on branch {branch!r}, expected {EXPECTED_BRANCH!r}; refusing to update."
    elif dirty:
        reason = "working tree has uncommitted changes; commit or stash before updating."
    elif latest is None:
        reason = "could not reach the remote to read its version."
        
    return UpdateStatus(repo_dir, current, latest, behind, branch, dirty,
                        reason, tuple(lines))


def apply_update(status: UpdateStatus, *,
                 log: Callable[[str], None] = print,
                 dry_run: bool = False) -> int:
    """Apply the update described by `status`. Returns 0 ok, 2 blocked, 3 failed.

    The caller has already confirmed with the user (a dialog in the GUI,
    a prompt in the CLI). Nothing here prompts: a library that prompts
    cannot be tested.
    Called by: cli._cmd_update(), services.apply_update().
    """
    if status.blocked_reason is not None:
        log(f"cannot update: {status.blocked_reason}")
        return 2
    if status.latest is None:
        log("cannot update: the remote version is unknown.")
        return 2
    if not status.behind:
        log(f"already up to date ({status.current}).")
        return 0

    log(f"updating {status.current} -> {status.latest}")
    if dry_run:
        log("dry run: would run `git pull --ff-only` then `python3 install.py`.")
        return 0

    # Re-run the gates immediately before mutating: the tree could have
    # changed since check() (TOCTOU).
    try:
        _check_not_root()
        _check_repo_permissions(status.repo_dir)
        branch, dirty = _git_state(status.repo_dir, log)
        if branch != EXPECTED_BRANCH:
            raise UpdateBlocked(f"branch changed to {branch!r}")
        if dirty:
            raise UpdateBlocked("working tree became dirty during the update")
    except UpdateBlocked as exc:
        log(f"refusing to update: {exc}")
        return 2

    try:
        pull_rc = _git(["pull", "--ff-only", REMOTE, EXPECTED_BRANCH],
                       cwd=status.repo_dir, timeout=PULL_TIMEOUT, log=log)
        if pull_rc != 0:
            raise UpdateFailed(f"git pull exited {pull_rc}")
        after = read_local_version()
        if after != status.latest:
            raise UpdateFailed(
                f"after pull, local version is {after}, expected {status.latest}; "
                "refusing to run the installer on unexpected code."
            )
        install_rc = _run([sys.executable, "install.py"],
                          cwd=status.repo_dir, timeout=INSTALL_TIMEOUT, log=log)
        if install_rc != 0:
            raise UpdateFailed(f"install.py exited {install_rc}")
    except UpdateFailed as exc:
        log(f"update failed: {exc}")
        log("the git tree may be partly updated; run `git status` before retrying.")
        return 3

    log(f"updated to {status.latest}. Restart the app to use it.")
    return 0
