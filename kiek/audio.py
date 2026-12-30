"""Sound output: the TV, or a Bluetooth speaker whenever it is on.

When PipeWire runs on the Pi (install.sh sets it up), all of Kiek's sound (mpv, the TV
browser with Netflix, Spotify Connect) goes through it. Kiek then picks the output:

- mode "auto" (default): the paired Bluetooth speaker while it is connected, otherwise the TV.
  A speaker that is switched on is reconnected within about RETRY seconds; when it goes
  off, the sound moves back to the TV by itself. A speaker that is already connected to
  another device (multipoint) may not come by itself: connect() asks for it explicitly.
- mode "tv": always the TV, even when the speaker is on.

Without PipeWire (an old install, or KIEK_AUDIO=0) everything plays straight on the TV's
HDMI port as before, and Bluetooth is reported as unavailable.

Uses `pactl` (pulseaudio-utils, talks to pipewire-pulse) and `bluetoothctl` (bluez).
Settings:
  KIEK_AUDIO=0            don't use PipeWire or Bluetooth
  PIPEWIRE_RUNTIME_DIR    where PipeWire's sockets are (default /run/user/<uid>)
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

ENABLED = os.environ.get("KIEK_AUDIO", "1") != "0"
RUNTIME = os.environ.get("PIPEWIRE_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
HDMI_PORT = os.environ.get("HDMI_PORT", "0").strip() or "0"
# The Pi 4's HDMI audio blocks, as they show up in PipeWire's sink names
HDMI_ADDR = {"0": "fef00700", "1": "fef05700"}
TICK = 4      # seconds between output checks
RETRY = 20    # seconds between reconnect attempts while the speaker is off
SINK_WAIT = 6  # seconds a connected speaker gets to show up as a sound output
MAC_RE = re.compile(r"^[0-9A-F]{2}(:[0-9A-F]{2}){5}$")


def _run(cmd, timeout=8):
    """Runs a command; returns (exit code, stdout). Never raises."""
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                           env=dict(os.environ, PIPEWIRE_RUNTIME_DIR=RUNTIME,
                                    PULSE_SERVER=f"unix:{RUNTIME}/pulse/native"))
        return p.returncode, p.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


class Audio:
    def __init__(self, data_dir, spawn=True, run=_run):
        self.file = Path(data_dir) / "audio.json"
        self.spawn = spawn
        self.run = run
        self.lock = threading.Lock()
        self.busy = threading.Lock()  # one Bluetooth scan/pair at a time
        self.settings = {"mode": "auto", "speaker": None}
        try:
            saved = json.loads(self.file.read_text())
            if saved.get("mode") in ("auto", "tv"):
                self.settings["mode"] = saved["mode"]
            sp = saved.get("speaker")
            if isinstance(sp, dict) and MAC_RE.match(str(sp.get("mac", ""))):
                self.settings["speaker"] = {"mac": sp["mac"], "name": str(sp.get("name") or sp["mac"])}
        except (OSError, ValueError, AttributeError):
            pass
        self.output = "tv"      # where the sound goes now: "tv" or "speaker"
        self.connected = False  # the speaker is connected over Bluetooth
        self._pw = None
        self._last_try = 0.0

    # ------------------------------------------------------------ what's there
    def pipewire(self):
        """PipeWire (with its PulseAudio server) is running for Kiek's user."""
        if not ENABLED:
            return False
        if self._pw is None or not self._pw:
            self._pw = Path(RUNTIME, "pulse", "native").exists() and shutil.which("pactl") is not None \
                and self.run(["pactl", "info"], 4)[0] == 0
        return self._pw

    def wait_ready(self, timeout=25):
        """At boot, waits a little for PipeWire when it is installed, so players don't grab
        the HDMI port directly just before PipeWire would have started."""
        if not ENABLED or not shutil.which("pipewire"):
            return self.pipewire()
        end = time.time() + timeout
        while not self.pipewire() and time.time() < end:
            time.sleep(1)
        return self.pipewire()

    def bluetooth(self):
        return self.pipewire() and shutil.which("bluetoothctl") is not None

    def _save(self):
        try:
            self.file.parent.mkdir(parents=True, exist_ok=True)
            self.file.write_text(json.dumps(self.settings))
        except OSError as e:
            print("could not save audio settings:", e, flush=True)

    # ------------------------------------------------------------ for the players
    def mpv_args(self):
        """Extra mpv options (they come after KIEK_MPV_EXTRA, so they win)."""
        return ["--ao=pipewire,alsa", "--audio-device=auto"] if self.pipewire() else []

    def alsa_device(self, fallback):
        """The ALSA device for players that only speak ALSA (librespot)."""
        return "pipewire" if self.pipewire() else fallback

    def env(self):
        """Environment that lets a player find PipeWire, even with another XDG_RUNTIME_DIR."""
        if not self.pipewire():
            return {}
        return {"PIPEWIRE_RUNTIME_DIR": RUNTIME, "PULSE_SERVER": f"unix:{RUNTIME}/pulse/native"}

    # ------------------------------------------------------------ PipeWire outputs
    def _sinks(self):
        code, out = self.run(["pactl", "list", "short", "sinks"])
        return [line.split("\t")[1] for line in out.splitlines() if code == 0 and "\t" in line]

    def _tv_sink(self, sinks):
        hdmi = [s for s in sinks if s.startswith("alsa_output.") and "hdmi" in s]
        addr = HDMI_ADDR.get(HDMI_PORT, "")
        mine = [s for s in hdmi if addr and addr in s]
        if not mine and len(hdmi) > 1:  # other naming: ask which sink is the vc4-hdmi-<port> card
            code, out = self.run(["pactl", "list", "sinks"])
            for block in out.split("\nSink #") if code == 0 else []:
                name = re.search(r"^\s*Name: (\S+)", block, re.M)
                if name and f'alsa.card_name = "vc4-hdmi-{HDMI_PORT}"' in block:
                    mine = [name.group(1)]
        return (mine or hdmi or [None])[0]

    def _speaker_sink(self, sinks):
        sp = self.settings["speaker"]
        if not sp:
            return None
        tag = "bluez_output." + sp["mac"].replace(":", "_")
        return next((s for s in sinks if s.startswith(tag)), None)

    def route(self):
        """Sends all sound to the right output. Returns "tv" or "speaker"."""
        sinks = self._sinks()
        bt = self._speaker_sink(sinks)
        self.connected = bt is not None or (self.connected and self._bt_connected())
        target = bt if (bt and self.settings["mode"] == "auto") else self._tv_sink(sinks)
        self.output = "speaker" if target and target == bt else "tv"
        if not target:
            return self.output
        code, cur = self.run(["pactl", "get-default-sink"])
        if code == 0 and cur.strip() != target:
            print("sound output:", target, flush=True)
            self.run(["pactl", "set-default-sink", target])
            code, out = self.run(["pactl", "list", "short", "sink-inputs"])
            for line in out.splitlines() if code == 0 else []:
                stream = line.split("\t")[0]
                if stream.isdigit():
                    self.run(["pactl", "move-sink-input", stream, target])
        return self.output

    # ------------------------------------------------------------ Bluetooth
    def _bt_connected(self):
        sp = self.settings["speaker"]
        if not sp:
            return False
        code, out = self.run(["bluetoothctl", "info", sp["mac"]])
        return code == 0 and "Connected: yes" in out

    def _reconnect(self):
        sp = self.settings["speaker"]
        if not sp or self.settings["mode"] != "auto" or self.connected:
            return
        if time.time() - self._last_try < RETRY or not self.busy.acquire(blocking=False):
            return
        try:
            self._last_try = time.time()
            if self.run(["bluetoothctl", "connect", sp["mac"]], 15)[0] == 0:
                print("Bluetooth speaker connected:", sp["name"], flush=True)
        finally:
            self.busy.release()

    def scan(self, seconds=10):
        """Looks for Bluetooth devices nearby. Speakers and headphones come first."""
        if not self.bluetooth():
            raise RuntimeError(self.unavailable_reason())
        with self.busy:
            self.run(["bluetoothctl", "power", "on"])
            self.run(["bluetoothctl", "--timeout", str(seconds), "scan", "on"], seconds + 6)
            code, out = self.run(["bluetoothctl", "devices"])
            found = []
            for line in out.splitlines() if code == 0 else []:
                parts = line.split(" ", 2)
                if len(parts) < 2 or parts[0] != "Device" or not MAC_RE.match(parts[1]):
                    continue
                mac = parts[1]
                name = parts[2].strip() if len(parts) > 2 else mac
                _, info = self.run(["bluetoothctl", "info", mac], 4)
                audio = "Icon: audio" in info or "Audio Sink" in info
                if name.replace("-", ":") == mac and not audio:
                    continue  # nameless and not a speaker: noise
                found.append({"mac": mac, "name": name, "audio": audio,
                              "paired": "Paired: yes" in info, "connected": "Connected: yes" in info})
            found.sort(key=lambda d: (not d["audio"], d["name"].lower()))
            return found

    def pair(self, mac, name=None):
        """Pairs, trusts and connects a speaker, and makes it the one to use."""
        mac = str(mac or "").upper().strip()
        if not MAC_RE.match(mac):
            raise ValueError("Give the speaker's Bluetooth address (mac)")
        if not self.bluetooth():
            raise RuntimeError(self.unavailable_reason())
        with self.busy:
            _, info = self.run(["bluetoothctl", "info", mac], 4)
            if "Paired: yes" not in info:
                code, out = self.run(["bluetoothctl", "pair", mac], 30)
                _, info = self.run(["bluetoothctl", "info", mac], 4)
                if "Paired: yes" not in info:
                    raise RuntimeError("Pairing didn't work. Put the speaker in pairing mode and try again.")
            self.run(["bluetoothctl", "trust", mac])
            self.run(["bluetoothctl", "connect", mac], 15)
            m = re.search(r"^\s*Name: (.+)$", info, re.M)
            old = self.settings["speaker"]
            with self.lock:
                self.settings["speaker"] = {"mac": mac, "name": (name or (m.group(1) if m else mac)).strip()}
                self.settings["mode"] = "auto"
                self._save()
            if old and old["mac"] != mac:
                self.run(["bluetoothctl", "disconnect", old["mac"]], 8)
        self._settle()
        return self.status()

    def _connect_sink(self, mac):
        """Connects and waits for the speaker's sound output. True when it is there."""
        code, _ = self.run(["bluetoothctl", "connect", mac], 15)
        if code != 0 and not self._bt_connected():
            return False
        end = time.time() + SINK_WAIT
        while not self._speaker_sink(self._sinks()):
            if time.time() >= end:
                return False
            time.sleep(0.5)
        return True

    def connect(self):
        """Connects the paired speaker now and sends the sound to it. For speakers that are
        connected to another device too (a phone), which don't always come by themselves."""
        if not self.settings["speaker"]:
            raise ValueError("No Bluetooth speaker is paired yet")
        if not self.bluetooth():
            raise RuntimeError(self.unavailable_reason())
        with self.busy:
            sp = self.settings["speaker"]
            if not sp:  # forgotten while waiting for a scan or reconnect
                raise ValueError("No Bluetooth speaker is paired yet")
            ok = self._speaker_sink(self._sinks()) is not None
            if not ok:
                self.run(["bluetoothctl", "power", "on"])
                ok = self._connect_sink(sp["mac"])
            if not ok:
                # Linked but without sound (or a half-open link): start over once
                if self._bt_connected():
                    self.run(["bluetoothctl", "disconnect", sp["mac"]], 8)
                ok = self._connect_sink(sp["mac"])
            self._last_try = time.time()
            if not ok:
                raise RuntimeError(f"Couldn't connect to {sp['name']}. Check that it's on and nearby. If it still "
                                   "doesn't work, disconnect it from one of your other devices and try again.")
            print("Bluetooth speaker connected:", sp["name"], flush=True)
            with self.lock:
                self.settings["mode"] = "auto"
                self._save()
        self._settle()
        return self.status()

    def forget(self):
        """Unpairs the speaker; the sound goes back to the TV."""
        sp = self.settings["speaker"]
        with self.lock:
            self.settings["speaker"] = None
            self._save()
        if sp and self.bluetooth():
            self.run(["bluetoothctl", "remove", sp["mac"]], 8)
        self.connected = False
        if self.pipewire():
            self.route()
        return self.status()

    def set_mode(self, mode):
        if mode not in ("auto", "tv"):
            raise ValueError("mode must be auto (speaker when it's on) or tv")
        with self.lock:
            self.settings["mode"] = mode
            self._save()
        self._last_try = 0
        if mode == "auto" and self.settings["speaker"] and self.bluetooth():
            threading.Thread(target=self._reconnect, daemon=True).start()
        self._settle()
        return self.status()

    def _settle(self):
        """Routes now and again shortly after (a new Bluetooth sink takes a moment to appear)."""
        if not self.pipewire():
            return
        self.route()
        if self.spawn:
            threading.Timer(3, self.route).start()

    # ------------------------------------------------------------ status + loop
    def unavailable_reason(self):
        if not ENABLED:
            return "Bluetooth sound is off (KIEK_AUDIO=0)"
        if not self.pipewire():
            return "The Pi's sound server (PipeWire) isn't running. Update Kiek, then reboot the Pi once."
        return "Bluetooth isn't installed on the Pi (bluez)"

    def status(self):
        sp = self.settings["speaker"]
        ok = self.bluetooth()
        return {"available": ok, "reason": None if ok else self.unavailable_reason(),
                "mode": self.settings["mode"], "output": self.output if ok else "tv",
                "speaker": dict(sp, connected=self.connected) if sp else None}

    def start(self):
        if self.spawn and ENABLED:
            threading.Thread(target=self._loop, daemon=True, name="kiek-audio").start()

    def _loop(self):
        while True:
            try:
                if self.pipewire():
                    self.route()
                    if self.bluetooth():
                        self._reconnect()
            except Exception as e:  # noqa: BLE001 - the loop must keep running
                print("audio check failed:", e, flush=True)
            time.sleep(TICK)
