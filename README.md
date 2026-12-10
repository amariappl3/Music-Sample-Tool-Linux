# YTMusic Tool

A command-line and window tool for searching, playing, queuing and downloading
from YouTube Music, and converting audio files you already have to another
format. Version 15.4.1. Runs on Linux and macOS.

## Quick install

You need Python 3.14 and mpv 0.42.0 or newer. Full details are in
[QUICK START.md](QUICK START.md), step 1.

1. Open a terminal in this folder.
2. Run the install script (it does not need administrator rights):

       python3 install.py

3. Try it:

       ./ytmusic search "daft punk"
       ./ytmusic gui

4. Check the install:

       ./ytmusic selfcheck

Open the window (needs a desktop session): `./ytmusic gui`.

To update a git copy: `git pull`, then `python3 install.py`.

Or let the tool do it: `./ytmusic update` (or the window's **Update**
button). See `./ytmusic help update`.

Prefer to do it by hand? QUICK START.md has the manual setup as option 1.

## What it does

- Search, browse, play and queue songs, albums and playlists. Playing a song
  also puts it in the saved queue, right after the track playing now.
- Download them in the format and quality you would like (YouTube decides what
  it offers, so these are preferences).
- **Convert** audio files or whole folders to mp3, m4a, opus, flac or wav, with
  the bitrate, sample rate and channels you choose. It needs ffmpeg.
- **Upload to Google Drive** (optional): copy audio files you choose
  to your own Drive (`./ytmusic gdrive upload`, or **Upload to Drive** on the
  window's Downloads page). It can see only the files it uploads. Setup:
  QUICK START.md, "Uploading to Google Drive".
- Everything works from the command line and from the window (`./ytmusic gui`).

## Where to read next

- **[QUICK START.md](QUICK START.md)**: start here. Prerequisites, both setup
  options, updates, and troubleshooting.
- `./ytmusic help`: the built-in help. `./ytmusic help <topic>` shows one topic.
- The beginner guide (Word or PDF): a tutorial for the code.
- **[TERMS.md](TERMS.md)** and **[PRIVACY.md](PRIVACY.md)**: the terms of use (use only material you have
  the right to use) and the privacy policy, including what the upload feature can and cannot access.

## Uninstall (Linux)

Run these steps in order from the package folder. Steps 1 to 3 need the tool,
so do them before you delete its folder. Nothing here needs `sudo`.

1. Delete every saved login and cookie profile the tool keeps:

       ./ytmusic cookies logout --all --yes

2. Remove the application menu entry (does nothing if you never added one):

       python3 install.py --remove-desktop

3. Delete the tool's private settings folder:

       rm -rf ~/.config/ytmusic-cli

   If you set `XDG_CONFIG_HOME`, delete `$XDG_CONFIG_HOME/ytmusic-cli` instead.
   If you chose another cookie folder with `./ytmusic cookies folder`, delete
   that folder too.

4. Leave the package folder, then delete it. This removes `.venv`, the caches,
   the logs and any git history. It cannot be undone:

       cd ..
       rm -rf ytmusictool-linux

   Use the name of the folder you downloaded or cloned.

5. Your music library (`~/Music/YTMusic` by default) is not deleted. Delete it
   yourself only if you no longer need the downloads: `rm -rf ~/Music/YTMusic`.
   System programs such as mpv are not removed. Remove them with your package
   manager only if nothing else uses them.

## Your own lock file (optional)

`install.py` installs the exact library versions in `requirements.lock`, checked by
their hashes. To use other versions (or a Python other than 3.14), make a
local lock of your own. Updates never change it, and git ignores it.

1. Copy the list of libraries the tool needs, then edit the copy:

   ```bash
   cp requirements.in requirements.local.in
   ```

   Keep every library that is in requirements.in; change only the versions.

2. Install those versions in the tool's environment (needs the internet):

   ```bash
   .venv/bin/python -m pip install -r requirements.local.in
   ```

3. Lock what is now installed (needs the internet: each package is
   downloaded once to record its hash). This writes `requirements.local.lock`:

   ```bash
   .venv/bin/python tools/lock_dependencies.py --local
   ```

4. Make the lock yours alone, then install from it:

   ```bash
   chmod 600 requirements.local.lock
   ```

   ```bash
   python3 install.py
   ```

   The installer says `[YOURS] installing from YOUR lock requirements.local.lock`.
   It refuses a lock that is a link, belongs to someone else, or can be
   changed by other users. Hashes are still required.

5. To check later that the installed libraries still match your lock:

   ```bash
   YTMUSIC_LOCK_FILE="$PWD/requirements.local.lock" .venv/bin/python tools/lock_dependencies.py --check
   ```

When an update changes requirements.in, `download --status` and the
self-check say your lock is out of date: repeat steps 1 to 4. To go back
to the project's lock, delete `requirements.local.in` and
`requirements.local.lock` and run `python3 install.py` again. To ask for
another Python, also set `python_version` in
`~/.config/ytmusic-cli/overrides.toml` (the allowed settings are listed at the
top of `ytmusic_cli/overrides.py`) and make the lock in an environment built
with that Python.

## Notes

- Do not run the tool or the install script with `sudo`. It refuses to run as root.
- The Mac package is built on Linux and has been tested on a real macOS machine
  (Apple Silicon, GitHub's hosted Mac), but not on Intel Macs or with a person
  answering the Keychain's "allow access" question. Please report any problem
  from `./ytmusic selfcheck` on your Mac.
