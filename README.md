<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/kiek-logo-white.svg">
    <img src="assets/logo/kiek-logo.svg" alt="Kiek" width="360">
  </picture>
</p>

# Kiek

*kiek* (Dutch, informal): to have a look.

Turns a Raspberry Pi 4 into a small smart TV that you control from your Android phone, with no cloud involved.

- **Home screen on the TV** with your apps (Netflix, YouTube, NPO Start …) and recently played items.
- **Cast from your phone.** Share a YouTube or other video link, or a video, song or photo from your phone, and it plays on the TV.
- **Netflix & co.** run full screen in Google Chrome on the TV. Your phone is the touchpad and keyboard.
- **Android app.** Finds the TV by itself, adds "Play on TV" and "Add to TV queue" to the Share menu, and turns your phone's volume buttons into TV volume buttons.
- **Home Assistant:** the TV shows up by itself as a media player and a remote, for automations and dashboards.
- **Claude can control it** through MCP: "put on some lo-fi", "pause", "open Netflix and search for Dark".
- **Over-the-air updates** from your own GitHub repository, with automatic rollback if an update breaks something.

## How it fits together

```
Phone (app or browser) ─┐                 ┌─ TV home screen + Netflix (Chrome, full screen)
Claude (MCP)          ──┼─► Pi: Kiek ┤
Share menu            ──┘   port 8080      └─ Video player (mpv) on top while something plays
```

The home screen is always running on the TV. When you cast a video, the player appears on top of it and disappears when the video ends or you press Home.

## What you need

- A Raspberry Pi 4 (2 GB or more) with **Raspberry Pi OS Lite (64-bit)**. Flash it with Raspberry Pi Imager and set Wi-Fi, a username and SSH in the Imager settings.
- The TV on the HDMI port **next to the USB-C power port** (HDMI 0).
- Ethernet if possible. Wi-Fi works too.

## Install

```bash
git clone https://github.com/fromej-dev/kiek.git
cd kiek
sudo ./install.sh
sudo reboot
```

Variations:

- TV on the other HDMI port: `sudo HDMI_PORT=1 ./install.sh`
- Player only, without home screen or Netflix: `sudo SKIP_TV_BROWSER=1 ./install.sh`

After the reboot the TV shows the home screen, with the remote's address and a QR code in the bottom-right corner.

## The Android app

The app is built by GitHub from the `android/` folder. The newest version is always at **https://github.com/fromej-dev/kiek/releases/download/app-latest/Kiek.apk**. The remote page also links to it under **Settings & updates**.

1. Open the release page on your phone and tap **Kiek.apk**. Allow installing from your browser when Android asks.
2. Open **Kiek**. It finds the TV on your Wi-Fi by itself. If it doesn't, type the address shown on the TV.

What you get:

- **Remote tab:** a round touch ring (tap, swipe, or hold to keep moving), OK, Back, Home, play/pause and volume. While something plays, you see its artwork, a seek bar and full controls. On Netflix and other websites the remote becomes a touchpad with Netflix's keys and a **Type** sheet.
- **Cast tab:** paste a link with one tap, search YouTube, send a photo, video or song from the phone, and manage what's up next.
- **Library tab:** your TV's apps and everything you played recently, with thumbnails. Tap to play again. **Add app** puts any website on the TV's home screen (see [Add your own apps](#add-your-own-apps-pwas)).
- **Share menu:** **Play on TV** and **Add to TV queue** work from YouTube, Netflix, the browser, the gallery and file apps. A small card shows the progress and confirms when it's playing. **Add to TV home screen** turns the shared website into an app on the TV.
- **Volume buttons:** while the app is open, the phone's volume buttons change the TV's volume.
- **Haptics:** every button gives a small tap you can feel.
- **Settings (gear icon):** the TV's address and version, update checks, a link to the newest app, and **Change TV**.

No app? Opening the address in Chrome and choosing **⋮ → Add to Home screen** gives you the same remote, but without the Share menu or volume buttons.

## Home Assistant

Kiek has a Home Assistant integration in `custom_components/kiek`.

**Install (with HACS):** go to HACS → ⋮ → **Custom repositories**. Add `https://github.com/fromej-dev/kiek` as type **Integration**, then install **Kiek** and restart Home Assistant. Home Assistant then finds the TV by itself: **Settings → Devices & services → "Kiek found" → Add**.

Without HACS, copy `custom_components/kiek` into Home Assistant's `config/custom_components/` folder and restart.

**What you get:**

| Entity / action | What it does |
|---|---|
| `media_player.kiek_…` | Play/pause, skip, seek, volume, mute, queue, artwork for YouTube. **Source** = the home screen or an app (Netflix, NPO Start …) |
| Media browser | Apps, recently played, and your Home Assistant media (local media, cameras, text-to-speech) |
| `remote.kiek_…_remote` | `remote.send_command` with `up`, `down`, `left`, `right`, `ok`, `back`, `home`, `play_pause`, `volume_up`, `volume_down` |
| Buttons | **Home screen**, **Check for updates** |
| `kiek.youtube_search` | Plays the top YouTube result for a search |
| `kiek.open_app` / `kiek.open_url` | Opens an app or any web page on the TV |
| `kiek.type_text` | Types into the TV browser (e.g. a Netflix search box) |
| `kiek.go_home` | Stops and shows the home screen |

**Ideas for automations:**

```yaml
# "Movie night": dim the lights and open Netflix
- action: light.turn_on
  target: { area_id: living_room }
  data: { brightness_pct: 20 }
- action: media_player.select_source
  target: { entity_id: media_player.kiek_tv }
  data: { source: Netflix }

# Show the doorbell camera on the TV when someone rings
- action: media_player.play_media
  target: { entity_id: media_player.kiek_tv }
  data:
    media_content_type: video
    media_content_id: media-source://camera/camera.doorbell

# Morning news on the TV
- action: kiek.youtube_search
  target: { entity_id: media_player.kiek_tv }
  data: { query: "NOS journaal" }
```

**A remote on your dashboard:**

```yaml
type: vertical-stack
cards:
  - type: media-control
    entity: media_player.kiek_tv
  - type: grid
    columns: 3
    square: false
    cards:
      - { type: button, icon: mdi:arrow-left, name: Back, tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: back } } }
      - { type: button, icon: mdi:chevron-up, name: " ", tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: up } } }
      - { type: button, icon: mdi:home, name: Home, tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: home } } }
      - { type: button, icon: mdi:chevron-left, name: " ", tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: left } } }
      - { type: button, icon: mdi:circle-medium, name: OK, tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: ok } } }
      - { type: button, icon: mdi:chevron-right, name: " ", tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: right } } }
      - { type: button, icon: mdi:volume-minus, name: " ", tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: volume_down } } }
      - { type: button, icon: mdi:chevron-down, name: " ", tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: down } } }
      - { type: button, icon: mdi:volume-plus, name: " ", tap_action: { action: perform-action, perform_action: remote.send_command, target: { entity_id: remote.kiek_tv_remote }, data: { command: volume_up } } }
```

Replace `kiek_tv` with your entity names, which you can find on the device page.

Text-to-speech and camera streams are played by the Pi from Home Assistant's own address. They replace whatever is playing, and Home Assistant's internal URL must be reachable from the Pi.

## The TV home screen

- **Apps** come from `/opt/kiek/static/apps.json`. To change them for good, copy that file to `~/.kiek/apps.json` on the Pi and edit the copy. Updates don't touch your copy. Each app needs a `name`, a `url` and optionally a `color`.
- **Apps you add** yourself (below) appear after the built-in ones, with their own icon and colour.
- **Recent** shows the last 30 things you played. Select one to play it again.
- Use the arrows and OK on the remote. Home always comes back here and stops what's playing. Back leaves the player or goes back a page.

### Add your own apps (PWAs)

Any website can go on the home screen, like "Add to home screen" on a phone:

- **Remote page:** Library → **Add app**, then type or paste the address, or tap the **Add** button with the site's name to add the website that's open on the TV right now.
- **Android:** share a link and pick **Add to TV home screen**.
- **Claude:** "add squoosh.app to the TV".

If the site is a web app (PWA, it has a web app manifest), Kiek uses the app's own name, start page, icon and colours. Other sites become a bookmark with the page title and the site's best icon. Added apps open full screen in the TV browser, and links to their site open there too (except YouTube, Vimeo and Twitch, which keep playing in the player). To remove one, long-press it in the Library tab, or tap **Edit**, then the ×. Built-in apps stay.

Added apps are kept in `~/.kiek/installed-apps.json` and their icons in `~/.kiek/app-icons/`, so updates don't touch them. Home Assistant picks them up as sources within five minutes.

## Netflix

Netflix can't be "cast" like a YouTube video because of its copy protection (DRM). So the Pi runs Netflix's own website in **Google Chrome**, the same way a smart TV runs an app.

- **Sign in once** with the remote's touchpad and **Type on the TV…** box, or with a USB keyboard plugged into the Pi. Chrome keeps you signed in. Kiek never stores your password.
- **Touchpad:** drag to move, tap to click, drag with two fingers to scroll, tap with two fingers to right-click. The buttons send Netflix's own keys: play/pause, 10 s back/forward, volume and full screen.
- **Quality:** on Linux, Netflix plays at **up to 1080p**, never in 4K or HDR. The Pi 4 decodes it in software, so expect 720p–1080p. A Pi 5 is smoother.
- Netflix doesn't guarantee its website works on a Raspberry Pi, so an update on their side could break this.

Links from Prime Video, Disney+, Max, Videoland, NPO Start and Spotify also open in the TV browser. Disney+ doesn't support Linux, so it may refuse to play.

## Claude (MCP)

The Pi serves an MCP endpoint at `http://<pi-address>:8080/mcp`. It works with Claude on a computer **on the same network as the Pi**.

**Claude Code:**

```bash
claude mcp add --transport http kiek http://192.168.1.50:8080/mcp
```

**Claude Desktop:** copy `mcp/kiek_mcp_bridge.py` to your computer. Then add this to Claude Desktop's config file (Settings → Developer → Edit Config) and restart Claude Desktop:

```json
{
  "mcpServers": {
    "kiek": {
      "command": "python3",
      "args": ["/path/to/kiek_mcp_bridge.py", "http://192.168.1.50:8080/mcp"]
    }
  }
}
```

On Windows, use `"command": "python"` and a Windows path. If you set a password (see below), add it as a third item in `args`.

**What Claude can do:** see what's on the TV and playing; cast links; play the top YouTube result for a search; pause, play, skip, seek, set the volume and manage the queue; open apps and websites (for example a Netflix search page); add websites to the home screen as apps and remove them; press remote keys and type text on the TV; go home; replay recent items; and check for and install updates.

The Claude mobile app and claude.ai can't reach your home network, so this only works from Claude Desktop or Claude Code.

## Updates (over the air)

Kiek updates itself from a git repository. You (or Claude) change the code, push it, and the Pi picks it up.

Updates come from **https://github.com/fromej-dev/kiek** by default. To use a fork instead, run `sudo KIEK_REPO=<url> ./install.sh`.

**Then:**

- **Automatically:** the Pi checks every night around 04:17.
- **Right away:** tap **Settings & updates → Check for updates** on the remote, or ask Claude to update Kiek.
- **Safety net:** after an update the Pi checks that Kiek starts. If it doesn't, the Pi goes back to the previous version by itself and saves the error in `/var/lib/kiek/failed-update.log`.
- If `install.sh` changed, the update runs it again, so new system packages are installed too.
- Changes in `android/` make GitHub build a new APK. Install it over the old one from the app-latest pre-release; your settings stay.
- **Home Assistant versions:** bump `version` in `custom_components/kiek/manifest.json` and push. GitHub then publishes a release `v<version>`, and HACS offers it as an update.

If you make the repository private, the Pi needs a read-only token in the URL (`https://<token>@github.com/fromej-dev/kiek.git`), and the APK link only works when you're signed in to GitHub.

To turn off the nightly check, set `KIEK_AUTO_UPDATE=0` in `/etc/default/kiek`, then run `sudo ./install.sh` again.

## Settings

All settings live in `/etc/default/kiek`. After changing one, run `sudo systemctl restart kiek`.

| Setting | Default | What it does |
|---|---|---|
| `KIEK_PORT` | 8080 | Port for the remote, the app and MCP |
| `KIEK_MAX_HEIGHT` | 1080 | Highest video quality to fetch; 4K stutters on a Pi 4 |
| `KIEK_TOKEN` | (empty) | Optional password for the remote, the app and MCP |
| `KIEK_TV_UI` | 1 | 0 = player only, no home screen |
| `KIEK_AUTO_UPDATE` | 1 | Nightly update check (re-run `install.sh` after changing) |
| `KIEK_REPO` | (empty) | Where updates come from |

**Password:** anyone on your Wi-Fi can use Kiek. To lock it, set `KIEK_TOKEN=some-secret`. Then:

- In the browser, open the remote once as `http://<pi>:8080/?token=some-secret`.
- In the app, enter the password under **Change TV**.
- For MCP, add `--header "Authorization: Bearer some-secret"` in Claude Code, or pass the password as the bridge's third argument.

## Troubleshooting

- **Logs:** `journalctl -u kiek -f` (updates: `journalctl -u kiek-update`)
- **Black screen or no home screen:** check `systemctl status seatd kiek`. Try a reboot.
- **No sound:** you're probably on the other HDMI port. Run `sudo HDMI_PORT=1 ./install.sh`.
- **Touchpad or arrows do nothing:** run `ls -l /dev/uinput`. It should belong to group `input`. Reboot once after installing.
- **YouTube stopped working:** run `sudo systemctl restart kiek`. That also updates yt-dlp.
- **The app can't find the TV:** make sure the phone is on the same Wi-Fi, not mobile data or a guest network, and type the address shown on the TV.

## Files

```
install.sh              installer (safe to re-run)
update.sh               over-the-air updater (runs as root, with rollback)
kiek/              the Pi app → /opt/kiek
  server.py             web server: remote, TV page, API, MCP
  core.py               TV screen, player, history, actions
  apps.py               the home screen's apps; adding websites/PWAs as apps
  mcp_tools.py          the tools Claude gets
  tvinput.py            virtual mouse/keyboard for the touchpad and arrows
  static/               remote page, TV home screen, apps.json
mcp/kiek_mcp_bridge.py   Claude Desktop ↔ Pi bridge
custom_components/kiek/  Home Assistant integration (HACS-ready, hacs.json; brand/ holds its icon and logo)
android/                Android app source (Java, no extra libraries)
.github/workflows/android.yml builds the APK on GitHub
assets/logo/            logo, TV mark and app icon (SVG and PNG)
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
| `GET /apps.json` | built-in apps plus added ones (`"installed": true`, `"kind": "pwa" \| "bookmark"`, `"icon"`) |
| `POST /api/apps/install` | `{"url"}` or `{"current": true}` (the site on the TV): adds it as an app; answers `{"kind": "pwa" \| "bookmark", "app"}` |
| `POST /api/apps/remove`, `DELETE /api/apps/<id>` | `{"id"}` or `{"name"}`: removes an app you added |
| `GET /app-icons/<file>` | icons of added apps (no password needed) |
| `POST /api/browser` | `{"url"}` opens a website; `{"action": "close"}` goes home |
| `POST /api/home` | stop and show the home screen |
| `GET /api/history`, `POST /api/history/play` | recent items; `{"index"}` replays one |
| `POST /api/youtube` | `{"query", "mode"}`: plays the top YouTube result |
| `GET /api/info` | name, version and device id (no password needed) |
| `POST /api/input` | touchpad and keyboard: `{"type": "move" \| "click" \| "scroll" \| "key" \| "text", …}` |
| `GET /api/update`, `POST /api/update` | update status; start an update check |
| `POST /mcp` | MCP (Streamable HTTP) |
