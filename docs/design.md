# Design and development

[Back to the README](../README.md)

## Design decisions

The full log is in [decyzje.md](decyzje.md) (Polish); these are the ones that shape how the app behaves.

### Architecture

- **yt-dlp runs only in worker processes**, also for file names: a long-lived helper process computes templates and naming rules, so the server process never imports yt-dlp and an update works without restarting the server.
- **The preview does not run a full extraction of many videos.** A full extraction takes seconds per video. An album from YouTube Music uses only ytmusicapi, a playlist one flat yt-dlp extraction, a single video one full extraction (reused for the download if it is under 4 hours old). This is how the basic preview gets down to 2-3 seconds. The rest (Deezer, MusicBrainz, more covers) arrives over server-sent events.
- **Priorities among sources:** MusicBrainz wins on differences, then Deezer, then YouTube Music. YouTube Music gives the instant preview, Deezer adds the release year, disc split and cover. Differences are shown so you can fix them by hand. MusicBrainz gets 2 requests per album, 4 at most; Deezer gets no per-track requests. Length tolerance when matching is 3 seconds or 2% of the track, whichever is larger, because YouTube audio is often 3-4 seconds longer than the CD.
- **Everything external goes through one client** with limits, cache and SSRF protection; the browser never talks to other sites.

### Files and tags

- **Music only.** Titles, artist, album, album artist, track and disc numbers and totals, year, compilation flag, cover and ReplayGain. No lyrics, no `.lrc`, no `.m3u8`; every other tag is removed. MusicBrainz ids stay in the app database, not in the files.
- **Square covers, embedded in every file.** The picker shows the covers it found as tiles with their resolution.
- **`cover.jpg` only in album folders**, because singles and playlists hold tracks from different releases.
- **MP3 is V0 only.** Opus and M4A are remuxed as they come from YouTube. Only when YouTube offers no audio in the chosen codec is the file converted, and the job log says so.
- **One name template** in yt-dlp template syntax, with a live preview; a ready-made variant adds the year to the album folder.
- **Fixed folder layouts for singles and playlists;** the name template applies to albums only.
- **ReplayGain is measured exactly:** the album on a concatenated stream, true peak, R128 in Q7.8 relative to -23 LUFS, ReplayGain relative to -18 LUFS.
- **One album, one album loudness:** after tracks are added to an album already on disk, the whole album is measured again and the earlier files get the new value too.
- **File names:** a series of three or more dots becomes one ellipsis character, so a track called `...` does not lose its name. Names are always safe for Windows and short enough to copy to a USB stick.
- **Temporary folder** on the same disk as the target; for removable media and FAT/exFAT/NTFS in the data folder.

### Downloading

- **The archive key includes the chapter number**, because an album in one video is many tracks with the same video id. An archive entry whose file is gone counts as not downloaded.
- **A track already downloaded as a single** is copied into the album folder (and tagged like the album) instead of being downloaded again.
- **The queue brakes** for 10 minutes on a 429 or a bot check, instead of retrying and making the block worse.
- **"Download without clicking"** waits for MusicBrainz, because only then it is known whether the match is certain; an uncertain album stops in "Needs review".
- **SponsorBlock** works only for video sources, never for official audio. By default every category that yt-dlp can cut is cut; you can narrow the list in Settings.
- **No preset list in the interface:** every job uses the built-in "Album opus" preset, with the format picked in the album preview (default from Settings) and the name template from Settings.

### Installation

- **Native mode first, container second.** Container mode runs as an unprivileged user, with the engine's own user mapping: rootless Docker and rootless Podman use `0:0` (which is your user on the host), rootful Docker uses your uid and gid. Podman through `sudo` is not supported.
- **Inside the container uvicorn listens on `0.0.0.0`,** but the port is published only on `127.0.0.1`; the app knows the external port for the `Host` check.
- **`restart: always`, not `unless-stopped`,** for autostart, and dlad does not turn on lingering itself: the container comes up with your session, not at boot ([how to change that](install.md#starting-with-your-session)).
- **yt-dlp and yt-dlp-ejs are updated as a pair.** In a container the pair goes to `pylib/<version>` without dependencies and the worker uses the newer of that and the one in the image, falling back to the image if the import fails.
- **Open folder through D-Bus** (`org.freedesktop.FileManager1`), because a systemd user service often has no display variables.
- **PO tokens:** one allowed plugin, off by default, switched on only with `dlad pot on`.
- **License and publishing:** MIT, the whole repository with its history and the files of the agents' work. The default library is `$XDG_MUSIC_DIR/dlad` instead of a hard-coded path.

## Security and privacy

- The server listens on `127.0.0.1` only (port 8765 by default) and checks the `Host` header, so other machines and DNS-rebinding pages cannot reach it.
- No accounts, no telemetry. The browser never talks to third-party services: cover images and metadata are fetched by the server through one client with limits, caching and SSRF protection.
- yt-dlp runs in separate worker processes, never in the web server process. All state-changing requests are protected against CSRF, and the pages use a strict Content Security Policy.
- The app writes music only to the library and to folders you allowed with `dlad folder add`.
- The cookies file is stored with `0600` permissions and never returned by the API or written to logs.

## Development

```bash
python -m venv .venv
.venv/bin/pip install fastapi python-multipart uvicorn httpx mutagen Pillow ytmusicapi \
    'yt-dlp[default,secretstorage]' pytest pytest-asyncio ruff
.venv/bin/pytest -q            # no network access needed
narzedzia/sprawdz              # full check: ruff, shellcheck, tests
```

The dependency list is in [`pyproject.toml`](../pyproject.toml). The tests also need `ffmpeg` and `ffprobe` on `PATH` (without them most audio tests are skipped and one fails); `shellcheck` is optional (its test is skipped when it is missing). Run the tests as a normal user: the `dlad` script refuses to run as root, so its tests fail under root.

Stack: FastAPI and uvicorn, SQLite, plain JavaScript modules without a build step, yt-dlp, ytmusicapi, mutagen, Pillow.

Scripts that need the real network are not part of the tests. `tests/record/` holds the ones that refresh the fixtures, and `python -m tests.record.bench_preview` measures how fast the link preview appears (in a temporary folder, never in your library). [`TESTY_RECZNE.md`](../TESTY_RECZNE.md) is the checklist of everything that has to be tried by hand: the real network, containers, a real phone.

This project was built with AI coding agents (Claude Code) working from a written specification. The Polish files in the repository are that working record: [`PROMPT.md`](../PROMPT.md) (specification), [`ZADANIA.md`](../ZADANIA.md) (task plan and contracts), [`PROGRESS.md`](../PROGRESS.md) and [`progress/`](../progress) (status reports), [`docs/decyzje.md`](decyzje.md) (decision log), [`TESTY_RECZNE.md`](../TESTY_RECZNE.md) (manual test checklist) and [`CLAUDE.md`](../CLAUDE.md) with `.claude/` (instructions and tools for the agents).
