"""HDMI-CEC: switch the TV on/off, make the Pi the active input, and use the TV remote.

Uses `cec-ctl` (package v4l-utils) on the kernel CEC device of the HDMI port the
TV is on (/dev/cec0 = HDMI0, /dev/cec1 = HDMI1 on a Pi 4). Everything is a quiet
no-op when cec-ctl or the device is missing. Standard library only.

Settings (environment):
  KIEK_CEC=1               0 turns CEC off completely
  KIEK_CEC_WAKE_ON_CAST=1  wake the TV and switch to the Pi when something starts
  KIEK_CEC_KEYS=1          0 = ignore the TV remote
  KIEK_CEC_DEVICE          default /dev/cec<HDMI_PORT>
  KIEK_CEC_CMD             default cec-ctl (tests point this at a fake script)
  KIEK_CEC_NAME            name the TV shows for the Pi (default Kiek)
  KIEK_CEC_TIMEOUT         seconds per cec-ctl call (default 5)
"""
import glob
import os
import re
import shutil
import subprocess
import threading
import time

ENABLED = os.environ.get("KIEK_CEC", "1") != "0"
WAKE_ON_CAST = os.environ.get("KIEK_CEC_WAKE_ON_CAST", "1") != "0"
KEYS = os.environ.get("KIEK_CEC_KEYS", "1") != "0"
CMD = os.environ.get("KIEK_CEC_CMD", "cec-ctl").split()
NAME = os.environ.get("KIEK_CEC_NAME", "Kiek")[:14]  # CEC OSD names are at most 14 characters
TIMEOUT = float(os.environ.get("KIEK_CEC_TIMEOUT", "5"))
POLL_SECONDS = 60

# CEC opcodes and <User Control Pressed> codes we care about
OP_STANDBY, OP_UCP, OP_ACTIVE_SOURCE, OP_REQUEST_ACTIVE_SOURCE = 0x36, 0x44, 0x82, 0x85
OP_SET_STREAM_PATH, OP_MENU_REQUEST, OP_GIVE_POWER, OP_REPORT_POWER = 0x86, 0x8D, 0x8F, 0x90
POWER = {0: "on", 1: "standby", 2: "on", 3: "standby"}  # 2/3 = switching to on/standby
UI_KEYS = {
    0x00: "select", 0x01: "up", 0x02: "down", 0x03: "left", 0x04: "right",
    0x09: "home", 0x0A: "home", 0x0B: "home", 0x0D: "back",
    0x44: "play", 0x45: "stop", 0x46: "pause", 0x48: "rewind", 0x49: "fastforward",
    0x4B: "next", 0x4C: "prev", 0x60: "play", 0x61: "toggle", 0x64: "stop",
}
RAW_RE = re.compile(r"Raw:((?:\s+0x[0-9a-fA-F]{2})+)")


def _device():
    dev = os.environ.get("KIEK_CEC_DEVICE")
    if dev:
        return dev
    dev = f"/dev/cec{os.environ.get('HDMI_PORT', '0')}"
    if os.path.exists(dev):
        return dev
    found = sorted(glob.glob("/dev/cec[0-9]*"))
    return found[0] if len(found) == 1 else dev


DEVICE = _device()


def available():
    return ENABLED and bool(CMD) and shutil.which(CMD[0]) is not None and os.path.exists(DEVICE)


def _parse_raw(text):
    """Every CEC message in cec-ctl -r output, as lists of byte values."""
    return [[int(b, 16) for b in m.group(1).split()] for m in RAW_RE.finditer(text)]


class Cec:
    def __init__(self):
        self.power = None          # "on" / "standby" / None (unknown)
        self.power_at = 0.0
        self.lock = threading.Lock()   # one cec-ctl transmit at a time
        self.busy = threading.Lock()   # one wake-up at a time
        self.configured = False
        self.proc = None

    # ------------------------------------------------------------ running cec-ctl
    def run(self, *args, timeout=None):
        """Runs cec-ctl on our device; returns its output ('' on any failure)."""
        if not available():
            return ""
        with self.lock:
            try:
                r = subprocess.run(CMD + ["-d", DEVICE] + list(args), capture_output=True, text=True,
                                   timeout=timeout or TIMEOUT)
                if r.returncode != 0:
                    print("cec-ctl", " ".join(args), "failed:", (r.stderr or r.stdout).strip()[:200], flush=True)
                return r.stdout
            except (OSError, subprocess.SubprocessError) as e:
                print("cec-ctl", " ".join(args), "failed:", e, flush=True)
                return ""

    def configure(self):
        """Claims a 'playback device' address so the TV lists the Pi and sends it remote keys.
        RC passthrough stays off: the keys come to us, not as a second keyboard."""
        out = self.run("-s", "--playback", "--osd-name", NAME, "--no-rc-passthrough")
        self.configured = bool(available())
        return out

    def _ensure(self):
        if not self.configured:
            self.configure()

    def phys_addr(self):
        out = self.run("-s", "-x")
        m = re.search(r"\b([0-9a-f])\.([0-9a-f])\.([0-9a-f])\.([0-9a-f])\b", out)
        if not m or m.group(0) == "f.f.f.f":
            return None
        return m.group(0)

    def _set_power(self, state):
        if state:
            self.power, self.power_at = state, time.time()

    # ------------------------------------------------------------ actions
    def wake(self):
        """TV on + switch its input to the Pi (Image View On + Active Source). Blocking."""
        self._ensure()
        self.run("-s", "--to", "0", "--image-view-on")
        pa = self.phys_addr()
        for _ in range(5):  # some TVs only report the address once they are on
            if pa:
                break
            time.sleep(1)
            pa = self.phys_addr()
        if pa:
            self.run("-s", "--to", "0", "--active-source", f"phys-addr={pa}")
        self._set_power("on")

    def standby(self):
        self._ensure()
        self.run("-s", "--to", "0", "--standby")
        self._set_power("standby")

    def query_power(self):
        """Asks the TV whether it is on. Returns 'on', 'standby' or None."""
        self._ensure()
        out = self.run("-s", "-r", "--to", "0", "--give-device-power-status")
        state = None
        for msg in _parse_raw(out):
            if len(msg) >= 3 and msg[1] == OP_REPORT_POWER:
                state = POWER.get(msg[2])
        if state is None:
            m = re.search(r"pwr-state:\s*([\w-]+)", out)
            if m:
                state = "on" if m.group(1).startswith(("on", "to-on")) else "standby"
        self._set_power(state)
        return state

    def background(self, fn, queue=False):
        """Runs a CEC action without making the caller wait. If one is still running it is
        skipped (automatic wake-ups), or waits its turn (queue=True: what the user asked for)."""
        if not available():
            return False

        def go():
            if not (self.busy.acquire(timeout=30) if queue else self.busy.acquire(blocking=False)):
                return
            try:
                fn()
            except Exception as e:  # noqa: BLE001
                print("CEC action failed:", e, flush=True)
            finally:
                self.busy.release()
        threading.Thread(target=go, daemon=True).start()
        return True

    def request(self, action):
        """'on' or 'off' asked by the user: runs in the background, state updates right away."""
        self._set_power("on" if action == "on" else "standby")
        return self.background(self.wake if action == "on" else self.standby, queue=True)

    def on_play(self):
        """Something was cast or an app was opened."""
        if WAKE_ON_CAST and available():
            self.background(self.wake)

    def state(self):
        return {"cec": available(), "tv_power": self.power if available() else None}

    # ------------------------------------------------------------ the TV remote
    def start(self):
        if not ENABLED:
            return
        threading.Thread(target=self._supervise, daemon=True, name="cec").start()
        threading.Thread(target=self._poll, daemon=True, name="cec-poll").start()

    def _poll(self):
        while True:
            time.sleep(POLL_SECONDS)
            if available() and not self.busy.locked():
                try:
                    self.query_power()
                except Exception as e:  # noqa: BLE001
                    print("CEC power check failed:", e, flush=True)

    def _supervise(self):
        delay = 5
        while True:
            if not available():
                time.sleep(30)  # cec-ctl not installed or no TV/adapter yet
                continue
            started = time.time()
            try:
                self.configure()
                if not KEYS:
                    return
                self.proc = subprocess.Popen(CMD + ["-d", DEVICE, "-s", "-r", "-W"], stdout=subprocess.PIPE,
                                             stderr=subprocess.DEVNULL, text=True, bufsize=1)
                print("CEC: listening to the TV remote on", DEVICE, flush=True)
                for line in self.proc.stdout:
                    for msg in _parse_raw(line):
                        try:
                            self.handle(msg)
                        except Exception as e:  # noqa: BLE001
                            print("CEC key failed:", e, flush=True)
                self.proc.wait()
                print(f"CEC listener exited ({self.proc.returncode}); restarting", flush=True)
            except Exception as e:  # noqa: BLE001
                print("CEC listener failed:", e, flush=True)
            delay = 5 if time.time() - started > 60 else min(delay * 2, 300)
            self.configured = False
            time.sleep(delay)

    def _reply(self, *args):
        threading.Thread(target=self.run, args=args, daemon=True).start()

    def handle(self, msg):
        """One received CEC message: [header, opcode, operands...]."""
        if len(msg) < 2:
            return
        src, op = msg[0] >> 4, msg[1]
        if op == OP_UCP and len(msg) >= 3:
            self._set_power("on")
            key = UI_KEYS.get(msg[2])
            if key:
                press(key)
        elif op == OP_STANDBY:
            self._set_power("standby")
        elif op == OP_REPORT_POWER and len(msg) >= 3 and src == 0:
            self._set_power(POWER.get(msg[2]))
        elif op in (OP_REQUEST_ACTIVE_SOURCE, OP_SET_STREAM_PATH, OP_ACTIVE_SOURCE) and src == 0:
            self._set_power("on")
        elif op == OP_GIVE_POWER:  # the TV asks before sending keys; we are always on
            self._reply("-s", "--to", str(src), "--report-power-status", "pwr-state=0")
        elif op == OP_MENU_REQUEST:  # tells the TV we take the remote keys
            self._reply("-s", "--to", str(src), "--menu-status", "menu-state=activated")


def press(key):
    """Maps a TV remote button to Kiek's own remote actions."""
    import core  # imported here: core imports this module
    web = core.screen() == "web"
    if key in ("up", "down", "left", "right", "home", "back"):
        return core.tv_key(key)
    if key == "select":
        return core.tv_key("enter")
    if web:  # Netflix & co. use the keyboard
        k = {"play": "space", "pause": "space", "toggle": "space",
             "rewind": "left", "fastforward": "right"}.get(key)
        return core.tv_key(k) if k else None
    if key in ("play", "pause", "toggle", "stop", "next", "prev"):
        return core.control(key)
    if key in ("rewind", "fastforward"):
        return core.control("seek", -10 if key == "rewind" else 30)


cec = Cec()
