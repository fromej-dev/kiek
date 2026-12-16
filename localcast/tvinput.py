"""Virtual mouse and keyboard for the TV, via Linux uinput (standard library only).

Lets the phone remote move a pointer, click, scroll and type in the
full-screen browser, as if a USB mouse and keyboard were plugged in.
"""
import fcntl
import os
import struct
import threading
import time

EV_SYN, EV_KEY, EV_REL = 0x00, 0x01, 0x02
SYN_REPORT = 0
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0x00, 0x01, 0x06, 0x08
BTN = {"left": 0x110, "right": 0x111, "middle": 0x112}

UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
BUS_USB = 0x03

KEY = {
    "esc": 1, "backspace": 14, "tab": 15, "enter": 28, "ctrl": 29, "shift": 42,
    "alt": 56, "space": 57, "f": 33, "f5": 63, "f11": 87,
    "home": 102, "up": 103, "pageup": 104, "left": 105, "right": 106, "end": 107,
    "down": 108, "pagedown": 109, "delete": 111,
}
# US keyboard layout: character -> (keycode, needs shift)
_rows = {
    "1234567890-=": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13],
    "!@#$%^&*()_+": [2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13],
    "qwertyuiop[]": [16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27],
    "QWERTYUIOP{}": [16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27],
    "asdfghjkl;'`": [30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41],
    'ASDFGHJKL:"~': [30, 31, 32, 33, 34, 35, 36, 37, 38, 39, 40, 41],
    "\\zxcvbnm,./": [43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53],
    "|ZXCVBNM<>?": [43, 44, 45, 46, 47, 48, 49, 50, 51, 52, 53],
}
CHARS = {" ": (57, False), "\n": (28, False), "\t": (15, False)}
for i, (chars, codes) in enumerate(_rows.items()):
    shifted = i % 2 == 1
    for ch, code in zip(chars, codes):
        CHARS[ch] = (code, shifted)

# input_event on 64-bit Linux: struct timeval (2 longs), u16 type, u16 code, s32 value
EVENT = struct.Struct("llHHi")


class _Device:
    def __init__(self, name, evbits, keybits=(), relbits=()):
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        for ev in evbits:
            fcntl.ioctl(self.fd, UI_SET_EVBIT, ev)
        for k in keybits:
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, k)
        for r in relbits:
            fcntl.ioctl(self.fd, UI_SET_RELBIT, r)
        # legacy struct uinput_user_dev: name[80], input_id, ff_effects_max, abs arrays
        dev = struct.pack("80sHHHHI", name.encode()[:79], BUS_USB, 0x1209, 0xC457, 1, 0)
        dev += b"\0" * (4 * 64 * 4)
        os.write(self.fd, dev)
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        time.sleep(0.3)  # give the compositor a moment to pick the device up

    def emit(self, events):
        data = b"".join(EVENT.pack(0, 0, t, c, v) for t, c, v in events)
        data += EVENT.pack(0, 0, EV_SYN, SYN_REPORT, 0)
        os.write(self.fd, data)

    def close(self):
        try:
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)


class TvInput:
    def __init__(self):
        self.lock = threading.Lock()
        self.mouse = None
        self.kbd = None

    def _ensure(self):
        if self.mouse is None:
            self.mouse = _Device(
                "Local.Cast touchpad",
                [EV_KEY, EV_REL],
                keybits=BTN.values(),
                relbits=[REL_X, REL_Y, REL_WHEEL, REL_HWHEEL],
            )
        if self.kbd is None:
            codes = set(KEY.values()) | {c for c, _ in CHARS.values()}
            self.kbd = _Device("Local.Cast keyboard", [EV_KEY], keybits=sorted(codes))

    def move(self, dx, dy):
        with self.lock:
            self._ensure()
            self.mouse.emit([(EV_REL, REL_X, int(dx)), (EV_REL, REL_Y, int(dy))])

    def click(self, button="left", double=False):
        code = BTN.get(button, BTN["left"])
        with self.lock:
            self._ensure()
            for _ in range(2 if double else 1):
                self.mouse.emit([(EV_KEY, code, 1)])
                time.sleep(0.02)
                self.mouse.emit([(EV_KEY, code, 0)])
                time.sleep(0.05)

    def scroll(self, dy=0, dx=0):
        with self.lock:
            self._ensure()
            ev = []
            if dy:
                ev.append((EV_REL, REL_WHEEL, int(dy)))
            if dx:
                ev.append((EV_REL, REL_HWHEEL, int(dx)))
            if ev:
                self.mouse.emit(ev)

    def key(self, name):
        """Press a named key or a combo like 'alt+left' or 'ctrl+l'."""
        parts = [p.strip().lower() for p in name.split("+")]
        codes = []
        for p in parts:
            if p in KEY:
                codes.append(KEY[p])
            elif len(p) == 1 and p in CHARS:
                codes.append(CHARS[p][0])
            else:
                raise ValueError(f"unknown key {p!r}")
        with self.lock:
            self._ensure()
            for c in codes:
                self.kbd.emit([(EV_KEY, c, 1)])
            for c in reversed(codes):
                self.kbd.emit([(EV_KEY, c, 0)])

    def type(self, text):
        skipped = 0
        with self.lock:
            self._ensure()
            for ch in text:
                if ch not in CHARS:
                    skipped += 1
                    continue
                code, shift = CHARS[ch]
                ev = [(EV_KEY, KEY["shift"], 1)] if shift else []
                ev += [(EV_KEY, code, 1)]
                self.kbd.emit(ev)
                up = [(EV_KEY, code, 0)] + ([(EV_KEY, KEY["shift"], 0)] if shift else [])
                self.kbd.emit(up)
                time.sleep(0.008)
        return skipped
