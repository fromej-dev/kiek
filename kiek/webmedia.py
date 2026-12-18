"""What plays on a website on the TV (Netflix, YouTube ...), read from Chrome.

Kiek already talks to the TV's Chrome over its DevTools port to open pages.
Here it runs a short script in the page over DevTools' WebSocket: the
title, artist and artwork the site gives Android and the lock screen
(navigator.mediaSession), plus the position of the <video> or <audio> that
plays. Sites that don't fill in mediaSession fall back to what their player
shows, or the page title.

Standard library only: a WebSocket client just big enough for one DevTools call.
"""
import base64
import json
import os
import socket
import struct
import threading
import time
from urllib.parse import urlparse

# Runs in the page. Returns null when nothing plays there.
# Players whose media element isn't in the page (Spotify's web player keeps it detached):
# their play/pause button and their position/duration text. Used when no element is found.
BUTTONS = ('[data-testid="control-button-playpause"]', '#play-pause-button', '.play-pause-button',
           'button[aria-label="Pause"]', 'button[aria-label="Play"]')
SCRIPT = r"""(() => {
  const ms = navigator.mediaSession, md = (ms && ms.metadata) || {};
  const els = [...document.querySelectorAll('video, audio')].filter(e => e.readyState > 0 && (e.duration > 0 || !e.paused));
  const m = els.find(e => !e.paused) || els.sort((a, b) => (b.duration || 0) - (a.duration || 0))[0];
  if (!m && !md.title) return null;
  let art = '';
  for (const a of md.artwork || []) {
    const w = Math.max(0, ...String(a.sizes || '').split(/\s+/).map(x => parseInt(x) || 0));
    if (!art || w >= art[1]) art = [a.src, w];
  }
  const text = sel => { const e = document.querySelector(sel); return e ? e.innerText.replace(/\s+/g, ' ').trim() : ''; };
  const secs = t => (t.match(/\d+(:\d+)+/) || [''])[0].split(':').reduce((s, x) => s * 60 + (+x || 0), 0);
  const dur = m && isFinite(m.duration) && m.duration > 0 ? m.duration : secs(text('[data-testid="playback-duration"]'));
  let paused = m ? m.paused : ms.playbackState === 'paused';
  if (!m && ms.playbackState !== 'playing' && ms.playbackState !== 'paused') {
    const b = document.querySelector(%s);
    paused = !!b && !/pau[sz]/i.test(b.getAttribute('aria-label') || '');
  }
  return {
    title: md.title || '', artist: md.artist || '', album: md.album || '', artwork: art ? art[0] : '',
    player_title: text('[data-uia="video-title"] h4') || text('[data-uia="video-title"]'),
    player_subtitle: text('[data-uia="video-title"] span'),
    page_title: document.title || '',
    has_media: !!m || !!md.title, paused,
    position: m ? m.currentTime : secs(text('[data-testid="playback-position"]')),
    duration: dur, has_video: !!(m && m.tagName === 'VIDEO'),
  };
})()""" % json.dumps(", ".join(BUTTONS))

PLAY_PAUSE = r"""((want) => {
  const els = [...document.querySelectorAll('video, audio')].filter(e => e.readyState > 0);
  const m = els.find(e => !e.paused) || els.sort((a, b) => (b.duration || 0) - (a.duration || 0))[0];
  if (m) {
    const play = want === 'toggle' ? m.paused : want === 'play';
    if (play) m.play(); else m.pause();
    return true;
  }
  const b = document.querySelector(%s);  // Spotify & co.: press the player's own button
  if (!b) return false;
  const playing = /pau[sz]/i.test(b.getAttribute('aria-label') || '');
  if (want === 'toggle' || (want === 'play') !== playing) b.click();
  return true;
})(%%s)""" % json.dumps(", ".join(BUTTONS))

# Page titles end in the site's name: "Dark | Netflix", "Song - YouTube".
_SUFFIXES = (" - YouTube", " | Netflix", " - Netflix", " | Prime Video", " | Disney+", " | Videoland",
             " | NPO Start", " | Max", " - Spotify", " | Spotify")
# Titles that only name the site or page, not what plays.
_GENERIC = {"netflix", "youtube", "prime video", "disney+", "max", "videoland", "npo start", "spotify",
            "home", "watch", "browse", ""}


def _clean_title(t):
    t = " ".join((t or "").split())
    if t.startswith("(") and ") " in t[:8]:  # "(3) Song - YouTube": unread notifications
        t = t.split(") ", 1)[1]
    for s in _SUFFIXES:
        if t.endswith(s):
            t = t[: -len(s)]
    return "" if t.lower() in _GENERIC else t


def summarize(raw, url, remembered=""):
    """The page's answer -> {title, artist, album, artwork, paused, position, duration, has_video},
    or None when nothing plays there."""
    if not isinstance(raw, dict) or not raw.get("has_media"):
        return None
    title = raw.get("title") or ""
    artist = raw.get("artist") or ""
    if not title and raw.get("player_title"):  # Netflix: its player bar shows the title
        title = raw["player_title"]
        artist = artist or raw.get("player_subtitle") or ""
    title = title or _clean_title(raw.get("page_title")) or remembered
    art = raw.get("artwork") or ""
    return {
        "title": title, "artist": artist, "album": raw.get("album") or "",
        "artwork": art if art.startswith(("http://", "https://")) else "",
        "paused": bool(raw.get("paused")),
        "position": round(float(raw.get("position") or 0), 1),
        "duration": round(float(raw.get("duration") or 0), 1),
        "has_video": bool(raw.get("has_video")),
    }


# ---------------------------------------------------------------- DevTools over WebSocket
def _recv_exact(f, n):
    data = f.read(n)
    if len(data) < n:
        raise ConnectionError("DevTools closed the connection")
    return data


def _read_frame(f):
    b1, b2 = _recv_exact(f, 2)
    n = b2 & 0x7F
    if n == 126:
        n = struct.unpack(">H", _recv_exact(f, 2))[0]
    elif n == 127:
        n = struct.unpack(">Q", _recv_exact(f, 8))[0]
    mask = _recv_exact(f, 4) if b2 & 0x80 else None
    data = _recv_exact(f, n)
    if mask:
        data = bytes(c ^ mask[i % 4] for i, c in enumerate(data))
    return b1 & 0x80, b1 & 0x0F, data


def _frame(payload, opcode=0x1):
    mask = os.urandom(4)
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        head += bytes([0x80 | 127]) + struct.pack(">Q", n)
    return head + mask + bytes(c ^ mask[i % 4] for i, c in enumerate(payload))


def cdp_call(ws_url, method, params=None, timeout=2.0):
    """One DevTools command on a page's WebSocket; returns its result."""
    u = urlparse(ws_url)
    deadline = time.monotonic() + timeout
    with socket.create_connection((u.hostname, u.port or 80), timeout=timeout) as sock:
        key = base64.b64encode(os.urandom(16)).decode()
        # No Origin header: Chrome only accepts WebSockets without one (or with an allowed one).
        sock.sendall((f"GET {u.path or '/'} HTTP/1.1\r\nHost: {u.hostname}:{u.port or 80}\r\n"
                      f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
                      "Sec-WebSocket-Version: 13\r\n\r\n").encode())
        f = sock.makefile("rb")
        status = f.readline()
        if b" 101 " not in status:
            raise ConnectionError(f"DevTools refused the WebSocket: {status.decode(errors='replace').strip()}")
        while f.readline() not in (b"\r\n", b"\n", b""):
            pass
        sock.sendall(_frame(json.dumps({"id": 1, "method": method, "params": params or {}}).encode()))
        message = b""
        while True:
            sock.settimeout(max(0.1, deadline - time.monotonic()))
            fin, opcode, data = _read_frame(f)
            if opcode == 0x8:
                raise ConnectionError("DevTools closed the connection")
            if opcode == 0x9:  # ping
                sock.sendall(_frame(data, 0xA))
                continue
            if opcode in (0x0, 0x1):
                message += data
                if not fin:
                    continue
                msg, message = json.loads(message), b""
                if msg.get("id") == 1:
                    if "error" in msg:
                        raise RuntimeError(msg["error"].get("message", "DevTools error"))
                    return msg.get("result") or {}


def evaluate(ws_url, expression, timeout=2.0):
    """Run JavaScript in the page and return its value."""
    res = cdp_call(ws_url, "Runtime.evaluate",
                   {"expression": expression, "returnByValue": True, "awaitPromise": False}, timeout)
    if res.get("exceptionDetails"):
        raise RuntimeError("the page's script failed")
    return (res.get("result") or {}).get("value")


class WebMedia:
    """Reads what plays in the TV browser, at most once a second however many remotes ask."""
    TTL = 1.0

    def __init__(self, page):
        self.page = page  # () -> {"url", "webSocketDebuggerUrl"} of the TV's page, or None
        self.lock = threading.Lock()
        self.cached = (0.0, None, None)  # (when, url, media)
        self.titles = {}  # url -> last title seen, for players that hide their title bar

    def now_playing(self):
        with self.lock:
            at, url, media = self.cached
            if time.monotonic() - at < self.TTL:
                return media
            try:
                page = self.page()
                url = page and page.get("url")
                ws = page and page.get("webSocketDebuggerUrl")
                media = summarize(evaluate(ws, SCRIPT, timeout=1.5), url, self.titles.get(url, "")) if ws else None
            except Exception:  # noqa: BLE001 - a busy or reloading page just shows nothing
                media = None
            if media and media["title"] and url:
                self.titles = {url: media["title"]}
            self.cached = (time.monotonic(), url, media)
            return media

    def control(self, action):
        """Play, pause or toggle the page's video. False when nothing can be paused there."""
        page = self.page()
        ws = page and page.get("webSocketDebuggerUrl")
        if not ws:
            return False
        ok = bool(evaluate(ws, PLAY_PAUSE % json.dumps(action)))
        with self.lock:
            self.cached = (0.0, None, None)
        return ok
