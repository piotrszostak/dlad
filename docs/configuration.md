# Configuring dlad

[Back to the README](../README.md)

Most options (language, theme, default format, name template, order of cover sources, SponsorBlock categories, `cookies.txt`) are in **Settings** in the app, which also shows the versions of the tools. This page covers folders and the configuration file.

## Where things are

| What | Where |
|---|---|
| Data: database, cache, logs, cookies, temporary download folders, updated yt-dlp (`pylib`), native virtual environment (`venv`), PO token files (`pot`) | `${XDG_DATA_HOME:-~/.local/share}/dlad` |
| Configuration | `${XDG_CONFIG_HOME:-~/.config}/dlad/config.toml` |
| Music | the library folder, plus folders added with `dlad folder add` |

## config.toml

The file is written by `dlad install` and `dlad folder`, and the app writes the `library` line when you choose the folder in the browser. You can also edit it by hand. Keys the script does not know are kept.

```toml
mode = "native"                       # "native" or "container"
port = 8765                           # port in the browser address
library = "/home/me/Music/dlad"       # where albums go; native mode: missing = not chosen yet
folders = ["/run/media/me/USB"]       # more folders the app may write to
```

The server reads hand edits only at start: run `dlad down` and `dlad up` afterwards.

## Choosing the library (native mode)

While no folder is chosen (`dlad doctor` says so), a window asks for it when you first open the app. It proposes `$XDG_MUSIC_DIR/dlad`, or `~/Music/dlad`. **Browse** lists your home folder and mounted disks without hidden folders, and any other path can be typed. **Save here** uses the folder at once.

After **Later** the window returns when you click **Download**, and nothing is downloaded until a folder is chosen.

In container mode the folder is chosen in the terminal [during the installation](install.md#the-music-folder).

## Changing the library

- **Native mode:** **Settings** → **Folders** → **Change** opens the same window. It works without a restart, and not while something is downloading or waiting in the queue.
- **Container mode:** run `dlad install container` again and type the new path, then `dlad up`.
- **By hand:** set `library = "…"` (an absolute path to an existing folder) in `config.toml`, then run `dlad down` and `dlad up`.

Changing the folder leaves your files on disk: albums from the old folder disappear from the library and come back when you choose it again.

Albums that already exist in the folder are scanned and shown in the library. The app never changes files it did not download unless you ask for it in the library view.

## Writing outside the library

The app writes music only to the library and to the folders on the list. To save albums somewhere else (a USB stick for the car, a podcast folder):

1. Run `dlad folder add /path/to/folder`.
2. Choose it under **Folder** in the album preview (**Downloads**).

**Container mode and a USB stick:** run `dlad down` before you remove the stick, and `dlad up` after you plug it in again. A running container keeps the disk open and can still write to it after the system says it is safe to remove. In native mode you can unplug it at any time when nothing is downloading.

`dlad folder list` shows the list and `dlad folder remove <path>` takes a folder off it; the files stay on the disk.

## Another port

Set `port = 8766` in `config.toml`, then run `dlad down` and `dlad up`, and open `http://127.0.0.1:8766`. The app checks the `Host` header, so it must be opened under `127.0.0.1` or `localhost` and this port.

## Language

The app opens in Polish when your browser is set to Polish, and in English otherwise. To choose the language yourself, use **Język / Language** in **Settings**.

- The choice also applies to the `dlad` command, which otherwise follows the system locale. While no language is chosen in **Settings**, `DLAD_LANG=en dlad doctor` forces one for a single command.
- The folder for downloaded playlists follows the language too (`Playlists` or `Playlisty`).
- Notes and job logs saved earlier stay in the language they were written in.

## E-mail for MusicBrainz

**Settings** → **Downloads** has an optional **E-mail for MusicBrainz** field. dlad adds the address to its MusicBrainz requests, so that the database's administrators can write to you instead of blocking you when there are too many. Everything works the same without it. An address given to `dlad install` before version 0.1.1 keeps working.
