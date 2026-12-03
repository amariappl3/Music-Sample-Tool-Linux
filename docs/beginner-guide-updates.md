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
included, `.venv` excepted) safe from other accounts, by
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
