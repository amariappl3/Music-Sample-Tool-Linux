# YTMusic Tool (Linux): Quick Start

This guide gets the tool running from its source folder and shows the
commands you use most. The full beginner guide, with a tutorial for each
part of the code, is in the Word/PDF guide. `python3 14.4.8_Linux.py help`
prints the built-in help, and `python3 14.4.8_Linux.py help <topic>` prints
one topic (for example `help playback`).

In this guide `{prog}` means the command you type. From the source folder
it is `python 14.4.8_Linux.py` once the virtual environment is active, so
`{prog} search "daft punk"` means `python 14.4.8_Linux.py search "daft punk"`.

## 1. What you need

- Python 3.14. The locked libraries were made with Python 3.14.4, and the
  hash check in step 3 is written for that version.
- mpv, for playback. Install it with your package manager, for example
  `sudo apt install mpv`. The tool only runs mpv from trusted install
  folders (`/usr/bin`, `/usr/local/bin`, `/snap/bin`).
- Optional, for specific features:
  - ffmpeg (`sudo apt install ffmpeg`): needed to re-tag downloaded files.
  - fpcalc (`sudo apt install libchromaprint-tools`): AcoustID checks.
  - gnupg (`sudo apt install gnupg`): encrypted saved logins.
  - libsecret-tools (`sudo apt install libsecret-tools`): the system keyring.

No administrator password is needed to run the tool itself.

## 2. Create the virtual environment

Run these in the folder that holds `14.4.8_Linux.py`:

    python3.14 -m venv .venv
    . .venv/bin/activate
    python -m pip install --upgrade pip

`.venv` is a private folder of Python libraries for this tool. Activate it
(`. .venv/bin/activate`) in every new terminal before you run the tool.

## 3. Install the locked libraries

    pip install --require-hashes -r requirements.lock

`requirements.lock` lists the exact version and file hash of every library
the tool uses. `--require-hashes` makes pip refuse any file that does not
match its recorded hash, so a changed or swapped download is caught.
Do not edit `requirements.lock` by hand.

## 4. First commands

With the environment active:

    python 14.4.8_Linux.py search "daft punk around the world"
    python 14.4.8_Linux.py play "daft punk around the world"
    python 14.4.8_Linux.py queue add "daft punk one more time"
    python 14.4.8_Linux.py queue play
    python 14.4.8_Linux.py skip
    python 14.4.8_Linux.py pause
    python 14.4.8_Linux.py download "daft punk one more time" --format m4a

The window needs PySide6, which is in `requirements.lock`:

    python 14.4.8_Linux.py gui

## 5. Check that it works

Run the self-check from the source folder, with the environment active:

    python tests/stress_14_4_8.py --quick --offline

`--offline` replays saved YouTube answers, so it does not need a network.
Add `--network` to also check YouTube's live sign-in wording. Add
`--only C,D` to run just some sections, and `--log out.txt` to save the
full report.

The self-check refuses to run as root, so run it as your normal user. A
`FAIL` line means something is wrong. Report it with the line from the
report.

## 6. Updating

- **yt-dlp** (the YouTube download engine) changes often. Upgrade it inside
  the environment with `pip install -U yt-dlp`.
- **Other libraries** are pinned. To change one, edit `requirements.in`,
  then run `python tools/lock_dependencies.py` (online). It rewrites
  `requirements.lock` with new versions and hashes. Then run the step 3
  install again and the self-check.

## 7. Developer tools (optional)

The developer tools (ruff, mypy, pip-audit) are kept in a separate lock so a
normal install stays small. To make their lock:

    python tools/lock_dev_tools.py OUTDIR

This writes one file per platform (`dev-linux-x86_64.txt`,
`dev-linux-aarch64.txt`, `dev-macos.txt`) into OUTDIR. Install one with:

    pip install --require-hashes -r OUTDIR/dev-linux-x86_64.txt

## 8. Where things are stored

- Your music library defaults to `~/Music/YTMusic`.
- Caches of recent answers (`resolved-*.json`), mpv's helper settings and
  refusal logs are kept in the tool's own folder, next to the code.
- Saved cookie profiles and logins are kept in private folders that only
  your account can read. Treat them like a password.

## 9. Moving or removing the tool

To move it, copy the whole folder (or use `git` if you cloned it) and
create a new `.venv` in the new place (step 2 and step 3), because a virtual
environment stores absolute paths. To remove it, delete the folder. The
library folder (`~/Music/YTMusic`) is separate: the tool does not delete it,
so delete it yourself only if you no longer want those files.

## 10. If something goes wrong

- `help troubleshooting` lists the common messages and what each means.
- A message that says a program was not found: install it (section 1).
- A message about the mpv folder or a library being changeable by another
  account: fix the folder's permissions, then start again. The tool refuses
  to run code another account could change, by design.
- Playback that stays silent: `help playback` explains the mpv checks.
