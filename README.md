# YTMusic Tool

A command-line and window tool for searching, playing, queuing and downloading
from YouTube Music. Version 15.0.0. Runs on Linux and macOS.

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

Prefer to do it by hand? QUICK START.md has the manual setup as option 1.

## Where to read next

- **[QUICK START.md](QUICK START.md)**: start here. Prerequisites, both setup
  options, updates, and troubleshooting.
- `./ytmusic help`: the built-in help. `./ytmusic help <topic>` shows one topic.
- The beginner guide (Word or PDF): a tutorial for the code.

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

## Notes

- Do not run the tool or the install script with `sudo`. It refuses to run as root.
- The Mac package has been checked on Linux only. Please report any problem
  from `./ytmusic selfcheck` on a real Mac.
