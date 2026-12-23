# Chapter: Updating from the tool itself

Overview: Beginner Guide, chapter "ytmusic_cli/updates.py",
"ytmusic_cli/commands_update.py", "ytmusic_gui/update_dialog.py".

This chapter is the outline the Word/PDF guide is authored from. It
introduces the update feature (an `update` command and an Update
button in the window) and walks through the code that makes it work.

## 1. Why an update engine is its own module

The command (`commands_update.py`) and the button (`main_window.py`,
through `services.check_updates` and `services.apply_update`) only ask
and show. Every decision is in `ytmusic_cli/updates.py`, so the two
cannot drift apart. It imports nothing from the window, so it is the
same file in the Linux and Mac copies; what differs (the address, the
trusted folders for git) is in `constants.py`.

## 2. Where an update comes from: `UpdateSource`

`default_source()` reads `UPDATE_URL`, `UPDATE_BRANCH` and
`UPDATE_SIGNERS_NAME` from constants.py. Why the address is fixed in
the code rather than taken from `.git/config`'s `origin`: whoever can
change that file, or `~/.gitconfig` (`url.*.insteadOf`), could
otherwise choose what the update installs. The tests pass their own
`UpdateSource` that points at a local repo.

## 3. `_Git`: running git safely

Read `_Git.__init__` and `_clean_env()`. git is found with
`hardening._resolve_tool` (the same rule as mpv and ffmpeg), every
`GIT_*` variable is removed, the system and user settings are ignored,
and each call gets `-c` settings that turn off hooks, fsmonitor and
submodules and allow one protocol only. Why each one matters: git can
run programs named in its settings, and a pull runs hooks.

## 4. `_run()`: output as it arrives, and a timeout that works

A reader thread forwards each line; the main thread waits with a
timeout. Why reading in the main thread would not work: `for line in
proc.stdout` blocks until the program ends, so a timeout checked
afterwards never fires. On a timeout the whole process group is killed.
`stdin` is `/dev/null`, so nothing can wait at a password prompt.

## 5. The versions: `Version` and `_version_at()`

`Version` is a `NamedTuple` of three numbers, so `<`, `<=` and `==`
just work (1.2.10 is after 1.2.9). `_version_at(git, rev)` reads the
version from a commit with `git show`, never from the running program:
after a merge the running program still has the old version in memory.

## 6. The safety gates

Read `_gates()` and `_repo_problem()`. Not root; the package folder,
every folder above it and everything in it (`.git` and its hooks
included; inside a top-level `.venv` or `venv` only the folder
itself is checked, as every venv holds links) safe from other accounts, by
`constants._library_problem`'s rule; a signers file; on main; no
change to a tracked file. Why untracked files are allowed: a
fast-forward never overwrites one (git refuses instead), and Finder
writes `.DS_Store` files.

## 7. `check()`: one commit, recorded

The gates first (nothing is fetched when they refuse). Then one branch
is fetched into a private ref, and its commit is recorded in
`UpdateStatus.commit`. It is offered only when it is newer by version,
a fast-forward, and signed by a key in your `update-signers` (git
`verify-commit` with an ssh allowed-signers file). Why the signers file
comes from your copy: the fetched copy could list any key.

Only an ssh signature counts. `gpg.format=ssh` sets how git *signs*, not
how it *checks*: git picks the checker from the signature itself, so an
OpenPGP signature would be checked by `gpg` against your own keyring
and never against `update-signers`. So `_signed_by_listed_key()` first
reads the raw commit and requires exactly one `gpgsig` header, an ssh
one; `_Git` also points `gpg.openpgp.program` and `gpg.x509.program` at
`/dev/null` and sets `gpg.minTrustLevel=fully`.

## 8. `apply_update()`: install exactly what was checked

Under a lock (`flock` on a file in `.git`), every gate again, the
downloader not running, HEAD unchanged since the check, the signature
again. Then `git merge --ff-only <commit>` (no second fetch: the
server may have moved on), a check that HEAD is that commit with the
offered version, and `install.py`. If `install.py` fails, `_roll_back`
puts the folder back and `install.py` runs again so the libraries match.

## 9. The command and the window

`commands_update._cmd_update`: the exit codes (0, 2, 3, and 10 for
"waiting"; 1 stays "error"), why `--json` needs `--check`, `--dry-run`
or `--yes`, and why asking needs a terminal (`_confirm_update`, the
same pattern as `convert --replace`).

`main_window.update_app()`: the check and the install run on their
own runner, lines arrive through the `update_line` signal (sent on
the runner's thread, delivered in order on the window's thread), and
the window cannot be closed while an update runs. After an install the
panels are turned off until the window is reopened.

## 10. Failure taxonomy

`UpdateBlocked`: a gate refused and nothing was changed (exit 2).
`UpdateFailed`: a step failed or timed out; the message says what
state the folder was left in (exit 3).

## 11. Testing

Read `tests/test_updates.py`. It builds, inside the project folder, a
bare repo as the server, a release folder that pushes ssh-signed
commits to it, and installed copies cloned from it, then installs end
to end: a newer signed release, the server moving on after the check,
a planted hook, unsigned and wrongly signed commits, an older version,
a failing `install.py`, the lock, and the timeouts. Run it with
`python tests/test_updates.py`.

# Chapter: Google Drive sign-in

Overview: Beginner Guide, chapter "ytmusic_cli/gdrive_auth.py", "ytmusic_cli/commands_gdrive.py",
"ytmusic_gui/logins_panel.py" (the Drive row). Outline the Word/PDF guide is authored from.

## 1. What OAuth sign-in is, in one page

The tool never sees your Google password. It opens Google's page in your browser; you choose the account and
press Allow; Google sends the browser back to a tiny listener on your own computer with a one-time `code`; the
tool trades the code for tokens. Read `login()` top to bottom: it is exactly those steps, in that order.

## 2. PKCE and `state`: why a stolen code is useless

`_pkce_pair()` makes a random secret (the verifier) and sends only its SHA-256 (the challenge) to the browser.
Trading the code needs the verifier, which never left this process. `state` is a second random value the
listener requires back, so a web page cannot push a forged answer in (`_LoopbackHandler.do_GET`). The listener
also checks the `Host` header, so a hostile DNS name cannot reach it.

## 3. The one permission: `drive.file`

`_check_scope()` refuses a grant of anything else, revokes it, and stores nothing. Why: the tool only ever needs
the files it creates itself.

## 4. Where the token lives, and why there is no file fallback

`keyring_logins.save_secret()`; the background downloader cannot ask for a password, so an encrypted file would
not work. `_check_keyring_first()` runs before the browser opens so you are told at once. Compare with the
cookie logins, which can use gpg and a password.

## 5. Talking to Google: `_google_request()` and `check_google_url()`

One function does all network I/O: https only, an exact host list, no redirects, timeouts, a 1 MiB cap, and
errors that name the kind of failure but never an address or a body. `register_secret()` is called the moment a
token arrives, so the redaction in `_trace()`, job notes and reports hides it even if a later line mentions it.

## 6. Keeping the sign-in alive: `access_token()`

Access tokens last about an hour. `access_token()` reuses a valid one with no network call, renews an old one
under `secret_lock()` (so two processes do not renew at once), keeps the refresh token, and turns
`invalid_grant` into "sign in again". Testing-mode apps lose the sign-in after 7 days; `status()` shows the date.

## 7. Command line and window share one engine

`commands_gdrive.py` and the Logins tab both call `gdrive_auth` (the tab through `services.gdrive_*`). The
window's sign-in runs on a background thread and has a Cancel button (a `threading.Event`); only the window's
own thread touches widgets, which is why `work()` in `drive_sign_in()` only clears a flag.

## 8. How it is tested without Google

`tests/test_gdrive_auth.py` replaces the keyring with a dictionary and `requests.Session` with a class that
returns canned answers, and plays the browser by calling the listener itself. Break the code on purpose (turn
off the state check, widen the scope) and the named check fails: that is how the tests were verified.

# Chapter: Uploading to Google Drive

Overview: Beginner Guide, chapters "ytmusic_cli/gdrive_files.py", "ytmusic_cli/gdrive_client.py",
"ytmusic_cli/gdrive_queue.py", "ytmusic_cli/background.py" (thread 4). Outline the Word/PDF guide is authored from.

## 1. The rule: nothing leaves the machine unless every guard says yes

`gdrive_files.py` is the guard. Read `check_file()` top to bottom: name and path first (no `..`, no hidden part,
no link in any part), then the refused folders, then the library rule, then the file itself (regular, yours,
not world-writable, not empty, not too big), then its first bytes (`_magic_ok`). `collect_files()` adds the job
caps: one file too many refuses the WHOLE job, so nothing half-runs. Why check twice: the command line checks to
give quick answers; the downloader checks again because a socket request is never trusted, and `open_checked()`
once more just before each file because a file can change in between.

## 2. No swap between "checked" and "sent"

`open_checked()` opens the file ONCE with `O_NOFOLLOW`, compares device and inode with what was checked, asks
ffprobe (the same locked-down call `convert` uses), compares again, and then every byte is read from that same
open descriptor with `os.pread`. Why not just pass the path along: a path can be pointed at a different file
between the check and the read.

## 3. Talking to Drive: `gdrive_client.py`

Queries are built from fixed templates with `escape_name()`; a name is data, never query text. `_api()` is the one
place that retries: which statuses (429, 5xx, rate-limit 403), how long (`_delay()`), and which are never retried
(quota). A resumable upload is a conversation: start, then parts with `Content-Range`, Drive answering 308 until
the last part. The address Drive gives for it is checked, kept in memory, and registered as a secret.

## 4. Proof the copy is right

The MD5 is computed from the same bytes as they are sent. Drive reports its own `md5Checksum` and size; a mismatch
moves the new copy to Drive's trash (`trash()`, never a delete) and fails the file.

## 5. The upload thread and the pause of thread 2

`UploadQueue` is a small, separate class so `background.py` stays readable: a FIFO of jobs, one file at a time, a
`busy` flag, one `stop` Event. `DownloaderSession` consults `_upload_busy()` in two places: the placement rule
(`_pick_thread_locked`) and thread 2's wait loop. Walk through the three cases in the code comments: upload starts,
upload ends (`_uploads_idle`), stop.

## 6. Where a failure is written

A failed file produces one log line: stage, chain of functions, plain sentence
(`upload failed [send]: upload_job > _upload_one > _api: HTTP 500`), through `job_notes.note()`, so it is redacted
and pruned after 48 hours like every job note, and shown by `download --log JOB`.

## 7. Testing without Drive

`tests/test_gdrive_upload.py` contains `FakeDrive`: a dictionary-backed Drive that answers the same calls. Read it
as a worked example of a test double. `tests/test_gdrive_files.py` builds real files and real links to test the
guards. The mutation habit: break each guard on purpose and see a named check fail.

# Chapter: Replacing and converting (Drive M3)

## 1. The desktop Trash (`ytmusic_cli/local_trash.py`)

A "delete" you can undo. The freedesktop Trash standard says: put the file in `Trash/files/` and write
`Trash/info/NAME.trashinfo` (original path, date). The function reserves the name by creating the `.trashinfo`
with `O_EXCL` (two programs cannot take the same name), then **renames** the file. Rename never copies and never
destroys: if it fails, the file stays and the `.trashinfo` is removed. A file on a USB drive goes to that drive's
own `.Trash-UID`, because a rename cannot cross drives. Before moving, it checks the file is the same
device+inode the caller checked, so a link swapped in meanwhile is never moved.

## 2. `--replace-remote` is strict

Order matters: upload, verify size and MD5, *then* trash the older copy. Any earlier failure leaves the old copy
untouched. A failing trash call never fails the upload; both copies stay and a note says so.

## 3. Convert then upload (`_convert_first`)

Calls the same `convert_file` as the `convert` command with `replace=False`, so conversion itself never deletes.
The converted file goes through `open_checked` like any file. `--replace` only moves the ORIGINAL to the Trash
afterwards, and only if it is unchanged (device, inode, size, mtime). `source=True` in `check_file` widens the
allowed endings for files that will be converted; all other guards stay.

## 4. Tests

`tests/test_gdrive_replace.py` (62 checks); `tests/gdrive_fakes.py` holds the shared fake Drive.

# Chapter: The window and `transfer` (Drive M4)

* **`transfer`** is a second name for `download --status/--log/--stop`: `_cmd_transfer` calls the same three
  functions, so the CLI has one implementation. It is a separate subcommand because uploads are not downloads.
* **Default Drive folder:** `gdrive_auth.default_folder()` / `set_default_folder()` keep one key (`folder`) in
  `gdrive.json`. `_checked_folder` is the single validator; unknown keys are preserved so a newer version's
  settings survive; a damaged file is an error, never "unset". The CLI (`gdrive folder`) and the Settings
  dialog call the same functions (through `services`), which is how CLI and window stay in step.
* **Upload status in the window:** the Downloads page prints `_status_lines`, the same text as `transfer --status`,
  so the "Upload thread 4" line and upload jobs appear in both without separate GUI code.
* Tests: `tests/test_gdrive_window.py`.

## Uploading from the window (`ytmusic_gui/upload_dialog.py`, the Downloads page)

What to teach: how one feature gets a window without a second implementation, and why the window asks in
two steps.

* **The dialog only collects.** `UploadDialog` is a list of paths and a form; every control is labelled with
  the flag it stands for. `choices()` returns an `UploadChoices` dataclass whose fields are exactly the keyword
  arguments of `services.gdrive_upload`; `as_kwargs()` uses `dataclasses.asdict`. Exercise: add a field and
  watch test 6h fail until `services.gdrive_upload` takes it too.
* **Options that depend on each other.** `_fill_qualities()` greys Quality and "--replace" unless a conversion
  is picked, and `choices()` drops them without one, so a combination the command refuses
  ("--keep, --replace and --quality only make sense with --convert-to") can never be sent.
* **Check, ask, then queue.** `DownloadsPanel.upload_to_drive()` runs `services.gdrive_upload_preview()` (the
  command's own `_prepare_upload` + `_upload_summary`, no sending) on the work runner, shows its lines in a
  yes/no box, and only on Yes runs `services.gdrive_upload()`. Why the checks run again on Yes: files and the
  sign-in can change while the box is open; the downloader then checks a third time itself. Why on the work
  runner: the checks read the keyring and every file, and the window's thread must never wait on a disk.
* **Never "clean" a path.** `services._upload_args` passes paths exactly as given. Removing a control character
  from `a<newline>b.mp3` gives `ab.mp3`, a different file that may exist; the guards refuse the original with a
  reason instead. Test 5g proves it with a real `ab.mp3` present.
* **Keeping window and command in step.** `tests/test_15_5_0_sync.py` section 3 lists every `gdrive upload` flag
  as either a dialog field or terminal-only (with its line on the Help page). A new flag in neither list fails
  the self-check. This check exists because Drive upload first shipped with no window button at all.
* Tests: `tests/test_gdrive_window.py` sections 5 and 6 (Qt offscreen, the real work runner, a fake downloader);
  each was checked by breaking the code it guards and watching it fail.

# Chapter: Keeping your own setup (`ytmusic_cli/overrides.py`, M5)

* **Why two places:** `install.py` runs before the environment exists, so it cannot import the package. It
  carries a small reader of its own (`read_overrides`); `tests/test_overrides.py` feeds both readers the same files
  and demands the same answers. Duplication on purpose, guarded by a test.
* **Reading a file you do not fully trust:** open once with `O_NOFOLLOW`, then judge the *handle* with `fstat`
  (regular, yours, no group/other bits, small). Judging the path and then opening it would leave a gap in which the
  file could be swapped (a TOCTOU race).
* **Floors:** a value below its lowest allowed value is refused with a sentence; the rest of the file still applies.
  A silent drop would hide a mistake, so every ignored item is reported.
* **The local lock replaces the committed pins**, so whoever can write it chooses what is installed. `install.py`
  therefore refuses it unless it is a regular file, yours, and not writable by others, says loudly that it is *yours*,
  and still runs pip with `--require-hashes --only-binary=:all:`.
* **Lock order:** `YTMUSIC_LOCK_FILE`, then the local lock, then `requirements.lock` (`check_target`).
* **Staleness:** a local lock records the sha256 of `requirements.in`; `local_lock_state` compares it, so a changed
  main list is reported instead of silently ignored.
* **Always visible:** `active_customisations()` feeds `_status_lines` (CLI and window share it), `--json` and the self-check.

# Chapter: Checking what arrives over the socket (`ytmusic_cli/download_requests.py`)

What to teach: why a program trusts nothing another program sends it, even when both are "itself", and how
moving code into its own module can remove an import cycle.

* **Two processes, one rule.** `download` runs in your terminal; the background downloader is a separate
  process listening on a socket. Anything on that socket is untrusted input. `_batch_from_request()` checks the
  job (kind, mode, album length, 1 to 1000 tracks, one library folder) and `_task_from_dict()` checks each
  track: every field's exact type (`type(value) is str`, not `isinstance`, so `True` is not taken for a
  number), numbers in range, a YouTube-shaped ID, and a link that must equal `song_url(id)` exactly, so no
  other address can be slipped in. Exercise: send a track whose `url` points elsewhere and read the refusal.
* **`_Batch`** is the session's record of one command: its tracks and how many are done, so one report is
  written when the last one finishes. A `@dataclass` with a computed `total` property.
* **Why its own module.** It lived in `background.py`, which grew past the 1,300-line guideline (self-check
  R4). It is also needed by `later.py`, which `background.py` imports; `later.py` had to import it inside a
  function to dodge the cycle. Here it imports nothing from either, so `later.py` imports it at the top like
  any other module, and reading the saved-for-later list no longer loads the whole downloader.
* Tests: `tests/test_14_core.py` (each field refused with a wrong type), `tests/test_14_podcasts.py` (the
  podcast field), `tests/test_15_5_0_later.py` (a batch from saved tracks).

# Chapter addition: "Retry or skip?" for failed uploads (`ytmusic_cli/gdrive_queue.py`, `background.py`)

What to teach: how one program asks a person a question it cannot answer, without stopping its work, and how
two locks are kept from deadlocking.

* **Which failures are worth asking about.** A network error, a Drive error, a lapsed sign-in or a full Drive
  may pass, so the files go into a `RetryFile` list. A file the guards refused would be refused again, and a
  stop was your own choice: neither is asked about. Exercise: in `_upload_one`, find the `except` branch for
  each case and say which list the file goes into.
* **One question per job.** `_ask()` runs when a job ends and puts every retryable file in ONE
  `UploadQuestion`. A full Drive can fail a thousand files at once; a thousand questions would be useless.
* **Retry is a new job with the old number.** `answer("retry")` makes an `UploadJob` with `is_retry=True`, so
  the report (which ADDS numbers together) does not count the files twice. A file converted before its upload
  failed is in `ready`; `_convert_first` sends that copy, but only if its device, inode, size and time are
  unchanged (otherwise it converts again: never send a file that changed while you were not looking).
* **Two locks, one order.** The session's lock is always taken before the queue's lock, never the other way.
  The queue only calls back into the session (question numbers, reports, the banner) after letting go of its
  own lock. Exercise: draw the two threads of a deadlock if `_ask` called `new_question_id` while holding
  `self._cond` and another thread was inside `status()`.
* **Ending without an answer.** The upload thread checks every second for questions older than 6 hours;
  `stop()` takes the rest. Both report the files as not uploaded, so a report never says "waiting" for ever.
* Tests: `tests/test_gdrive_retry.py` (62 checks): one proves no call into the session is ever made with the
  queue's lock held (a race test alone rarely hits a deadlock), one answers twelve jobs from four threads at
  once, and one sends answers through the real socket. Each rule was broken on purpose to see its check fail.

# Chapter addition: a timing bug you can only catch by repeating (`MpvSession.skip`, `playback.py`)

What to teach: how to chase a bug that shows up one run in ten, and why "it passed 3 times" proves nothing.

* **The symptom.** `tests/test_14_speed.py` J10 sometimes found mpv on track 2 but silent. It failed about
  1 run in 8, so it looked random.
* **Make it frequent, then make it disappear.** A loop of 40 runs measures a rate. Changing one thing at a
  time showed: a skip ~1 s into a track never stalls; a skip within ~50 ms of the track starting stalls about
  13 % of the time, and only while a client keeps asking mpv for its state; a stalled mpv starts playing about
  0.1 s after the asking stops. Exercise: a bug that hits 13 % of runs has a 0.87^40 (about 0.4 %) chance of
  hiding through 40 runs. How many runs would you need to be as sure about a 2 % bug?
* **Check your harness, too.** Several early loops stopped on the PREVIOUS track's position and "proved"
  nothing. Print what a loop waited for before trusting its result.
* **The fix is a guard, not a sleep.** `_settle_current()` waits until the current track has played
  `_SKIP_SETTLE_POS` (0.1 s), at most `_SKIP_SETTLE_MAX` (0.25 s). A skip of a track that is playing does not
  wait; one while a stream is still loading waits up to 0.25 s, and a stream that never reports a position
  cannot hang the skip. Right after a skip, mpv's `time-pos` can briefly still be the OLD track's (seen once in
  40 double skips), so it counts only once `playlist-playing-pos` says this entry is the one playing.
  `back()` gets the same guard.
* Tests: `tests/test_14_play_queue.py` drives the real `skip()` and `back()` against a scripted mpv (no wait
  when playing, waits when just started, gives up after 0.25 s, ignores an old track's position, the last
  track still says no). Removing each part of the guard fails its check.

# Chapter addition: where start-up time goes (`ytmusic` launcher, `cli.py`, `storage.py`, `mpv_cleanup.py`)

What to teach: measure before changing, and know when you have reached the floor.

* **Measure the parts.** `python -c pass` takes ~10 ms; `python 15.5.0_Linux.py --version` ~70 ms;
  `./ytmusic --version` was ~155 ms. So the shell launcher cost more than the whole program. `strace -f -e
  trace=execve` counted 50 helper programs (find, ls, awk ...) per command, each ~1.5 ms.
* **Same checks, fewer programs.** `find A B C -maxdepth 0 ... -print` checks many paths in one program and
  prints the ones that fail; the reason is worked out only for a path that fails. The old and new launcher
  were run side by side on 32 set-ups (world-writable folders, shared groups, 20 links, a missing Python ...)
  and printed the same thing every time.
* **Python's own share.** `python -X importtime` and `cProfile` showed (cProfile itself slows code down, so
  these are upper bounds): building the argparse parser (~25 ms, every command), importing the package
  (~35 ms), reading the queue (~30 ms, up to 3 times in `queue list`). Exercise: why does `PersistentQueue`
  re-read its file in every public method, and why would caching it be risky?
* **What was left, and why.** Three costs remain that are not security checks: building every sub-command's
  parser when only one is used, the start-up queue check (`reconcile_on_startup`) on commands that never use
  the queue, and the queue's repeated re-reads. Each can be cut, but each changes behaviour that tests and
  help text rely on (error hints, a queue repaired at start, two commands editing the queue at once), so they
  are listed as follow-ups rather than slipped in with a timing fix.

# Chapter addition: the floor of starting a track and of a sign-in (`playback.py`, `tool_commands.py`, `signin.py`)

What to teach: overlap work that waits on different things, stop waiting once the answer is known, and write
down the floor of each step with the measurement that proves it.

* **Measure each step on its own.** In 15.4.4 a first `play` spent, before mpv even started: `mpv --version`
  (~55 ms), loading yt-dlp's option parser in the tool (~150 ms, only to learn whether `--no-plugin-dirs`
  exists), the launcher's test run (~300 ms) and `mpv --list-options` (~55 ms). mpv itself needs ~65 ms to
  answer, and a local track sounds ~30 ms after it is loaded.
* **Overlap what does not depend on each other.** mpv only runs yt-dlp once it is given a link, so it can
  start while the launcher is being tested. If the test fails, that mpv is stopped and another started with the
  yt-dlp program: the slow path is still correct, only rarer. `_ytdlp_for_mpv(while_testing=...)` is the seam.
* **Check the check.** The plan was "write the launcher with `--no-plugin-dirs` and let its test fail if yt-dlp
  does not know it". It would not have failed: yt-dlp prints `--version` before it checks the other options
  (`python -m yt_dlp --no-such-option --version` exits 0). The version the test prints decides instead.
  Exercise: find the line in yt_dlp/options.py that makes this so.
* **The floor.** Starting mpv now takes as long as the launcher test, and the test is one Python loading
  yt-dlp: `python -I -c "import yt_dlp"` (~250 ms here; tests/test_speed_floor.py measures it on your machine
  and compares). Removing the test would go below it, but the test is what notices a launcher that cannot run.
* **Stop waiting when the answer is known.** A failed track used to be waited on for the full 25 s, three times.
  Once mpv has been on the entry and has left it without sound, nothing brings it back but the tool's own
  retry, so waiting longer cannot change the answer (`MpvSession._wait_for_entry`, `_attempt_over`).
* **What stays, and why.** The 0.5 s check that sound keeps flowing (it does not delay the sound, only the
  prompt), the 5 s pause between attempts, the follow-up yt-dlp question that finds the reason a track failed,
  a wait YouTube asks for (an ad), and every ownership check of a sign-in browser (~2 ms in all).
* **Tests:** `tests/test_speed_floor.py`.
