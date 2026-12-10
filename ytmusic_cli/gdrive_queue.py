"""ytmusic_cli/gdrive_queue.py: the upload thread ("thread 4") of the background downloader (staging doc, section 3).

Overview: Beginner Guide, chapter "ytmusic_cli/gdrive_queue.py".

One thread, started on the first upload job, uploads ONE file at a time across all jobs, jobs first in first
out. The session (background.py) keeps it honest:

    * `busy` is true from the moment a job is queued until the last one is finished; download thread 2 pauses
      while it is (it finishes its track, takes no new one), and wakes when `on_change()` is called;
    * stop() sets one Event: waits end, a running upload is abandoned (nothing is left half-made in Drive:
      an unfinished resumable upload creates no file), queued jobs are handed back to be reported;
    * every file goes through gdrive_files.open_checked() just before it is sent, whatever the request said.

A failure is written to the job's log (job_notes, redacted, kept 48 hours) as one line:
    upload failed [stage]: upload_job > _upload_one > <where>: <plain sentence>
so the log shows which step failed and the chain of functions that led there. The same sentence is in the
job report. A failure that every later file would share (quota full, signed out) ends the job at once.
"""

import os
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .constants import YTMusicWrapperError
from .local_trash import trash_file
from .gdrive_client import DriveClient, DriveError, Stopped
from .gdrive_files import GuardedFile, Refused, check_file, open_checked
from .hardening import _clamp_text, _trace
from .job_notes import JobNotes, job_scope, note

_JOB_NOTES_MAX = 30          # notes kept per job report (the full text is in the job log)
_MAX_REPLACED = 5            # --replace-remote: more same-named copies than this and nothing is replaced


@dataclass
class UploadJob:
    """One `gdrive upload` command, from the moment the downloader accepts it.

        id             the job number (shared with download jobs)
        files          what collect_files() passed
        folder         the destination: a Drive folder name or ID, or None for the default
        library_root   the library folder (for the "inside the library" rule)
        allow_outside  True when --allow-outside-library was given
        state          "queued", "running" or "done"
        done, ok       files finished, files uploaded
        failed         (file name, reason) for each file not uploaded
        notes          warnings (a name that got a number, ...); at most _JOB_NOTES_MAX
        stopped        True when the downloader stopped before the job finished
        convert        (format, quality or None): convert each file first, then upload the converted file
        replace_local  with `convert`: move the ORIGINAL to the desktop Trash once its upload is verified
        replace_remote an earlier upload of the same name in the folder goes to Drive's trash once the new
                       one is verified (strict: both copies stay if anything goes wrong)
    """
    id: int
    files: list[GuardedFile]
    folder: Optional[str]
    library_root: Path
    allow_outside: bool
    state: str = "queued"
    done: int = 0
    ok: int = 0
    failed: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    stopped: bool = False
    convert: Optional[tuple[str, Optional[str]]] = None
    replace_local: bool = False
    replace_remote: bool = False


class UploadQueue:
    """The upload thread and its queue of jobs.

        report(job)     called (no lock held) when a job ends, to write its report
        on_change()     called (no lock held) when the queue goes from busy to idle
        client_factory  makes the DriveClient (the tests give a fake)
    Made by: DownloaderSession._uploads(). Used by: DownloaderSession.
    """

    def __init__(self, *, report: Callable[[UploadJob], None], on_change: Callable[[], None],
                 client_factory: Optional[Callable[[threading.Event], DriveClient]] = None) -> None:
        """Set up empty; the thread starts with the first job. Called by: DownloaderSession._uploads()."""
        self.stop_event = threading.Event()
        self._report, self._on_change = report, on_change
        self._client_factory = client_factory or DriveClient
        self._cond = threading.Condition()
        self._jobs: list[UploadJob] = []
        self._running: Optional[UploadJob] = None
        self._current: Optional[str] = None
        self._percent = 0
        self._busy = False
        self.thread: Optional[threading.Thread] = None

    @property
    def busy(self) -> bool:
        """True while a job is queued or running. A plain read: safe to call while holding another lock.

        Called by: DownloaderSession._upload_busy().
        """
        return self._busy

    def submit(self, job: UploadJob) -> bool:
        """Queue a job and start the thread if this is the first. False when the queue is stopping.

        Called by: DownloaderSession.add_upload().
        """
        with self._cond:
            if self.stop_event.is_set():
                return False
            self._jobs.append(job)
            self._busy = True
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, name="upload-4", daemon=True)
                self.thread.start()
            self._cond.notify_all()
        return True

    def status(self) -> dict[str, object]:
        """What `download --status` shows about uploads: busy, the file being sent, its percent, jobs waiting.

        Called by: DownloaderSession.status().
        """
        with self._cond:
            return {"busy": self._busy, "running": self._current, "percent": self._percent,
                    "waiting_jobs": len(self._jobs), "job": self._running.id if self._running else None}

    def jobs_summary(self) -> list[dict[str, object]]:
        """The queued and running jobs as status rows (direction "up").

        Called by: DownloaderSession.status().
        """
        with self._cond:
            rows = ([self._running] if self._running else []) + self._jobs
            return [{"id": j.id, "kind": "upload", "state": j.state, "done": j.done, "total": len(j.files),
                     "parked": 0, "direction": "up"} for j in rows]

    def stop(self) -> list[UploadJob]:
        """Stop: wake every wait, abandon the running upload, and return the queued jobs that never started.

        Called by: DownloaderSession.stop().
        """
        with self._cond:
            self.stop_event.set()
            dropped, self._jobs = self._jobs, []
            self._cond.notify_all()
        for job in dropped:
            job.stopped, job.state = True, "done"
        return dropped

    # ---- the thread ---------------------------------------------------------------

    def _run(self) -> None:
        """Body of the upload thread: take the oldest job, run it, report it, repeat until stopped.

        Called by: UploadQueue.submit() (as a thread).
        """
        client = self._client_factory(self.stop_event)
        while True:
            with self._cond:
                while not self._jobs and not self.stop_event.is_set():
                    self._cond.wait(1.0)
                if self.stop_event.is_set():
                    self._running, self._busy = None, False
                    return
                job = self._jobs.pop(0)
                job.state, self._running = "running", job
            try:
                self._run_job(job, client)
            except Exception as exc:  # noqa: BLE001 - one job's crash never ends the thread; it is in the report
                _trace("gdrive_queue._run", f"job {job.id}: unexpected {type(exc).__name__}")
                job.failed.append(("(the rest of the job)", f"internal error ({type(exc).__name__})"))
            job.state = "done"
            try:
                self._report(job)
            except Exception as exc:  # noqa: BLE001 - a report that cannot be written must not stop the queue
                _trace("gdrive_queue._run", f"job {job.id}: report failed: {type(exc).__name__}")
            with self._cond:
                self._running, self._current, self._percent = None, None, 0
                idle = not self._jobs
                if idle:
                    self._busy = False
            if idle:
                self._on_change()

    def _run_job(self, job: UploadJob, client: DriveClient) -> None:
        """Upload every file of `job`, one at a time. A fatal failure or a stop ends the job, counting the rest.

        Called by: UploadQueue._run().
        """
        remaining = list(job.files)
        why_not = ""
        try:
            with job_scope(job.id, "folder") as collected:
                try:
                    folder_id = client.ensure_folder(job.folder)
                except Stopped:
                    raise
                except YTMusicWrapperError as exc:
                    stage = getattr(exc, "stage", "") or "destination folder"
                    where = getattr(exc, "where", "") or "ensure_folder"
                    note(f"upload failed [{stage}]: upload_job > {where}: {exc}")
                    why_not = f"the Drive folder could not be used: {_clamp_text(str(exc), 160)}"
                    raise _EndJob() from None
                finally:
                    self._take(job, collected)
            while remaining:
                gf = remaining[0]
                fatal = self._upload_one(job, client, folder_id, gf)
                remaining.pop(0)
                if fatal:
                    why_not = fatal
                    break
        except Stopped:
            job.stopped = True
            why_not = "stopped before this file was uploaded (the local file is untouched)"
        except _EndJob:
            pass
        for gf in remaining:
            job.done += 1
            job.failed.append((gf.name, why_not or "not uploaded"))

    def _take(self, job: UploadJob, collected: JobNotes) -> None:
        """Move a job scope's notes into the job (bounded). Called by: _run_job(), _upload_one()."""
        for text in collected.take():
            if len(job.notes) < _JOB_NOTES_MAX:
                job.notes.append(text)

    def _upload_one(self, job: UploadJob, client: DriveClient, folder_id: str, gf: GuardedFile) -> str:
        """Check, name and upload ONE file; count it in the job. Returns "" or, when later files would fail the
        same way, the sentence to give them.

        Called by: UploadQueue._run_job().
        """
        with self._cond:
            self._current, self._percent = gf.name, 0

        def progress(sent: int, total: int) -> None:
            """Remember the percent for `download --status`. Called by: DriveClient.upload()."""
            self._percent = int(sent * 100 / total) if total else 0

        fatal = ""
        with job_scope(job.id, gf.name) as collected:
            try:
                target, converted = self._convert_first(job, gf)
                with open_checked(target, job.library_root, job.allow_outside) as opened:
                    old_ids: list[str] = []
                    if job.replace_remote:
                        old_ids = client.find_ids(folder_id, target.name)
                        if len(old_ids) > _MAX_REPLACED:
                            raise DriveError(f"{len(old_ids)} files with that name are already in the Drive folder, "
                                             "so nothing was replaced and nothing was uploaded.", "look for the name",
                                             "_upload_one: too many same-named copies")
                        name = target.name
                    else:
                        name, suffixed = client.unique_name(folder_id, target.name)
                        if suffixed:
                            note(f"'{target.name}' was already in that Drive folder, so it was uploaded as '{name}'.")
                    client.upload(opened, folder_id, name, progress)
                job.ok += 1
                self._replace_remote(client, old_ids, name)
                if converted and job.replace_local:
                    self._replace_local(gf)
            except Stopped:
                self._take(job, collected)            # _run_job counts this file with the rest: "stopped"
                raise
            except Refused as exc:
                note(f"not uploaded [guards]: upload_job > _upload_one > open_checked: {exc}")
                job.failed.append((gf.name, str(exc)))
            except YTMusicWrapperError as exc:
                stage = getattr(exc, "stage", "") or "sign-in"
                where = getattr(exc, "where", "") or "access_token"
                note(f"upload failed [{stage}]: upload_job > _upload_one > {where}: {exc}")
                job.failed.append((gf.name, _clamp_text(str(exc), 300)))
                if getattr(exc, "fatal", not isinstance(exc, DriveError)):
                    fatal = _clamp_text(str(exc), 160)
            except Exception as exc:  # noqa: BLE001 - this file's failure, in the report; the job goes on
                note(f"upload failed [internal]: upload_job > _upload_one: {type(exc).__name__}")
                job.failed.append((gf.name, f"internal error ({type(exc).__name__})"))
        self._take(job, collected)
        job.done += 1
        return fatal


    def _convert_first(self, job: UploadJob, gf: GuardedFile) -> tuple[GuardedFile, bool]:
        """(the file to upload, whether it is a NEW file made here). Without `convert` that is the file itself.

        With `convert`: a file already in the wanted format is uploaded as it is; any other is converted by the
        same code as the `convert` command (ffprobe check, free space, a private temporary file, length
        check, never overwriting), always KEEPING the original here. The converted file then passes the
        normal upload guards, exactly like a file named on the command line.
        Raises Refused (a sentence) when it cannot be converted or the result is not uploadable.
        Called by: UploadQueue._upload_one().
        """
        if job.convert is None:
            return gf, False
        audio_format, quality = job.convert
        if os.path.splitext(gf.path)[1].lower() == f".{audio_format}":
            note(f"'{gf.name}' is already {audio_format}, so it is uploaded as it is.")
            return check_file(gf.path, job.library_root, job.allow_outside), False
        from .convert import convert_file, convert_options
        result = convert_file(Path(gf.path), convert_options(audio_format, quality, replace=False),
                              job.library_root, self.stop_event.is_set)
        if self.stop_event.is_set():
            raise Stopped()
        if result.status != "converted" or result.output is None:
            raise Refused(f"it could not be converted: {_clamp_text(result.message, 200)}")
        note(f"converted: {_clamp_text(result.message, 200)}")
        return check_file(str(result.output), job.library_root, job.allow_outside), True

    def _replace_remote(self, client: DriveClient, old_ids: list[str], name: str) -> None:
        """Strict replace: the new copy is verified (upload() did that), only now the older copies go to Drive's trash.

        A failure never fails the file (it is uploaded and verified): both copies stay and a note says which.
        Never a delete: trashed=true.
        Called by: UploadQueue._upload_one().
        """
        for file_id in old_ids:
            try:
                client.trash(file_id)
                note(f"the earlier Drive copy of '{name}' was moved to Drive's trash.")
            except (YTMusicWrapperError, Stopped) as exc:
                note(f"'{name}' was uploaded, but the earlier Drive copy could not be moved to Drive's trash "
                     f"({_clamp_text(str(exc), 120) or 'stopped'}); both copies remain.")

    def _replace_local(self, gf: GuardedFile) -> None:
        """--replace: move the ORIGINAL (not the converted file) to the desktop Trash, now that Drive holds a verified copy.

        Only if the original is still the same file, unchanged; otherwise it is kept and a note says why. If the
        Trash cannot take it, it is kept too. Never a delete.
        Called by: UploadQueue._upload_one().
        """
        try:
            now = os.lstat(gf.path)
            if (now.st_dev, now.st_ino, now.st_size, now.st_mtime_ns) != (gf.dev, gf.ino, gf.size, gf.mtime_ns):
                note(f"'{gf.name}' was uploaded, but the original changed meanwhile, so it was kept.")
                return
            where = trash_file(Path(gf.path), (gf.dev, gf.ino))
            note(f"the original '{gf.name}' was moved to your Trash ({_clamp_text(where.parent.parent.name, 40)}).")
        except (OSError, YTMusicWrapperError) as exc:
            note(f"'{gf.name}' was uploaded, but the original could not be moved to the Trash "
                 f"({_clamp_text(str(exc), 160)}); it was kept.")


class _EndJob(Exception):
    """Internal: the job cannot start (no destination folder); every file is counted as not uploaded."""
