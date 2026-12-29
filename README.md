# dlad

Paste a YouTube Music link, get a clean album: consistent file names, tags, cover art and ReplayGain. A local web app on top of [yt-dlp](https://github.com/yt-dlp/yt-dlp) and [ffmpeg](https://ffmpeg.org/), with metadata from MusicBrainz and Deezer.

![Downloads screen: on the left the link box and an album preview with cover, title, one Download button, format choice and track list; on the right an album being downloaded](docs/img/download-preview.png)

| Pick albums from an artist's channel | Browse your library |
|---|---|
| ![Artist channel: albums as covers, three of them selected to open as previews](docs/img/artist-channel.png) | ![Library: a wall of covers with the newest album large in front, search and a link to the download history](docs/img/library.png) |

> **Status:** personal project, version 0.1.0 ([changelog](CHANGELOG.md)), tested on Arch Linux only. The interface and the `dlad` command speak **English and Polish** (see [Language](#language)).

## What it does

- **Albums first.** Paste a link to an album, playlist, single track, video or artist channel from `music.youtube.com`, `youtube.com` or `youtu.be`. You get a preview with the track list, target file names and cover before anything is downloaded.
- **A whole artist at once.** A link to an artist channel shows their albums and singles as tiles; select the ones you want and each opens as its own preview.
- **Official audio, not music videos.** When a link points to a music video, dlad looks up the album version on YouTube Music (matching artist, title and duration) and shows which version it picked.
- **Metadata from several sources.** YouTube Music gives the instant preview, Deezer adds the release year, disc split and cover, MusicBrainz has the final say. No API keys needed. Differences are shown so you can fix them by hand.
- **Only what you need in the files.** Title, artist, album, album artist, track and disc numbers, year, compilation flag, embedded square cover and optional ReplayGain. Every other tag is removed. The only extra file is `cover.jpg` in the album folder: no lyrics, no `.lrc`, no playlists.
- **No needless re-encoding.** Opus and M4A are remuxed as they come from YouTube; MP3 (V0) is the only format that gets encoded.
- **Consistent names.** File names come from one template (yt-dlp template syntax) with a live preview: `Artist/Album/01 - Title.opus` by default, or with the year in the album folder. Names are always safe for Windows and short enough to copy to a USB stick.
- **Cover art picker.** Covers from Cover Art Archive, iTunes, Deezer and YouTube are shown as tiles with their resolution; you can also paste an image URL or upload a file.
- **Queue and library.** Downloads run in the background with progress per album and per track. The library is the start screen: a wall of covers with the newest album in front. It plays your files in the browser, scans folders you already have, warns about duplicates, and can change covers, move folders, refresh metadata and check completeness.
- **Extras.** Splitting a full-album video by chapters, SponsorBlock for non-music segments in videos, `cookies.txt` import, and a yt-dlp update button when a new release appears on PyPI.

## Requirements

- Linux with systemd (developed on Arch Linux).
- **Native mode:** Python 3.12 or newer, ffmpeg (with ffprobe), [Deno](https://deno.com/) 2.3.0 or newer (yt-dlp uses it to solve YouTube's JavaScript challenges). On Arch: `sudo pacman -S --needed python ffmpeg deno`.
- **Container mode:** Docker or Podman with the `compose` subcommand (`docker-compose` or `podman-compose`), rootless works. The image brings everything else.
- Only for the optional PO token feature in native mode: `git` (see [PO tokens](#po-tokens-optional)).

## Install

1. Install the programs from [Requirements](#requirements). On Arch, native mode:

   ```bash
   sudo pacman -S --needed git python ffmpeg deno
   ```

2. Clone the repository and run the installer as your normal user (not `sudo`):

   ```bash
   git clone https://github.com/piotrszostak/dlad.git
   cd dlad
   ./dlad install native        # or: ./dlad install container
   ```

3. Start the app; it opens `http://127.0.0.1:8765` in your browser:

   ```bash
   dlad up
   ```

4. If something is off, `dlad doctor` lists what is missing; every line should say `[OK]`.

To remove the app later: `dlad uninstall` (your music stays; it asks whether to delete the app's data and config as well).

**Other distributions** (not tested): you need the same programs. On Debian and Ubuntu the virtual environment also needs `python3-venv` (`sudo apt install python3 python3-venv ffmpeg git`). Distribution packages of Deno are often older than 2.3.0; then install it with the [official installer](https://docs.deno.com/runtime/getting_started/installation/). Container mode avoids all of this: it needs only Docker or Podman.

Keep the cloned folder: the `dlad` command is a link to the script in it, and in native mode the service runs the code from it. Run `dlad` as a normal user, never with `sudo`: the script refuses to work as root.

`dlad install` checks the required programs (on Arch it prints the `pacman` command for you to run, it never calls `sudo` itself), asks for the music library folder and optionally for an e-mail address that goes into the MusicBrainz User-Agent. It links the script to `~/.local/bin/dlad`; add that folder to your `PATH` if the script tells you to.

**The music folder.** In native mode you can simply press Enter and choose the folder in the browser (see [Folders and configuration](#folders-and-configuration)); typing a path sets it right away. If a folder is already set, Enter keeps it. In container mode the folder is chosen in the terminal: Enter takes `$XDG_MUSIC_DIR/dlad`, or `~/Music/dlad` without that variable.

### Native mode

`dlad install native` creates a Python virtual environment in the data folder (`~/.local/share/dlad/venv`), installs the dependencies from `pyproject.toml` into it and writes a systemd user service, `dlad.service`, that runs the server on `127.0.0.1`. `dlad up` starts the service and opens the browser; `dlad down` stops it. Only in this mode the **Open folder** button in the library opens your file manager.

### Container mode

One `packaging/compose.yaml` works with both `docker compose` and `podman compose`; the image is built locally (`python:3.12-slim` with ffmpeg and Deno) and takes a few minutes the first time. If both engines are installed, choose one with `DLAD_ENGINE`:

```bash
DLAD_ENGINE=podman ./dlad install container     # or DLAD_ENGINE=docker
```

The choice is stored in `config.toml`, so later commands use the same engine. Install the engine yourself first, for example `sudo pacman -S --needed podman podman-compose` or `sudo pacman -S --needed docker docker-compose`.

- **Docker:** either your user is in the `docker` group, or you use rootless Docker (`dockerd-rootless-setuptool.sh install`). `dlad` detects which one and sets the container user so that files in the library belong to you in both cases.
- **Podman:** rootless only. With `docker-compose` as the compose provider, start the socket first: `systemctl --user start podman.socket`. Running `dlad` through `sudo` is not supported.
- The container runs with a read-only root file system, no extra capabilities and `no-new-privileges`. The port is published on `127.0.0.1` only. It sees only the data folder, the config folder (read-only), the library and the folders you added with `dlad folder add`, each under the same path as on your computer, so paths shown in the interface are real paths. In this mode the library has **Copy path** instead of **Open folder**.
- You can switch between the modes at any time: the data and the library stay where they are, and `dlad install container` turns the native service off so that it does not hold the port.

### Commands

| Command | What it does |
|---|---|
| `dlad up` / `dlad down` | start (and open the browser) / stop |
| `dlad logs` | application log (native: `journalctl --user -u dlad`, container: engine logs); extra arguments are passed on |
| `dlad update` | update yt-dlp and the other dependencies (native: Python environment, container: rebuild of the image) |
| `dlad doctor` | check versions of yt-dlp, yt-dlp-ejs, ytmusicapi, ffmpeg, Deno and folder permissions |
| `dlad folder add\|remove <path>`, `dlad folder list` | folders the app may write to besides the library; the app restarts after a change |
| `dlad autostart on\|off` | start together with your user session |
| `dlad pot on\|off\|status` | optional PO token provider (off by default, see below) |
| `dlad uninstall` | remove the app; asks separately whether to delete its data and config |

`dlad doctor` should show only `[OK]` lines. It is the first thing to run when something does not work.

## Folders and configuration

| What | Where |
|---|---|
| Data: database, cache, logs, cookies, temporary download folders, updated yt-dlp (`pylib`), native virtual environment (`venv`), PO token files (`pot`) | `${XDG_DATA_HOME:-~/.local/share}/dlad` |
| Configuration | `${XDG_CONFIG_HOME:-~/.config}/dlad/config.toml` |
| Music | the library folder, plus folders added with `dlad folder add` |

`config.toml` is written by `dlad install` and `dlad folder`, and the app writes the `library` line when you choose the folder in the browser; you can also edit it by hand. Keys the script does not know are kept.

```toml
mode = "native"                       # "native" or "container"
port = 8765                           # port in the browser address
library = "/home/me/Music/dlad"       # where albums go; native mode: missing = not chosen yet
folders = ["/run/media/me/USB"]       # more folders the app may write to
mb_contact = "me@example.com"         # optional, goes into the MusicBrainz User-Agent
```

**Choosing the library in the browser (native mode).** While no folder is chosen (`dlad doctor` says so), a window asks for it when you first open the app. It proposes `$XDG_MUSIC_DIR/dlad`, or `~/Music/dlad`; **Browse** lists your home folder and mounted disks without hidden folders, and any other path can be typed. **Save here** uses the folder at once. After **Later** the window returns when you click **Download**, and nothing is downloaded until a folder is chosen.

**Changing the library.** Native mode: **Settings** → **Folders** → **Change** opens the same window; it works without a restart, and not while something is downloading or waiting in the queue. Container mode: run `dlad install container` again and type the new path, then `dlad up`. Changing the folder leaves your files on disk: albums from the old folder disappear from the library and come back when you choose it again.

You can also set `library = "…"` (an absolute path to an existing folder) in `config.toml`, then run `dlad down` and `dlad up`: the server reads hand edits only at start. Existing albums in the folder are scanned and shown in the library; the app never changes files it did not download unless you ask for it in the library view.

**Writing outside the library.** The app writes only to the library and to the folders on the list. To save albums somewhere else (a USB stick for the car, a podcast folder), run `dlad folder add /path/to/folder`, then choose it under **Folder** in the album preview (**Downloads**).

**Another port.** Set `port = 8766` in `config.toml`, then `dlad down` and `dlad up`, and open `http://127.0.0.1:8766`. The app checks the `Host` header, so it must be opened under `127.0.0.1` or `localhost` and this port.

## Running

1. `dlad up` starts the app and opens `http://127.0.0.1:8765` (the port from `config.toml`). On the first start it asks for the music folder, unless you typed one during the installation.
2. Open **Downloads** and paste the link; the preview opens by itself in a few seconds. If you typed the link, press Enter. Metadata from Deezer and MusicBrainz arrives afterwards without blocking the view. Click **Download** to start.
3. The album moves to **Downloading now** on the same screen, with live progress and, below, the download history; you can add more links while it works. **Library** lists the albums, **Settings** holds language, format, name template, covers order, SponsorBlock categories, `cookies.txt` and tool versions.
4. `dlad autostart on` starts the app with your session. For Podman and rootless Docker in container mode this means "after you log in"; to start at boot without logging in, run `loginctl enable-linger "$USER"` once. The same applies to the native user service.

## Language

The app opens in Polish when your browser is set to Polish, and in English otherwise. To choose the language yourself, use **Język / Language** in **Settings**; the choice also applies to the `dlad` command, which otherwise follows the system locale (`DLAD_LANG=en dlad doctor` forces a language for one command). The folder for downloaded playlists follows the language too (`Playlists` or `Playlisty`). Notes and job logs saved earlier stay in the language they were written in. The screenshots show the Polish version, with album covers replaced by plain colours, except for one album in the public domain (CC0).

## Updating

- **yt-dlp** (the usual cause of sudden errors, because YouTube changes often): the app checks PyPI at start and once a day and shows an **Update** button; the next download already uses the new version. yt-dlp and yt-dlp-ejs are always updated as a pair. Only prebuilt packages are installed, no install scripts run.
- **Everything else:** `git pull` in the cloned folder, then `dlad update` (native: reinstalls the Python dependencies and restarts the service; container: rebuilds the image without cache and restarts the container).
- Updating never touches your music or your data.

## Troubleshooting

| Problem | What to do |
|---|---|
| Something does not work | `dlad doctor`, then `dlad logs`. Each download job has its own log, `~/.local/share/dlad/logs/<job id>.log`. |
| The browser says **"Invalid Host header"** | Open the app as `http://127.0.0.1:<port>/`, not under a host name or another port than the one in `config.toml`. |
| The port is taken | Change `port` in `config.toml` (see above). |
| **"YouTube refused access (error 403)"** or "confirm you're not a bot" | In this order: update yt-dlp (button or `dlad update`); import `cookies.txt` of a logged-in browser in Settings; as a last resort see [PO tokens](#po-tokens-optional). After a 429 or a bot check the queue pauses for 10 minutes on purpose (**Resume now** resumes it); repeating the request would only make the block worse. |
| "The JavaScript runtime (Deno) needed by yt-dlp is missing" or doctor shows Deno below 2.3.0 | Install or update Deno (`sudo pacman -S --needed deno`); in container mode run `dlad update`. |
| "ffmpeg is missing" | `sudo pacman -S --needed ffmpeg` (container mode: `dlad update`). |
| "No access to the folder" | The target is not on the list: `dlad folder add <path>`. |
| Docker says it cannot connect, or `dlad` says Docker does not answer | The service is not running, or your user is not in the `docker` group (or rootless Docker is not started: `systemctl --user start docker.service`). |
| "Podman with root privileges is not supported" | Run `dlad` as your normal user, without `sudo`. |
| `dlad install container` says there is no `compose` command | Install `docker-compose` or `podman-compose`. |
| Container starts without a folder you added (a USB stick) | `dlad` skips folders that are not present and warns. Plug the stick in and run `dlad up`, or remove the folder with `dlad folder remove <path>`. |
| The container does not start after logging in | `dlad autostart on` was not set, or you stopped it with `dlad down`. Docker: the `docker.service` must be enabled (the script prints the command). Podman: `podman-restart.service` is enabled by `dlad autostart on`. |
| The preview waits long for MusicBrainz | MusicBrainz limits requests and is sometimes slow; the app shows "MusicBrainz is responding slowly" and keeps the rest usable. The download button is active from the start. |
| Old file names with `...` or a missing title | Use **Refresh metadata** on the album's page in the library; it proposes renaming the files. |

## Security and privacy

- The server listens on `127.0.0.1` only (port 8765 by default) and checks the `Host` header, so other machines and DNS-rebinding pages cannot reach it.
- No accounts, no telemetry. The browser never talks to third-party services: cover images and metadata are fetched by the server through one client with limits, caching and SSRF protection.
- yt-dlp runs in separate worker processes, never in the web server process. All state-changing requests are protected against CSRF, and the pages use a strict Content Security Policy.
- The app writes only to the library and to folders you allowed with `dlad folder add`.
- The cookies file is stored with `0600` permissions and never returned by the API or written to logs.

## PO tokens (optional)

Some requests from programs other than a web browser are rejected by YouTube unless they carry a "proof of origin" (PO) token, which a browser obtains on its own. For most music yt-dlp works without one, so this feature is **off by default**. If downloads fail with HTTP 403 or "confirm you're not a bot" and updating yt-dlp and importing cookies did not help, you can switch it on.

dlad does not contain this functionality. It can use one external yt-dlp plugin, [bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider) (pinned to version 2.0.2 in `app/pot.py`), which lets yt-dlp get a token from a small local token server. Nothing else is loaded: the plugin goes into its own folder (`~/.local/share/dlad/pot/plugin`), is installed only from the pinned wheel with a checked hash, and the download workers load plugins from that folder only, and only while the feature is on. The token server listens on the local machine only. See also yt-dlp's [PO Token Guide](https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide).

**Your responsibility.** You use this feature at your own risk: check YouTube's terms of service and the law of your country. dlad is meant for recordings you have the right to download (your own, under free licenses, or within personal-use exceptions).

The switch is a command, there is no button in the interface. `dlad pot status` shows what is installed and running at any time; the Settings screen shows the same state and the command to copy.

**Natively** (needs `git` and Deno; `sudo pacman -S --needed git deno`):

1. `dlad install native` (once), then `dlad pot on`.
2. The command installs the plugin, downloads the token server from the plugin's git tag with `git`, installs its dependencies with Deno, writes the user service `dlad-pot.service` and enables it. The service starts and stops together with `dlad.service` and listens on `127.0.0.1:4416`.
3. `dlad pot status` should say "PO tokens: on" and show the plugin version and a running server. The plugin takes effect from the next download.

**With Docker:**

1. `DLAD_ENGINE=docker dlad install container`, then `dlad up`. The app container must be running.
2. `dlad pot on` installs the plugin into the app container's data folder and starts a second container, `dlad-pot`, from the image `docker.io/brainicism/bgutil-ytdlp-pot-provider:2.0.2-deno` (pulled on first use). No port is published on your computer; the app reaches it as `http://pot:4416` on the compose network. `git` is not needed on your computer.
3. `dlad pot status` shows the state.

**With Podman:** the same steps with `DLAD_ENGINE=podman dlad install container`; `podman-compose` or `docker-compose` as the compose provider.

`dlad pot off` stops the server and disables the feature; the plugin files stay in `~/.local/share/dlad/pot` but are not loaded. `dlad update` keeps the pinned plugin while the feature is on. Container mode was checked with rootful Docker and rootless Podman; rootless Docker has not been checked yet.

## Design decisions

The full log is in `docs/decyzje.md` (Polish); these are the ones that shape how the app behaves.

**Architecture**

- **yt-dlp runs only in worker processes**, also for file names: a long-lived helper process computes templates and naming rules, so the server process never imports yt-dlp and an update works without restarting the server.
- **The preview does not run a full extraction of many videos.** A full extraction takes seconds per video. An album from YouTube Music uses only ytmusicapi, a playlist one flat yt-dlp extraction, a single video one full extraction (reused for the download if it is under 4 hours old). This is how the basic preview gets down to 2-3 seconds. The rest (Deezer, MusicBrainz, more covers) arrives over server-sent events.
- **Priorities among sources:** MusicBrainz wins on differences, then Deezer, then YouTube Music. MusicBrainz gets 2 requests per album, 4 at most; Deezer gets no per-track requests. Length tolerance when matching is 3 seconds or 2% of the track, whichever is larger, because YouTube audio is often 3-4 seconds longer than the CD.
- **Everything external goes through one client** with limits, cache and SSRF protection; the browser never talks to other sites.

**Files and tags**

- **Music only.** Titles, artist, album, album artist, track and disc numbers and totals, year, compilation flag, cover and ReplayGain. No lyrics, no `.lrc`, no `.m3u8`, no other tags. MusicBrainz ids stay in the app database, not in the files.
- **`cover.jpg` only in album folders**, because singles and playlists hold tracks from different releases.
- **MP3 is V0 only.** Opus and M4A are never re-encoded.
- **Fixed folder layouts for singles and playlists;** the name template applies to albums only.
- **ReplayGain is measured exactly:** the album on a concatenated stream, true peak, R128 in Q7.8 relative to -23 LUFS, ReplayGain relative to -18 LUFS.
- **File names:** a series of three or more dots becomes one ellipsis character, so a track called `...` does not lose its name. Names are always safe for Windows.
- **Temporary folder** on the same disk as the target; for removable media and FAT/exFAT/NTFS in the data folder.

**Downloading**

- **The archive key includes the chapter number**, because an album in one video is many tracks with the same video id. An archive entry whose file is gone counts as not downloaded.
- **A track already downloaded as a single** is copied into the album folder (and tagged like the album) instead of being downloaded again.
- **The queue brakes** for 10 minutes on a 429 or a bot check, instead of retrying and making the block worse.
- **"Download without clicking"** waits for MusicBrainz, because only then it is known whether the match is certain; an uncertain album stops in "Needs review".
- **SponsorBlock** works only for video sources, never for official audio. By default every category that yt-dlp can cut is cut; you can narrow the list in Settings.
- **No preset list in the interface:** every job uses the built-in "Album opus" preset, with the format picked in the album preview (default from Settings) and the name template from Settings.

**Installation**

- **Native mode first, container second.** Container mode runs as an unprivileged user, with the engine's own user mapping: rootless Docker and rootless Podman use `0:0` (which is your user on the host), rootful Docker uses your uid and gid. Podman through `sudo` is not supported.
- **Inside the container uvicorn listens on `0.0.0.0`,** but the port is published only on `127.0.0.1`; the app knows the external port for the `Host` check.
- **`restart: always`, not `unless-stopped`,** for autostart, and no lingering: the container comes up with your session, not at boot.
- **yt-dlp and yt-dlp-ejs are updated as a pair.** In a container the pair goes to `pylib/<version>` without dependencies and the worker uses the newer of that and the one in the image, falling back to the image if the import fails.
- **Open folder through D-Bus** (`org.freedesktop.FileManager1`), because a systemd user service often has no display variables.
- **PO tokens:** one allowed plugin, off by default, switched on only with `dlad pot on`.
- **License and publishing:** MIT, the whole repository with its history and the files of the agents' work. The default library is `$XDG_MUSIC_DIR/dlad` instead of a hard-coded path.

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

Scripts that need the real network are not part of the tests. `tests/record/` holds the ones that refresh the fixtures, and `python -m tests.record.bench_preview` measures how fast the link preview appears (in a temporary folder, never in your library). `TESTY_RECZNE.md` is the checklist of everything that has to be tried by hand: the real network, containers, a real phone.

This project was built with AI coding agents (Claude Code) working from a written specification. The Polish files in the repository are that working record: `PROMPT.md` (specification), `ZADANIA.md` (task plan and contracts), `PROGRESS.md` and `progress/` (status reports), `docs/decyzje.md` (decision log), `TESTY_RECZNE.md` (manual test checklist) and `CLAUDE.md` with `.claude/` (instructions and tools for the agents).

## Legal notice

dlad is meant for making copies for your own private use. Download only content you have the right to download, and follow the copyright law of your country and the terms of the service you use. Do not distribute downloaded files.

The app does not circumvent DRM and does not download DRM-protected content. This project is not affiliated with YouTube or Google. YouTube and YouTube Music are trademarks of their owners and are mentioned here only to describe what the app works with.

The authors are not responsible for how the app is used.

## License

[MIT](LICENSE)
