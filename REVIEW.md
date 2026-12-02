# Code review: YTMusic Tool 14.4.9 (Linux copy)

Date: 2026-12-01. Commit reviewed: `0dd5191`. The review was read-only: no project file was changed, and nothing was installed or run.

**How it was done.** Three reviews ran in parallel: security, code correctness, and architecture. Each finding marked **verified** was checked against the source after the three reports came back. Findings marked **plausible** are probably right, but the code path wasn't followed all the way. One reported item was dropped: an unguarded tracker abort in `ytmusic_api.py`'s `finally`. The commit path sets `reserved = False`, so that abort cannot fire on success.

**Checks requested but not run:**

| Check | Status |
|---|---|
| `ruff check .` | Skipped: ruff isn't installed (it's in `requirements-dev.in`, which is not installed by default) |
| `mypy .` | Skipped: mypy isn't installed |
| `pytest -q` | Skipped: pytest isn't installed, and the project doesn't use it. Tests are standalone scripts (`python tests/test_14_*.py`) |
| Running the test scripts | Not done: there is no `.venv`, the project needs Python 3.14 and this machine has 3.12, and the project's dependencies aren't installed |

**Overall.** The security posture is strong for a personal tool:
- No `shell=True` anywhere.
- Owner and mode checks on the program, its sockets and its secrets.
- SO_PEERCRED on IPC.
- mpv links limited to an allow-list.
- JSON as the only deserialization.
- Safe zip import.
- `.desktop` values validated.

Type-hint coverage is very high: about 98% of `ytmusic_cli` functions and 100% of `ytmusic_gui`, `tools` and `install.py`. The main weaknesses are:
- concurrency edge cases in queue and downloader state
- unreaped child processes in the long-running GUI
- an install and lock pipeline that is less strict than it looks
- an inverted layering between the "shared core" and the CLI commands

---

## 1. Bugs and security issues

### Security

**S1. Medium: decrypted cookie profiles can be left on disk in plaintext.** Verified.
`ytmusic_cli/cookie_files.py:689` (`run-<hex>.txt`), `cookie_files.py:640-648`, `ytmusic_cli/hardening.py:587-592`.
- `_private_state_dir()` prefers `$XDG_RUNTIME_DIR` (tmpfs), but when that is unset it falls back to `~/.cache/ytmusic-cli`, which is on disk.
- Keyring logins refuse that case ("never written to disk"), but gpg cookie profiles are decrypted into it anyway.
- Cleanup is only a `finally` block, and nothing sweeps old `cookies/run-*.txt` files.

What breaks: you run `download --wait` over SSH or from cron, so there is no runtime dir. The process is OOM-killed or gets SIGKILL. The full YouTube session cookies then sit in plaintext in `~/.cache` indefinitely and end up in home backups. That undoes the gpg encryption.

**S2. Low/medium: pip is upgraded without a pin or hash just before the hash-checked install.** Verified.
`install.py:376-378`. `pip install --upgrade pip` takes whatever the configured index serves. `PIP_INDEX_URL`, `PIP_EXTRA_INDEX_URL` or `pip.conf` can redirect that index. The pip it installs is the program that then enforces `--require-hashes`. A malicious index can serve a "pip" that ignores hashes, and the lock file's guarantee is then void.

**S3. Low: the entry script can import code planted next to it.** Verified for the launcher, plausible for exploitability.
- `ytmusic:82` runs `"$PY" "$ENTRY"` without `-P`/`-I`, so the project folder is `sys.path[0]`.
- `14.4.9_Linux.py:10` imports `pathlib` before `_check_package()` runs.
- The launcher's check (`ytmusic:52`) tests only `-perm -o+w` and ignores group-writable. The Python-side `_others_can_write` treats group-writable as unsafe.
- `.venv/pyvenv.cfg` is never checked.

What breaks: in a group-writable folder (mode 2775 team share), a group member drops `pathlib.py` beside the entry file, and the next run executes it as you.

**S4. Low: symlink race on predictable temp names that ffmpeg writes in the library folder.** Plausible.
`ytmusic_cli/tagging.py:409-422`, `ytmusic_cli/note_copies.py:103-110`. The temp names are `<track>.retag.<ext>` and `<stem>.notetag.<ext>`. `_ensure_not_symlink` checks first, then `ffmpeg -y` opens the file, following symlinks and truncating. In a shared library such as `/srv/music` (which `storage.py:296` only warns about), another account can plant `X.retag.m4a -> ~/.bashrc` between the check and the open.

**S5. Low: check-then-move can overwrite a file.** Verified.
`ytmusic_cli/download.py:584-594`. `target.exists()` is checked and then `shutil.move` (that is, `os.rename`) replaces anything at the target. If two downloader threads or two instances finish the same title at once, both pick the same free name and the second file silently replaces the first.

**S6. Low (macOS only): the socket peer check always passes on macOS.** Plausible.
`ytmusic_cli/hardening.py:212-213`. Without `SO_PEERCRED`, `_peer_credentials_ok` returns `True` without trying `getpeereid`/`LOCAL_PEERCRED`. Protection then rests only on the 0700 folder.

### Bugs

**B1. The installer accepts Python versions and CPUs that the lock file cannot serve.** Verified.
`install.py:290` also accepts `python3.15` and `python3.16`. `requirements.lock` holds one hash per package, and some of those are cp314 x86_64-only wheels (`grep -c cp314` = 3). On 3.15, or on aarch64, `pip --require-hashes` fails partway through, after `.venv` has been created.

**B2. The lock file was edited by hand, although its header says "Do not edit by hand".** Verified.
`requirements.lock:6`: "pyacoustid and the libraries it runs added 2026-11-26". The header's "Made 2026-11-24 with Python 3.14.4" no longer describes the file, and `tools/lock_dependencies.py` might not reproduce it.

**B3. `download stop` leaves parked questions counted as "waiting" forever.** Verified.
`ytmusic_cli/background.py:918-925` runs `self.questions.clear()` without the `self._report(job_id, parked=-1, ...)` that expiry sends (`background.py:681-685`). `_save_report` adds these numbers into the saved job report, so after a stop or SIGTERM the job keeps saying "1 waiting for an answer" until the report expires, and nothing can answer it.

**B4. A job report that fails to save is dropped silently.** Verified.
`ytmusic_cli/downloader_client.py:193` wraps all of `_save_report` in `contextlib.suppress(YTMusicWrapperError, OSError)`. The fallback in `background.py:476-488` expects a failed save ("a full disk") to raise. It never does, so on a full disk the result is lost and nothing is traced.

**B5. "Play queue" can lose an entry added at the same moment.** Verified.
`ytmusic_cli/commands_queue.py:650-655` reads `queue.entries()`, refreshes, then calls `queue.replace_all(refreshed)`. `replace_all` (`storage.py:945-956`) reloads from disk under the lock and then overwrites it with the old snapshot. A `queue add X` from a terminal in between is silently erased.

**B6. `queue remove` can remove the wrong entry from mpv.** Plausible.
`ytmusic_cli/commands_queue.py:495-503`. `before = len(queue.entries())` and `queue.remove(number)` take the lock separately, and the mpv sync compares only lengths, so a reordered playlist of the same length passes. The GUI's "still the same track?" check (`ytmusic_gui/queue_panel.py:255-260`) also runs outside the lock.

**B7. Child processes are never reaped in the long-running GUI.** Plausible (the `Popen` calls were confirmed; zombies weren't observed).
- The background downloader: `downloader_client.py:278`.
- The prefetcher: `playback.py:906`.
- The kept-alive mpv: `playback.py:356`.

None of them is `wait()`ed. Each one that exits stays `<defunct>` until the window closes. `note_editors.py:114` already does this correctly with a reaper thread.

**B8. File-descriptor leaks.** Verified.
- `MpvSession.close()` (`ytmusic_cli/playback.py:446-454`) closes the socket but never `_stderr_pipe` (set at line 77). Each mpv the GUI starts leaks a pipe. If nothing drains it, mpv may block once the 64 KiB pipe buffer fills (plausible).
- `ytmusic_cli/storage.py:1070-1076`: when `connect` fails on a stale mpv socket, the socket is not closed. This runs at the start of every command. CPython's garbage collector closes it eventually, but `with socket.socket(...)` is the fix.

**B9. `YouTubeMusic._call` can let errors escape that aren't `YTMusicWrapperError`.** Verified.
`ytmusic_cli/ytmusic_api.py:363-376`. The `except` clauses read `yt_tracker.SafetyBufferBreachedException` and `QuotaExceededException` from the user's own tracker file. `constants.py:225-256` never checks that those names exist. Two things can go wrong:
- If `record_endpoint_call` raises anything else (an `OSError` from its database, say), it escapes unwrapped.
- If one of the exception names is missing, an `AttributeError` replaces the real error.

The docstring promises that only wrapper errors come out, and the GUI shows anything else as a "bug".

**B10. Closing the window races with running jobs.** Plausible.
`ytmusic_gui/main_window.py:611-613`. `runner.stop()` doesn't wait, then `_delete_unlocked_copies()` deletes the unlocked login files right away. `_UNLOCKED_COPIES` is a module-level list changed from several threads. `keyring_logins.py:218-220` copies it and then `.remove(path)`s, which raises `ValueError` if another thread got there first.

**B11. The GUI's job runner gets stuck on a `BaseException`.** Plausible (no path to one was found).
`ytmusic_gui/workers.py:117-128` catches only `Exception`. If `work()` raises a `BaseException` (`SystemExit` from a shared helper, for example), `_pending` never returns to 0 and the window shows "busy" forever.

**B12. The security checks in the stress test vanish under `python -O`.** Verified by reading.
`tests/stress_14_4_9.py:1010-1090` checks the keyring unlock count, the 0700/0600 modes and the cache TTL with bare `assert`. Run with `-O`, these checks pass without running. The same applies to `tests/test_14_core.py:613` and `tests/test_14_bump.py:119`. Production code avoids `assert` deliberately.

---

## 2. Maintainability

**Layering is inverted.** `ytmusic_cli/services.py` presents itself as the shared core for the CLI and GUI.
- It imports the CLI command modules (`services.py:30-61`) and drives them by building fake `argparse.Namespace` objects (around lines 548-630).
- It imports about 40 underscore-private names.
- The GUI bypasses services and imports CLI internals directly:
  - `main_window.py:19` `_delete_unlocked_copies`
  - `settings.py:17-18` `_atomic_write_private`, `_config_dir`, `_read_small_file`
  - `common.py:16` `_clamp_text`, `_trace`
  - the `_MAX_*` limits

*Change:* move the logic into typed core functions, and make `commands_*` thin argparse adapters that call them. Export what the GUI needs publicly, then enforce "ytmusic_gui imports only `ytmusic_cli.services`" with a check.

**Circular imports are hidden behind function-level imports.** There are about 47 of them, for example `cookie_files.py:130,668` ↔ `keyring_logins.py:24`, `login_errors.py:324` → `signin`, and `constants._ui()` at `constants.py:841`. *Change:* a `logins/` subpackage that imports one way (store → keyring → signin → errors), plus an import-cycle check.

**`constants.py` holds much more than constants (851 lines).** It also has library loaders, the tracker loader, exception classes and `__version__`. It also holds a ~230-line Python program kept as a string (`_YTDLP_LAUNCHER_FOR_MPV`, about lines 529-745), which ruff and mypy never see. *Change:* split it into `errors.py`, `limits.py` and `libraries.py`, and move the launcher into a real `.py` file that is copied at runtime.

**The terminal is still used directly in the shared code.** `login_errors.py:276-292`, `tagging.py:236-239,297,358` and `commands_download.py:469,497` call `input()`/`print()` instead of `get_ui()`. Under the GUI, that output goes to an unseen stdout. `_cookie_fallback_for_run` (`login_errors.py:258`) is meant to last one run, but in the window it lasts the whole session.

**The UI singleton contract is implicit.** `QtUI` subclasses the concrete `TerminalUI` (`ui.py:133-156`). If someone adds a UI method and doesn't override it in QtUI, the GUI quietly falls back to `input()`. *Change:* make the UI a `Protocol`/ABC, or at least have a GUI test assert that every method is overridden.

**Error handling.** There is one `YTMusicWrapperError` family and a clean last-resort handler (`cli.py:719-735`). But:
- There are no subclasses, so front ends match on message text.
- 27 `except Exception` blocks remain, 7 of them in `background.py`.
- Whether an ignored error gets traced depends on the file (see B4).

*Change:* add `AuthError`, `NetworkError`, `RefusedError` and `ConfigError` subclasses.

**Storage locations are spread across modules, and the uninstall steps leave data behind.** Paths are built in `cookie_files.py:35`, `hardening.py:581`, `keyring_logins.py:80,417`, `signin.py:376` and `tool_commands.py:68`. The README uninstall steps remove only `~/.config/ytmusic-cli`. They miss:
- `~/.local/share/ytmusic-cli/gnupg`, a private GPG home
- `~/.local/share/ytmusic-cli/signin`
- `~/.cache/ytmusic-cli` (see S1)

*Change:* one `paths.py` that uninstall, help and the docs all read, and ideally an `uninstall --purge` command.

**Startup integrity check.** `14.4.9_Linux.py:126-141` checks `ytmusic_cli/` and `ytmusic_gui/`. The tracker file is checked separately, but `Subprocesses/__pycache__` is not, and `exec_module` can load a `.pyc` from there.

**Packaging and versioning.**
- `pyproject.toml` has only ruff and mypy config: no `[project]` table, no dependencies, no console script. Every test and the entry file change `sys.path` themselves.
- The version is in filenames (`14.4.9_Linux.py`, `stress_14_4_9.py`), 22 files mention it, and `__version__` is defined twice (`constants.py:274`, `__init__.py:73`).
- `tools/bump_version.py` treats the symptom.
- Renaming files every release also breaks `git log` without `--follow`.

*Change:* a stable `ytmusic_cli/__main__.py`, one version source, and test files named by topic.

**Dependency hygiene.**
- `requirements.in` says "the command line works without" PySide6, but it is a hard requirement in the lock. Make it an optional `gui` extra.
- The dev-tool locks are written to a folder outside the repo (`requirements-dev.in`), so ruff and mypy versions aren't reproducible.
- `pyproject.toml` `extend-exclude` lists folders that don't exist (`OldYTMusicAppV`, `Security & Testing_old`).

**Test gaps.**
- There is no test runner. `stress_14_4_9.py` (1,775 lines) acts as one, so nothing notices a new test file that is never run.
- These modules aren't referenced by any test:
  - core: `commands_notes.py`, `downloader_state.py`
  - GUI: `browse_panel.py`, `logins_panel.py`, `queue_panel.py`, `results_view.py`, `help_panel.py`, `log_panel.py`
- The code paths behind B3, B5 and B6 (stop with parked questions, concurrent queue changes) aren't tested.
- `tests/legacy/retired/` is dead weight that git history already keeps.

**Size.**
- `download.py` (1,300 lines), `playback.py` (1,228), `cli.py` (1,127), `background.py` (1,116), `storage.py` (1,080).
- `DownloaderSession` (about 800 lines) does five jobs: scheduling, questions, the socket server, reports and login files.
- `cli._build_parser` is 286 lines.

**Type hints on public functions.** These are the real gaps:
- `storage.py:65,100` (context managers without `-> Iterator[None]`)
- `ytmusic_api.py:347` (`_call`, untyped)
- `cli.py:244`, `cookie_files.py:676`, `download.py:69-86`

**The Linux and Mac copies are forks.** `tools/check_copies.py:55-89` lists 37 files that differ on purpose, five of them with the reason "to be recorded". Only 4 `sys.platform` checks exist in the code. One tree with platform adapters would remove most of this, and remove the need for `check_copies.py`.

**Minor.** `storage.py:24` calls `sys.exit` when imported, if `fcntl` is missing. That only happens on non-POSIX systems, but a shared module should raise and let `cli.main` exit.

---

## 3. Style (inconsistencies within the repo only)

- **Telling the user something** is done four ways: `get_ui().say` (119 calls), `constants._ui().say`, `print(..., file=sys.stderr)` (85 calls in `ytmusic_cli`), and `job_notes.note()`.
- **Child processes** are handled three ways: a reaper thread (`note_editors.py`), `waitpid` polling (`playback._process_gone`), and nothing (B7).
- **Guarding against a queue changed elsewhere** is done three ways: `shuffle`/`undo_shuffle` check the expected IDs inside the lock, the GUI's remove checks outside it, and `queue_start`/`queue_remove` don't check (B5, B6).
- **Ignoring an error** is done three ways: `contextlib.suppress`, a traced `except` with a `noqa` reason, and silent suppression.
- **Optional types:** `Optional[...]` in 52 files and `X | None` in 6. `from __future__ import annotations` is in only 9 files. `install.py` uses `typing.List/Dict/Tuple`, and everything else uses `list[...]`.
- **Locks:** `storage.py` uses a non-reentrant `Lock` plus `flock`. `DownloaderSession` uses an RLock `Condition` and does disk I/O while holding it (`background.py:684-687, 699-700`).
- **Naming:** tests mix `test_14_*`, `test_14_4_9`, `stress_14_4_9`, `probe_keyring_14_4_4` and `test_ytm_12_0_4`. `Subprocesses/` is capitalised and isn't a package. `QUICK START.md` has a space in its name.
- **Imports:** unsorted in `services.py` and elsewhere. The ruff config selects only `E9` and `F`, not `I`.
- **"Called by:" docstrings** are maintained by hand and drift (14.4.8 had to correct several; the `_call` docstring here describes behaviour the code doesn't have).
- **Stale notes:** `updates/review-round-5-open-items.md` still says 14.4.4, uses `ytmusictool_linux/app` paths, and cites old line numbers.

---

## Top 5 fixes

1. **Stop plaintext cookies from reaching the disk (S1).** Refuse the `~/.cache` fallback for decrypted profile copies, the same way keyring logins already do. Or sweep `cookies/run-*.txt` at startup and at `cookies logout`. This is the only finding that exposes account credentials.
2. **Make the install pipeline as strict as the lock looks (S2, B1, B2).**
   - Pin and hash pip, or drop the pip upgrade.
   - Accept only the Python minor version and CPU the lock was built for, and check before creating `.venv`.
   - Regenerate `requirements.lock` with `tools/lock_dependencies.py` instead of editing it by hand.
3. **Fix the queue and downloader state bugs (B3, B4, B5, B6).**
   - In `stop()`, report `parked=-1` per dropped question.
   - Trace or raise in `_save_report` instead of suppressing.
   - Make `queue_start` and `queue_remove` read, modify and write under one lock: pass a transform to `PersistentQueue`, like `shuffle` does.
   - Add tests for each.
4. **Reap children and close descriptors in the GUI process (B7, B8, B10).**
   - Reuse `note_editors.py`'s reaper thread for the downloader, prefetcher and mpv.
   - Close `_stderr_pipe` in `MpvSession.close()`.
   - Use `with socket.socket(...)` in `storage.py:1070`.
   - Wait for the runner before deleting unlocked copies on window close.
5. **Harden startup and route all user I/O through the UI (S3, maintainability).**
   - Run the entry file with `-P` (or `-I`) from the launcher.
   - Treat group-writable as unsafe in `ytmusic:52`.
   - Replace the remaining `input()`/`print()` in `login_errors.py`, `tagging.py` and `commands_download.py` with `get_ui()`.
   - Turn the UI into a Protocol so QtUI can't silently fall back to the terminal.

   After that, start on the larger refactor: `services` as the real core, and the CLI and GUI as thin adapters over it.
