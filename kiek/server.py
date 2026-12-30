#!/usr/bin/env python3
"""Kiek - turns a Raspberry Pi into a small smart TV you control from your phone.

- /        phone remote page
- /tv      the TV home screen (shown on the TV itself)
- /api/*   the API used by the remote page, the TV page and the Android app
           (/api/events pushes live status as Server-Sent Events)
- /mcp     an MCP server so Claude can control the TV
Standard library only.
"""
import hmac
import json
import re
import shutil
import socket
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

import apps
import core
import events
import mcp_tools
from core import STATIC, TOKEN, UPLOAD_DIR

STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/tv": ("tv.html", "text/html; charset=utf-8"),
    "/manifest.json": ("manifest.json", "application/manifest+json"),
    "/icon.svg": ("icon.svg", "image/svg+xml"),
    "/icon-192.png": ("icon-192.png", "image/png"),
    "/icon-512.png": ("icon-512.png", "image/png"),
    "/splash.png": ("splash.png", "image/png"),
}


class Handler(BaseHTTPRequestHandler):
    server_version = f"Kiek/{core.APP_VERSION}"

    def log_message(self, fmt, *args):
        if self.path.startswith(("/api/status", "/api/input", "/api/history", "/api/events")):
            return
        # never write a password from an old-style ?token= link to the log
        super().log_message(fmt, *(re.sub(r"token=[^&\s]+", "token=***", str(a)) for a in args))

    def _send(self, code, body=b"", ctype="application/json", headers=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        if body or code != 202:
            self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _local(self):
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _authorized(self):
        if not TOKEN or self._local():
            return True
        auth = self.headers.get("Authorization", "")
        given = (self.headers.get("X-Kiek-Token")
                 or (auth[7:].strip() if auth[:7].lower() == "bearer " else "")
                 # old links (?token=...); new links put it after the # so it never reaches the server or its logs
                 or parse_qs(urlparse(self.path).query).get("token", [""])[0])
        return hmac.compare_digest(given.encode(), TOKEN.encode())

    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        ctype = self.headers.get("Content-Type", "")
        if "json" in ctype:
            return json.loads(raw or b"{}")
        if "form" in ctype:
            return {k: v[0] for k, v in parse_qs(raw.decode()).items()}
        return {"text": raw.decode(errors="replace")}

    # ------------------------------------------------------------ GET
    def do_GET(self):
        path = urlparse(self.path).path
        if path in STATIC_FILES:
            name, ctype = STATIC_FILES[path]
            f = STATIC / name
            return self._send(200, f.read_bytes(), ctype) if f.exists() else self._send(404, "missing", "text/plain")
        if path == "/apps.json":
            return self._send(200, core.load_apps())
        if path == "/api/apps/hidden":  # built-in apps taken off the home screen
            return self._send(200, {"ok": True, "items": apps.hidden_apps()})
        if path.startswith("/app-icons/"):
            found = apps.icon_file(path.rsplit("/", 1)[-1])
            if not found:
                return self._send(404, "missing", "text/plain")
            return self._send(200, found[0].read_bytes(), found[1], {
                "X-Content-Type-Options": "nosniff",
                "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; sandbox"})
        if path == "/mcp":
            return self._send(405, {"error": "Use POST"}, headers={"Allow": "POST"})
        if path == "/api/info":
            return self._send(200, {"ok": True, "name": "Kiek", "version": core.version(),
                                    "app_version": core.APP_VERSION,
                                    "id": core.device_id(), "hostname": socket.gethostname(),
                                    "tv_ui": core.tv.enabled, "address": f"http://{core.lan_ip()}:{core.PORT}",
                                    "auth": bool(TOKEN), "cec": core.cec.state()["cec"]})
        if not self._authorized():
            return self._send(401, {"ok": False, "error": "bad token"})
        if path == "/api/status":
            s = dict(core.status(), **core.cec.state())
            if self._local():  # the TV page: its QR code pairs a phone in one scan
                s["pair_url"] = s["address"] + (f"/#token={quote(TOKEN, safe='')}" if TOKEN else "/")
                s["token"] = TOKEN
            return self._send(200, s)
        if path == "/api/events":
            return events.stream(self)
        if path == "/api/history":
            return self._send(200, {"ok": True, "items": core.history.list()})
        if path == "/api/update":
            return self._send(200, dict(core.update_status(), ok=True))
        if path == "/api/youtube/search":
            q = parse_qs(urlparse(self.path).query)
            return self._youtube_results((q.get("query") or q.get("q") or [""])[0], (q.get("limit") or [10])[0])
        if path == "/api/tv_power":
            return self._tv_power("status")
        if path == "/api/audio":
            return self._send(200, dict(core.audio.status(), ok=True))
        self._send(404, {"ok": False, "error": "not found"})

    # ------------------------------------------------------------ POST
    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/mcp":
            return self._mcp()
        if not self._authorized():
            return self._send(401, {"ok": False, "error": "bad token"})
        try:
            if path == "/api/upload":
                return self._upload()
            data = self._body()
            if path == "/api/cast":
                url = core.extract_url(data.get("url") or data.get("text") or "")
                if not url:
                    return self._send(400, {"ok": False, "error": "No link found in what you sent"})
                where = core.cast_link(url, data.get("mode", "now"), data.get("resume", True) is not False)
                return self._send(200, {"ok": True, "url": url, "screen": where})
            if path == "/api/youtube/search":
                return self._youtube_results(data.get("query") or data.get("q") or "", data.get("limit", 10))
            if path == "/api/youtube":
                q = str(data.get("query", "")).strip()
                if not q:
                    return self._send(400, {"ok": False, "error": "Type what to search for"})
                core.youtube_search(q, data.get("mode", "now"))
                return self._send(200, {"ok": True})
            if path == "/api/control":
                core.control(data.get("action"), data.get("value"))
                return self._send(200, {"ok": True})
            if path == "/api/browser":
                if data.get("action") == "close":
                    core.go_home()
                    return self._send(200, {"ok": True})
                url = core.extract_url(data.get("url") or "") or "https://www.netflix.com/browse"
                core.open_site(url)
                return self._send(200, {"ok": True, "url": url})
            if path == "/api/app":
                core.open_app(data.get("name", ""))
                return self._send(200, {"ok": True})
            if path == "/api/apps/install":
                return self._install_app(data)
            if path == "/api/apps/remove":
                gone = apps.remove(data.get("id") or data.get("name"))
                return self._send(200, {"ok": True, "removed": gone["name"], "hidden": bool(gone.get("hidden"))})
            if path == "/api/apps/order":
                return self._send(200, {"ok": True, "items": apps.set_order(data.get("ids"))})
            if path == "/api/apps/move":
                app = apps.move(data.get("id") or data.get("name"), data.get("position"))
                return self._send(200, {"ok": True, "moved": app["name"]})
            if path == "/api/apps/restore":
                back = apps.restore(data.get("id") or data.get("name"))
                return self._send(200, {"ok": True, "restored": [a["name"] for a in back]})
            if path == "/api/spotify/event":  # from spotify_event.py (librespot's hook) on the Pi itself
                if not self._local():
                    return self._send(403, {"ok": False, "error": "only the Pi itself sends Spotify events"})
                kind = core.spotify.handle(data)
                events.hub.wake.set()
                return self._send(200, {"ok": True, "event": kind})
            if path == "/api/tv/shown":  # from tv.html on the Pi itself: the boot logo can go
                if not self._local():
                    return self._send(403, {"ok": False, "error": "only the TV itself sends this"})
                core.tv.shown()
                return self._send(200, {"ok": True})
            if path == "/api/home":
                core.go_home()
                return self._send(200, {"ok": True})
            if path == "/api/key":
                core.tv_key(str(data.get("key", "")).lower())
                return self._send(200, {"ok": True})
            if path == "/api/history/play":
                where = core.play_history(int(data.get("index", -1)), bool(data.get("from_start")))
                return self._send(200, {"ok": True, "screen": where})
            if path == "/api/input":
                return self._input(data)
            if path == "/api/tv_power":
                return self._tv_power(str(data.get("action", "status")))
            if path == "/api/update":
                if data.get("check_only"):
                    core.request_update(check_only=True)
                    return self._send(200, {"ok": True, "message": "Checking for a new version (nothing is installed)."})
                core.request_update()
                return self._send(200, {"ok": True, "message": "Checking for updates. If there is one, Kiek restarts in about a minute."})
            if path == "/api/audio":
                return self._audio(data)
            if path == "/api/sleep":
                at = core.sleep_timer.set(data.get("minutes", 0))
                return self._send(200, {"ok": True, "sleep_at": int(at) if at else None})
        except (ConnectionError, FileNotFoundError, socket.timeout):
            return self._send(503, {"ok": False, "error": "The player is still starting, try again in a moment"})
        except OSError as e:
            return self._send(500, {"ok": False, "error": f"Touchpad/keys not available on the Pi ({e.strerror})"})
        except Exception as e:  # noqa: BLE001
            return self._send(400, {"ok": False, "error": str(e)})
        self._send(404, {"ok": False, "error": "not found"})

    def _youtube_results(self, query, limit):
        """YouTube search results without playing anything (for the result picker)."""
        try:
            limit = int(limit or 10)
        except (TypeError, ValueError):
            return self._send(400, {"ok": False, "error": "limit must be a number"})
        try:
            results = core.youtube_results(query, limit)
        except ValueError as e:
            return self._send(400, {"ok": False, "error": str(e)})
        except RuntimeError as e:
            return self._send(502, {"ok": False, "error": str(e)})
        return self._send(200, {"ok": True, "query": query, "results": results})

    def _audio(self, data):
        """Sound output: scan for and pair a Bluetooth speaker, connect or forget it, or choose
        mode auto (the speaker whenever it's on) or tv."""
        a, action = core.audio, str(data.get("action", "status"))
        if action == "status":
            return self._send(200, dict(a.status(), ok=True))
        if action == "scan":
            return self._send(200, dict(a.status(), ok=True, devices=a.scan()))
        if action == "pair":
            return self._send(200, dict(a.pair(data.get("mac"), data.get("name")), ok=True))
        if action == "connect":
            return self._send(200, dict(a.connect(), ok=True))
        if action == "forget":
            return self._send(200, dict(a.forget(), ok=True))
        if action == "mode":
            return self._send(200, dict(a.set_mode(str(data.get("mode", ""))), ok=True))
        return self._send(400, {"ok": False, "error": "action must be status, scan, pair, connect, forget or mode"})

    def _tv_power(self, action):
        """Off stops playback and blacks out the screen; with HDMI-CEC the TV goes to standby too
        (in the background: CEC can take seconds). Status asks the TV when CEC works."""
        c = core.cec
        if action not in ("on", "off", "status"):
            return self._send(400, {"ok": False, "error": "action must be on, off or status"})
        cec = c.state()["cec"]
        if action == "status":
            if cec and not core.power.off:
                c.query_power()
            return self._send(200, {"ok": True, "cec": cec, "power": core.power.state()})
        return self._send(200, {"ok": True, "cec": cec, "power": core.power.set(action)})

    def do_DELETE(self):
        path = urlparse(self.path).path
        if not self._authorized():
            return self._send(401, {"ok": False, "error": "bad token"})
        if path.startswith("/api/apps/"):
            try:
                gone = apps.remove(unquote(path[len("/api/apps/"):]))
                return self._send(200, {"ok": True, "removed": gone["name"], "hidden": bool(gone.get("hidden"))})
            except ValueError as e:
                return self._send(404, {"ok": False, "error": str(e)})
        self._send(404, {"ok": False, "error": "not found"})

    def _install_app(self, data):
        """Add a site to the home screen: a PWA when it has a manifest, else a bookmark."""
        if data.get("current"):
            url = core.tv.current_url()
            if not url or url.startswith(core.HOME_URL):
                return self._send(400, {"ok": False, "error": "There's no website open on the TV"})
        else:
            url = core.extract_url(data.get("url") or data.get("text") or "") or str(data.get("url") or "").strip()
        app = apps.install(url)
        return self._send(200, {"ok": True, "kind": app["kind"], "app": app})

    def _input(self, d):
        if not core.tv.enabled:
            return self._send(409, {"ok": False, "error": "The TV browser isn't installed"})
        t, tv = d.get("type"), core.tv_input
        if t == "move":
            tv.move(d.get("dx", 0), d.get("dy", 0))
        elif t == "click":
            tv.click(d.get("button", "left"), bool(d.get("double")))
        elif t == "scroll":
            tv.scroll(d.get("dy", 0), d.get("dx", 0))
        elif t == "key":
            tv.key(d.get("key", ""))
        elif t == "text":
            skipped = tv.type(d.get("text", ""))
            if skipped:
                return self._send(200, {"ok": True, "warning": f"{skipped} character(s) could not be typed"})
        else:
            raise ValueError(f"unknown input type {t!r}")
        return self._send(200, {"ok": True})

    def _upload(self):
        """Raw body upload: the file bytes are the request body."""
        name = unquote(self.headers.get("X-Filename", "upload.bin"))
        name = re.sub(r"[^\w.\- ]", "_", Path(name).name)[:120] or "upload.bin"
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return self._send(400, {"ok": False, "error": "empty upload"})
        if length > shutil.disk_usage(UPLOAD_DIR).free - 500 * 1024 * 1024:
            return self._send(507, {"ok": False, "error": "Not enough space on the Pi"})
        dest = UPLOAD_DIR / f"{time.time_ns()}_{name}"  # ns: two uploads in the same second don't clash
        remaining = length
        with open(dest, "wb") as f:
            while remaining > 0:
                chunk = self.rfile.read(min(1 << 20, remaining))
                if not chunk:
                    break
                f.write(chunk)
                remaining -= len(chunk)
        if remaining:
            dest.unlink(missing_ok=True)
            return self._send(400, {"ok": False, "error": "upload interrupted"})
        core.play_file(dest, self.headers.get("X-Mode", "now"))
        core.clean_uploads()
        return self._send(200, {"ok": True, "file": name})

    # ------------------------------------------------------------ MCP
    def _mcp(self):
        origin = self.headers.get("Origin")
        if origin:  # block web pages from other sites (DNS rebinding)
            host = urlparse(origin).hostname or ""
            own = urlparse("//" + (self.headers.get("Host") or "")).hostname or ""  # handles [::1]:8080 too
            if host not in ("localhost", "127.0.0.1", "::1", own):
                return self._send(403, {"error": "origin not allowed"})
        if not self._authorized():
            return self._send(401, {"error": "bad token"}, headers={"WWW-Authenticate": "Bearer"})
        try:
            n = int(self.headers.get("Content-Length") or 0)
            msg = json.loads(self.rfile.read(n) or b"null")
        except ValueError:
            return self._send(400, mcp_tools._error(None, -32700, "Parse error"))
        if isinstance(msg, list):
            out = [r for r in (mcp_tools.handle(m) for m in msg) if r is not None]
        else:
            out = mcp_tools.handle(msg)
        if not out:
            return self._send(202)
        return self._send(200, out)


def main():
    core.start()
    httpd = ThreadingHTTPServer(("0.0.0.0", core.PORT), Handler)
    httpd.daemon_threads = True
    print(f"Kiek listening on http://{core.lan_ip()}:{core.PORT}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
