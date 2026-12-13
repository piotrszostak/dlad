# dlad

Paste a YouTube Music link, get a clean album: consistent file names, tags, cover art and ReplayGain. A local web app on top of [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [ffmpeg](https://ffmpeg.org/), with metadata from MusicBrainz and Deezer.

![Album preview on the Download screen: track list with target file names, metadata sources and one item to review](docs/img/download-preview.png)

> **Status:** personal project, version 0.1, tested on Arch Linux only. The user interface is in **Polish**; there is no English translation yet.

## What it does

- **Albums first.** Paste a link to an album, playlist, single track, video or artist channel from `music.youtube.com`, `youtube.com` or `youtu.be`. You get a preview with the track list, target file names and cover before anything is downloaded.
- **Official audio, not music videos.** When a link points to a music video, dlad looks up the album version on YouTube Music (matching artist, title and duration) and shows which version it picked.
- **Metadata from several sources.** YouTube Music gives the instant preview, Deezer adds the release year, disc split and cover, MusicBrainz has the final say. No API keys needed. Differences are shown so you can fix them by hand.
- **Only what you need in the files.** Title, artist, album, album artist, track and disc numbers, year, compilation flag, embedded square cover and optional ReplayGain. Every other tag is removed. The only extra file is `cover.jpg` in the album folder: no lyrics, no `.lrc`, no playlists.
- **No needless re-encoding.** Opus and M4A are remuxed as they come from YouTube; MP3 (V0) is the only format that gets encoded.
- **Consistent names.** File names come from one template (yt-dlp template syntax) with a live preview, for example `Artist/Album (Year)/01 - Title.opus`. Names are always safe for Windows and short enough to copy to a USB stick.
- **Cover art picker.** Covers from Cover Art Archive, iTunes, Deezer and YouTube are shown as tiles with their resolution; you can also paste an image URL or upload a file.
- **Queue and library.** Downloads run in the background with progress per album and per track. The library view shows your albums as a cover grid, scans folders you already have, warns about duplicates, and can change covers, move folders, refresh metadata and check completeness.
- **Extras.** Splitting a full-album video by chapters, SponsorBlock for non-music segments in videos, `cookies.txt` import, and a yt-dlp update button when a new release appears on PyPI.

## Requirements

- Linux with systemd (developed on Arch Linux).
- **Native mode:** Python 3.12 or newer, ffmpeg, [Deno](https://deno.com/) 2.3.0 or newer (yt-dlp uses it to solve YouTube's JavaScript challenges).
- **Container mode:** Docker or Podman, rootless works. The image brings everything else.

## Install

```bash
git clone https://github.com/piotrszostak/dlad.git
cd dlad
./dlad install native        # or: ./dlad install container
dlad up                      # starts the app and opens http://127.0.0.1:8765
```

`dlad install` checks the required programs (on Arch it prints the `pacman` command for you to run, it never calls `sudo` itself), asks for the music library folder (default: `~/Music/dlad`, or `$XDG_MUSIC_DIR/dlad`) and optionally for an e-mail address that goes into the MusicBrainz User-Agent. It links the script to `~/.local/bin/dlad`.

Native mode runs the server as a systemd user service (`dlad.service`). Container mode uses one `packaging/compose.yaml` that works with both `docker compose` and `podman compose`; files in the library belong to your user in both modes.

### Commands

| Command | What it does |
|---|---|
| `dlad up` / `dlad down` | start (and open the browser) / stop |
| `dlad logs` | application log |
| `dlad update` | update yt-dlp and the other dependencies |
| `dlad doctor` | check versions of yt-dlp, ffmpeg, Deno and folder permissions |
| `dlad folder add\|remove\|list` | folders the app may write to besides the library |
| `dlad autostart on\|off` | start together with your user session |
| `dlad pot on\|off\|status` | optional PO token provider (off by default, see below) |
| `dlad uninstall` | remove the app; asks separately whether to delete its data |

### Where things live

- Data (database, cache, logs, cookies, updated yt-dlp): `~/.local/share/dlad`
- Configuration (mode, port, library, allowed folders): `~/.config/dlad/config.toml`
- Music: the library folder you chose, plus folders added with `dlad folder add`

## Security and privacy

- The server listens on `127.0.0.1` only (port 8765 by default) and checks the `Host` header, so other machines and DNS-rebinding pages cannot reach it.
- No accounts, no telemetry. The browser never talks to third-party services: cover images and metadata are fetched by the server through one client with limits, caching and SSRF protection.
- yt-dlp runs in separate worker processes, never in the web server process. All state-changing requests are protected against CSRF, and the pages use a strict Content Security Policy.
- The app writes only to the library and to folders you allowed with `dlad folder add`.
- The cookies file is stored with `0600` permissions and never returned by the API or written to logs.

## PO tokens (optional)

YouTube increasingly asks clients for a "proof of origin" (PO) token. yt-dlp still works without one for most music, so this is **off by default**. If downloads start failing with HTTP 403 or "confirm you're not a bot", `dlad pot on` installs exactly one pinned plugin, [bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider), and starts its token server (natively as `dlad-pot.service`, which needs `git` and Deno; in container mode as a second compose service). `dlad pot status` shows the state.

## Development

```bash
python -m venv .venv
.venv/bin/pip install fastapi python-multipart uvicorn httpx mutagen Pillow ytmusicapi \
    'yt-dlp[default,secretstorage]' pytest pytest-asyncio ruff
.venv/bin/pytest -q            # no network access needed
narzedzia/sprawdz              # full check: ruff, shellcheck, tests
```

The dependency list is in `pyproject.toml`. The tests also need `ffmpeg` and `ffprobe` on `PATH` (without them most audio tests are skipped and one fails); `shellcheck` is optional (its test is skipped when it is missing). Run the tests as a normal user: the `dlad` script refuses to run as root, so its tests fail under root.

Stack: FastAPI and uvicorn, SQLite, plain JavaScript modules without a build step, yt-dlp, ytmusicapi, mutagen, Pillow.

This project was built with AI coding agents (Claude Code) working from a written specification. The Polish files in the repository are that working record: `PROMPT.md` (specification), `ZADANIA.md` (task plan and contracts), `PROGRESS.md` and `progress/` (status reports), `docs/decyzje.md` (decision log), `TESTY_RECZNE.md` (manual test checklist) and `CLAUDE.md` with `.claude/` (instructions and tools for the agents).

## Legal notice

dlad is meant for making copies for your own private use. Download only content you have the right to download, and follow the copyright law of your country and the terms of the service you use. Do not distribute downloaded files.

The app does not circumvent DRM and does not download DRM-protected content. This project is not affiliated with YouTube or Google. YouTube and YouTube Music are trademarks of their owners and are mentioned here only to describe what the app works with.

The authors are not responsible for how the app is used.

## License

[MIT](LICENSE)
