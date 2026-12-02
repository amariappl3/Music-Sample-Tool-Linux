#!/usr/bin/env python3
"""tests/test_15_0_1.py: the fixes of 15.0.1 (the code review's findings).

Run:  python3 tests/test_15_0_1.py
Every test uses throw-away folders for HOME, the runtime folder and the
config, so your real settings, logins and library are never touched.

1. S1  decrypted cookie copies never reach a disk: they go only into the
       runtime folder (memory); a killed run's left-over copies are swept.
"""

import contextlib
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT))

SCRATCH = Path(tempfile.mkdtemp(prefix="t1501-"))
HOME = SCRATCH / "home"
RUN = SCRATCH / "run"
HOME.mkdir()
RUN.mkdir(mode=0o700)
os.environ.update(HOME=str(HOME), XDG_RUNTIME_DIR=str(RUN), XDG_CONFIG_HOME=str(SCRATCH / "cfg"))
os.environ.pop("MPV_YTDL_COOKIES", None)

from ytmusic_cli import cookie_files  # noqa: E402
from ytmusic_cli.constants import YTMusicWrapperError  # noqa: E402

FAILURES = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    """Print one result line and count failures."""
    global FAILURES
    FAILURES += not ok
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


def dead_pid() -> int:
    """The id of a process that has already ended."""
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def refused(call) -> str:
    """The message of the YTMusicWrapperError that `call` raises, or '' when it does not raise."""
    try:
        call()
    except YTMusicWrapperError as exc:
        return str(exc)
    return ""


# ---------------------------------------------------------------- 1. S1
print("1. decrypted cookie copies stay in memory")
SECRET = b"# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tsecret\n"
cookie_files._cookie_file_bytes = lambda src: SECRET          # stands in for the gpg step
profile = SCRATCH / "work.gpg"
profile.write_bytes(b"x")
plain = SCRATCH / "cookies.txt"
plain.write_bytes(SECRET)

copy = cookie_files._private_cookie_copy(str(profile), "run-1.txt")
check("with a runtime folder, a saved profile is copied into it", copy.is_relative_to(RUN) and copy.read_bytes() == SECRET)
check("the copy is 0600", stat.S_IMODE(copy.stat().st_mode) == 0o600)
copy.unlink()

del os.environ["XDG_RUNTIME_DIR"]
message = refused(lambda: cookie_files._private_cookie_copy(str(profile), "run-2.txt"))
check("without a runtime folder, a saved profile is refused with a clear message",
      "XDG_RUNTIME_DIR" in message and "desktop session" in message, message)
check("... and nothing was written below the cache folder",
      not (HOME / ".cache").exists() or not any(p.is_file() for p in (HOME / ".cache").rglob("*")))
disk_folder = HOME / ".cache" / "ytmusic-cli" / "mpv" / "ytm-abc"
disk_folder.mkdir(parents=True, mode=0o700)
message = refused(lambda: cookie_files._private_cookie_copy(str(profile), "mpv-cookies.txt", disk_folder))
check("mpv's own folder on disk is refused too (the folder falls back to cache without a runtime folder)",
      "XDG_RUNTIME_DIR" in message and not (disk_folder / "mpv-cookies.txt").exists(), message)
copy = cookie_files._private_cookie_copy(str(plain), "run-3.txt")
check("a plain cookies.txt (already plain text) may still be copied to cache",
      copy.read_bytes() == SECRET and ".cache" in copy.parts)
copy.unlink()
os.environ["XDG_RUNTIME_DIR"] = str(RUN)

link_target = SCRATCH / "elsewhere"
link_target.mkdir(mode=0o700)
(RUN / "ytmusic-cli" / "mpvlink").symlink_to(link_target)
message = refused(lambda: cookie_files._private_cookie_copy(str(profile), "x.txt", RUN / "ytmusic-cli" / "mpvlink"))
check("a link inside the runtime folder that points out of it is not taken as memory and nothing is written through it",
      bool(message) and not (link_target / "x.txt").exists(), message)

print("   the sweep")
folder = RUN / "ytmusic-cli" / "cookies"
folder.mkdir(parents=True, exist_ok=True, mode=0o700)
gone = dead_pid()
mine = folder / f"run-{os.getpid()}-{'a' * 16}.txt"
stale = folder / f"run-{gone}-{'b' * 16}.txt"
old_format_old = folder / f"run-{'c' * 16}.txt"
old_format_new = folder / f"run-{'d' * 16}.txt"
other_name = folder / "keep-me.txt"
for path in (mine, stale, old_format_old, old_format_new, other_name):
    path.write_bytes(SECRET)
long_ago = time.time() - 7200
os.utime(old_format_old, (long_ago, long_ago))
planted = folder / f"run-{gone}-{'e' * 16}.txt.target"
planted.write_bytes(b"not a cookie copy")
linked = folder / f"run-{gone}-{'f' * 16}.txt"
linked.symlink_to(planted)

count = cookie_files._sweep_cookie_copies()
check("a copy of a run that no longer exists is deleted", not stale.exists())
check("a copy of a run that is still alive is kept", mine.exists())
check("an older-format copy more than an hour old is deleted; a newer one is kept",
      not old_format_old.exists() and old_format_new.exists())
check("a file with another name is never touched", other_name.exists())
check("a link is never followed or deleted", linked.is_symlink() and planted.exists())
check("the sweep says how many it deleted", count == 2, str(count))
check("a second sweep finds nothing", cookie_files._sweep_cookie_copies() == 0)

seen: list[str] = []
real_location = cookie_files._cookie_location
cookie_files._cookie_location = lambda text: ("file", str(plain))
stale2 = folder / f"run-{gone}-{'1' * 16}.txt"
stale2.write_bytes(SECRET)
with cookie_files._cookie_copy("whatever") as chosen:
    path = Path(chosen[1])
    seen.append(path.name)
    inside = path.exists()
check("a run makes its copy as run-<its pid>-<random>.txt and deletes it afterwards",
      inside and seen[0].startswith(f"run-{os.getpid()}-") and not path.exists(), seen[0])
check("starting a run also sweeps the copies of killed runs", not stale2.exists())
cookie_files._cookie_location = real_location

print(f"\n{'FAILED: ' + str(FAILURES) if FAILURES else 'all passed'}")
with contextlib.suppress(OSError):
    import shutil
    shutil.rmtree(SCRATCH, ignore_errors=True)
sys.exit(1 if FAILURES else 0)
