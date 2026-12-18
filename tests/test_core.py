"""Unit tests for the helpers in core.py."""
import pytest

import core


@pytest.mark.parametrize("text, url", [
    ("https://youtu.be/dQw4w9WgXcQ", "https://youtu.be/dQw4w9WgXcQ"),
    ("Watch this! https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10 so good",
     "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=10"),
    ("Check https://example.com/video.mp4.", "https://example.com/video.mp4"),
    ("(see https://example.com/a)", "https://example.com/a"),
    ("link: https://example.com/a, and more", "https://example.com/a"),
    ('<a href="https://example.com/x">', "https://example.com/x"),
    ("HTTP://EXAMPLE.COM/UP", "HTTP://EXAMPLE.COM/UP"),
    ("rtsp://192.168.1.5:554/stream", "rtsp://192.168.1.5:554/stream"),
    ("first https://a.example/1 then https://b.example/2", "https://a.example/1"),
    ("no link here", None),
    ("ftp://example.com/file", None),
    ("", None),
    (None, None),
])
def test_extract_url(text, url):
    assert core.extract_url(text) == url


@pytest.mark.parametrize("text, url", [
    ("https://en.wikipedia.org/wiki/Python_(programming_language)",
     "https://en.wikipedia.org/wiki/Python_(programming_language)"),
    ("(https://en.wikipedia.org/wiki/Python_(programming_language))",
     "https://en.wikipedia.org/wiki/Python_(programming_language)"),
    ("see (https://example.com/a).", "https://example.com/a"),
])
def test_extract_url_parentheses(text, url):
    assert core.extract_url(text) == url


@pytest.mark.parametrize("url, vid", [
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://youtube.com/watch?feature=share&v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://youtu.be/dQw4w9WgXcQ?si=abc", "dQw4w9WgXcQ"),
    ("https://www.youtube.com/shorts/abcdefghijk", "abcdefghijk"),
    ("https://www.youtube.com/live/abc-def_123", "abc-def_123"),
    ("https://www.youtube.com/embed/dQw4w9WgXcQ", "dQw4w9WgXcQ"),
    ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", "dQw4w9WgXcQ"),
])
def test_thumb_for_youtube(url, vid):
    assert core.thumb_for(url) == f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"


@pytest.mark.parametrize("url", [
    "https://vimeo.com/123456", "https://www.youtube.com/", "/home/pi/video.mp4",
    "ytdl://ytsearch1:cats", "", None,
])
def test_thumb_for_others(url):
    assert core.thumb_for(url) is None


def test_display_name_upload_strips_timestamp():
    path = str(core.UPLOAD_DIR / "1700000000_my_holiday.mp4")
    assert core.display_name(path) == "my_holiday.mp4"


def test_display_name_other_paths_unchanged():
    assert core.display_name("https://example.com/a_b.mp4") == "https://example.com/a_b.mp4"
    assert core.display_name("/media/usb/1700000000_x.mp4") == "/media/usb/1700000000_x.mp4"
    assert core.display_name("") == ""


@pytest.mark.parametrize("url, browser", [
    ("https://www.netflix.com/watch/123", True),
    ("https://netflix.com/browse", True),
    ("https://open.spotify.com/track/1", True),
    ("https://npo.nl/start", True),
    ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", False),
    ("https://notnetflix.com/watch", False),
    ("https://netflix.com.evil.example/", False),
    ("not a url", False),
])
def test_wants_browser(url, browser):
    assert core.wants_browser(url) is browser


def test_load_apps_reads_bundled_list():
    names = [a["name"] for a in core.load_apps()]
    assert "Netflix" in names and "YouTube" in names


def test_history_dedupes_and_keeps_title(tmp_path, monkeypatch):
    h = core.History()
    monkeypatch.setattr(h, "path", tmp_path / "history.json")
    h.items = []
    h.add("https://a.example/1", "link", "First")
    h.add("https://b.example/2", "link")
    h.add("https://a.example/1", "link")
    items = h.list()
    assert [i["url"] for i in items] == ["https://a.example/1", "https://b.example/2"]
    assert items[0]["title"] == "First" and items[0]["index"] == 0
    h.set_title("https://b.example/2", "Second")
    assert h.list()[1]["title"] == "Second"
    for n in range(40):
        h.add(f"https://c.example/{n}", "link")
    assert len(h.list()) == 30


def test_history_drops_missing_files(tmp_path, monkeypatch):
    h = core.History()
    monkeypatch.setattr(h, "path", tmp_path / "history.json")
    h.items = []
    kept = tmp_path / "kept.mp4"
    kept.write_bytes(b"x")
    h.add(str(tmp_path / "gone.mp4"), "file")
    h.add(str(kept), "file")
    assert [i["url"] for i in h.list()] == [str(kept)]


# ---------------------------------------------------------------- boot
def test_wait_for_network_returns_once_there_is_an_address(monkeypatch):
    answers = iter(["127.0.0.1", "127.0.0.1", "192.168.1.50"])
    monkeypatch.setattr(core, "lan_ip", lambda: next(answers))
    monkeypatch.setattr(core.time, "sleep", lambda s: None)
    core.wait_for_network(timeout=60)
    assert next(answers, "done") == "done"


def test_wait_for_network_gives_up(monkeypatch):
    monkeypatch.setattr(core, "lan_ip", lambda: "127.0.0.1")
    clock = iter(range(0, 1000, 10))
    monkeypatch.setattr(core.time, "time", lambda: next(clock))
    monkeypatch.setattr(core.time, "sleep", lambda s: None)
    core.wait_for_network(timeout=30)  # returns instead of hanging


def test_hide_splash_only_closes_its_own_window():
    class Proc:
        def __init__(self):
            self.stopped = False
        def terminate(self):
            self.stopped = True
        def wait(self):
            return 0
    old, new = Proc(), Proc()
    core.tv.splash = new
    core.tv._hide_splash(old)  # a late timer from an earlier start
    assert core.tv.splash is new and not new.stopped
    core.tv._hide_splash()
    assert core.tv.splash is None and new.stopped
