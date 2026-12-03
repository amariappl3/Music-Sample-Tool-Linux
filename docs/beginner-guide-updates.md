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

## 3. `_version_at()` and the version source of truth

Both versions come from git: `git show <commit>:ytmusic_cli/constants.py`
for your HEAD and for origin/main's commit. Not from the running
process: its modules were imported before the update and never change,
so a check after the merge would always see the old version. The first
version of this code read `services.__version__` and so refused every
real update after the pull, before install.py could run.

## 4. `_run()` and the streaming model

`Popen` and reading `stdout` line by line, so the GUI can show
progress. No shell=True, ever. Timeouts bound each step.

## 5. The safety gates

`_check_not_root` and `_check_repo_permissions` mirror the launcher's
safeguards. `apply_update` re-runs every gate immediately before
mutating, and refuses if HEAD moved since `check()`. `check()` records
the commit it read the new version from; `apply_update()` does not fetch
again but runs `git merge --ff-only <that commit>` and confirms HEAD
landed there before `install.py` runs, so what is installed is exactly
what the user was shown.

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

cd ~/Documents/Programming/ytmusictool-linux

python3 - <<'PYEOF'
from pathlib import Path

path = Path("docs/beginner-guide-updates.md")
text = path.read_text(encoding="utf-8")

marker = "## Appendix: How these patches were applied"

appendix = """## Appendix: How these patches were applied

This appendix records how the update feature landed in the Linux tree,
because the first attempts lost several hours to a problem worth naming.

### What did not work

The feature was first sent as a series of `git format-patch` mailboxes
(`Patch2_Linux.patch`, `Patch3_Linux.patch`, `Patch4_Linux.patch`),
each a proper RFC 2822 message with `From:`, `Subject:`, `---`, a stat
block and `diff --git` hunks. `git am --3way` was the intended applier.
It failed every time, with three different messages:

- `error: patch fragment without header at line N: @@ ...` — a second
  `@@` hunk under a `diff --git` block that did not re-open the file.
- `error: corrupt patch at line N` — `--3way` could not find the
  `index <old>..<new> <mode>` line it needs to build a fake ancestor.
- `fatal: previous rebase directory .git/rebase-apply still exists but
  mbox given.` — the previous failed `git am` had not been cleared.

Each one was fixable in isolation. Together they were a trap: a
hand-built mailbox is fragile to copy, to line endings, to a missing
blank line, and to a moving tree. `git am` is designed for patches a
machine generated from a tree the applier has, not for a hand-assembled
mailbox from a chat message.

### What did work

Three plain commands, repeated per file, each with a check after it:

1. **`git mv OLD NEW`** for the renames
   (`15.0.1_Linux.py` → `15.0.2_Linux.py`, `stress_15_0_1.py` →
   `stress_15_0_2.py`, `test_15_0_1.py` → `test_15_0_2.py`). Git records
   the rename; no diff header, no `similarity index`, no `rename from`
   is typed.

2. **`sed -i 's/old/new/' FILE`** for the one-line changes
   (`__version__ = ...`, `_ENTRY_NAME = ...`, the three `ENTRY = PROJECT
   / ...` lines, the test-file docstring). One line, one replacement, no
   hunk header, no context line to keep in sync.

3. **`python3 - <<'PYEOF' ... PYEOF`** for the multi-line block
   insertions (`CHANGELOG.md` entry, `QUICK START.md` bullet, `README.md`
   line, the new `docs/beginner-guide-updates.md`). The script reads the
   file, checks whether the block is already present (idempotent), and
   inserts it at a named anchor. Re-running is safe.

For the code edits (the `services.py` splice, the `update_dialog.py` new
file, the `main_window.py` splice), the same three steps applied: write
the file with a heredoc, or find the anchor line and insert above or
below it.

### The three checks after every edit

After each edit, run all three. They catch a different class of mistake,
and skipping one is how the first few attempts went wrong:

```bash
python3 -m py_compile FILE           # syntax
./ytmusic --version                  # imports work, launcher picks up new name
./ytmusic gui &                      # the window loads the new code
