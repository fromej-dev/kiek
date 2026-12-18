"""The HTTP API in server.py, driven against a fake mpv."""
import pytest

import core
import server
from conftest import TOKEN

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.fixture
def remote(monkeypatch):
    """Pretend requests come from another device on the network (not localhost)."""
    monkeypatch.setattr(server.Handler, "_local", lambda self: False)


# ---------------------------------------------------------------- info / status
def test_info(client):
    code, body, _ = client.get("/api/info")
    assert code == 200
    assert body["ok"] is True and body["name"] == "Kiek"
    assert body["tv_ui"] is True
    assert len(body["id"]) == 12
    assert body["address"].startswith("http://") and body["address"].endswith(":8080")


def test_status_home(client):
    code, body, _ = client.get("/api/status")
    assert code == 200
    assert body["screen"] == "home"
    assert body["player_ready"] is True and body["idle"] is True
    assert body["playlist"] == []
    assert body["volume"] == 100


def test_status_without_player(client, fake_mpv, monkeypatch):
    monkeypatch.setattr(core, "SOCK", fake_mpv.path + ".missing")
    code, body, _ = client.get("/api/status")
    assert code == 200
    assert body["player_ready"] is False and body["playlist"] == []


def test_status_playing(client):
    client.post("/api/cast", {"url": YT})
    code, body, _ = client.get("/api/status")
    assert body["screen"] == "player"
    assert body["idle"] is False and body["has_video"] is True
    assert body["title"] == YT
    assert body["thumb"] == "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"
    assert body["playlist"] == [{"index": 0, "title": YT, "current": True}]


def test_unknown_paths(client):
    assert client.get("/api/nope")[0] == 404
    assert client.post("/api/nope", {})[0] == 404
    assert client.get("/mcp")[0] == 405


def test_static_files(client):
    code, body, hdrs = client.get("/manifest.json")
    assert code == 200 and hdrs["Content-Type"] == "application/manifest+json"
    code, body, hdrs = client.get("/")
    assert code == 200 and hdrs["Content-Type"].startswith("text/html")
    code, body, _ = client.get("/apps.json")
    assert code == 200 and any(a["name"] == "Netflix" for a in body)


# ---------------------------------------------------------------- cast
def test_cast_plays_in_player(client, fake_mpv):
    code, body, _ = client.post("/api/cast", {"url": YT})
    assert code == 200
    assert body == {"ok": True, "url": YT, "screen": "player"}
    assert ["loadfile", YT, "replace"] in fake_mpv.commands
    assert ["set_property", "pause", False] in fake_mpv.commands
    assert core.history.list()[0]["url"] == YT


def test_cast_extracts_url_from_shared_text(client, fake_mpv):
    code, body, _ = client.post("/api/cast", {"text": f"Look at this: {YT}. Fun!"})
    assert code == 200 and body["url"] == YT


def test_cast_form_and_plain_text_bodies(client):
    code, body, _ = client.post("/api/cast", raw=f"url={YT}".encode().replace(b"&", b"%26"),
                                headers={"Content-Type": "application/x-www-form-urlencoded"})
    assert code == 200 and body["url"] == YT
    code, body, _ = client.post("/api/cast", raw=f"hey {YT}".encode(), headers={"Content-Type": "text/plain"})
    assert code == 200 and body["url"] == YT


def test_cast_without_link(client, fake_mpv):
    code, body, _ = client.post("/api/cast", {"text": "no link"})
    assert code == 400 and body["ok"] is False
    assert fake_mpv.commands == []


def test_cast_bad_json(client):
    code, body, _ = client.post("/api/cast", raw=b"{nope", headers={"Content-Type": "application/json"})
    assert code == 400 and body["ok"] is False


def test_cast_netflix_opens_browser(client, fake_mpv):
    url = "https://www.netflix.com/watch/80100172"
    code, body, _ = client.post("/api/cast", {"url": url})
    assert code == 200 and body["screen"] == "web"
    assert core.tv.current == url
    assert ["stop"] in fake_mpv.commands
    assert not fake_mpv.sent("loadfile")
    code, st, _ = client.get("/api/status")
    assert st["screen"] == "web" and st["web_url"] == url
    item = core.history.list()[0]
    assert item["kind"] == "site" and item["title"] == "netflix.com"


def test_cast_mode_browser_forces_browser(client, fake_mpv):
    code, body, _ = client.post("/api/cast", {"url": "https://example.com/page", "mode": "browser"})
    assert code == 200 and body["screen"] == "web"


def test_cast_leaves_website_first(client, fake_mpv):
    core.tv.current = "https://www.netflix.com/browse"
    code, body, _ = client.post("/api/cast", {"url": YT})
    assert code == 200 and body["screen"] == "player"
    assert core.tv.current == core.HOME_URL


def test_cast_queue_and_next(client, fake_mpv):
    client.post("/api/cast", {"url": "https://example.com/1.mp4"})
    client.post("/api/cast", {"url": "https://example.com/2.mp4", "mode": "queue"})
    client.post("/api/cast", {"url": "https://example.com/3.mp4", "mode": "next"})
    names = [p["filename"] for p in fake_mpv.playlist]
    assert names == ["https://example.com/1.mp4", "https://example.com/3.mp4", "https://example.com/2.mp4"]
    assert fake_mpv.pos == 0


def test_cast_browser_link_in_plain_mode(client, monkeypatch):
    monkeypatch.setattr(core.tv, "enabled", False)
    code, body, _ = client.post("/api/cast", {"url": "https://www.netflix.com/browse"})
    assert code == 400 and "browser" in body["error"]
    assert client.get("/api/status")[1]["screen"] == "plain"


def test_player_not_running_gives_503(client, fake_mpv, monkeypatch):
    monkeypatch.setattr(core, "SOCK", fake_mpv.path + ".missing")
    code, body, _ = client.post("/api/cast", {"url": YT})
    assert code == 503


# ---------------------------------------------------------------- control
@pytest.mark.parametrize("action, value, cmd", [
    ("toggle", None, ["cycle", "pause"]),
    ("pause", None, ["set_property", "pause", True]),
    ("play", None, ["set_property", "pause", False]),
    ("stop", None, ["stop"]),
    ("next", None, ["playlist-next", "force"]),
    ("prev", None, ["playlist-prev", "force"]),
    ("seek", -10, ["seek", -10.0, "relative"]),
    ("seekto", "42", ["seek", 42.0, "absolute"]),
    ("volume", 500, ["set_property", "volume", 130]),
    ("volume", -5, ["set_property", "volume", 0]),
    ("volrel", 5, ["add", "volume", 5.0]),
    ("mute", None, ["cycle", "mute"]),
    ("subs", None, ["cycle", "sub"]),
    ("audio", None, ["cycle", "audio"]),
    ("clear", None, ["playlist-clear"]),
])
def test_control(client, fake_mpv, action, value, cmd):
    client.post("/api/cast", {"url": "https://example.com/1.mp4"})
    client.post("/api/cast", {"url": "https://example.com/2.mp4", "mode": "queue"})
    fake_mpv.commands.clear()
    code, body, _ = client.post("/api/control", {"action": action, "value": value})
    assert (code, body) == (200, {"ok": True})
    assert fake_mpv.commands == [cmd]


def test_control_playlist_index_and_remove(client, fake_mpv):
    for n in range(3):
        client.post("/api/cast", {"url": f"https://example.com/{n}.mp4", "mode": "queue"})
    assert client.post("/api/control", {"action": "playindex", "value": 2})[0] == 200
    assert fake_mpv.pos == 2
    assert client.post("/api/control", {"action": "remove", "value": 0})[0] == 200
    assert len(fake_mpv.playlist) == 2


def test_control_effects(client, fake_mpv):
    client.post("/api/cast", {"url": YT})
    client.post("/api/control", {"action": "toggle"})
    assert client.get("/api/status")[1]["paused"] is True
    client.post("/api/control", {"action": "volume", "value": 40})
    assert client.get("/api/status")[1]["volume"] == 40


@pytest.mark.parametrize("data", [{"action": "explode"}, {}, {"action": "seek", "value": "abc"}])
def test_control_bad_input(client, data):
    code, body, _ = client.post("/api/control", data)
    assert code == 400 and body["ok"] is False


# ---------------------------------------------------------------- youtube / keys / apps
def test_youtube_search(client, fake_mpv):
    code, body, _ = client.post("/api/youtube", {"query": " lofi beats "})
    assert (code, body) == (200, {"ok": True})
    assert ["loadfile", "ytdl://ytsearch1:lofi beats", "replace"] in fake_mpv.commands
    assert core.history.list()[0]["title"] == "YouTube: lofi beats"


def test_youtube_search_empty(client, fake_mpv):
    code, body, _ = client.post("/api/youtube", {"query": "  "})
    assert code == 400
    assert fake_mpv.commands == []


def test_key_in_player_controls_mpv(client, fake_mpv, fake_input):
    client.post("/api/cast", {"url": YT})
    fake_mpv.commands.clear()
    client.post("/api/key", {"key": "RIGHT"})
    assert fake_mpv.commands == [["seek", 30.0, "relative"]]
    assert fake_input.events == []


def test_key_on_web_goes_to_browser(client, fake_input):
    core.tv.current = "https://www.netflix.com/browse"
    client.post("/api/key", {"key": "volup"})
    client.post("/api/key", {"key": "back"})
    assert fake_input.events == [("key", "up"), ("key", "alt+left")]


def test_key_home(client):
    core.tv.current = "https://www.netflix.com/browse"
    assert client.post("/api/key", {"key": "home"})[0] == 200
    assert core.tv.current == core.HOME_URL


def test_open_app(client):
    code, _, _ = client.post("/api/app", {"name": "netflix"})
    assert code == 200 and core.tv.current == "https://www.netflix.com/browse"
    code, body, _ = client.post("/api/app", {"name": "nonexistent"})
    assert code == 400 and "Netflix" in body["error"]


def test_browser_open_and_close(client):
    code, body, _ = client.post("/api/browser", {"url": "https://www.primevideo.com"})
    assert code == 200 and core.tv.current == "https://www.primevideo.com"
    assert client.post("/api/browser", {"action": "close"})[0] == 200
    assert core.tv.current == core.HOME_URL


def test_history_and_replay(client, fake_mpv):
    client.post("/api/cast", {"url": "https://example.com/1.mp4"})
    client.post("/api/cast", {"url": "https://example.com/2.mp4"})
    code, body, _ = client.get("/api/history")
    assert [i["url"] for i in body["items"]] == ["https://example.com/2.mp4", "https://example.com/1.mp4"]
    code, body, _ = client.post("/api/history/play", {"index": 1})
    assert code == 200 and body["screen"] == "player"
    assert fake_mpv.current()["filename"] == "https://example.com/1.mp4"
    assert client.post("/api/history/play", {"index": 9})[0] == 400


def test_input(client, fake_input):
    for d in ({"type": "move", "dx": 3, "dy": -2}, {"type": "click", "double": True},
              {"type": "scroll", "dy": 1}, {"type": "key", "key": "enter"}):
        assert client.post("/api/input", d)[0] == 200
    code, body, _ = client.post("/api/input", {"type": "text", "text": "héllo"})
    assert code == 200 and "warning" in body
    assert client.post("/api/input", {"type": "wiggle"})[0] == 400
    assert fake_input.events[:2] == [("move", 3, -2), ("click", "left", True)]


def test_input_needs_tv_browser(client, monkeypatch):
    monkeypatch.setattr(core.tv, "enabled", False)
    assert client.post("/api/input", {"type": "key", "key": "enter"})[0] == 409


def test_update_not_installed(client):
    code, body, _ = client.get("/api/update")
    assert code == 200 and body["available"] is False and body["state"] == "never"
    code, body, _ = client.post("/api/update", {})
    assert code == 400


# ---------------------------------------------------------------- upload
def _upload(client, data, name=None, **headers):
    if name is not None:
        headers["X-Filename"] = name
    return client.post("/api/upload", raw=data, headers=headers)


def test_upload_plays_file(client, fake_mpv):
    code, body, _ = _upload(client, b"\x00video" * 100, "holiday.mp4")
    assert (code, body) == (200, {"ok": True, "file": "holiday.mp4"})
    files = list(core.UPLOAD_DIR.glob("*_holiday.mp4"))
    assert len(files) == 1 and files[0].read_bytes() == b"\x00video" * 100
    assert fake_mpv.current()["filename"] == str(files[0])
    code, st, _ = client.get("/api/status")
    assert st["title"] == "holiday.mp4"
    assert core.history.list()[0]["kind"] == "file"


@pytest.mark.parametrize("sent, saved", [
    ("../../etc/passwd", "passwd"),
    ("%2E%2E%2Fsecret.mp4", "secret.mp4"),
    ("my%20video%20(1).mp4", "my video _1_.mp4"),
    ("a;b|c$d.mkv", "a_b_c_d.mkv"),
    ("%C3%A9t%C3%A9.mp4", "été.mp4"),
    ("", "upload.bin"),
    ("x" * 300 + ".mp4", "x" * 120),
])
def test_upload_sanitises_filename(client, sent, saved):
    code, body, _ = _upload(client, b"data", sent)
    assert code == 200 and body["file"] == saved
    assert list(core.UPLOAD_DIR.glob("*_" + saved))
    assert all(p.parent == core.UPLOAD_DIR for p in core.UPLOAD_DIR.rglob("*"))


def test_upload_same_name_twice_keeps_both(client):
    for data in (b"first", b"second"):
        assert _upload(client, data, "clip.mp4")[0] == 200
    assert sorted(p.read_bytes() for p in core.UPLOAD_DIR.glob("*_clip.mp4")) == [b"first", b"second"]


def test_upload_default_name(client):
    code, body, _ = _upload(client, b"data")
    assert code == 200 and body["file"] == "upload.bin"


def test_upload_empty_body(client, fake_mpv):
    code, body, _ = _upload(client, b"", "empty.mp4")
    assert code == 400 and body["error"] == "empty upload"
    assert not list(core.UPLOAD_DIR.glob("*_empty.mp4"))
    assert not fake_mpv.sent("loadfile")


def test_upload_queue_mode(client, fake_mpv):
    client.post("/api/cast", {"url": YT})
    code, _, _ = _upload(client, b"data", "next.mp4", **{"X-Mode": "queue"})
    assert code == 200 and len(fake_mpv.playlist) == 2


# ---------------------------------------------------------------- token
def test_local_requests_need_no_token(client):
    assert client.get("/api/status")[0] == 200


@pytest.mark.parametrize("path", ["/api/status", "/api/history", "/api/update"])
def test_remote_get_needs_token(client, remote, path):
    code, body, _ = client.get(path)
    assert code == 401 and body["ok"] is False


def test_remote_post_needs_token(client, remote, fake_mpv):
    assert client.post("/api/cast", {"url": YT})[0] == 401
    assert client.post("/api/upload", raw=b"x", headers={"X-Filename": "a.mp4"})[0] == 401
    assert fake_mpv.commands == []
    assert not list(core.UPLOAD_DIR.glob("*_a.mp4"))


def test_remote_public_endpoints(client, remote):
    assert client.get("/api/info")[0] == 200
    assert client.get("/manifest.json")[0] == 200


@pytest.mark.parametrize("how", [
    {"headers": {"X-Kiek-Token": TOKEN}},
    {"headers": {"Authorization": f"Bearer {TOKEN}"}},
    {"query": f"?token={TOKEN}"},
])
def test_remote_with_token(client, remote, how):
    code, _, _ = client.get("/api/status" + how.get("query", ""), headers=how.get("headers"))
    assert code == 200


@pytest.mark.parametrize("headers", [
    {"X-Kiek-Token": "wrong"}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN},
])
def test_remote_with_wrong_token(client, remote, headers):
    assert client.get("/api/status", headers=headers)[0] == 401


def test_no_token_configured_allows_everyone(client, remote, monkeypatch):
    monkeypatch.setattr(server, "TOKEN", "")
    assert client.get("/api/status")[0] == 200


def test_events_push_home_screen_apps(client):
    """An app added from anywhere (here: straight into the store) reaches open pages live."""
    import socket
    import time

    import apps

    def events_until(sock, needle, timeout):
        buf, end = b"", time.time() + timeout
        while needle not in buf and time.time() < end:
            sock.settimeout(max(0.1, end - time.time()))
            try:
                chunk = sock.recv(65536)
            except socket.timeout:
                break
            if not chunk:
                break
            buf += chunk
        return buf

    port = int(client.base.rsplit(":", 1)[1])
    s = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        s.sendall(b"GET /api/events HTTP/1.1\r\nHost: localhost\r\n\r\n")
        first = events_until(s, b"event: apps", 5)
        assert b"event: apps" in first            # sent on connect, so a page coming back catches up
        before = apps.installed()
        apps._save(before + [{"id": "test-app", "name": "Test App", "url": "https://example.com/",
                              "color": "#123456", "kind": "bookmark"}])
        try:
            later = events_until(s, b"Test App", 5)
            assert b"event: apps" in later and b"Test App" in later
        finally:
            apps._save(before)
    finally:
        s.close()


# ---------------------------------------------------------------- home screen layout
@pytest.fixture
def clean_layout():
    import apps
    before = apps.installed()
    apps.LAYOUT.unlink(missing_ok=True)
    yield apps
    apps.LAYOUT.unlink(missing_ok=True)
    apps._save(before)


def _names(client):
    return [a["name"] for a in client.get("/apps.json")[1]]


def test_built_in_apps_have_ids(client, clean_layout):
    ids = [a["id"] for a in client.get("/apps.json")[1]]
    assert ids[:2] == ["netflix", "youtube"] and len(set(ids)) == len(ids)


def test_reorder_apps(client, clean_layout):
    clean_layout._save([{"id": "mine-1", "name": "Mine", "url": "https://mine.example/", "color": "#123456"}])
    assert _names(client)[-1] == "Mine"
    code, body, _ = client.post("/api/apps/order", {"ids": ["mine-1", "spotify", "bogus"]})
    assert code == 200 and body["ok"]
    names = _names(client)
    assert names[:3] == ["Mine", "Spotify", "Netflix"]        # the rest keeps its order after them
    assert len(names) == 7
    assert client.post("/api/apps/move", {"name": "netflix", "position": 1})[0] == 200
    assert _names(client)[:3] == ["Netflix", "Mine", "Spotify"]
    assert client.post("/api/apps/order", {"ids": "nope"})[0] == 400


def test_new_apps_go_at_the_end(client, clean_layout):
    client.post("/api/apps/order", {"ids": ["spotify"]})
    clean_layout._save([{"id": "new-1", "name": "New", "url": "https://new.example/", "color": "#123456"}])
    names = _names(client)
    assert names[0] == "Spotify" and names[-1] == "New"


def test_hide_and_restore_built_in_apps(client, clean_layout):
    code, body, _ = client.post("/api/apps/remove", {"id": "netflix"})
    assert (code, body) == (200, {"ok": True, "removed": "Netflix", "hidden": True})
    assert "Netflix" not in _names(client)
    assert [a["name"] for a in client.get("/api/apps/hidden")[1]["items"]] == ["Netflix"]
    client.post("/api/apps/remove", {"name": "Spotify"})
    core.open_app("Netflix")                                   # still opens by name
    code, body, _ = client.post("/api/apps/restore", {"name": "netflix"})
    assert body["restored"] == ["Netflix"] and "Netflix" in _names(client)
    assert client.post("/api/apps/restore", {"name": "YouTube"})[0] == 400   # not hidden
    assert client.post("/api/apps/restore", {})[1]["restored"] == ["Spotify"]
    assert client.get("/api/apps/hidden")[1]["items"] == []


def test_layout_survives_a_broken_file(client, clean_layout):
    clean_layout.LAYOUT.parent.mkdir(parents=True, exist_ok=True)
    clean_layout.LAYOUT.write_text("{not json")
    assert _names(client)[0] == "Netflix"


def test_tv_off_without_cec_blacks_out_and_wakes(client, fake_mpv, fake_input):
    """Off works without HDMI-CEC: playback stops, the home screen goes black, casting wakes it."""
    client.post("/api/cast", {"url": YT})
    core.sleep_timer.set(30)
    code, body, _ = client.post("/api/tv_power", {"action": "off"})
    assert code == 200 and body["power"] == "standby" and body["cec"] is False
    assert ["stop"] in fake_mpv.commands and core.sleep_timer.at is None
    assert client.get("/api/status")[1]["screen_off"] is True
    assert client.get("/api/tv_power")[1]["power"] == "standby"
    client.post("/api/cast", {"url": YT})
    assert "screen_off" not in client.get("/api/status")[1]


def test_tv_off_first_key_only_wakes(client, fake_input):
    core.tv.current = "https://www.netflix.com/browse"
    client.post("/api/tv_power", {"action": "off"})
    assert core.tv.current == core.HOME_URL
    client.post("/api/key", {"key": "right"})
    assert fake_input.events == [] and not core.power.off
    client.post("/api/key", {"key": "right"})
    assert fake_input.events == [("key", "right")]
    assert client.post("/api/tv_power", {"action": "dim"})[0] == 400


# ---------------------------------------------------------------- boot
def test_tv_shown_closes_the_boot_splash(client):
    core.tv.page_shown.clear()
    code, body, _ = client.post("/api/tv/shown", {})
    assert code == 200 and body == {"ok": True}
    assert core.tv.page_shown.is_set()


def test_tv_shown_only_from_the_pi(client, remote):
    core.tv.page_shown.clear()
    hdrs = {"Authorization": f"Bearer {TOKEN}"}
    code, body, _ = client.post("/api/tv/shown", {}, headers=hdrs)
    assert code == 403 and body["ok"] is False
    assert not core.tv.page_shown.is_set()


def test_splash_image_is_served(client):
    code, _, hdrs = client.get("/splash.png")
    assert code == 200 and hdrs["Content-Type"] == "image/png"
