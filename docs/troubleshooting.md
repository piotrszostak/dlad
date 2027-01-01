# Troubleshooting

[Back to the README](../README.md)

Start with `dlad doctor` (every check should say `[OK]`), then `dlad logs`. Each download job also has its own log: `~/.local/share/dlad/logs/<job id>.log`.

## YouTube refuses access

For **"YouTube refused access (error 403)"** or "confirm you're not a bot", in this order:

1. Update yt-dlp: the **Update** button in the app, or `dlad update`.
2. Import `cookies.txt` of a logged-in browser in **Settings**. It uses your YouTube account, which may get blocked if overused.
3. As a last resort, see [PO tokens](po-tokens.md).

After a 429 or a bot check the queue pauses for 10 minutes on purpose (**Resume now** resumes it); repeating the request would only make the block worse.

## Other problems

| Problem | What to do |
|---|---|
| The browser says **"Invalid Host header"** | Open the app as `http://127.0.0.1:<port>/`, not under a host name or another port than the one in `config.toml`. |
| The port is taken | Change `port` in `config.toml`, see [Another port](configuration.md#another-port). |
| "The JavaScript runtime (Deno) needed by yt-dlp is missing", or `dlad doctor` shows Deno below 2.3.0 | Install or update Deno (`sudo pacman -S --needed deno`); in container mode run `dlad update`. |
| "ffmpeg is missing" | `sudo pacman -S --needed ffmpeg` (container mode: `dlad update`). |
| "No access to the folder" | The target is not on the list: `dlad folder add <path>`. |
| Docker says it cannot connect, or `dlad` says "Docker is not responding" | The service is not running, or your user is not in the `docker` group (or rootless Docker is not started: `systemctl --user start docker.service`). |
| "Podman with root privileges is not supported" | Run `dlad` as your normal user, without `sudo`. |
| `dlad install container` says the `compose` command is missing | Install `docker-compose` or `podman-compose` (Ubuntu: `docker-compose-v2`). |
| The container starts without a folder you added (a USB stick) | `dlad` skips folders that are not present and warns. Plug the stick in and run `dlad up`, or remove the folder with `dlad folder remove <path>`. |
| The container does not start after logging in, and the music folder or an added folder is on a USB stick | The disk was not plugged in when the container started. Plug it in and run `dlad up`. |
| Container mode: a USB stick plugged in while dlad is running is empty or missing in the app | A running container does not see a disk plugged in later. Run `dlad down`, then `dlad up`. |
| The container does not start after logging in | `dlad autostart on` was not set, or you stopped it with `dlad down`. Docker: the `docker.service` must be enabled (the script prints the command). Podman: `podman-restart.service` is enabled by `dlad autostart on`. |
| The preview waits long for MusicBrainz | MusicBrainz limits requests and is sometimes slow; the app shows "MusicBrainz is responding slowly" and keeps the rest usable. The download button is active from the start. |
| Old file names with `...` or a missing title | Use **Refresh metadata** on the album's page in the library; it proposes renaming the files. |
