"""Live updates for /api/events (Server-Sent Events).

One shared sampler thread runs while at least one client is listening. It is
woken right away by mpv property changes (a second IPC connection that uses
observe_property) and otherwise checks every second, so changes that mpv
doesn't report (the TV browser moving to another site) still arrive. It diffs
the status, the recent list and the home screen apps and fans out only what changed to every client.

The playback position alone does not cause an event: every status event
carries `position` plus `ts` (server time), and clients count forward while
playing. A new event is sent when the position jumps (a seek) or drifts.
"""
import json
import socket
import threading
import time

import core

# mpv properties whose changes wake the sampler (time-pos is left out on purpose)
WATCH = ["pause", "volume", "mute", "idle-active", "media-title", "path", "duration",
         "paused-for-cache", "playlist-count", "playlist-pos", "vid", "seeking"]
TICK = 1.0          # check at least this often while clients listen
MIN_GAP = 0.25      # coalesce bursts of mpv changes (a file loading changes many)
DRIFT = 2.5         # seconds the real position may differ from the counted one


def full_status():
    """What /api/status sends (minus the TV-only pairing fields): player state plus HDMI-CEC."""
    return dict(core.status(), **core.cec.state())


def apps_payload():
    """The home screen apps in order, plus the built-in ones that were hidden."""
    import apps
    return {"ok": True, "items": core.load_apps(), "hidden": apps.hidden_apps()}


def encode(event, data):
    return f"event: {event}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n".encode()


def stamped(status):
    return dict(status, ts=round(time.time(), 3))


def _without_positions(s):
    out = {k: v for k, v in s.items() if k != "position"}
    if out.get("web_media"):
        out["web_media"] = {k: v for k, v in out["web_media"].items() if k != "position"}
    return out


def _drifted(old, new, duration, moving, elapsed):
    """The position jumped (a seek) or drifted from the one clients count forward."""
    old, new = old or 0, new or 0
    expected = old + elapsed if moving else old
    if duration:
        expected = min(expected, duration)
    return abs(new - expected) > (DRIFT if moving else 0.5)


class Subscriber:
    """One listening client. Keeps only the newest message per event type, so a
    slow client never builds up a backlog."""

    def __init__(self):
        self.cond = threading.Condition()
        self.pending = {}

    def put(self, event, payload):
        with self.cond:
            self.pending.pop(event, None)
            self.pending[event] = payload
            self.cond.notify()

    def take(self, timeout):
        with self.cond:
            if not self.pending:
                self.cond.wait(timeout)
            out = list(self.pending.values())
            self.pending.clear()
            return out


class Hub:
    def __init__(self):
        self.lock = threading.Lock()
        self.subs = set()
        self.running = False
        self.gen = 0  # bumped each time the threads start, so stale ones stop
        self.wake = threading.Event()
        self.last, self.last_t = None, 0.0  # the status clients were last sent
        self.hist = None                    # ... and the recent list (as JSON)
        self.apps = None                    # ... and the home screen apps (as JSON)

    # ------------------------------------------------------------ clients
    def subscribe(self):
        sub = Subscriber()
        with self.lock:
            self.subs.add(sub)
            if not self.running:
                self.running = True
                self.gen += 1
                threading.Thread(target=self._sample, daemon=True, name="kiek-events").start()
                threading.Thread(target=self._observe, args=(self.gen,), daemon=True,
                                 name="kiek-mpv-observe").start()
        return sub

    def unsubscribe(self, sub):
        with self.lock:
            self.subs.discard(sub)

    def seed(self, status, when, items, apps):
        """A new client got these; the sampler diffs against them."""
        with self.lock:
            if self.last is None:
                self.last, self.last_t = status, when
            if self.hist is None:
                self.hist = json.dumps(items, sort_keys=True)
            if self.apps is None:
                self.apps = json.dumps(apps, sort_keys=True)

    def _listening(self, gen):
        with self.lock:
            return bool(self.subs) and gen == self.gen

    def _broadcast(self, payload):
        with self.lock:
            subs = list(self.subs)
        for s in subs:
            s.put(payload[:payload.index(b"\n")], payload)

    # ------------------------------------------------------------ sampler
    def _sample(self):
        while True:
            with self.lock:
                if not self.subs:
                    self.running = False
                    self.last = self.hist = self.apps = None
                    return
            if self.wake.wait(TICK):
                time.sleep(MIN_GAP)  # let related changes arrive together
            self.wake.clear()
            try:
                s = full_status()
                now = time.time()
                with self.lock:
                    changed = self._changed(self.last, self.last_t, s, now)
                    if changed:
                        self.last, self.last_t = s, now
                if changed:
                    self._broadcast(encode("status", stamped(s)))
                items = core.history.list()
                key = json.dumps(items, sort_keys=True)
                with self.lock:
                    changed, self.hist = key != self.hist, key
                if changed:
                    self._broadcast(encode("history", {"ok": True, "items": items}))
                # apps added or removed from anywhere (share menu, remote, MCP)
                listed = apps_payload()
                key = json.dumps(listed, sort_keys=True)
                with self.lock:
                    changed, self.apps = key != self.apps, key
                if changed:
                    self._broadcast(encode("apps", listed))
            except Exception as e:  # noqa: BLE001 - never let the sampler die
                print(f"events: {e}", flush=True)
                time.sleep(1)

    @staticmethod
    def _changed(prev, prev_t, s, now):
        if prev is None:
            return True
        if _without_positions(prev) != _without_positions(s):
            return True
        moving = prev.get("player_ready") and not (prev.get("idle") or prev.get("paused") or prev.get("buffering"))
        if _drifted(prev.get("position"), s.get("position"), prev.get("duration"), moving, now - prev_t):
            return True
        pw, sw = prev.get("web_media") or {}, s.get("web_media") or {}  # a website's video (webmedia.py)
        return bool(pw) and _drifted(pw.get("position"), sw.get("position"), pw.get("duration"),
                                     not pw.get("paused"), now - prev_t)

    # ------------------------------------------------------------ mpv observer
    def _observe(self, gen):
        """Second IPC connection that only listens for mpv events."""
        while self._listening(gen):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(5)
            try:
                s.connect(core.SOCK)
                cmds = [{"command": ["observe_property", i + 1, p], "request_id": 900_000 + i}
                        for i, p in enumerate(WATCH)]
                s.sendall("".join(json.dumps(c) + "\n" for c in cmds).encode())
                buf = b""
                while self._listening(gen):
                    try:
                        chunk = s.recv(65536)
                    except socket.timeout:
                        continue
                    if not chunk:
                        break  # mpv restarted
                    buf += chunk
                    while b"\n" in buf:
                        line, buf = buf.split(b"\n", 1)
                        try:
                            msg = json.loads(line)
                        except ValueError:
                            continue
                        if msg.get("event"):  # property-change, seek, start-file, end-file, ...
                            self.wake.set()
            except OSError:
                pass
            finally:
                s.close()
            if self._listening(gen):
                time.sleep(2)  # mpv not up yet; the 1 s sampler covers the gap


hub = Hub()


def stream(handler):
    """Serves one /api/events client on its own request thread until it goes away."""
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("X-Accel-Buffering", "no")
    handler.end_headers()
    handler.close_connection = True
    sub = hub.subscribe()
    try:
        s, items, listed = full_status(), core.history.list(), apps_payload()
        hub.seed(s, time.time(), items, listed)
        first = b"retry: 3000\n\n" + encode("status", stamped(s))
        first += encode("history", {"ok": True, "items": items})
        first += encode("apps", listed)
        handler.wfile.write(first)
        while True:
            msgs = sub.take(15)
            handler.wfile.write(b"".join(msgs) if msgs else b": ping\n\n")
            handler.wfile.flush()
    except OSError:  # BrokenPipe / ConnectionReset: the client left
        pass
    finally:
        hub.unsubscribe(sub)
