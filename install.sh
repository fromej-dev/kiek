#!/usr/bin/env bash
# Kiek installer for Raspberry Pi 4 (Raspberry Pi OS Lite, 64-bit). Safe to run again.
#
#   sudo ./install.sh
#   sudo HDMI_PORT=1 ./install.sh                     TV on the second HDMI port
#   sudo KIEK_REPO=https://github.com/you/kiek.git ./install.sh   enable updates
#   sudo SKIP_TV_BROWSER=1 ./install.sh               no home screen / Netflix (player only)
#   sudo KIEK_TOKEN=off ./install.sh                  no password: anyone on the Wi-Fi can use the TV
#   sudo KIEK_CEC=0 ./install.sh                      don't touch the TV over HDMI-CEC
#   sudo KIEK_SPOTIFY=0 ./install.sh                  no Spotify Connect speaker
#   sudo KIEK_SPOTIFY_NAME="Living room" ./install.sh name in the Spotify app's device list
#   sudo KIEK_OVERSCAN=40 ./install.sh                TV cuts off the edges: 40 px border (see overscan.sh)
#   sudo KIEK_AUDIO=0 ./install.sh                    no PipeWire/Bluetooth: sound only on the TV's HDMI port
#   sudo KIEK_BOOT=0 ./install.sh                     leave the boot alone (no Kiek logo, no boot tuning)
set -euo pipefail

if [[ $EUID -ne 0 ]]; then echo "Run with sudo: sudo ./install.sh"; exit 1; fi
FROM_UPDATE=0; [[ "${1:-}" == "--from-update" ]] && FROM_UPDATE=1

# Settings: values given now win, then saved ones, then defaults.
E_HDMI="${HDMI_PORT:-}"; E_PORT="${KIEK_PORT:-}"; E_REPO="${KIEK_REPO:-}"
E_AUTO="${KIEK_AUTO_UPDATE:-}"; E_TOKEN="${KIEK_TOKEN:-}"; E_SKIPTV="${SKIP_TV_BROWSER:-}"
E_CEC="${KIEK_CEC:-}"; E_CECWAKE="${KIEK_CEC_WAKE_ON_CAST:-}"
E_SPOTIFY="${KIEK_SPOTIFY:-}"; E_SPOTNAME="${KIEK_SPOTIFY_NAME:-}"
E_OVERSCAN="${KIEK_OVERSCAN:-}"; E_AUDIO="${KIEK_AUDIO:-}"; E_BOOT="${KIEK_BOOT:-}"
HAD_SETTINGS=0; [[ -f /etc/default/kiek ]] && HAD_SETTINGS=1 && . /etc/default/kiek
RUN_USER="${SUDO_USER:-${KIEK_USER:-pi}}"
RUN_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
HDMI_PORT="${E_HDMI:-${HDMI_PORT:-0}}"
PORT="${E_PORT:-${KIEK_PORT:-8080}}"
REPO="${E_REPO:-${KIEK_REPO:-https://github.com/fromej-dev/kiek.git}}"
AUTO_UPDATE="${E_AUTO:-${KIEK_AUTO_UPDATE:-1}}"
TOKEN="${E_TOKEN:-${KIEK_TOKEN:-}}"
NEW_TOKEN=0
SKIP_TV="${E_SKIPTV:-${SKIP_TV_BROWSER:-0}}"
CEC="${E_CEC:-${KIEK_CEC:-1}}"
CEC_WAKE="${E_CECWAKE:-${KIEK_CEC_WAKE_ON_CAST:-1}}"
SPOTIFY="${E_SPOTIFY:-${KIEK_SPOTIFY:-1}}"
SPOTIFY_NAME="${E_SPOTNAME:-${KIEK_SPOTIFY_NAME:-Kiek}}"
MAX_HEIGHT="${KIEK_MAX_HEIGHT:-1080}"
OVERSCAN="${E_OVERSCAN:-${KIEK_OVERSCAN:-}}"
AUDIO="${E_AUDIO:-${KIEK_AUDIO:-1}}"
BOOT="${E_BOOT:-${KIEK_BOOT:-1}}"
SRC="$(cd "$(dirname "$0")" && pwd)"
ARCH="$(uname -m)"
REPO_DIR=/opt/kiek-src

echo "==> Installing packages"
apt-get update
apt-get install -y mpv python3 avahi-daemon curl unzip gnupg git rsync ca-certificates fonts-dejavu-core
# HDMI-CEC (TV on/off, TV remote): cec-ctl. Optional, so a failure doesn't stop the install.
apt-get install -y v4l-utils || echo "!! v4l-utils could not be installed; HDMI-CEC stays off"
# /dev/cec0 (HDMI0) and /dev/cec1 (HDMI1) for the video group, which Kiek's user is in
echo 'KERNEL=="cec[0-9]*", SUBSYSTEM=="cec", GROUP="video", MODE="0660"' >/etc/udev/rules.d/60-kiek-cec.rules
udevadm control --reload-rules && udevadm trigger --subsystem-match=cec || true

echo "==> Installing latest yt-dlp (the apt version is too old for YouTube)"
curl -fL https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp -o /usr/local/bin/yt-dlp
chmod 755 /usr/local/bin/yt-dlp

if [[ "$ARCH" == "aarch64" ]]; then
  if ! command -v deno >/dev/null; then
    echo "==> Installing Deno (yt-dlp needs a JavaScript runtime for YouTube)"
    tmp="$(mktemp -d)"
    curl -fL https://github.com/denoland/deno/releases/latest/download/deno-aarch64-unknown-linux-gnu.zip -o "$tmp/deno.zip"
    unzip -o "$tmp/deno.zip" -d /usr/local/bin
    chmod 755 /usr/local/bin/deno
    rm -rf "$tmp"
  fi
else
  echo "!! $ARCH detected. Use 64-bit Raspberry Pi OS: YouTube and Chrome need it."
fi

if [[ "$SPOTIFY" == "1" ]] && ! command -v librespot >/dev/null; then
  # librespot makes the TV a Spotify Connect speaker. Kiek runs it itself (see kiek/spotify.py),
  # so the raspotify package is only used for its librespot build. Optional: failure is fine.
  echo "==> Installing librespot (Spotify Connect) from the raspotify repository"
  if curl -fsSL https://dtcooper.github.io/raspotify/key.asc -o /usr/share/keyrings/raspotify_key.asc; then
    chmod 644 /usr/share/keyrings/raspotify_key.asc
    echo "deb [signed-by=/usr/share/keyrings/raspotify_key.asc] https://dtcooper.github.io/raspotify raspotify main" \
      >/etc/apt/sources.list.d/raspotify.list
    { apt-get update && apt-get install -y raspotify; } || echo "!! librespot could not be installed; Spotify Connect stays off"
  else
    echo "!! The raspotify repository can't be reached; Spotify Connect stays off"
  fi
fi
# raspotify's own service would show up as a second speaker and grab the sound output
if systemctl list-unit-files raspotify.service >/dev/null 2>&1; then
  systemctl disable --now raspotify.service 2>/dev/null || true
  systemctl mask raspotify.service 2>/dev/null || true
fi

if [[ "$SKIP_TV" != "1" ]]; then
  echo "==> TV screen: kiosk window manager + seat manager"
  apt-get install -y cage seatd libwidevinecdm0 || apt-get install -y cage seatd
  apt-get install -y wlopm || echo "   (wlopm not available: turning the TV off keeps a black screen)"

  if [[ "$ARCH" == "aarch64" ]] && ! command -v google-chrome-stable >/dev/null; then
    echo "==> Installing Google Chrome (supported by Netflix, Widevine built in)"
    install -d -m 755 /etc/apt/keyrings
    curl -fsSL https://dl.google.com/linux/linux_signing_key.pub | gpg --dearmor --yes -o /etc/apt/keyrings/google-chrome.gpg
    echo "deb [arch=arm64 signed-by=/etc/apt/keyrings/google-chrome.gpg] https://dl.google.com/linux/chrome/deb/ stable main" \
      >/etc/apt/sources.list.d/google-chrome.list
    apt-get update
    apt-get install -y google-chrome-stable || {
      echo "!! Chrome could not be installed; using Firefox instead"
      rm -f /etc/apt/sources.list.d/google-chrome.list
      apt-get update
      apt-get install -y firefox || apt-get install -y firefox-esr
    }
  fi
  mkdir -p /etc/firefox/policies   # only used if Chrome isn't there
  echo '{"policies":{"EncryptedMediaExtensions":{"Enabled":true,"Locked":true},"DisableAppUpdate":true}}' \
    >/etc/firefox/policies/policies.json

  # seatd lets the kiosk use the screen and input without a desktop login
  mkdir -p /etc/systemd/system/seatd.service.d
  printf '[Service]\nExecStart=\nExecStart=%s -g video\n' "$(command -v seatd)" \
    >/etc/systemd/system/seatd.service.d/kiek.conf
  systemctl daemon-reload
  systemctl enable --now seatd

  # Virtual mouse/keyboard for the phone touchpad and remote keys
  echo uinput >/etc/modules-load.d/kiek-uinput.conf
  modprobe uinput || true
  echo 'KERNEL=="uinput", SUBSYSTEM=="misc", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"' \
    >/etc/udev/rules.d/60-kiek-uinput.rules
  udevadm control --reload-rules && udevadm trigger --name-match=uinput || true
fi

# Default sound output = the TV (used by the browser; mpv picks the device itself)
if [[ ! -f /etc/asound.conf ]] || grep -q "Kiek" /etc/asound.conf; then
  cat >/etc/asound.conf <<EOF
# Kiek: default sound output = TV (HDMI $HDMI_PORT)
pcm.!default { type plug; slave.pcm "hdmi:CARD=vc4hdmi${HDMI_PORT},DEV=0" }
ctl.!default { type hw; card vc4hdmi${HDMI_PORT} }
EOF
else
  echo "!! /etc/asound.conf already exists; left it alone. Browser sound may not go to the TV."
fi

# Sound server + Bluetooth speaker. With PipeWire, Kiek sends all sound (player, browser,
# Spotify) to a paired Bluetooth speaker whenever it is on, and to the TV otherwise (kiek/audio.py).
# Optional: if it can't be installed, sound keeps going straight to the TV.
RUN_UID="$(id -u "$RUN_USER")"
if [[ "$AUDIO" == "1" ]]; then
  echo "==> Sound server (PipeWire) and Bluetooth speakers"
  if apt-get install -y pipewire pipewire-pulse pipewire-alsa wireplumber libspa-0.2-bluetooth \
       pulseaudio-utils bluez dbus-user-session; then
    usermod -aG bluetooth "$RUN_USER" || true
    rfkill unblock bluetooth 2>/dev/null || true
    systemctl enable --now bluetooth.service 2>/dev/null || true
    # WirePlumber only uses Bluetooth for a user who is logged in at the screen. Kiek runs
    # without a login, so switch that check off (0.4 reads the .lua file, 0.5 the .conf file).
    mkdir -p /etc/wireplumber/bluetooth.lua.d /etc/wireplumber/wireplumber.conf.d
    echo 'bluez_monitor.properties["with-logind"] = false  -- Kiek: no desktop login' \
      >/etc/wireplumber/bluetooth.lua.d/80-kiek.lua
    printf '# Kiek: no desktop login\nwireplumber.profiles = {\n  main = {\n    monitor.bluez.seat-monitoring = disabled\n  }\n}\n' \
      >/etc/wireplumber/wireplumber.conf.d/80-kiek.conf
    # PipeWire runs as Kiek's user, started at boot without a login
    systemctl --global enable pipewire.socket pipewire-pulse.socket wireplumber.service 2>/dev/null || true
    loginctl enable-linger "$RUN_USER" || true
    systemctl --user -M "$RUN_USER@" daemon-reload 2>/dev/null || true
    systemctl --user -M "$RUN_USER@" start pipewire.socket pipewire-pulse.socket 2>/dev/null || true
    systemctl --user -M "$RUN_USER@" restart wireplumber.service 2>/dev/null || true
  else
    echo "!! PipeWire/Bluetooth could not be installed; sound stays on the TV only"
  fi
fi

# ---------------------------------------------------------------- code + updates
APP_SRC="$SRC"
if [[ -z "$REPO" && -d "$SRC/.git" ]]; then
  REPO="$(git -C "$SRC" remote get-url origin 2>/dev/null || true)"
fi
if [[ -n "$REPO" && "${KIEK_REPO_SKIP:-0}" != "1" ]]; then
  echo "==> Setting up over-the-air updates from $REPO"
  if [[ -d "$REPO_DIR/.git" ]]; then
    git -C "$REPO_DIR" remote set-url origin "$REPO"
    git -C "$REPO_DIR" fetch --quiet origin && git -C "$REPO_DIR" reset --quiet --hard '@{u}'
  else
    rm -rf "$REPO_DIR"
    git clone --quiet "$REPO" "$REPO_DIR"
  fi
fi
[[ -d "$REPO_DIR/.git" ]] && APP_SRC="$REPO_DIR"

if [[ $FROM_UPDATE -eq 0 ]]; then
  echo "==> Copying Kiek to /opt/kiek"
  mkdir -p /opt/kiek
  rsync -a --delete --exclude __pycache__ "$APP_SRC/kiek/" /opt/kiek/
  if [[ -d "$APP_SRC/.git" ]]; then
    git -C "$APP_SRC" log -1 --format='%h · %s · %cs' >/opt/kiek/VERSION
  else
    echo "installed $(date +%F)" >/opt/kiek/VERSION
  fi
fi
[[ $FROM_UPDATE -eq 0 ]] && install -m 755 "$APP_SRC/update.sh" /usr/local/sbin/kiek-update
install -m 755 "$APP_SRC/overscan.sh" /usr/local/sbin/kiek-overscan

echo "==> Giving $RUN_USER access to screen, video decoder, audio and input"
usermod -aG video,render,audio,input "$RUN_USER"
install -d -m 775 -o root -g "$RUN_USER" /var/lib/kiek

# Password for the remote, the app, Home Assistant and MCP. A new install gets a random
# one; a re-install keeps the saved one. KIEK_TOKEN=off turns it off. Automatic updates
# (--from-update) never add one, so phones and Home Assistant that work now keep working.
if [[ -z "$TOKEN" && $FROM_UPDATE -eq 0 ]]; then
  TOKEN="$(python3 -c 'import secrets; print("".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(10)))')"
  NEW_TOKEN=1
fi

echo "==> Saving settings to /etc/default/kiek"
cat >/etc/default/kiek <<EOF
# Kiek settings. After changing: sudo systemctl restart kiek
KIEK_USER=$RUN_USER
KIEK_PORT=$PORT
KIEK_MAX_HEIGHT=$MAX_HEIGHT
HDMI_PORT=$HDMI_PORT
KIEK_MPV_EXTRA="--audio-device=alsa/hdmi:CARD=vc4hdmi${HDMI_PORT},DEV=0"
KIEK_TV_UI=$([[ "$SKIP_TV" == "1" ]] && echo 0 || echo 1)
KIEK_TOKEN=$TOKEN
KIEK_REPO=$REPO
KIEK_AUTO_UPDATE=$AUTO_UPDATE
KIEK_CEC=$CEC
KIEK_CEC_WAKE_ON_CAST=$CEC_WAKE
KIEK_SPOTIFY=$SPOTIFY
KIEK_SPOTIFY_NAME="$SPOTIFY_NAME"
KIEK_OVERSCAN=$OVERSCAN
KIEK_AUDIO=$AUDIO
KIEK_BOOT=$BOOT
EOF
chmod 640 /etc/default/kiek
chgrp "$RUN_USER" /etc/default/kiek

# ---------------------------------------------------------------- boot
# A quick, quiet boot: the Kiek logo from power-on until the home screen, no text on the TV.
CMDLINE=/boot/firmware/cmdline.txt; [[ -f $CMDLINE ]] || CMDLINE=/boot/cmdline.txt
CONFIG=/boot/firmware/config.txt; [[ -f $CONFIG ]] || CONFIG=/boot/config.txt
PLYMOUTH_QUIT=""
if [[ "$BOOT" == "1" ]]; then
  echo "==> Quick, quiet boot with the Kiek logo"
  apt-get install -y --no-install-recommends plymouth || echo "!! Plymouth could not be installed; no logo while the Pi starts"
  if command -v plymouth-set-default-theme >/dev/null; then
    PLYMOUTH="$(command -v plymouth)"
    THEME=/usr/share/plymouth/themes/kiek
    REBUILD=0
    install -d -m 755 "$THEME"
    for f in kiek.plymouth kiek.script logo.png; do
      if ! cmp -s "$APP_SRC/boot/plymouth/$f" "$THEME/$f"; then
        install -m 644 "$APP_SRC/boot/plymouth/$f" "$THEME/$f"; REBUILD=1
      fi
    done
    if [[ "$(plymouth-set-default-theme 2>/dev/null)" != "kiek" ]]; then
      plymouth-set-default-theme kiek; REBUILD=1
    fi
    # The boot screen starts from the initramfs (when the Pi uses one), so that needs the theme too
    if [[ $REBUILD -eq 1 ]] && command -v update-initramfs >/dev/null \
       && compgen -G "$(dirname "$CMDLINE")/initramfs*" >/dev/null; then
      echo "   Rebuilding the initramfs for the boot screen (takes a minute or two)"
      update-initramfs -u -k all >/dev/null || echo "!! The initramfs could not be rebuilt; the logo may show a bit later"
    fi
    # When Plymouth stops, it leaves the logo on the screen until the TV screen takes over
    mkdir -p /etc/systemd/system/plymouth-quit.service.d
    printf '[Service]\nExecStart=\nExecStart=-%s quit --retain-splash\n' "$PLYMOUTH" \
      >/etc/systemd/system/plymouth-quit.service.d/kiek.conf
    # The TV screen needs the display, so Kiek stops the boot screen (keeping the logo) as it starts
    PLYMOUTH_QUIT="ExecStartPre=+-$PLYMOUTH quit --retain-splash"
  fi
  if [[ -f $CMDLINE ]]; then
    # Kernel text on tty3 instead of the TV, the boot logo instead of the raspberries, no cursor
    python3 - "$CMDLINE" <<'PY'
import sys
path = sys.argv[1]
tokens = ["console=tty3" if t == "console=tty1" else t for t in open(path).read().split()]
for t in ("quiet", "splash", "loglevel=3", "logo.nologo", "plymouth.ignore-serial-consoles",
          "vt.global_cursor_default=0", "consoleblank=0"):
    key = t.split("=")[0] + "="
    if t not in tokens and not ("=" in t and any(x.startswith(key) for x in tokens)):
        tokens.append(t)
open(path, "w").write(" ".join(tokens) + "\n")
PY
  fi
  if [[ -f $CONFIG ]] && ! grep -q "^# Kiek: quick boot" "$CONFIG"; then
    printf '\n[all]\n# Kiek: quick boot (no rainbow screen, no extra second of waiting)\ndisable_splash=1\nboot_delay=0\n' >>"$CONFIG"
  fi
  # No login prompt flashing on the TV (SSH, and Ctrl+Alt+F2 with a keyboard, still give a console)
  systemctl disable getty@tty1.service 2>/dev/null || true
  # Desktop extras that only slow the boot down on a TV
  for unit in cups.service cups.socket cups.path cups-browsed.service ModemManager.service; do
    if systemctl list-unit-files "$unit" 2>/dev/null | grep -q "^$unit"; then
      systemctl disable --now "$unit" 2>/dev/null || true
    fi
  done
else
  # Only hide the console text and cursor behind the TV screen
  if [[ -f $CMDLINE ]] && ! grep -q "vt.global_cursor_default=0" "$CMDLINE"; then
    sed -i 's/$/ consoleblank=0 vt.global_cursor_default=0 quiet loglevel=3/' "$CMDLINE"
  fi
  rm -f /etc/systemd/system/plymouth-quit.service.d/kiek.conf
  systemctl enable getty@tty1.service 2>/dev/null || true
fi

echo "==> Creating the services"
# Kiek doesn't wait for the network: the home screen comes up first, and the address and QR code
# appear as soon as there is one. yt-dlp updates itself on the side (kiek-ytdlp.service).
cat >/etc/systemd/system/kiek.service <<EOF
[Unit]
Description=Kiek
After=sound.target seatd.service bluetooth.service user@$RUN_UID.service
Wants=kiek-ytdlp.service

[Service]
User=$RUN_USER
Environment=HOME=$RUN_HOME
# PipeWire (sound server, Bluetooth speaker) runs in this user's runtime directory
Environment=XDG_RUNTIME_DIR=/run/user/$RUN_UID PIPEWIRE_RUNTIME_DIR=/run/user/$RUN_UID
EnvironmentFile=/etc/default/kiek
$PLYMOUTH_QUIT
ExecStart=/usr/bin/python3 /opt/kiek/server.py
KillMode=control-group
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

cat >/etc/systemd/system/kiek-ytdlp.service <<EOF
[Unit]
Description=Kiek: update yt-dlp (YouTube changes often), each time Kiek starts
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
Nice=10
ExecStart=-/usr/local/bin/yt-dlp -U
TimeoutStartSec=5min
EOF

cat >/etc/systemd/system/kiek-update.service <<EOF
[Unit]
Description=Kiek over-the-air update
After=network-online.target

[Service]
Type=oneshot
ExecStart=/usr/local/sbin/kiek-update
EOF

cat >/etc/systemd/system/kiek-update.path <<EOF
[Unit]
Description=Run a Kiek update when the remote or Claude asks for one

[Path]
PathModified=/var/lib/kiek/update-request
Unit=kiek-update.service

[Install]
WantedBy=multi-user.target
EOF

cat >/etc/systemd/system/kiek-update.timer <<EOF
[Unit]
Description=Nightly Kiek update check

[Timer]
OnCalendar=*-*-* 04:17
RandomizedDelaySec=30m
Persistent=true

[Install]
WantedBy=timers.target
EOF

cat >/etc/avahi/services/kiek.service <<EOF
<?xml version="1.0" standalone='no'?>
<!DOCTYPE service-group SYSTEM "avahi-service.dtd">
<service-group>
  <name>Kiek</name>
  <service><type>_kiek._tcp</type><port>$PORT</port><txt-record>path=/</txt-record></service>
  <service><type>_http._tcp</type><port>$PORT</port></service>
</service-group>
EOF

# Friendly network name: http://kiek.local:8080 (only if the Pi still has its default name)
if [[ "$(hostname)" == "raspberrypi" ]]; then
  echo "==> Naming this Pi 'kiek' on the network"
  hostnamectl set-hostname kiek
  sed -i 's/\braspberrypi\b/kiek/g' /etc/hosts
fi

# TV cuts off the edges: black border via the kernel's display margins (only when set,
# so hand-made video= settings in cmdline.txt are left alone otherwise)
if [[ -n "$OVERSCAN" && $FROM_UPDATE -eq 0 ]]; then
  echo "==> Overscan: $OVERSCAN pixels"
  # shellcheck disable=SC2086
  /usr/local/sbin/kiek-overscan --quiet ${OVERSCAN//,/ } || echo "!! Overscan could not be set"
fi
if [[ "$(systemctl get-default)" == "graphical.target" ]]; then
  echo "==> Desktop detected: switching to console boot so Kiek can use the screen"
  systemctl set-default multi-user.target
fi

systemctl daemon-reload
systemctl enable kiek.service kiek-update.path
if [[ "$AUTO_UPDATE" == "1" ]]; then systemctl enable --now kiek-update.timer; else systemctl disable --now kiek-update.timer 2>/dev/null || true; fi
systemctl start kiek-update.path
systemctl restart avahi-daemon

[[ $FROM_UPDATE -eq 1 ]] && exit 0
IP="$(hostname -I | awk '{print $1}')"
echo
echo "Done! Reboot once:  sudo reboot"
echo "Then scan the QR code on the TV with your phone, or open:  http://$IP:$PORT   (or http://$(hostname).local:$PORT)"
case "${TOKEN,,}" in
  ""|off|none|no|0|false) echo "No password is set: anyone on your Wi-Fi can use the TV." ;;
  *) echo "Password (also shown on the TV):  $TOKEN"
     echo "One-tap link with the password:  http://$IP:$PORT/#token=$TOKEN"
     [[ $NEW_TOKEN -eq 1 && $HAD_SETTINGS -eq 1 ]] && echo "!! This TV now has a password. Phones, the app and Home Assistant ask for it once (or scan the QR code on the TV)." ;;
esac
[[ -z "$REPO" ]] && echo "Updates are off. To turn them on, re-run with KIEK_REPO=<your git repo url>."
exit 0
