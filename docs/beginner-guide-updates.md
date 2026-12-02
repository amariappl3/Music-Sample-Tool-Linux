# Chapter: Updating from the tool itself

Overview: Beginner Guide, chapter "ytmusic_cli/updates.py",
"ytmusic_gui/update_dialog.py", "ytmusic_cli/cli.py (`update`)".

This chapter is the outline the Word/PDF guide is authored from. It
introduces the update feature - a new `update` command and an Update
button in the window - and walks through the code that makes it work.

## 1. Why an update engine is its own module

The update feature could have lived in cli.py (for the command) and
main_window.py (for the button). It does not. It lives in
ytmusic_cli/updates.py, and both front ends call it.

## 2. `Version` and semver comparison

Read `Version.__lt__` line by line. Why numeric parts compare first,
why a prerelease sorts before the release, and why the comparison is
deliberately simpler than full semver.

## 3. `read_local_version()` and the version source of truth

The function reads `ytmusic_cli.services.__version__`, which is the
string every other part of the program already uses.

## 4. `_run()` and the streaming model

`Popen` and reading `stdout` line by line, so the GUI can show
progress. No shell=True, ever. Timeouts bound each step.

## 5. The safety gates

`_check_not_root` and `_check_repo_permissions` mirror the launcher's
safeguards. `apply_update` re-runs every gate immediately before
mutating. `git pull --ff-only` aborts on conflict.

## 6. `check()` vs `apply_update()`

Why `check()` only runs `git fetch`, and why `apply_update()` is
separate. A front end can call `check()` freely.

## 7. The CLI `update` verb

Read `_cmd_update` in cli.py and the `update` subparser.

## 8. The GUI button and progress dialog

Read `main_window.update_app()` and `update_dialog.py`.

## 9. Failure taxonomy

`UpdateBlocked` vs `UpdateFailed`: "the user must act" vs "retry may
work".

## 10. Testing

Read `tests/test_updates.py`. It follows the project's test
convention and is run as part of `./ytmusic selfcheck`.
