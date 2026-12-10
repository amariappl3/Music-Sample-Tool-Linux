---
title: Music Sample Tool
---

# Music Sample Tool

Music Sample Tool is free, open-source software for Linux that you install and run on your own computer. It
has a command line and a desktop window, and both share the same queue, player, downloader and sign-ins.

**[Privacy Policy](PRIVACY.md)** · **[Terms of Use](TERMS.md)** ·
[Source code](https://github.com/amariappl3/Music-Sample-Tool-Linux)

## What it does

- **Search and play** music from YouTube Music, with a play queue and a desktop player.
- **Download** songs, albums, playlists and podcast episodes into a music library on your computer, in the
  format and quality you choose.
- **Convert** audio files you already have to another format, bitrate or sample rate.
- **Organise** your library with tags, notes and a download history.
- **Upload** audio files you choose to your own Google Drive (optional; see below).

Everything runs locally. There is no account with us and no server of ours, and the tool sends no
analytics or telemetry. Use it only with material you have the right to use: see the
[Terms of Use](TERMS.md).

## Google Drive upload, and how it uses your Google data

The upload feature copies audio files **from your computer to your own Google Drive**. It is optional: the
rest of the tool works without a Google account.

- It asks for one permission, `drive.file`. With it, the tool can access **only the files it uploads
  itself**. It cannot see, open or change anything else in your Drive.
- It reads your account's email address only to show you which account is signed in.
- It uploads only audio files you select, after showing you the full list and asking first. It checks
  each upload by size and checksum. If you ask it to replace an earlier upload, that copy goes to Drive's
  trash; it is never deleted outright.
- Your sign-in is kept in your computer's keyring and never leaves your computer except to talk to Google.
  Signing out revokes the tool's access and deletes the sign-in.

The full details, including the Limited Use disclosure, are in the [Privacy Policy](PRIVACY.md).

## Getting it

The tool is installed from its [source code repository](https://github.com/amariappl3/Music-Sample-Tool-Linux),
which has setup instructions in `QUICK START.md`.
