#!/usr/bin/env python3
"""tests/test_15_0_1.py: the fixes of 15.0.1 (the code review's findings).

Run:  python3 tests/test_15_0_1.py
Every test uses throw-away folders for HOME, the runtime folder and the
config, so your real settings, logins and library are never touched.

1. S1  decrypted cookie copies never reach a disk: they go only into the
       runtime folder (memory); a killed run's left-over copies are swept.
2. B3  `download stop` takes the dropped questions off the job's "waiting" count.
3. B4  a job report that cannot be saved is kept, retried, and shown by `download --status`.
4. B5  Play queue refreshes targets without erasing an entry added at the same time.
5. B6  `queue remove` edits mpv's playlist only when it holds exactly the queue it removed from.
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


# ---------------------------------------------------------------- 2-3. B3, B4
import errno  # noqa: E402
import threading  # noqa: E402

from ytmusic_cli import background, commands_download, commands_queue, downloader_client  # noqa: E402
from ytmusic_cli.download import Question, TrackTask  # noqa: E402
from ytmusic_cli.models import QueueEntry  # noqa: E402
from ytmusic_cli.storage import PersistentQueue  # noqa: E402

background.DownloaderSession._release_unlocked = lambda self, everything=False: None   # no login files here
background.DownloaderSession._sync_attention = lambda self: None                        # no banner or notice
background.prune_old_logs = lambda: None
lib = SCRATCH / "library"
lib.mkdir()
task = TrackTask(video_id="AAAAAAAAAAA", url="https://music.youtube.com/watch?v=AAAAAAAAAAA",
                 title="Song", library_root=str(lib), number=1, total=1)


def report_of(job: int) -> dict:
    """The saved report of one job ({} if none)."""
    return next((r for r in downloader_client._load_reports() if r["job"] == job), {})


print("2. download stop and the questions that wait")
session = background.DownloaderSession()
session._report(7, label="song", tracks=1, ok=0, parked=1)         # the job's own report: one question waits
session._park(7, task, Question("exists", {"path": "x"}))
check("before the stop the job says one question waits", report_of(7).get("parked") == 1, str(report_of(7)))
answer = session.stop()
check("stop says one question was dropped", answer.get("discarded_questions") == 1, str(answer))
check("... and the job no longer says it waits for an answer (before: 'waiting' until the report expired)",
      report_of(7).get("parked") == 0, str(report_of(7)))
check("... and the report says why the track has no result",
      any("stopped" in f["error"] for f in report_of(7).get("failed", [])), str(report_of(7).get("failed")))

print("3. a report that cannot be saved")
session = background.DownloaderSession()
real_write = downloader_client._atomic_write_private


def full_disk(path, data):
    """Stands in for a disk that refuses the write."""
    raise OSError(errno.ENOSPC, "No space left on device")


downloader_client._atomic_write_private = full_disk
check("_save_report says False when the disk refuses (before: it hid the failure)",
      downloader_client._save_report({"job": 90, "label": "x", "tracks": 1, "ok": 1, "parked": 0, "answered": 0,
                                      "auto": 0, "notes": [], "failed": [], "when": int(time.time())}) is False)
session._report(31, label="song", tracks=1, ok=1)
check("the session keeps the report it could not write", len(session.unsaved_reports) == 1)
check("the status says so", session.status().get("unsaved_reports") == 1)
lines = commands_download._status_lines({"threads": [], "questions": [], "unsaved_reports": 1})
check("`download --status` shows a warning line", any("could not be written to disk" in line for line in lines), str(lines))
downloader_client._atomic_write_private = real_write
session._report(32, label="song", tracks=1, ok=1)
check("when the disk works again, the kept report is written with the next one",
      report_of(31).get("ok") == 1 and report_of(32).get("ok") == 1 and not session.unsaved_reports,
      f"{report_of(31)} {report_of(32)} {session.unsaved_reports}")
threads = []
for n in range(40, 48):
    threads.append(threading.Thread(target=session._report, args=(n,), kwargs={"label": "song", "tracks": 1, "ok": 1}))
for t in threads:
    t.start()
for t in threads:
    t.join(20)
check("many reports at once all arrive (none lost to the retry list)",
      all(report_of(n).get("ok") == 1 for n in range(40, 48)))

# ---------------------------------------------------------------- 4. B5
print("4. Play queue and an entry added at the same time")
root = SCRATCH / "queue-root"
root.mkdir()


def remote(n: int) -> QueueEntry:
    """A remote queue entry for track n."""
    video = f"Trk{n:08d}"
    return QueueEntry(video_id=video, title=f"Song {n}", artist="Band",
                      target=f"https://music.youtube.com/watch?v={video}", source="remote")


def local_of(entry: QueueEntry, base: Path) -> QueueEntry:
    """The same track after it was downloaded (a real file inside the library folder `base`)."""
    file = base / f"{entry.video_id}.m4a"
    file.write_bytes(b"x")
    return QueueEntry(video_id=entry.video_id, title=entry.title, artist=entry.artist, album=entry.album,
                      target=str(file), source="local")


queue = PersistentQueue(root)
queue.add([remote(1), remote(2)])
seen = queue.entries()
PersistentQueue(root).add([remote(3)])                                   # another terminal, meanwhile
changed = queue.refresh_targets([(seen[0], local_of(seen[0], root))])
now = PersistentQueue(root).entries()
check("the refreshed entry changed", changed == 1 and now[0].source == "local" and now[0].target.endswith(".m4a"))
check("an entry added meanwhile is still there (before: erased by replace_all)",
      [e.video_id for e in now] == [e.video_id for e in (remote(1), remote(2), remote(3))],
      str([e.video_id for e in now]))
PersistentQueue(root).remove(2)                                          # removed meanwhile
check("an entry removed meanwhile is simply skipped",
      queue.refresh_targets([(seen[1], local_of(seen[1], root))]) == 0)
check("the other entries are untouched", [e.video_id for e in PersistentQueue(root).entries()]
      == [remote(1).video_id, remote(3).video_id])

root2 = SCRATCH / "queue-root2"
root2.mkdir()
q2 = PersistentQueue(root2)
q2.add([remote(1), remote(2)])
real_replace_all, real_refresh = PersistentQueue.replace_all, commands_queue._refresh_targets


def refresh_then_race(entries, library):
    """The library search: meanwhile another command adds track 3."""
    PersistentQueue(root2).add([remote(3)])
    return [local_of(entries[0], root2), entries[1]], True


class StubSession:
    """Stands in for mpv: stops queue_start right after the stored queue was refreshed."""

    @classmethod
    def refresh(cls, **kw):
        """Never starts mpv."""
        raise YTMusicWrapperError("stub: mpv not started")

    @classmethod
    def reconnect(cls):
        """No mpv is running."""
        return None


PersistentQueue.replace_all = lambda *a, **k: (_ for _ in ()).throw(AssertionError("queue_start must not replace the whole queue"))
commands_queue._refresh_targets = refresh_then_race
real_mpv = commands_queue.MpvSession
commands_queue.MpvSession = StubSession
try:
    message = refused(lambda: commands_queue.queue_start(root2))
finally:
    commands_queue.MpvSession = real_mpv
    commands_queue._refresh_targets = real_refresh
    PersistentQueue.replace_all = real_replace_all
final = PersistentQueue(root2).entries()
check("queue_start went on to start mpv (the stub's refusal reached us)", "stub: mpv not started" in message, message)
check("queue_start keeps the entry added while it refreshed (3 tracks, the first one now a file)",
      [e.video_id for e in final] == [remote(n).video_id for n in (1, 2, 3)] and final[0].source == "local",
      str([(e.video_id, e.source) for e in final]))

# ---------------------------------------------------------------- 5. B6
print("5. queue remove and mpv's playlist")
root3 = SCRATCH / "queue-root3"
root3.mkdir()
q3 = PersistentQueue(root3)
q3.add([remote(1), remote(2), remote(3)])
gone, before = q3.remove(2)
check("remove returns the entry and the IDs of the queue it removed from",
      gone.video_id == remote(2).video_id and before == [remote(n).video_id for n in (1, 2, 3)], str(before))
message = refused(lambda: q3.remove(1, expected_video_id=remote(9).video_id))
check("a window that saw another track as entry 1 gets 'changed in the meantime', and nothing is removed",
      "changed in the meantime" in message and len(PersistentQueue(root3).entries()) == 2, message)
gone, _ = q3.remove(1, expected_video_id=remote(1).video_id)
check("with the right track it removes", gone.video_id == remote(1).video_id)


class FakeMpv:
    """An mpv whose playlist is the given links; records what was removed."""

    def __init__(self, links):
        self.links = links
        self.removed = []

    def playlist_targets(self):
        """The playlist."""
        return list(self.links)

    def remove_index(self, index0):
        """Remember the removal."""
        self.removed.append(index0)

    def close(self):
        """Nothing to close."""


def link(n: int) -> str:
    """The link mpv holds for track n."""
    return remote(n).target


def run_remove(links, number=2):
    """Queue of tracks 1-3, remove `number` with an mpv holding `links`; returns (result, fake)."""
    root = SCRATCH / f"rm-{secrets_token()}"
    root.mkdir()
    PersistentQueue(root).add([remote(1), remote(2), remote(3)])
    fake = FakeMpv(links)
    real = commands_queue.MpvSession.reconnect
    commands_queue.MpvSession.reconnect = classmethod(lambda cls: fake)
    try:
        return commands_queue.queue_remove(root, number), fake
    finally:
        commands_queue.MpvSession.reconnect = real


def secrets_token() -> str:
    """A short random name for a scratch folder."""
    import secrets
    return secrets.token_hex(4)


result, fake = run_remove([link(1), link(2), link(3)])
check("mpv holds exactly the queue: its entry is removed too", result.synced and fake.removed == [1])
result, fake = run_remove([link(3), link(2), link(1)])
check("mpv holds the same tracks in another order (same length): NOT touched (before: the wrong track was removed)",
      not result.synced and fake.removed == [], str(fake.removed))
result, fake = run_remove([link(1), link(2)])
check("mpv holds fewer tracks: not touched", not result.synced and fake.removed == [])
result, fake = run_remove([link(1), link(2), "https://music.youtube.com/watch?v=Other000001"])
check("mpv holds another track in place of one: not touched", not result.synced and fake.removed == [])
check("the stored queue is changed in every case", result.total == 2)

print(f"\n{'FAILED: ' + str(FAILURES) if FAILURES else 'all passed'}")
with contextlib.suppress(OSError):
    import shutil
    shutil.rmtree(SCRATCH, ignore_errors=True)
sys.exit(1 if FAILURES else 0)
