"""ytmusic_cli/mpv_cleanup.py: stopping mpv players this tool started and lost track of (section 5e).

Overview: Beginner Guide, chapter "ytmusic_cli/mpv_cleanup.py".
"""

import os
import select
import shutil
import signal
import socket
import stat
import sys
import time
from pathlib import Path
from typing import Optional

from .constants import _MPV_TAG_ENV, _MPV_TAG_FG_PREFIX, _ORPHAN_MIN_AGE
from .hardening import _mpv_parent_dirs, _trace
from .storage import _read_last_socket


# ============================================================================
# 5e. STRAY MPV CLEANUP
# ============================================================================
# Overview: Beginner Guide, chapter "ytmusic_cli/mpv_cleanup.py".

def _proc_start_ticks(pid: int) -> Optional[int]:
    """When a process started, in clock ticks since boot (field 22 of /proc/<pid>/stat); None if unknown.

    A process ID can be reused after its process ends; the pair (pid, start
    time) cannot, so it identifies one process for good.
    Called by: _proc_age_seconds(), _kill_with_escalation(), _reap_orphan_mpv(), keyring_logins._write_owner_list(),
        keyring_logins._owner_has_ended().
    """
    try:
        text = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        # The command name (field 2) is in parentheses and may contain spaces or ")",
        # so the fields are counted from the LAST ")".
        return int(text.rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError):
        return None


def _proc_age_seconds(pid: int, start_ticks: Optional[int] = None) -> Optional[float]:
    """How long a process has been running, read from /proc (Linux only); None if unknown.

    Called by: _reap_orphan_mpv().
    """
    if start_ticks is None:
        start_ticks = _proc_start_ticks(pid)
    if start_ticks is None:
        return None
    try:
        uptime = float(Path("/proc/uptime").read_text().split()[0])
        return uptime - start_ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None


def _kill_with_escalation(pid: int, start_ticks: int) -> bool:
    """Stop one process: ask politely (SIGTERM), then force it (SIGKILL) after 2 seconds.

    `start_ticks` is the start time read when the process was judged; if the
    number now belongs to another process, nothing is sent. Where the system
    has pidfds (Linux 5.3+), the process is pinned first and every signal goes
    through it, so even a number reused during the 2-second wait is safe.
    Returns True if a signal was sent.
    Called by: _reap_orphan_mpv().
    """
    pidfd: Optional[int] = None
    if hasattr(os, "pidfd_open") and hasattr(signal, "pidfd_send_signal"):
        try:
            pidfd = os.pidfd_open(pid)
        except ProcessLookupError:
            return False
        except OSError as exc:
            _trace("_kill_with_escalation", f"no pidfd ({type(exc).__name__}); using start-time checks")
    try:
        # Checked AFTER pinning: if the start time still matches, the pidfd is our process.
        if _proc_start_ticks(pid) != start_ticks:
            _trace("_kill_with_escalation", "the process changed before it was stopped; left alone")
            return False
        if not _send(pid, pidfd, signal.SIGTERM):
            return False
        if pidfd is not None:
            ended, _, _ = select.select([pidfd], [], [], 2.0)
            if ended:
                return True
        else:
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if _proc_start_ticks(pid) != start_ticks:
                    return True
                time.sleep(0.05)
            if _proc_start_ticks(pid) != start_ticks:
                return True
        _trace("_kill_with_escalation", "mpv did not stop within 2 s; forcing it")
        _send(pid, pidfd, signal.SIGKILL)
        return True
    finally:
        if pidfd is not None:
            os.close(pidfd)


def _send(pid: int, pidfd: Optional[int], sig: int) -> bool:
    """Send `sig` through the pidfd if there is one, else by number. False if the process is gone or not ours.

    Called by: _kill_with_escalation().
    """
    try:
        if pidfd is not None and sys.platform.startswith("linux"):   # only Linux has pidfds
            signal.pidfd_send_signal(pidfd, sig)
        else:
            os.kill(pid, sig)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        _trace("_send", "not allowed to signal that process; left alone")
        return False


def _in_our_mpv_area(sock_path: Path) -> bool:
    """True if `sock_path` lies in a ytm-* folder directly inside one of _mpv_parent_dirs().

    That is where open_persistent makes mpv's private folders. Says nothing
    about who owns the folder; callers check that too.
    Called by: _remove_socket_dir(), _socket_folder_is_ours().
    """
    parent = Path(sock_path).parent
    if not parent.name.startswith("ytm-"):
        return False
    try:
        return parent.parent.resolve() in _mpv_parent_dirs()
    except (OSError, RuntimeError):
        return False


def _remove_socket_dir(sock_path: Path) -> None:
    """Delete mpv's private ytm-* folder, after waiting for its socket to go.

    Only folders directly inside one of _mpv_parent_dirs(), named ytm-* and
    owned by us are removed.

    Called by: MpvSession.shutdown(), queue_start(), player_quit(),
    _end_private_mpv(), play_with_mpv(), _reap_orphan_mpv().
    """
    parent = Path(sock_path).parent
    if not _in_our_mpv_area(Path(sock_path)):
        return
    try:
        st = parent.lstat()
    except OSError:
        return
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        return
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        try:
            if not sock_path.exists():
                break
        except OSError:
            break
        time.sleep(0.05)
    shutil.rmtree(parent, ignore_errors=True)


def _reachable_live_socket() -> Optional[Path]:
    """The remembered live session's socket, if something answers on it; else None.

    Called by: _reap_orphan_mpv().
    """
    live_socket = _read_last_socket()
    if live_socket is None:
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            s.connect(str(live_socket))
    except OSError:
        return None
    return live_socket


def _orphan_mpv_candidate(entry: Path, tag_prefix: bytes) -> Optional[tuple[int, bytes]]:
    """(pid, command line) of a process that may be one of our stray mpv players, else None.

    Checks, in order: a process folder of yours that can be read; not this
    program; the program itself is named exactly mpv (the second word covers
    mpv started through a wrapper script, "/bin/sh /usr/local/bin/mpv ...");
    carries our environment tag; and a "fg-<pid>" tag only while that owner is
    gone. Every check must pass, so the order only sets the cost: the command
    line is short and rules out almost every process, so the environment (often
    several KB) is read only for an mpv. Age and socket checks are the caller's.
    Called by: _reap_orphan_mpv().
    """
    if not entry.name.isdigit():
        return None
    pid = int(entry.name)
    if pid == os.getpid():
        return None
    try:
        if entry.stat().st_uid != os.getuid():
            return None
        cmdline = (entry / "cmdline").read_bytes()
        head = cmdline.split(b"\x00")[:2]
        if not any(os.path.basename(word) == b"mpv" for word in head):
            return None
        env_bytes = (entry / "environ").read_bytes()
    except (OSError, PermissionError):
        return None
    tag_value = next((v[len(tag_prefix):] for v in env_bytes.split(b"\x00")
                      if v.startswith(tag_prefix)), None)
    if tag_value is None:
        return None
    # Not the kept-alive tag, so it must be "fg-<owner pid>": leave it alone
    # while that owner is still running.
    if tag_value != b"1":
        owner = tag_value[len(_MPV_TAG_FG_PREFIX):]
        if not tag_value.startswith(_MPV_TAG_FG_PREFIX.encode()) or not owner.isdigit():
            return None
        if Path(f"/proc/{int(owner)}").exists():
            return None
    return pid, cmdline


def _mpv_socket_argument(cmdline: bytes) -> Optional[Path]:
    """The path after --input-ipc-server= in an mpv command line, or None.

    Called by: _reap_orphan_mpv().
    """
    for part in [c for c in cmdline.split(b"\x00") if c]:
        if part.startswith(b"--input-ipc-server="):
            return Path(part.split(b"=", 1)[1].decode("utf-8", "replace"))
    return None


def _reap_orphan_mpv() -> None:
    """Stop mpv processes this tool started that nothing uses any more (Linux).

    Every mpv we start carries the environment tag YTMUSIC_CLI_KEEPALIVE:
    "1" for the kept-alive player, "fg-<pid>" for a --no-keep-alive one.
    A kept-alive mpv is spared if it is the remembered live session. A
    foreground mpv is spared while its owner process is alive. Anything
    younger than _ORPHAN_MIN_AGE (30 seconds, longer than the wait for a new
    mpv's socket), or whose age cannot be read, is spared. The
    full list of checks is at the top of this section.
    Called by: _prepare_run() at start and at exit, services.startup() (the window), and MpvSession.refresh().
    """
    if not sys.platform.startswith("linux"):
        return
    tag_prefix = f"{_MPV_TAG_ENV}=".encode()
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return
    live_socket: Optional[Path] = None
    asked = False                           # the live socket is asked about once, and only if an mpv needs it
    for entry in proc_root.iterdir():
        candidate = _orphan_mpv_candidate(entry, tag_prefix)
        if candidate is None:
            continue
        pid, cmdline = candidate
        start_ticks = _proc_start_ticks(pid)
        age = _proc_age_seconds(pid, start_ticks)
        if start_ticks is None or age is None or age < _ORPHAN_MIN_AGE:
            continue
        sock = _mpv_socket_argument(cmdline)
        if sock is None:
            continue
        if not asked:
            live_socket, asked = _reachable_live_socket(), True
        if live_socket is not None and sock == live_socket:
            continue
        if not _socket_folder_is_ours(sock):
            _trace("_reap_orphan_mpv", "a tagged mpv whose folder is not one of ours; left alone")
            continue
        if _kill_with_escalation(pid, start_ticks):
            _trace("_reap_orphan_mpv", "stopped an mpv that nothing uses any more")
            _remove_socket_dir(sock)


def _socket_folder_is_ours(sock: Path) -> bool:
    """True if mpv's socket `sock` is in a private folder this tool made.

    The path must be absolute and in a ytm-* folder inside _mpv_parent_dirs()
    (_in_our_mpv_area). If that folder still exists it must be a real folder
    (not a link) that you own. A folder that is already gone is accepted:
    an mpv whose folder was removed is exactly the stray player this cleanup
    is for, and the other checks (your account, our tag, the name mpv) hold.
    Called by: _reap_orphan_mpv().
    """
    if not sock.is_absolute() or not _in_our_mpv_area(sock):
        return False
    try:
        st = sock.parent.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid()
