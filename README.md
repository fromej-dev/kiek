# Local.Cast

Turns a Raspberry Pi 4 into a small smart TV that you control from your Android phone, with no cloud involved.

- **Home screen on the TV** with your apps (Netflix, YouTube, NPO Start …) and recently played items.
- **Cast from your phone.** Share a YouTube or other video link, or a video, song or photo from your phone, and it plays on the TV.
- **Netflix & co.** run full screen in Google Chrome on the TV. Your phone is the touchpad and keyboard.
- **Android app.** Finds the TV by itself, adds "Play on TV" and "Add to TV queue" to the Share menu, and turns your phone's volume buttons into TV volume buttons.
- **Claude can control it** through MCP: "put on some lo-fi", "pause", "open Netflix and search for Dark".
- **Over-the-air updates** from your own GitHub repository, with automatic rollback if an update breaks something.

## How it fits together

```
Phone (app or browser) ─┐                 ┌─ TV home screen + Netflix (Chrome, full screen)
Claude (MCP)          ──┼─► Pi: Local.Cast ┤
Share menu            ──┘   port 8080      └─ Video player (mpv) on top while something plays
```

The home screen is always running on the TV. When you cast a video, the player appears on top of it and disappears when the video ends or you press Home.

## What you need

- A Raspberry Pi 4 (2 GB or more) with **Raspberry Pi OS Lite (64-bit)**. Flash it with Raspberry Pi Imager and set Wi-Fi, a username and SSH in the Imager settings.
- The TV on the HDMI port **next to the USB-C power port** (HDMI 0).
- Ethernet if possible. Wi-Fi works too.

## Install

```bash
git clone https://github.com/<you>/localcast.git   # or unzip Local.Cast.zip
cd localcast
sudo ./install.sh
sudo reboot
```

Variations:

- TV on the other HDMI port: `sudo HDMI_PORT=1 ./install.sh`
- Player only, without home screen or Netflix: `sudo SKIP_TV_BROWSER=1 ./install.sh`

After the reboot the TV shows the home screen, with the remote's address and a QR code in the bottom-right corner.

## The Android app

The app is built by GitHub from the `android/` folder (see **Updates** below). Each new version appears on your repository's **app-latest** release page as `LocalCast.apk`. The remote page also links to it under **Settings & updates**.

1. Open the release page on your phone and tap **LocalCast.apk**. Allow installing from your browser when Android asks.
2. Open **Local.Cast**. It finds the TV on your Wi-Fi by itself. If it doesn't, type the address shown on the TV.

What you get:

- **Remote:** D-pad (arrows, OK, Back, Home), app buttons, now playing, queue, and the touchpad when a website is open.
- **Share menu:** **Play on TV** and **Add to TV queue** work from YouTube, Netflix, the browser, the gallery and file apps. Netflix links open in the TV's Netflix.
- **Volume buttons:** while the app is open, the phone's volume buttons change the TV's volume.
- **Menu → Change TV** if you ever get a second one.

No app? Opening the address in Chrome and choosing **⋮ → Add to Home screen** gives you the same remote, but without the Share menu or volume buttons.

## The TV home screen

- **Apps** come from `/opt/localcast/static/apps.json`. To change them for good, copy that file to `~/.localcast/apps.json` on the Pi and edit the copy. Updates don't touch your copy. Each app needs a `name`, a `url` and optionally a `color`.
- **Recent** shows the last 30 things you played. Select one to play it again.
- Use the arrows and OK on the remote. Home always comes back here and stops what's playing. Back leaves the player or goes back a page.

## Netflix

Netflix can't be "cast" like a YouTube video because of its copy protection (DRM). So the Pi runs Netflix's own website in **Google Chrome**, the same way a smart TV runs an app.

- **Sign in once** with the remote's touchpad and **Type on the TV…** box, or with a USB keyboard plugged into the Pi. Chrome keeps you signed in. Local.Cast never stores your password.
- **Touchpad:** drag to move, tap to click, drag with two fingers to scroll, tap with two fingers to right-click. The buttons send Netflix's own keys: play/pause, 10 s back/forward, volume and full screen.
- **Quality:** on Linux, Netflix plays at **up to 1080p**, never in 4K or HDR. The Pi 4 decodes it in software, so expect 720p–1080p. A Pi 5 is smoother.
- Netflix doesn't guarantee its website works on a Raspberry Pi, so an update on their side could break this.

Links from Prime Video, Disney+, Max, Videoland, NPO Start and Spotify also open in the TV browser. Disney+ doesn't support Linux, so it may refuse to play.

## Claude (MCP)

The Pi serves an MCP endpoint at `http://<pi-address>:8080/mcp`. It works with Claude on a computer **on the same network as the Pi**.

**Claude Code:**

```bash
claude mcp add --transport http localcast http://192.168.1.50:8080/mcp
```

**Claude Desktop:** copy `mcp/localcast_mcp_bridge.py` to your computer. Then add this to Claude Desktop's config file (Settings → Developer → Edit Config) and restart Claude Desktop:

```json
{
  "mcpServers": {
    "localcast": {
      "command": "python3",
      "args": ["/path/to/localcast_mcp_bridge.py", "http://192.168.1.50:8080/mcp"]
    }
  }
}
```

On Windows, use `"command": "python"` and a Windows path. If you set a password (see below), add it as a third item in `args`.

**What Claude can do:** see what's on the TV and playing; cast links; play the top YouTube result for a search; pause, play, skip, seek, set the volume and manage the queue; open apps and websites (for example a Netflix search page); press remote keys and type text on the TV; go home; replay recent items; and check for and install updates.

The Claude mobile app and claude.ai can't reach your home network, so this only works from Claude Desktop or Claude Code.

## Updates (over the air)

Local.Cast updates itself from a git repository. You (or Claude) change the code, push it, and the Pi picks it up.

**Set up once:** put this folder in a GitHub repository. A public repo is easiest. Then install from a clone of it, or point an existing install at it:

```bash
sudo LOCALCAST_REPO=https://github.com/<you>/localcast.git ./install.sh
```

**Then:**

- **Automatically:** the Pi checks every night around 04:17.
- **Right away:** tap **Settings & updates → Check for updates** on the remote, or ask Claude to update Local.Cast.
- **Safety net:** after an update the Pi checks that Local.Cast starts. If it doesn't, the Pi goes back to the previous version by itself and saves the error in `/var/lib/localcast/failed-update.log`.
- If `install.sh` changed, the update runs it again, so new system packages are installed too.
- Changes in `android/` make GitHub build a new APK. Install it over the old one from the app-latest release; your settings stay.

Private repository? The Pi needs read access. Use a read-only token in the URL (`https://<token>@github.com/<you>/localcast.git`), and note that the APK link then only works when you're signed in to GitHub.

To turn off the nightly check, set `LOCALCAST_AUTO_UPDATE=0` in `/etc/default/localcast`, then run `sudo ./install.sh` again.

## Settings

All settings live in `/etc/default/localcast`. After changing one, run `sudo systemctl restart localcast`.

| Setting | Default | What it does |
|---|---|---|
| `LOCALCAST_PORT` | 8080 | Port for the remote, the app and MCP |
| `LOCALCAST_MAX_HEIGHT` | 1080 | Highest video quality to fetch; 4K stutters on a Pi 4 |
| `LOCALCAST_TOKEN` | (empty) | Optional password for the remote, the app and MCP |
| `LOCALCAST_TV_UI` | 1 | 0 = player only, no home screen |
| `LOCALCAST_AUTO_UPDATE` | 1 | Nightly update check (re-run `install.sh` after changing) |
| `LOCALCAST_REPO` | (empty) | Where updates come from |

**Password:** anyone on your Wi-Fi can use Local.Cast. To lock it, set `LOCALCAST_TOKEN=some-secret`. Then:

- In the browser, open the remote once as `http://<pi>:8080/?token=some-secret`.
- In the app, enter the password under **Change TV**.
- For MCP, add `--header "Authorization: Bearer some-secret"` in Claude Code, or pass the password as the bridge's third argument.

## Troubleshooting

- **Logs:** `journalctl -u localcast -f` (updates: `journalctl -u localcast-update`)
- **Black screen or no home screen:** check `systemctl status seatd localcast`. Try a reboot.
- **No sound:** you're probably on the other HDMI port. Run `sudo HDMI_PORT=1 ./install.sh`.
- **Touchpad or arrows do nothing:** run `ls -l /dev/uinput`. It should belong to group `input`. Reboot once after installing.
- **YouTube stopped working:** run `sudo systemctl restart localcast`. That also updates yt-dlp.
- **The app can't find the TV:** make sure the phone is on the same Wi-Fi, not mobile data or a guest network, and type the address shown on the TV.

## Files

```
install.sh              installer (safe to re-run)
update.sh               over-the-air updater (runs as root, with rollback)
localcast/              the Pi app → /opt/localcast
  server.py             web server: remote, TV page, API, MCP
  core.py               TV screen, player, history, actions
  mcp_tools.py          the tools Claude gets
  tvinput.py            virtual mouse/keyboard for the touchpad and arrows
  static/               remote page, TV home screen, apps.json
mcp/localcast_mcp_bridge.py   Claude Desktop ↔ Pi bridge
android/                Android app source (Java, no extra libraries)
.github/workflows/android.yml builds the APK on GitHub
```

## API

| Call | What it does |
|---|---|
| `GET /api/status` | Screen (`home`, `player`, `web`), what's playing, volume, queue |
| `POST /api/cast` | `{"url" or "text", "mode": "now" \| "next" \| "queue"}` |
| `POST /api/upload` | the raw file as the body; headers `X-Filename`, `X-Mode` |
| `POST /api/control` | `{"action": "toggle" \| "pause" \| "play" \| "stop" \| "next" \| "prev" \| "seek" \| "seekto" \| "volume" \| "volrel" \| "mute" \| "subs" \| "audio" \| "playindex" \| "remove" \| "clear", "value"}` |
| `POST /api/key` | `{"key": "up" \| "down" \| "left" \| "right" \| "enter" \| "back" \| "home" \| "volup" \| "voldown" …}` |
| `POST /api/app` | `{"name": "Netflix"}` |
| `POST /api/browser` | `{"url"}` opens a website; `{"action": "close"}` goes home |
| `POST /api/home` | stop and show the home screen |
| `GET /api/history`, `POST /api/history/play` | recent items; `{"index"}` replays one |
| `POST /api/input` | touchpad and keyboard: `{"type": "move" \| "click" \| "scroll" \| "key" \| "text", …}` |
| `GET /api/update`, `POST /api/update` | update status; start an update check |
| `POST /mcp` | MCP (Streamable HTTP) |
