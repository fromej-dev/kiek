"""Test harness for the Pi app.

core.py reads its settings from the environment at import time, so they are
set here before anything imports it. mpv is replaced by FakeMpv, which speaks
mpv's JSON IPC on a Unix socket; the virtual keyboard by FakeInput.
"""
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="kiek-test-"))

TOKEN = "s3cret"
os.environ.update({
    "KIEK_NO_SPAWN": "1",
    "KIEK_TV_UI": "1",
    "KIEK_BROWSER": "fake-chrome",  # any name that isn't firefox = Chrome mode
    "KIEK_KIOSK": "",               # no cage needed
    "KIEK_DATA": str(_TMP / "data"),
    "KIEK_SOCKET": str(_TMP / "mpv.sock"),
    "KIEK_UPDATE_DIR": str(_TMP / "no-updater"),
    "KIEK_TOKEN": TOKEN,
    "KIEK_PORT": "8080",
})
sys.path.insert(0, str(ROOT / "kiek"))

import core  # noqa: E402
import server  # noqa: E402


class FakeMpv:
    """Just enough of mpv's JSON IPC to drive Kiek."""

    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.reset()
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.bind(path)
        self.sock.listen(16)
        self.running = True
        threading.Thread(target=self._serve, daemon=True).start()

    def reset(self):
        with self.lock:
            self.commands = []
            self.playlist = []  # [{"filename": ..., "title": ...}]
            self.pos = -1
            self.props = {"pause": False, "volume": 100.0, "mute": False, "time-pos": None,
                          "duration": None, "paused-for-cache": False, "sub": "auto", "audio": "auto"}

    # -- helpers
    def current(self):
        return self.playlist[self.pos] if 0 <= self.pos < len(self.playlist) else None

    def sent(self, name):
        return [c for c in self.commands if c[0] == name]

    def _get(self, prop):
        cur = self.current()
        if prop == "idle-active":
            return cur is None
        if prop == "playlist":
            return [dict(it, current=(i == self.pos)) for i, it in enumerate(self.playlist)]
        if prop == "playlist-count":
            return len(self.playlist)
        if prop == "playlist-pos":
            return self.pos
        if prop == "path":
            return cur["filename"] if cur else None
        if prop == "media-title":
            return (cur.get("title") or cur["filename"]) if cur else None
        if prop == "vid":
            return 1 if cur else False
        if prop in self.props:
            return self.props[prop]
        raise KeyError(prop)

    def _run(self, cmd):
        name, args = cmd[0], cmd[1:]
        pl = self.playlist
        if name == "get_property":
            try:
                return self._get(args[0])
            except KeyError:
                raise LookupError("property unavailable")
        if name == "set_property":
            self.props[args[0]] = args[1]
        elif name == "loadfile":
            flag = args[1] if len(args) > 1 else "replace"
            if flag == "replace":
                pl[:] = [{"filename": args[0]}]
                self.pos = 0
            else:
                pl.append({"filename": args[0]})
                if self.pos < 0:
                    self.pos = len(pl) - 1
        elif name == "stop":
            pl.clear()
            self.pos = -1
        elif name == "cycle":
            if isinstance(self.props.get(args[0]), bool):
                self.props[args[0]] = not self.props[args[0]]
        elif name == "add":
            self.props[args[0]] = self.props.get(args[0], 0) + args[1]
        elif name == "playlist-next":
            self.pos = self.pos + 1 if self.pos + 1 < len(pl) else -1
        elif name == "playlist-prev":
            self.pos = max(0, self.pos - 1)
        elif name == "playlist-play-index":
            self.pos = int(args[0])
        elif name == "playlist-remove":
            del pl[int(args[0])]
        elif name == "playlist-clear":
            cur = self.current()
            pl[:] = [cur] if cur else []
            self.pos = 0 if cur else -1
        elif name == "playlist-move":
            item = pl.pop(int(args[0]))
            pl.insert(int(args[1]), item)
        elif name in ("seek", "show-text"):
            pass
        else:
            raise LookupError("invalid parameter")
        return None

    def _serve(self):
        while self.running:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self._client, args=(conn,), daemon=True).start()

    def _client(self, conn):
        buf = b""
        with conn:
            while True:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    msg = json.loads(line)
                    cmd = msg["command"]
                    with self.lock:
                        if cmd[0] != "get_property":
                            self.commands.append(cmd)
                        try:
                            reply = {"data": self._run(cmd), "error": "success"}
                        except LookupError as e:
                            reply = {"error": str(e).strip("'")}
                    reply["request_id"] = msg.get("request_id", 0)
                    # an event line first, like real mpv sends, to check it is skipped
                    conn.sendall(b'{"event":"property-change"}\n' + json.dumps(reply).encode() + b"\n")

    def close(self):
        self.running = False
        self.sock.close()
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass


class FakeInput:
    """Stands in for the uinput keyboard/mouse."""

    def __init__(self):
        self.events = []

    def move(self, dx, dy):
        self.events.append(("move", dx, dy))

    def click(self, button="left", double=False):
        self.events.append(("click", button, double))

    def scroll(self, dy=0, dx=0):
        self.events.append(("scroll", dy, dx))

    def key(self, name):
        self.events.append(("key", name))

    def type(self, text):
        self.events.append(("type", text))
        return sum(1 for ch in text if ord(ch) > 127)


class Client:
    def __init__(self, base):
        self.base = base

    def request(self, method, path, body=None, headers=None, raw=None):
        headers = dict(headers or {})
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                code, hdrs, payload = r.status, r.headers, r.read()
        except urllib.error.HTTPError as e:
            code, hdrs, payload = e.code, e.headers, e.read()
        try:
            parsed = json.loads(payload) if payload else None
        except ValueError:
            parsed = payload
        return code, parsed, hdrs

    def get(self, path, **kw):
        return self.request("GET", path, **kw)

    def post(self, path, body=None, **kw):
        return self.request("POST", path, body=body, **kw)


@pytest.fixture(scope="session")
def fake_mpv():
    m = FakeMpv(os.environ["KIEK_SOCKET"])
    yield m
    m.close()


@pytest.fixture(scope="session")
def http_server():
    core.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    httpd.daemon_threads = True
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    yield httpd
    httpd.shutdown()
    httpd.server_close()
    shutil.rmtree(_TMP, ignore_errors=True)


@pytest.fixture
def fake_input(monkeypatch):
    fi = FakeInput()
    monkeypatch.setattr(core, "tv_input", fi)
    return fi


@pytest.fixture(autouse=True)
def _clean_state(request):
    """Every test starts on the home screen with an empty player and history."""
    core.tv.current = core.HOME_URL
    core.power.off = False
    with core.history.lock:
        core.history.items = []
    with core.spotify.lock:
        core.spotify._clear()
        core.spotify._forget_refusals()
    if "fake_mpv" in request.fixturenames or "client" in request.fixturenames:
        request.getfixturevalue("fake_mpv").reset()
    yield


@pytest.fixture
def client(http_server, fake_mpv, fake_input):
    return Client(f"http://127.0.0.1:{http_server.server_address[1]}")
