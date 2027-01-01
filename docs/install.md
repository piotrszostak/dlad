# Installing dlad

[Back to the README](../README.md)

## Requirements

- Linux with systemd (developed on Arch Linux).
- **Native mode:** Python 3.12 or newer, ffmpeg (with ffprobe) and [Deno](https://deno.com/) 2.3.0 or newer (yt-dlp uses it to solve YouTube's JavaScript challenges).
- **Container mode:** Docker or Podman with the `compose` subcommand (`docker-compose` or `podman-compose`); rootless works. The image brings everything else.
- `git`, to clone the repository. In native mode the optional [PO tokens](po-tokens.md) need it too.

Run `dlad` as your normal user, never with `sudo`: the script refuses to work as root.

Keep the cloned folder: the `dlad` command is a link to the script in it, and in native mode the service runs the code from it.

## Native mode

```bash
sudo pacman -S --needed git python ffmpeg deno
git clone https://github.com/piotrszostak/dlad.git
cd dlad
./dlad install native
dlad up
```

`dlad install native`:

1. checks that Python, ffmpeg and Deno are present; if something is missing, it prints a `pacman` command for you to run and stops (it never calls `sudo` itself),
2. asks for the [music folder](#the-music-folder),
3. creates a Python virtual environment in the data folder (`~/.local/share/dlad/venv`) and installs the dependencies from `pyproject.toml` into it,
4. writes a systemd user service, `dlad.service`, that runs the server on `127.0.0.1`,
5. links the script to `~/.local/bin/dlad`; add that folder to your `PATH` if the script tells you to.

`dlad up` starts the service and opens `http://127.0.0.1:8765` (the port from [`config.toml`](configuration.md)) in the browser; `dlad down` stops it. Only in this mode the **Open folder** button opens your file manager.

### Native mode on other distributions

Not tested. You need the same programs. On Debian and Ubuntu the virtual environment also needs `python3-venv`:

```bash
sudo apt install python3 python3-venv ffmpeg git
```

Distribution packages of Deno are often older than 2.3.0; then install it with the [official installer](https://docs.deno.com/runtime/getting_started/installation/). `dlad install` checks only that Deno is present; `dlad doctor` checks its version. Container mode avoids all of this.

## Container mode

```bash
git clone https://github.com/piotrszostak/dlad.git
cd dlad
./dlad install container
dlad up
```

Install the engine yourself first:

- Arch Linux: `sudo pacman -S --needed podman podman-compose` or `sudo pacman -S --needed docker docker-compose`
- Ubuntu (checked on 26.04): `sudo apt install git docker.io docker-compose-v2`

One `packaging/compose.yaml` works with both `docker compose` and `podman compose`. The image is built locally (`python:3.12-slim` with ffmpeg and Deno) and takes a few minutes. The installer also asks for the [music folder](#the-music-folder) and links the script to `~/.local/bin/dlad`.

If both engines are installed, choose one with `DLAD_ENGINE`:

```bash
DLAD_ENGINE=podman ./dlad install container     # or DLAD_ENGINE=docker
```

The choice is stored in `config.toml`, so later commands use the same engine.

- **Docker:** either your user is in the `docker` group, or you use rootless Docker (`dockerd-rootless-setuptool.sh install`). `dlad` detects which one and sets the container user so that files in the library belong to you in both cases. Rootless Docker has not been checked yet.
- **Podman:** rootless only; running `dlad` through `sudo` is not supported. With `docker-compose` as the compose provider, start the socket first: `systemctl --user start podman.socket`.
- **Isolation:** the container runs with a read-only root file system, no extra capabilities and `no-new-privileges`. The port is published on `127.0.0.1` only.
- **Folders:** the container sees only the data folder, the config folder (read-only), the library and the folders added with `dlad folder add`. Each has the same path as on your computer, so paths shown in the interface are real paths. In this mode there is **Copy path** instead of **Open folder**.

You can switch between the modes at any time: the data and the library stay where they are, and `dlad install container` turns the native service off so that it does not hold the port.

## The music folder

`dlad install` asks for the music library folder. If one is already set, Enter keeps it; typing a path sets it right away, and a missing folder is created.

- **Native mode:** you can press Enter and choose the folder in the browser, see [Choosing the library](configuration.md#choosing-the-library-native-mode).
- **Container mode:** the folder is chosen in the terminal. Enter takes `$XDG_MUSIC_DIR/dlad`, or `~/Music/dlad` without that variable.

## Commands

| Command | What it does |
|---|---|
| `dlad install native\|container` | install in the chosen mode |
| `dlad up` / `dlad down` | start (and open the browser) / stop |
| `dlad logs` | application log (native: `journalctl --user -u dlad`, container: engine logs); extra arguments are passed on |
| `dlad update` | update yt-dlp and the other dependencies (native: Python environment, container: rebuild of the image) |
| `dlad doctor` | check versions of yt-dlp, yt-dlp-ejs, ytmusicapi, ffmpeg, Deno and folder permissions |
| `dlad folder add\|remove <path>`, `dlad folder list` | folders the app may write to besides the library; the app restarts after a change |
| `dlad autostart on\|off` | start together with your user session |
| `dlad pot on\|off\|status` | optional [PO token](po-tokens.md) provider (off by default) |
| `dlad uninstall` | remove the app; asks separately whether to delete its data and config |

Every check in `dlad doctor` should say `[OK]`. It is the first thing to run when something does not work.

## Starting with your session

`dlad autostart on` starts the app with your session, `dlad autostart off` turns that off.

- **Native mode, Podman and rootless Docker:** this means "after you log in". To start at boot without logging in, run this once:

  ```bash
  loginctl enable-linger "$USER"
  ```

- **Docker:** the `docker.service` must be enabled; if it is not, the script prints the command.
- **Podman:** the command also enables `podman-restart.service`.
- In container mode an app stopped with `dlad down` does not come back by itself; run `dlad up`.

## Updating

- **yt-dlp** is the usual cause of sudden errors, because YouTube changes often. The app checks PyPI at start and once a day and shows an **Update** button; the next download already uses the new version. yt-dlp and yt-dlp-ejs are always updated as a pair. The button installs only prebuilt packages and runs no install scripts.
- **Everything else:** run `git pull` in the cloned folder, then `dlad update`. In native mode it reinstalls the Python dependencies and restarts the service; in container mode it rebuilds the image without cache and restarts the container.
- Updating never touches your music or your data.

## Uninstalling

`dlad uninstall` removes the app. Your music stays, and the script asks whether to delete the app's data and configuration as well. You can delete the cloned folder yourself afterwards.
