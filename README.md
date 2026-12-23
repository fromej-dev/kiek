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
- **Spotify Connect.** The TV shows up as a speaker in the Spotify app on every phone and computer at home.
- **Bluetooth speaker as backup.** Pair a Bluetooth speaker once; the sound moves to it whenever you switch it on, and back to the TV when you switch it off.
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

- A Raspberry Pi 4 (2 GB or more) with **Raspberry Pi OS Lite (64-bit)**. Flash it with Raspberry Pi Imager and set Wi-Fi, a username and SSH in the Imager settings. The full Raspberry Pi OS (with desktop) works too: the installer switches its desktop off, but Lite boots a little faster.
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
- No password (anyone on your Wi-Fi can use the TV): `sudo KIEK_TOKEN=off ./install.sh`
- TV cuts off the edges: `sudo KIEK_OVERSCAN=40 ./install.sh` (see Troubleshooting)
- No Bluetooth speaker support, sound only through HDMI: `sudo KIEK_AUDIO=0 ./install.sh`
- Leave the boot alone (no Kiek logo, no boot tuning): `sudo KIEK_BOOT=0 ./install.sh`
- Another name in Spotify's device list: `sudo KIEK_SPOTIFY_NAME="Living room" ./install.sh`. No Spotify Connect: `sudo KIEK_SPOTIFY=0 ./install.sh`

From power-on, the TV shows the Kiek logo (no text, no raspberries) until the home screen fades in. After the reboot the TV shows the home screen, with the remote's address, its password and a QR code in the bottom-right corner. Scan the QR code with your phone's camera: it opens the remote with the password filled in, so one scan pairs the phone.

## The Android app

The app is built by GitHub from the `android/` folder. The newest version is always at **https://github.com/fromej-dev/kiek/releases/download/app-latest/Kiek.apk**. The remote page also links to it under **Settings & updates**.

1. Open the release page on your phone and tap **Kiek.apk**. Allow installing from your browser when Android asks.
2. Open **Kiek**. It finds the TV on your Wi-Fi by itself and asks for the password shown on the TV. If it can't find the TV, type the address and password shown on the TV (or paste the link from the QR code).

Already opened the remote in your phone's browser by scanning the QR code? Tap **Settings → Open app** there to hand the address and password to the app.

What you get:

- **Remote tab:** a round touch ring (tap, swipe, or hold to keep moving), OK, Back, Home, play/pause and volume. While something plays, you see its artwork, a seek bar and full controls, plus **Subtitles** and **Audio** choosers when the video has tracks to pick from. On Netflix and other websites the remote becomes a touchpad with Netflix's keys and a **Type** sheet. Above the touchpad it shows what plays there (title, episode or artist, artwork and progress, on Netflix, YouTube, Spotify and most other sites) with a play/pause button.
- **Cast tab:** paste a link with one tap, search YouTube and pick from the results (tap to play, or add it next or to the queue), send a photo, video or song from the phone, and manage what's up next.
- **Library tab:** your TV's apps and everything you played recently, with thumbnails. Tap to play again. Videos you stopped halfway show a progress bar and **Resume from 12:34**; **From start** plays them from the beginning. **Add app** puts any website on the TV's home screen (see [Add your own apps](#add-your-own-apps-pwas)).
- **Share menu:** **Play on TV** and **Add to TV queue** work from YouTube, Netflix, the browser, the gallery and file apps. A small card shows the progress and confirms when it's playing. **Add to TV home screen** turns the shared website into an app on the TV.
- **Volume buttons:** while the app is open, the phone's volume buttons change the TV's volume.
- **TV on/off from your home screen:** add the **TV power** widget, or long-press the Kiek icon and drag **TV on/off** onto the home screen. One tap turns the TV off, or back on.
- **Haptics:** every button gives a small tap you can feel.
- **Settings (gear icon):** the TV's address and version, where the sound plays (TV or Bluetooth speaker), a sleep timer, update checks, a link to the newest app, and **Change TV**.

No app? Opening the address in Chrome and choosing **⋮ → Add to Home screen** gives you the same remote, but without the Share menu or volume buttons.

## Home Assistant

Kiek has a Home Assistant integration in `custom_components/kiek`.

**Install (with HACS):** go to HACS → ⋮ → **Custom repositories**. Add `https://github.com/fromej-dev/kiek` as type **Integration**, then install **Kiek** and restart Home Assistant. Home Assistant then finds the TV by itself: **Settings → Devices & services → "Kiek found" → Add**.

Without HACS, copy `custom_components/kiek` into Home Assistant's `config/custom_components/` folder and restart.

**What you get:**

| Entity / action | What it does |
|---|---|
| `media_player.kiek_…` | Play/pause, skip, seek, volume, mute, queue, artwork for YouTube. **Source** = the home screen or an app (Netflix, NPO Start …). **Turn off** stops playback and blacks out the screen (and puts the TV in standby if HDMI-CEC works); **turn on** or casting anything brings it back (see [Turning the TV off](#turning-the-tv-off)). **Sound mode** = the audio track, when a video has more than one |
| Media browser | Apps, recently played, **Search YouTube** (Home Assistant 2025.2 or newer), and your Home Assistant media (local media, cameras, text-to-speech) |
| `remote.kiek_…_remote` | `remote.send_command` with `up`, `down`, `left`, `right`, `ok`, `back`, `home`, `play_pause`, `volume_up`, `volume_down` |
| Buttons | **Home screen**, **Check for updates** |
| `update.kiek_…_software` | Shows when a new Kiek version is on GitHub (checked every 12 hours) and installs it |
| `kiek.youtube_search` | Plays the top YouTube result for a search |
| `kiek.open_app` / `kiek.open_url` | Opens an app or any web page on the TV |
| `kiek.type_text` | Types into the TV browser (e.g. a Netflix search box) |
| `kiek.go_home` | Stops and shows the home screen |
| `kiek.sleep_timer` | Stops playing after `minutes` (fades out the last 30 s); `0` turns it off |
| Diagnostics | **Download diagnostics** on the device page (the password is left out) |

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
- **Rearrange and hide:** in the remote's Library tab, long-press an app (or tap **Edit**), then drag apps to a new place or tap the × to take one off. A built-in app you take off is only hidden: it stays under **Hidden** while you edit, and tapping it puts it back. Every phone, the TV and Home Assistant see the change straight away. Claude can do it too ("move YouTube to the front", "hide Videoland"). The layout is kept in `~/.kiek/home-layout.json`; new apps, and new built-in apps after an update, go at the end.
- **Recent** shows the last 30 things you played. Select one to play it again. Videos longer than 3 minutes continue where you stopped them (a bar on the tile shows how far you got); casting the same link again resumes too.
- Use the arrows and OK on the remote. Home always comes back here and stops what's playing. Back leaves the player or goes back a page.

### Add your own apps (PWAs)

Any website can go on the home screen, like "Add to home screen" on a phone:

- **Remote page:** Library → **Add app**, then type or paste the address, or tap the **Add** button with the site's name to add the website that's open on the TV right now.
- **Android:** share a link and pick **Add to TV home screen**.
- **Claude:** "add squoosh.app to the TV".

If the site is a web app (PWA, it has a web app manifest), Kiek uses the app's own name, start page, icon and colours. Other sites become a bookmark with the page title and the site's best icon. Added apps open full screen in the TV browser, and links to their site open there too (except YouTube, Vimeo and Twitch, which keep playing in the player). To remove one, long-press it in the Library tab, or tap **Edit**, then the ×.

Added apps are kept in `~/.kiek/installed-apps.json` and their icons in `~/.kiek/app-icons/`, so updates don't touch them. Home Assistant picks them up as sources straight away.

## Netflix

Netflix can't be "cast" like a YouTube video because of its copy protection (DRM). So the Pi runs Netflix's own website in **Google Chrome**, the same way a smart TV runs an app.

- **Sign in once** with the remote's touchpad and **Type on the TV…** box, or with a USB keyboard plugged into the Pi. Chrome keeps you signed in. Kiek never stores your password.
- **Touchpad:** drag to move, tap to click, drag with two fingers to scroll, tap with two fingers to right-click. The buttons send Netflix's own keys: play/pause, 10 s back/forward, volume and full screen.
- **Quality:** on Linux, Netflix plays at **up to 1080p**, never in 4K or HDR. The Pi 4 decodes it in software, so expect 720p–1080p. A Pi 5 is smoother.
- Netflix doesn't guarantee its website works on a Raspberry Pi, so an update on their side could break this.

Links from Prime Video, Disney+, Max, Videoland, NPO Start and Spotify also open in the TV browser. Disney+ doesn't support Linux, so it may refuse to play.

## Spotify

The TV is a **Spotify Connect** speaker, like a smart speaker. In the Spotify app, tap the speaker icon (**Connect to a device**) and pick **Kiek**. The music plays through the TV, and the TV's home screen, the remote, Home Assistant and Claude show the song, artist and cover.

- **Needs Spotify Premium.** Spotify only lets Premium accounts play on Connect speakers. With a free account, open the **Spotify** app on the TV's home screen instead (the web player).
- **Everyone at home can use it.** Any phone or computer on the same Wi-Fi sees the TV in its device list, without the Kiek password.
- **Control it from the Spotify app:** skip, seek, shuffle and Spotify's own volume. Kiek can't pause Spotify, so **pause**, **stop** and **Home** on the remote (or in Home Assistant) stop it on the TV and hand it back to the phone. Pick the TV again to carry on.
- **Connected, but no sound?** Spotify refuses to play songs from some accounts this way ([librespot issue 1649](https://github.com/librespot-org/librespot/issues/1649)); Kiek can't change that. The remote and the TV then say **Spotify won't let this account play here**. Open the **Spotify** app on the TV's home screen instead.
- **No Spotify DJ:** librespot [doesn't support it yet](https://github.com/librespot-org/librespot/issues/1604). It does work in the Spotify app on the TV's home screen.
- **One thing at a time:** casting a video or opening Netflix stops Spotify, and starting Spotify stops what Kiek was playing.
- It's [librespot](https://github.com/librespot-org/librespot), installed from the [raspotify](https://github.com/dtcooper/raspotify) package. Kiek runs it itself, so raspotify's own service stays off.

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

On Windows, use `"command": "python"` and a Windows path. If your TV has a password (see below), add it as a third item in `args`.

**What Claude can do:** see what's on the TV and playing; cast links; search YouTube and pick a result, or play the top one; pause, play, skip, seek, set the volume and manage the queue; open apps and websites (for example a Netflix search page); add websites to the home screen as apps, remove them, rearrange the home screen and hide or restore built-in apps; press remote keys and type text on the TV; go home; replay recent items; switch the TV on or off; set a sleep timer; and check for and install updates.

The Claude mobile app and claude.ai can't reach your home network, so this only works from Claude Desktop or Claude Code.

## Turning the TV off

The **power button** at the top of the remote, next to the settings cog, turns the TV off with one tap; it turns green while the TV is off and a second tap turns it back on. In the Android app, long-press the Kiek icon for **TV on/off** (drag it out to keep it on your home screen), or add the **TV power** widget. Off (also in Home Assistant's media player or from Claude) works on every TV:

- Whatever plays stops, Netflix & co. close and the sleep timer is cancelled.
- The screen goes black, and the Pi switches its HDMI signal off (with `wlopm`, which the installer adds). Many TVs then show "no signal" and go to sleep by themselves.
- With HDMI-CEC the TV itself goes to standby too.

Casting something, opening an app, Spotify starting, **On**, or any remote button switches it back on (the first button press only wakes the screen). `KIEK_DISPLAY_OFF=0` keeps the HDMI signal on and just shows black.

## Bluetooth speaker

The Pi 4 has Bluetooth built in, so a Bluetooth speaker can take over the TV's sound: everything Kiek plays, Netflix & co. in the TV browser, and Spotify Connect.

- **Pair once:** put the speaker in pairing mode, open **Settings → Sound plays on → Speaker** on the remote, tap **Search for speakers** and pick yours.
- **Then it's automatic:** switch the speaker on and within about 20 seconds the sound moves to it, even in the middle of a video. Switch it off (or walk out of range) and the sound goes back to the TV.
- **Always the TV:** tap **Always the TV** in Settings to keep the speaker paired but unused; **Speaker when it's on** turns it back on. Claude can switch it too ("play the sound on the TV").
- **One speaker at a time.** Pairing another one replaces the first. **Forget** unpairs it.
- **Picture and sound stay in sync** on the speaker: Bluetooth runs about 0.2 s behind, and the player and Chrome wait for it. The TV itself is silent while the speaker plays, so you don't hear an echo.

This uses PipeWire, the standard Linux sound server, which the installer sets up (an update installs it too). **Reboot the Pi once** after the update that adds it. The paired speaker is kept in `~/.kiek/audio.json`.

## HDMI-CEC (TV power and the TV's own remote)

Over the HDMI cable, Kiek can:

- **Wake the TV and switch it to the Pi** when you cast something or open an app.
- **Turn the TV on or off:** in the remote's Settings, from Home Assistant (the media player's on/off) and from Claude.
- **Listen to the TV's own remote:** arrows, OK, back, home/menu, play, pause, stop, fast-forward and rewind control Kiek, just like the phone remote. Select the Pi as the input first.

You need to **turn on CEC in the TV's settings**. Every brand has its own name for it: Anynet+ (Samsung), Bravia Sync (Sony), SimpLink (LG), EasyLink (Philips), Viera Link (Panasonic), Regza Link (Toshiba), CEC or HDMI control on most others. Some TVs also need "auto power on" or "device auto power" turned on.

The installer adds `cec-ctl` (package `v4l-utils`) and uses `/dev/cec0` for HDMI0 or `/dev/cec1` for HDMI1, following `HDMI_PORT`. Without a working CEC connection, everything else keeps working, and **Off** still stops playback and blacks out the screen (see below).

To check it by hand: `cec-ctl -d /dev/cec0 --playback -o Kiek` then `cec-ctl -d /dev/cec0 -S` lists the devices on the HDMI bus. If the TV isn't listed, CEC is off on the TV or the cable doesn't carry it.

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

### Signing the Android app (maintainers)

Out of the box the APK is signed with `android/app/kiek-debug.keystore`, which is public in this repository. Anyone could use it to sign an APK that Android installs as an "update" over the real app. To sign with your own private key instead:

1. Make a keystore on your computer (pick your own passwords and keep the file safe; losing it means users must reinstall again):

   ```sh
   keytool -genkeypair -v -keystore kiek-release.keystore -alias kiek \
     -keyalg RSA -keysize 4096 -validity 10000 -storetype PKCS12
   ```

2. In GitHub, go to **Settings → Secrets and variables → Actions** and add four repository secrets:

   | Secret | Value |
   |---|---|
   | `KIEK_KEYSTORE_BASE64` | output of `base64 -w0 kiek-release.keystore` (macOS: `base64 -i kiek-release.keystore`) |
   | `KIEK_KEYSTORE_PASSWORD` | the keystore password |
   | `KIEK_KEY_ALIAS` | `kiek` (the `-alias` you used) |
   | `KIEK_KEY_PASSWORD` | the key password (with PKCS12 this is the same as the keystore password) |

3. Run the **Android app** workflow again. Its log no longer shows the "signed with the public key" warning.

**One-time consequence:** Android only installs an update that is signed with the same key. The first APK signed with the new key will not install over the old one, so every user must uninstall Kiek once and install the new APK (the app's settings are lost; it finds the TV again by itself). After that, updates install over each other as before.

Without the secrets the workflow, and local builds, keep using the committed key.

## Settings

All settings live in `/etc/default/kiek`. After changing one, run `sudo systemctl restart kiek`.

| Setting | Default | What it does |
|---|---|---|
| `KIEK_PORT` | 8080 | Port for the remote, the app and MCP |
| `KIEK_MAX_HEIGHT` | 1080 | Highest video quality to fetch; 4K stutters on a Pi 4 |
| `KIEK_TOKEN` | random | Password for the remote, the app, Home Assistant and MCP. `off` = no password |
| `KIEK_TV_UI` | 1 | 0 = player only, no home screen |
| `KIEK_AUTO_UPDATE` | 1 | Nightly update check (re-run `install.sh` after changing) |
| `KIEK_REPO` | (empty) | Where updates come from |
| `KIEK_DISPLAY_OFF` | 1 | 0 = turning the TV off shows a black screen but keeps the HDMI signal on |
| `KIEK_CEC` | 1 | 0 = never talk to the TV over HDMI-CEC |
| `KIEK_CEC_WAKE_ON_CAST` | 1 | 0 = don't switch the TV on and to the Pi when something starts |
| `KIEK_CEC_KEYS` | 1 | 0 = ignore the TV's own remote |
| `KIEK_CEC_DEVICE` | `/dev/cec<HDMI_PORT>` | The CEC device to use |
| `KIEK_SPOTIFY` | 1 | 0 = no Spotify Connect speaker |
| `KIEK_SPOTIFY_NAME` | Kiek | The TV's name in the Spotify app |
| `KIEK_SPOTIFY_DEVICE` | the TV's HDMI port | ALSA sound output for Spotify when PipeWire isn't running |
| `KIEK_AUDIO` | 1 | 0 = no PipeWire or Bluetooth speaker; sound goes straight to the TV's HDMI port (re-run `install.sh` after changing) |
| `KIEK_BOOT` | 1 | 1 = quick, quiet boot with the Kiek logo; 0 = leave the boot alone (re-run `install.sh` after changing) |
| `KIEK_OVERSCAN` | (empty) | Black border in pixels when the TV cuts off the edges. Change it with `sudo kiek-overscan`, then reboot |

**Password:** the installer gives every new TV a random password, so others on your Wi-Fi can't control the TV or send it files. The TV shows it under the address, and the QR code contains it (`http://<pi>:8080/#token=<password>`; the part after `#` never reaches the server or its logs).

- **Browser:** scan the QR code, or open the remote and type the password when it asks. It's remembered.
- **App:** it asks for the password the first time, or when it changes. **Change TV** also takes it, or paste the link from the QR code into the address field.
- **Home Assistant:** discovery finds the TV, then asks for the password. If it changes later, Home Assistant shows a **Re-authenticate** notice that asks for the new one.
- **MCP:** add `--header "Authorization: Bearer <password>"` in Claude Code, or pass the password as the bridge's third argument.
- **Change it:** set a new `KIEK_TOKEN` in `/etc/default/kiek` and run `sudo systemctl restart kiek`. **Turn it off:** `KIEK_TOKEN=off`.
- **Installed before passwords were the default?** Updates don't add one, so nothing changes until you choose to: run `sudo ./install.sh` again (it then creates one and prints it) or set `KIEK_TOKEN` yourself.
- The TV's own home screen talks to Kiek on the Pi itself (127.0.0.1), which never needs the password.

## Troubleshooting

- **Logs:** `journalctl -u kiek -f` (updates: `journalctl -u kiek-update`)
- **Black screen or no home screen:** check `systemctl status seatd kiek`. Try a reboot.
- **Slow start:** `systemd-analyze` shows how long the boot took, and `systemd-analyze blame` what took longest. Kiek doesn't wait for the network, so the home screen can come up before Wi-Fi; the address and QR code appear as soon as the Pi has one. A USB SSD instead of the SD card makes Chrome start a lot faster.
- **Text or raspberries during boot:** re-run `sudo ./install.sh` and reboot; it installs the Kiek boot screen. The console is still there: plug in a keyboard and press Ctrl+Alt+F2, or use SSH.
- **The picture doesn't fit the TV (edges cut off):** first look in the TV's picture settings for the picture size or aspect ratio and pick **Just Scan**, **Screen Fit**, **Full Pixel**, **Original** or **1:1** (the name depends on the brand). That gives the sharpest picture. If the TV has no such option, shrink the picture on the Pi: run `sudo kiek-overscan 40` and `sudo reboot`. Raise the number if the edges are still cut off, lower it if you see a black border. Use four numbers (`sudo kiek-overscan 60 60 30 30`, for left, right, top, bottom) when only some sides are cut off. `sudo kiek-overscan off` turns it off. The setting applies to everything on the screen: the home screen, Netflix and videos.
- **No sound:** you're probably on the other HDMI port. Run `sudo HDMI_PORT=1 ./install.sh`.
- **Settings says Bluetooth isn't available, or the speaker isn't found:** reboot the Pi once after the update that added it. Then check `systemctl --user -M $USER@ status pipewire wireplumber` (on the Pi, as Kiek's user), `bluetoothctl show` (should say `Powered: yes`) and `journalctl -u kiek | grep -i sound`. Put the speaker in pairing mode before you search; a speaker still connected to a phone often doesn't show up.
- **The speaker is on but the sound stays on the TV:** check that Settings says **Speaker when it's on**, and give it 20 seconds. Some speakers only reconnect to the last device they used: press their Bluetooth button once.
- **Touchpad or arrows do nothing:** run `ls -l /dev/uinput`. It should belong to group `input`. Reboot once after installing.
- **TV doesn't switch on, or its remote does nothing:** turn on CEC in the TV's settings (see HDMI-CEC). Check `ls -l /dev/cec*` (group `video`) and `journalctl -u kiek | grep -i cec`.
- **The TV isn't in Spotify's device list:** check `journalctl -u kiek | grep -i spotify` and `command -v librespot`. Re-run `sudo ./install.sh` to install it. The phone has to be on the same Wi-Fi.
- **Spotify connects but skips every song:** `journalctl -u kiek | grep "audio key"` shows `error audio key` when Spotify refuses the account (see [Spotify](#spotify)). Use the Spotify app on the TV.
- **YouTube stopped working:** run `sudo systemctl restart kiek`. That also updates yt-dlp (`journalctl -u kiek-ytdlp`).
- **The app can't find the TV:** make sure the phone is on the same Wi-Fi, not mobile data or a guest network, and type the address shown on the TV.

## Files

```
install.sh              installer (safe to re-run)
update.sh               over-the-air updater (runs as root, with rollback)
overscan.sh             black border for TVs that cut off the edges → /usr/local/sbin/kiek-overscan
boot/plymouth/          the Kiek boot screen (Plymouth theme) → /usr/share/plymouth/themes/kiek
kiek/              the Pi app → /opt/kiek
  server.py             web server: remote, TV page, API, MCP
  core.py               TV screen, player, history, actions
  audio.py              sound output: TV or Bluetooth speaker (PipeWire)
  apps.py               the home screen's apps; adding websites/PWAs as apps
  mcp_tools.py          the tools Claude gets
  tvinput.py            virtual mouse/keyboard for the touchpad and arrows
  cec.py                HDMI-CEC: TV on/off, switch input, the TV's own remote
  spotify.py            Spotify Connect: runs librespot, tracks what it plays
  spotify_event.py      librespot's event hook: passes each event to Kiek
  static/               remote page, TV home screen, apps.json, splash.png (logo while Chrome starts)
mcp/kiek_mcp_bridge.py   Claude Desktop ↔ Pi bridge
custom_components/kiek/  Home Assistant integration (HACS-ready, hacs.json; brand/ holds its icon and logo)
android/                Android app source (Java, no extra libraries)
.github/workflows/android.yml builds the APK on GitHub
assets/logo/            logo, TV mark and app icon (SVG and PNG)
```

## API

| Call | What it does |
|---|---|
| `GET /api/status` | Screen (`home`, `player`, `web`), what's playing, volume, queue, `tracks` (`audio`/`sub`: `id`, `lang`, `title`, `label`, `selected`). While Spotify plays: `source: "spotify"`, `artist`, `album`, and `spotify` (`name`, `artist`, `album`, `cover`, `duration`, `position`, `paused`, `client`, `volume`); `spotify_connect` says whether librespot is installed; `spotify_refused: true` when Spotify won't let the account play over Connect |
| `GET /api/events` | live updates as Server-Sent Events: a `status` event (the `/api/status` data plus `ts`, the server time of `position`) whenever something changes, a `history` event when the recent list changes, an `apps` event (`items` as in `/apps.json`, `hidden` built-in apps) on connect and when the home screen apps change, a keep-alive every 15 s. The position isn't pushed every second: count forward from `ts` while playing. Browsers pass the password as `?token=` |
| `POST /api/cast` | `{"url" or "text", "mode": "now" \| "next" \| "queue"}`; a video in Recent resumes where it was stopped unless `"resume": false` |
| `POST /api/upload` | the raw file as the body; headers `X-Filename`, `X-Mode` |
| `POST /api/control` | `{"action": "toggle" \| "pause" \| "play" \| "stop" \| "next" \| "prev" \| "seek" \| "seekto" \| "volume" \| "volrel" \| "mute" \| "subs" \| "audio" \| "set_sub" \| "set_audio" \| "playindex" \| "remove" \| "clear", "value"}` |
| `POST /api/key` | `{"key": "up" \| "down" \| "left" \| "right" \| "enter" \| "back" \| "home" \| "volup" \| "voldown" …}` |
| `POST /api/app` | `{"name": "Netflix"}` |
| `GET /apps.json` | the home screen apps in order, each with an `id`: built-in ones (minus hidden ones) plus added ones (`"installed": true`, `"kind": "pwa" \| "bookmark"`, `"icon"`) |
| `GET /api/apps/hidden` | built-in apps taken off the home screen: `{"items"}` |
| `POST /api/apps/install` | `{"url"}` or `{"current": true}` (the site on the TV): adds it as an app; answers `{"kind": "pwa" \| "bookmark", "app"}` |
| `POST /api/apps/remove`, `DELETE /api/apps/<id>` | `{"id"}` or `{"name"}`: removes an app you added, or hides a built-in one (`"hidden": true`) |
| `POST /api/apps/order` | `{"ids": [...]}`: the new order, first to last; apps left out go at the end |
| `POST /api/apps/move` | `{"id" or "name", "position"}`: moves one app (1 = first) |
| `POST /api/apps/restore` | `{"id" or "name"}` puts a hidden built-in app back; `{}` puts them all back |
| `GET /app-icons/<file>` | icons of added apps (no password needed) |
| `POST /api/browser` | `{"url"}` opens a website; `{"action": "close"}` goes home |
| `POST /api/home` | stop and show the home screen |
| `GET /api/history`, `POST /api/history/play` | recent items (with `pos`/`dur` when there's a resume point); `{"index", "from_start"}` replays one, resuming unless `from_start` |
| `POST /api/youtube` | `{"query", "mode"}`: plays the top YouTube result |
| `GET /api/youtube/search?query=…&limit=10`, `POST /api/youtube/search` | YouTube results without playing: `{"results": [{"id", "url", "title", "channel", "duration", "thumb", "live"}]}`. Play one with `/api/cast` |
| `GET /api/info` | name, version, device id, `auth` (whether a password is needed) and `cec` (whether HDMI-CEC works); no password needed |
| `POST /api/tv_power` | `{"action": "on" \| "off" \| "status"}`: off stops playback and blacks out the screen (plus CEC standby); `GET` = status. `/api/status` has `screen_off: true` while it is off |
| `POST /api/input` | touchpad and keyboard: `{"type": "move" \| "click" \| "scroll" \| "key" \| "text", …}` |
| `GET /api/update`, `POST /api/update` | update status (`latest` = newest version found); start an update, or `{"check_only": true}` to only look for one |
| `POST /api/sleep` | `{"minutes"}`: stop playing and go home after that long (`0` cancels); `/api/status` then has `sleep_at` |
| `POST /api/spotify/event` | librespot's events, from the Pi itself only (see `spotify_event.py`) |
| `POST /mcp` | MCP (Streamable HTTP) |

## License

MIT, see [LICENSE](LICENSE).
