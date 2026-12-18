"""What plays on websites in the TV browser (webmedia.py)."""
import base64
import hashlib
import json
import socket
import struct
import threading

import core
import events
import webmedia


def test_summarize_media_session():
    raw = {"title": "Song", "artist": "Band", "album": "LP", "artwork": "https://i/x.jpg",
           "has_media": True, "paused": False, "position": 12.34, "duration": 200, "has_video": False}
    m = webmedia.summarize(raw, "https://open.spotify.com/")
    assert m == {"title": "Song", "artist": "Band", "album": "LP", "artwork": "https://i/x.jpg",
                 "paused": False, "position": 12.3, "duration": 200.0, "has_video": False}


def test_summarize_nothing_plays():
    assert webmedia.summarize(None, "u") is None
    assert webmedia.summarize({"has_media": False, "page_title": "Netflix"}, "u") is None


def test_summarize_netflix_player_title_and_memory():
    raw = {"has_media": True, "player_title": "Dark", "player_subtitle": "S1:E1 Secrets",
           "page_title": "Netflix", "has_video": True, "duration": 3000}
    m = webmedia.summarize(raw, "https://www.netflix.com/watch/1")
    assert m["title"] == "Dark" and m["artist"] == "S1:E1 Secrets" and m["has_video"]
    # the player bar hid: the page title says only "Netflix", so the remembered title is kept
    raw = {"has_media": True, "page_title": "Netflix", "has_video": True}
    assert webmedia.summarize(raw, "https://www.netflix.com/watch/1", "Dark")["title"] == "Dark"


def test_page_title_cleanup():
    assert webmedia._clean_title("(3) Never Gonna Give You Up - YouTube") == "Never Gonna Give You Up"
    assert webmedia._clean_title("YouTube") == ""


def test_no_data_urls_as_artwork():
    m = webmedia.summarize({"has_media": True, "title": "x", "artwork": "data:image/png;base64,AA"}, "u")
    assert m["artwork"] == ""


# ---------------------------------------------------------------- the WebSocket client
def _fake_devtools(answer):
    """A one-shot DevTools WebSocket that answers Runtime.evaluate with `answer`."""
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    seen = {}

    def serve():
        conn, _ = srv.accept()
        f = conn.makefile("rb")
        head = b""
        while not head.endswith(b"\r\n\r\n"):
            head += f.read(1)
        seen["head"] = head.decode()
        key = [ln.split(": ")[1] for ln in head.decode().split("\r\n") if ln.lower().startswith("sec-websocket-key")][0]
        acc = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
        conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        fin, op, data = webmedia._read_frame(f)
        seen["request"] = json.loads(data)
        conn.sendall(b"\x89\x00")  # a ping first
        for msg in ({"method": "Some.event"}, {"id": 1, "result": {"result": {"value": answer}}}):
            body = json.dumps(msg).encode()
            n = len(body)
            hdr = bytes([0x81]) + (bytes([n]) if n < 126 else bytes([126]) + struct.pack(">H", n))
            conn.sendall(hdr + body)
        # Wait until the client hangs up: closing now could reset the connection before its
        # pong (the answer to the ping) arrives, and the client would see that as an error.
        conn.settimeout(5)
        try:
            while conn.recv(1024):
                pass
        except OSError:
            pass
        conn.close()
        srv.close()

    threading.Thread(target=serve, daemon=True).start()
    return f"ws://127.0.0.1:{srv.getsockname()[1]}/devtools/page/ABC", seen


def test_evaluate_over_websocket():
    big = {"title": "x" * 300}  # longer than 125 bytes: the 16-bit length form
    ws, seen = _fake_devtools(big)
    assert webmedia.evaluate(ws, "1+1") == big
    assert seen["request"]["method"] == "Runtime.evaluate"
    assert seen["request"]["params"]["expression"] == "1+1"
    assert "GET /devtools/page/ABC " in seen["head"] and "origin" not in seen["head"].lower()


# ---------------------------------------------------------------- in /api/status
def test_status_shows_website_media(client, monkeypatch):
    media = {"title": "Dark", "artist": "", "album": "", "artwork": "", "paused": False,
             "position": 5.0, "duration": 3000.0, "has_video": True}
    monkeypatch.setattr(core.web_media, "now_playing", lambda: media)
    client.post("/api/browser", {"url": "https://www.netflix.com/watch/1"})
    s = client.get("/api/status")[1]
    assert s["screen"] == "web" and s["web_media"] == media
    assert s["idle"] is True  # the touchpad stays: mpv isn't playing


def test_no_website_media_on_home(client, monkeypatch):
    monkeypatch.setattr(core.web_media, "now_playing", lambda: {"title": "x"})
    assert "web_media" not in client.get("/api/status")[1]


def test_play_pause_goes_to_the_website(client, fake_mpv, monkeypatch):
    calls = []
    monkeypatch.setattr(core.web_media, "control", lambda a: calls.append(a) or True)
    client.post("/api/browser", {"url": "https://www.netflix.com/watch/1"})
    assert client.post("/api/control", {"action": "toggle"})[0] == 200
    assert calls == ["toggle"] and not fake_mpv.sent("cycle")


def test_website_position_counts_forward_without_events():
    prev = {"screen": "web", "web_media": {"title": "a", "position": 10.0, "duration": 100, "paused": False}}
    now = {"screen": "web", "web_media": {"title": "a", "position": 12.0, "duration": 100, "paused": False}}
    assert not events.Hub._changed(prev, 0.0, now, 2.0)
    seek = {"screen": "web", "web_media": {"title": "a", "position": 60.0, "duration": 100, "paused": False}}
    assert events.Hub._changed(prev, 0.0, seek, 2.0)
    other = {"screen": "web", "web_media": {"title": "b", "position": 12.0, "duration": 100, "paused": False}}
    assert events.Hub._changed(prev, 0.0, other, 2.0)
