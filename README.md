# dlad

Local web app for Linux that turns YouTube Music links into tidy albums – tags, cover art, consistent file names.

![Downloads screen in the light theme: a preview of "Whenever You Need Somebody" by Rick Astley with one Download button, a choice of opus, m4a or mp3 and the track list; on the right another album is downloading, track 18 of 31, its cover regaining colour from the bottom up](docs/img/download-preview.png)

What you get on disk:

```text
Rick Astley/
└── Whenever You Need Somebody/
    ├── 01 - Never Gonna Give You Up.opus
    ├── 02 - Whenever You Need Somebody.opus
    ├── …
    └── cover.jpg
```

<p align="center">
  <img src="docs/img/library.png" width="40%" alt="Library in the dark theme: a wall of covers with the newest album large in front, a search box, download history and folder scan">
  <img src="docs/img/album.png" width="40%" alt="Album page: large cover, title, player and the list of ten tracks">
  <img src="docs/img/phone.png" width="12.5%" alt="The same album page in a narrow, phone-sized window">
</p>

The screen adapts to a narrow window, but dlad opens only on the computer it runs on. Public-domain artworks stand in for album covers in the screenshots ([sources, in Polish](docs/img/ZRODLA.md)).

**Status:** personal project, version 0.1.2 ([changelog](CHANGELOG.md)), developed and tested on Arch Linux. Container mode was also checked on Ubuntu 26.04 with Docker.

## What it does

- **Preview first.** Paste a link to an album, playlist, track, video or artist channel from `music.youtube.com`, `youtube.com` or `youtu.be`; you see the tracks, file names and cover before anything is downloaded. A channel shows its albums and singles as tiles, and each one you select opens as its own preview.
- **Official audio, not music videos.** For a music video dlad looks up the album version on YouTube Music (by artist, title and duration) and shows which version it picked.
- **Basic tags and a cover, nothing else.** Metadata comes from YouTube Music, Deezer and MusicBrainz, without API keys, and can be edited. Covers come from Cover Art Archive, iTunes, Deezer, YouTube, an image address or your own file.
- **Opus and M4A as they come from YouTube, or MP3 (V0).** Names follow one template, by default `Artist/Album/01 - Title`, and are always safe for Windows. One track picked from an album can be saved as a single.
- **Queue and library.** Downloads run in the background with progress per track. The library is the start screen; it plays your files, scans folders you already have, warns about duplicates, and can change covers, move folders and refresh metadata.
- **Incomplete albums.** **Check completeness** shows what is missing and **Get the missing ones** downloads it. Tracks added later get the same album loudness (ReplayGain) as the earlier files. **Change edition** picks another MusicBrainz edition to compare with.
- **Extras.** Splitting a full-album video by chapters, cutting non-music parts of videos with SponsorBlock, `cookies.txt` import, and a button that updates yt-dlp.

## Install

You need Linux with systemd. Run everything as your normal user; `dlad` refuses to work as root.

**Arch Linux, natively:**

```bash
sudo pacman -S --needed git python ffmpeg deno
git clone https://github.com/piotrszostak/dlad.git
cd dlad
./dlad install native
dlad up
```

**Other distributions, in a container.** Install `git` and Docker or Podman with the `compose` subcommand, then:

```bash
git clone https://github.com/piotrszostak/dlad.git
cd dlad
./dlad install container
dlad up
```

`dlad up` opens `http://127.0.0.1:8765` in your browser. If the shell cannot find `dlad`, add `~/.local/bin` to your `PATH`. Keep the cloned folder: the `dlad` command is a link into it.

`dlad doctor` checks the installation. `dlad uninstall` removes the app, keeps your music and asks whether to delete the app's data and configuration. Details, all commands and starting with your session: [docs/install.md](docs/install.md).

## Using it

1. Start the app with `dlad up`. In native mode it asks for the music folder on the first start, unless you typed one during the installation.
2. Open **Downloads** and paste a link. The preview opens in a few seconds; if you typed the link, press Enter.
3. Check the format and the tracks, then click **Download**. The album moves to **Downloading now**, with the download history below it; you can add more links meanwhile.
4. Find the album in **Library**. Language, default format, file names and the rest are in **Settings**.

## Updating

- **yt-dlp:** click **Update** when the app shows a new version. An outdated yt-dlp is the usual cause of sudden errors, because YouTube changes often.
- **Everything else:** run `git pull` in the cloned folder, then `dlad update`. Your music and data stay untouched.

## When something fails

Run `dlad doctor` first: every check should say `[OK]`. Then look at `dlad logs`.

For "YouTube refused access (error 403)" or "confirm you're not a bot", in this order: update yt-dlp, import `cookies.txt` in **Settings**, and only then try [PO tokens](docs/po-tokens.md). Other problems: [docs/troubleshooting.md](docs/troubleshooting.md).

## More documentation

- [Installation](docs/install.md): requirements, both modes, commands, autostart
- [Configuration](docs/configuration.md): folders, `config.toml`, port, language
- [Troubleshooting](docs/troubleshooting.md): messages and what to do about them
- [PO tokens](docs/po-tokens.md): an optional feature for persistent 403 errors
- [Design and development](docs/design.md): how the app works and why, tests, working files

## Security and privacy

- The server listens on `127.0.0.1` only. There are no accounts and no telemetry. The browser never talks to third-party services; the server fetches covers and metadata.
- The app writes music only to the library and to folders you allowed. The cookies file is readable only by you and never appears in logs. [More](docs/design.md#security-and-privacy).

## Development

Built on [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [ffmpeg](https://ffmpeg.org/), with FastAPI, SQLite and plain JavaScript modules without a build step; the tests need no network. Setup and design decisions are in [docs/design.md](docs/design.md). The project was built with AI coding agents (Claude Code) working from a written specification.

## Legal notice

dlad is meant for making copies for your own private use. Download only content you have the right to download, and follow the copyright law of your country and the terms of the service you use. Do not distribute downloaded files.

The app does not circumvent DRM and does not download DRM-protected content. This project is not affiliated with YouTube or Google. YouTube and YouTube Music are trademarks of their owners and are mentioned here only to describe what the app works with.

The authors are not responsible for how the app is used.

## License

[MIT](LICENSE)
