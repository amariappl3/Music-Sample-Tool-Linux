# Code review: YTMusic Tool 15.0.0 (Linux copy)

Date: 2026-12-01. Commit reviewed: `8266fa9`. The previous review covered 14.4.9 at `0dd5191`; there are 14 commits since then (58 files, +4457/−783), and git history keeps the old REVIEW.md.

The review was read-only. No project file except this one was changed, and nothing was installed. Three reviews ran in parallel: security, code correctness, and architecture. Findings marked **verified** were checked against the source after the reports came back. Findings marked **plausible** are probably right, but the full code path wasn't followed.

**Checks requested but not run:**

| Check | Status |
|---|---|
| `ruff check .` | Skipped: ruff isn't installed (it's in `requirements-dev.in`, not in a normal install) |
| `mypy .` | Skipped: mypy isn't installed |
| `pytest -q` | Skipped: pytest isn't installed, and the project doesn't use it. Tests are standalone scripts run by `tests/stress_15_0_0.py` |
| Running the test scripts | Not done: there is no `.venv`, the project needs Python 3.14 and this machine has 3.12, and the dependencies aren't installed |

The type-hint count below came from parsing the code with Python's `ast` module. Nothing was imported or run.

**Overall.** The new Convert feature is careful work:
- ffmpeg and ffprobe are fixed binaries run with no shell. Paths are passed as `file:` with `-protocol_whitelist file`, and option values come from tables.
- Results are placed with hard links, so nothing is overwritten.
- A per-file `flock` plus a stat re-check guards each file.
- The original is deleted only after the codec, length and unchanged-source checks.

Play-adds-to-queue uses the locked `PersistentQueue.insert`. However, **none of the 14.4.9 findings has been fixed.** Every security bug (S1–S6), every correctness bug (B1–B12) and every maintainability point is still in the code at HEAD. The new bugs are mostly at the edges of Convert: symlinked paths, errors after the file is placed, stopping a run, and drives without hard links. One older design problem became a real bug once Convert started saving settings: a damaged settings file is quietly replaced by an empty one.

---

## 1. Bugs and security issues

### 1a. New in 15.0.0

**C1. Replace mode deletes the original but leaves the library index and queue pointing at it when the path goes through a symlink.** Verified.
- `find_audio_files` builds paths with `os.path.abspath`, which doesn't resolve links (`ytmusic_cli/convert.py:249`).
- `library_root_from_arg` uses `.resolve()` (`ytmusic_cli/storage.py:277`).
- `_follow_in_library` calls `old.relative_to(library_root)` inside `contextlib.suppress(ValueError, OSError)` (`convert.py:492-495`).

Failure: `~/Music` is a symlink to `/data/Music`, and you run `convert ~/Music/YTMusic/x.flac --format mp3 --replace`. `relative_to` raises `ValueError`, which is suppressed, so the index and queue are not updated. Then `os.unlink(source)` (`convert.py:650`) deletes the original. Both now point at a missing file, and nothing reports it. `repoint`/`retarget` also compare exact strings (`storage.py:663,997`). Fix: compare resolved paths or use `os.path.samefile`, and don't suppress the error.

**C2. A damaged `cookies.json` is replaced, which erases every saved setting.** Verified.
- When the file is unreadable, too big, owned by someone else or not valid JSON, `_load_cookie_config` (`ytmusic_cli/cookie_files.py:192-198`) warns and returns `{}`.
- Every setter writes that `{}` back with only its own key added: `store_replace` (`convert.py:159-164`, new in 15.0.0), `store_download_format` (`cookie_files.py:252-257`), `store_download_quality` and `_store_cookie_default`.
- The cookie folder, login defaults and format and quality defaults are all lost.

Fix: setters should refuse to save over a file they couldn't read. Only a missing file should mean "start from `{}`".

**C3. Changes to `cookies.json` can overwrite each other.** Verified that there is no lock; plausible that it happens in practice.
- The read-modify-write in C2 takes no `flock` and no thread lock.
- The GUI changes settings from separate runner threads (`ytmusic_gui/main_window.py:88-92`): Convert's Replace choice, the download format, and logins.
- A CLI process can write at the same moment. Whichever change saves last silently removes the other.

`storage.py` already has the right pattern: `_lock` plus `_file_lock`.

**C4. A storage error after the new file is in place is reported as "failed".** Verified.
`_follow_in_library` suppresses only `ValueError`/`OSError`, but `PersistentQueue`/`LibraryIndex` lock and reload errors are `YTMusicWrapperError`. That error escapes after `_place()` has already created `X.mp3` (`convert.py:638-648`). `convert_file` then turns it into `status="failed", output=None` (`convert.py:690`). The GUI keeps the row (`ytmusic_gui/convert_panel.py:323`), so running it again creates `X (2).mp3`. The index may also have been repointed while the original was kept.

**C5. On drives without hard links (vfat/exFAT, some FUSE), the promise never to overwrite fails.** Verified.
`convert.py:465-469`: if `os.link` fails with anything other than `FileExistsError`, the code checks `lexists` and then calls `os.rename`, which replaces anything that appeared in between. Example: you convert `a.flac` and `a.wav` to mp3 on a USB stick from the window and from a terminal at the same time, and one output replaces the other. Fix: on that path, create the target with `O_CREAT|O_EXCL` and then rename onto it.

**C6. Renaming the note file can overwrite a file.** Verified.
`convert.py:497-499`: `not os.path.lexists(new_note)` is checked, then `os.rename(old_note, new_note)` runs, and `os.rename` overwrites. Use `os.link` + `unlink` as in `_place`.

**C7. ffmpeg's output can be redirected through a symlink in a shared, non-sticky folder.** Plausible. Low severity.
- `_new_temp` creates the temp file safely: `O_EXCL|O_NOFOLLOW`, 0600, random name (`convert.py:436-442`).
- ffmpeg then reopens it by path with `-y` (`convert.py:407-408`), which follows symlinks and truncates.
- `os.chmod(tmp, …)` (`:625`) and `os.link(tmp, target)` (`:462`) also follow symlinks.

In a group-writable folder without the sticky bit, another member of the group can replace the temp name with a symlink to a file you own. ffmpeg then writes audio into that file. Convert doesn't warn about folders that others can write to, though the library commands do. This is the same kind of bug as S4. Fix: give ffmpeg an inherited file descriptor (`pipe:N` + `pass_fds`), or use a private 0700 subfolder, and pass `follow_symlinks=False`.

**C8. The window freezes while it scans a large folder.** Verified.
`ConvertPanel.add_paths` calls `services.find_audio_files` on the window's thread (`convert_panel.py:180`). That is an `os.walk` over up to 200,000 entries, with an `lstat` for each file. On a network share the window stops responding. Run it through `self._runner`.

**C9. Ctrl-C during `convert` prints no summary. With `--json` it prints nothing at all.** Verified.
`_cmd_convert` passes no `cancel` and doesn't catch `KeyboardInterrupt` (`ytmusic_cli/commands_convert.py:85`). In Replace mode some originals may already be deleted, and a script reading `--json` gets no record of which ones. The ffmpeg kill and the temp-file cleanup do work (`convert.py:426-428,656-659`).

**C10. Stop is reported as a failure, and isn't checked while probing.** Verified.
`Cancelled` becomes `status="failed"` (`convert.py:688-689`), so the GUI shows the summary as an error (`convert_panel.py:345`). `_probe` can take up to 60 s without checking `cancel` (`convert.py:333`).

**C11. Closing the window during a conversion can leave ffmpeg running and a temp file behind.** Plausible.
- `closeEvent` sets the stop flag and doesn't wait (`main_window.py:616`).
- The convert thread is a daemon (`ytmusic_gui/workers.py:55`), and ffmpeg is only killed at its next 0.25 s poll (`convert.py:419-428`).
- If the interpreter exits first, the `finally: _stop(proc)` never runs. ffmpeg keeps writing `.<hex>.converting.<ext>` without the lock.
- That leftover file is only removed by a later sweep: after 1 h, and only once per process per folder (`convert.py:75,579-587`).

**C12. `_place` can raise after the hard link exists.** Plausible.
If `os.unlink(tmp)` fails (`convert.py:470`), the error is reported as "failed" even though the converted file is already at `target`.

**C13. Play-adds-to-queue works out the insert position before playing.** Plausible.
- `at` is read before `play_kept_alive` (`ytmusic_cli/commands_player.py:465`), which can retry for several seconds, and is used afterwards (`:471`). A `queue add` or `queue remove` from another terminal in between puts the track in the wrong place.
- When mpv is idle with old entries, mpv appends at the end (`playback.py:870-876`), but the saved queue inserts at 0. The tests accept this difference (`tests/test_14_play_queue.py:283,292`).
- Because of this, B6's length-only check is more likely to remove the wrong mpv entry.

**C14. `_stop` can leave a zombie process.** Plausible, rare. `convert.py:381-382` suppresses `TimeoutExpired` after `wait(10)`, so a child process that doesn't exit by then is never reaped.

**C15. ffprobe's whole answer is read into memory before its size is checked.** Info. `convert.py:333` uses `capture_output=True`, and `_PROBE_MAX_BYTES` is applied afterwards (`:339`). A crafted file only costs memory in your own process.

### 1b. Still present from the 14.4.9 review (none fixed)

Line numbers are at HEAD. The previous REVIEW.md in git history has the full scenarios.

| ID | Sev. | Finding | Where now |
|---|---|---|---|
| S1 | **Medium** | Decrypted cookie profile written to `~/.cache` when `$XDG_RUNTIME_DIR` is unset. It is only cleaned up in `finally`, and no sweep removes it | `hardening.py:599-614`, `cookie_files.py:593-599,641-647` |
| S2 | Low/Med | `pip install --upgrade pip` without a pin or hash runs before the `--require-hashes` install | `install.py:376-378` |
| S3 | Low | The launcher runs the entry file without `-P`/`-I`, and `pathlib` is imported before `_check_package()`. The launcher ignores group-writable | `ytmusic:82`, `ytmusic:52`, `15.0.0_Linux.py:9` |
| S4 | Low | Symlink race on predictable ffmpeg temp names (`.retag.`, `.notetag.`) | `tagging.py:409-414`, `note_copies.py:103-109` |
| S5 | Low | `exists()` then `shutil.move` can overwrite a download | `download.py:570-579` |
| S6 | Low (macOS) | The peer check returns True without `SO_PEERCRED` | `hardening.py:224-230` |
| B1 | Bug | The installer tries python3.15/3.16 and doesn't check the CPU, but the lock has cp314 x86_64-only wheels | `install.py:290` |
| B2 | Bug | Hand-edited note in a "Do not edit by hand" lock file | `requirements.lock:6` |
| B3 | Bug | `stop()` clears parked questions without reporting `parked=-1` | `background.py:918` |
| B4 | Bug | A failed `_save_report` is suppressed | `downloader_client.py:193` |
| B5 | Bug | `queue_start` (and `queue_clear`) read, refresh, then `replace_all`, which loses an add made in between | `commands_queue.py:664-667`, `:638` |
| B6 | Bug | `queue_remove` syncs mpv by comparing lengths only. The GUI checks outside the lock | `commands_queue.py:508-515`, `queue_panel.py:268-273` |
| B7 | Bug | Downloader, prefetcher and mpv child processes are never reaped in the GUI | `downloader_client.py:278`, `playback.py:356,925` |
| B8 | Bug | `MpvSession.close()` leaves `_stderr_pipe` open. The stale-socket probe doesn't close its socket | `playback.py:446-454`, `storage.py:1116-1119` |
| B9 | Bug | `_call` can let errors other than `YTMusicWrapperError` out, from the tracker | `ytmusic_api.py:361-376` |
| B10 | Bug | Window close doesn't wait for jobs. `_UNLOCKED_COPIES` is changed from several threads | `main_window.py:616-620`, `keyring_logins.py:218-220` |
| B11 | Bug | The runner catches only `Exception`, so a `BaseException` leaves it "busy" forever | `workers.py:121` |
| B12 | Test bug | Security checks use bare `assert`, which `python -O` removes (16 in the stress harness, 20 across `tests/`) | e.g. `tests/stress_15_0_0.py:1063-1072,1128-1129` |

### 1c. Test harness

**T1. A renamed or deleted test file is reported as SKIP, not FAIL.** Verified.
`run_test_file` returns SKIP when the file isn't found (`tests/stress_15_0_0.py:303-305`). The list of test files is typed by hand (`:1735-1747`). Commit 6765b6a had to add five test files that had never been run, so this has already happened. Today every file is registered, but nothing checks that `tests/test_*.py` matches the list.

---

## 2. Maintainability

**Layering is still inverted** (highest payoff). Verified.
- `ytmusic_cli/services.py:34-66` imports `commands_player`, `commands_queue`, `cookies_command` and `commands_download`, and drives them with fake `argparse.Namespace` objects (`services.py:524-606`).
- About 51 underscore-private names are imported there.
- The GUI imports CLI private names directly: `main_window.py:19`, `settings.py:17-18`, `common.py:15-16`, `launch.py:11-12`, `search_panel.py:13`, `workers.py:15`.
- A new cycle: `commands_queue.py:39` imports `commands_player`, and `commands_player.py:412` imports `commands_queue` back inside a function. There are about 58 function-level imports in all.

Convert already has the right shape: a typed core with no argparse (`convert.py`), a 93-line adapter (`commands_convert.py`), and the GUI going through `services`. Apply that shape to the queue, player and cookies, then add a stress check that `ytmusic_gui` imports only from `ytmusic_cli.services` plus a short allowlist.

**Settings belong to the cookie module.** The download format, quality and Convert's Replace choice are all kept in `cookies.json` through `cookie_files`, and `convert.py:31` imports `_load_cookie_config`/`_save_cookie_config` to use them. This is the cause of C2 and C3. Fix: a `settings.py` with locked read-modify-write that fails loudly on a damaged file.

**Convert depends on private names in other modules.** It imports `_BIT_DEPTH_ARGS`, `_OWN_ENCODERS` and `_is_convert_leftover` from `download.py` (`convert.py:32`), and `commands_convert.py:11` imports `_print_json` from `commands_player`. A shared `audio_formats` module would fix this.

**The temp-file naming rule is written down twice.** `_TEMP_MARK` + `token_hex(6)` (`convert.py:66,439`) and `CONVERT_TEMP_RE` (`constants.py:460`), which has its own list of formats. If a format is added to `CONVERT_FORMATS` but not to the regex, that format's leftover temp files are never swept. Build the regex from `CONVERT_FORMATS`.

**Process-wide "once per run" state.** `_lock_warned` and `_swept_folders` (`convert.py:74-75`) are module globals. In the long-running GUI, "once per run" becomes "once per session". So a temp file left by C11 isn't swept until the window is restarted.

**The GUI can't do a one-off Replace.** Ticking Replace saves it as the default, and answering "No" unticks it (`convert_panel.py:250-260`). The CLI has `--replace`/`--keep` for one run.

**Error handling.**
- There is one `YTMusicWrapperError` with no subclasses for auth, network or config, so front ends match on message text.
- 25 `except Exception` blocks remain, 7 of them in `background.py`. Each now has a `noqa` reason, which the stress harness checks.
- Convert reports results as values (`ConvertResult`), while everything else raises. Both are reasonable, but `contextlib.suppress` in `_follow_in_library` hides real failures (C1, C4) in a module that otherwise reports every problem.

**Type hints on public functions.** Good: 545 of 547 public functions are fully annotated.
- The two public gaps are `ytmusic_gui/job_logs.py:109,114` (`showEvent`/`hideEvent` `event`).
- In `ytmusic_cli`, 9 of 791 functions lack hints:
  - new: `convert.py:509` `_locked` (no `-> Iterator[None]`)
  - older: `storage.py:65,100`, `ytmusic_api.py:347`, `cli.py:244`, `cookie_files.py:628`, `download.py:69,81,86`

**Test gaps.** These have no test:
- `_follow_in_library` with a symlinked root (C1), or an index or queue error (C4)
- a damaged `cookies.json` followed by a setter (C2)
- `_confirm_replace`: refusing with no terminal, and `--yes`
- `_move_after`
- `_record_in_queue` on the login-retry path (`commands_player.py:482-483`)
- closing the window during a conversion
- Ctrl-C and `--json`
- the B3, B5 and B6 paths, still

`_Busy` is covered only through message text (`test_14_convert_harden.py:420-435`). Retired tests still sit in `tests/legacy/retired/`, along with `probe_keyring_14_4_4.py`.

**Packaging and versioning.**
- `pyproject.toml` has no `[project]` table, no `requires-python`, no entry point and no extras.
- Its mypy `files` hard-codes `15.0.0_Linux.py`, and `extend-exclude` lists three folders that don't exist.
- Each release, `tools/bump_version.py` renames the entry file and the stress and test files, and rewrites 28 files that mention the version.
- `__version__` is defined twice (`constants.py:274`, `ytmusic_cli/__init__.py:76`).

Fix: a stable `ytmusic_cli/__main__.py`, one place for the version, `requires-python = ">=3.14,<3.15"`, and test files named by topic.

**Dependency hygiene.**
- `requirements.in:11` says the CLI works without PySide6, yet the lock requires it. Make it a `gui` extra.
- `requirements-dev.in` lists ruff, mypy and pip-audit unpinned, and their locks go to an `OUTDIR` outside the repo, so checker versions can't be reproduced.
- B1 and B2 above.

**Size.**
- `download.py` is 1,293 lines, 7 below the harness's 1,300-line WARN (`stress_15_0_0.py:1586`), and that cap encourages squeezing over splitting.
- `cli._build_parser` grew from 286 to 313 lines.
- `DownloaderSession` is 885 lines with 33 methods, doing scheduling, questions, the socket server and reports.
- `services.py` (1,019 lines) is a facade that keeps growing.
- `help_text.py` and `storage.py` are large but hang together.

**Everything else from 14.4.9 is unchanged:**
- `constants.py` (855 lines) still holds the mpv launcher program as a string (`:535`), exception classes and loaders.
- Terminal `input()`/`print()` calls remain in shared code (`tagging.py:236-239,297`, `login_errors.py:292`, `commands_download.py:463,491`).
- `QtUI(TerminalUI)` has no Protocol (`ytmusic_gui/bridge.py:63`). Today it overrides every method, but no test checks that.
- Storage paths are built in several modules, and the README's uninstall steps miss `~/.local/share/ytmusic-cli` and `~/.cache/ytmusic-cli`.
- `Subprocesses/__pycache__` isn't covered by the startup integrity check.
- `storage.py:24` calls `sys.exit` when imported.

---

## 3. Style (inconsistencies within the repo only)

- **Module names:** `commands_*.py` sit next to `cookies_command.py` and `tool_commands.py`. `tool_commands.py` is yt-dlp and mpv configuration, not a command.
- **Test names:**
  - Tests for 15.0.0 features are called `test_14_convert*.py` and `test_14_play_queue.py`, next to `test_15_0_0.py` and `stress_15_0_0.py`.
  - Legacy names add `test_ytm_12_0_4` and `probe_keyring_14_4_4`.
- **Paths:** `convert.py` mixes `os.path.lexists`/`os.walk`/`os.path.join`/`os.path.islink` with `Path` in the same functions (`:274-287,458-466,497`).
- **Telling the user something:** `get_ui().say`, `constants._ui().say`, `print(..., file=sys.stderr)` (86 calls) and `job_notes.note()`. The new `commands_convert.py` uses `print()` for 5 messages but `get_ui().ask_line` for its question.
- **Optional types:** `Optional[...]` in 56 files and `X | None` in 5. `install.py` uses `typing.List/Dict/Tuple`.
- **Guarding against changes made elsewhere:** convert uses `flock` + stat, the queue uses lock-and-reload, the GUI's remove checks outside the lock, and `cookies.json` has no guard.
- **Locks:** `LibraryIndex` has a lock shared by the class (`storage.py:422`), `PersistentQueue` has one per instance (`:829`), and `DownloaderSession` uses an RLock `Condition` and does disk I/O while holding it.
- **Ignoring an error:** `contextlib.suppress`, a traced `except` with a `noqa` reason, and silent suppression all appear, sometimes in the same module.
- **Two job models:** downloads run in a separate process with saved reports. Conversions run in the calling process and keep no state, so closing the window ends them.
- **"Called by:" docstrings have drifted:** `cookie_files.py:182-184,203` list neither Convert nor `store_download_*`.
- **File and folder names:** `Subprocesses/` is capitalised and isn't a package. `QUICK START.md` has a space in its name. `updates/review-round-5-open-items.md` still describes 14.4.4.

---

## Top 5 fixes

1. **Keep decrypted cookies off the disk (S1).** Refuse the `~/.cache` fallback for decrypted cookie copies, as keyring logins already do, or sweep `cookies/run-*.txt` at startup and at `cookies logout`. This is still the only finding that exposes account credentials, and it is still open after a release.
2. **Make Replace mode safe at the edges (C1, C4, C5, C6, C12).**
   - In `_follow_in_library`, compare resolved paths (or use `samefile`), and stop suppressing errors.
   - Don't delete the original unless the index and queue updates succeeded.
   - Once `_place` has succeeded, report "converted" even if a later step fails.
   - Create the target first with `O_CREAT|O_EXCL` on drives without hard links, and use link + unlink for the note rename.
   - Add tests for a symlinked library and for an index or queue error.
3. **Give settings their own locked store (C2, C3).** Move format, quality and Replace out of `cookies.json` handling into a `settings.py` with `flock`, read-modify-write under the lock, and a refusal to save over a file that couldn't be read.
4. **Make the install pipeline as strict as the lock looks (S2, B1, B2).**
   - Pin and hash pip, or drop the upgrade.
   - Accept only the Python minor version and CPU the lock was built for, and check that before creating `.venv`.
   - Regenerate `requirements.lock` with `tools/lock_dependencies.py`.
   - Add `[project] requires-python` and a `gui` extra.
5. **Fix the queue, process and cancel bugs that keep carrying over (B3–B8, C9–C11, T1).**
   - Read, modify and write `queue_start`/`queue_clear`/`queue_remove` under one lock.
   - Report `parked=-1` on stop, and trace failed report saves.
   - Reuse `note_editors.py`'s reaper thread for the downloader, prefetcher and mpv, and close `_stderr_pipe`.
   - Wait for runners (including convert) on window close.
   - Catch `KeyboardInterrupt` in `convert` so it still prints a summary or JSON.
   - Make a missing test file a FAIL in the stress harness.

   After that, continue the larger refactor that Convert has already started: `services` as a real core, and `commands_*` and the GUI as thin adapters over it.
