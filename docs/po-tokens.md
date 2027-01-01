# PO tokens (optional)

[Back to the README](../README.md)

Some requests from programs other than a web browser are rejected by YouTube unless they carry a "proof of origin" (PO) token, which a browser obtains on its own. For most music yt-dlp works without one, so this feature is **off by default**. If downloads fail with HTTP 403 or "confirm you're not a bot" and updating yt-dlp and importing cookies [did not help](troubleshooting.md#youtube-refuses-access), you can switch it on.

**Your responsibility.** You use this feature at your own risk: check YouTube's terms of service and the law of your country. dlad is meant for recordings you have the right to download (your own, under free licenses, or within personal-use exceptions).

## What it uses

dlad does not contain this functionality. It can use one external yt-dlp plugin, [bgutil-ytdlp-pot-provider](https://github.com/Brainicism/bgutil-ytdlp-pot-provider) (pinned to version 2.0.2 in `app/pot.py`), which lets yt-dlp get a token from a small local token server.

- Nothing else is loaded: the plugin goes into its own folder (`~/.local/share/dlad/pot/plugin`) and is installed only from the pinned wheel with a checked hash.
- The download workers load plugins from that folder only, and only while the feature is on.
- The token server is reachable only from your computer.

See also yt-dlp's [PO Token Guide](https://github.com/yt-dlp/yt-dlp/wiki/PO-Token-Guide).

## Switching it on

The switch is a command, there is no button in the interface. `dlad pot status` shows what is installed and running at any time; the **Settings** screen shows the same state and the command to copy.

### Native mode

Needs `git` and Deno (`sudo pacman -S --needed git deno`).

1. Run `dlad install native` (once), then `dlad pot on`.
2. The command installs the plugin, downloads the token server from the plugin's git tag with `git`, installs its dependencies with Deno, writes the user service `dlad-pot.service` and enables it. The service starts and stops together with `dlad.service` and listens on `127.0.0.1:4416`.
3. `dlad pot status` should say "PO tokens: on" and show the plugin version and a running server. The plugin takes effect from the next download.

### Docker

1. Run `DLAD_ENGINE=docker dlad install container`, then `dlad up`. The app container must be running.
2. `dlad pot on` installs the plugin into the app container's data folder and starts a second container, `dlad-pot`, from the image `docker.io/brainicism/bgutil-ytdlp-pot-provider:2.0.2-deno` (pulled on first use). No port is published on your computer; the app reaches it as `http://pot:4416` on the compose network. `git` is not needed for this step.
3. `dlad pot status` shows the state.

### Podman

The same steps with `DLAD_ENGINE=podman dlad install container`, and `podman-compose` or `docker-compose` as the compose provider.

Container mode was checked with rootful Docker and rootless Podman; rootless Docker has not been checked yet.

## Switching it off and updating

`dlad pot off` stops the server and disables the feature; the plugin files stay in `~/.local/share/dlad/pot` but are not loaded. `dlad update` keeps the pinned plugin while the feature is on.
