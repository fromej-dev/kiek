"""Kiek core: the TV screen, the video player and everything you can do with them.

Two ways the Pi can run:
- TV mode (default when Chrome/Firefox + cage are installed): a full-screen
  browser shows the Kiek home screen at all times. Videos play in mpv,
  whose window appears on top of the home screen and disappears when it stops.
  Netflix & other DRM sites open in that same browser.
- Plain mode: only mpv, straight on the screen, with a "ready" banner.
"""
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import threading
import time
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from tvinput import TvInput

# ---------------------------------------------------------------- settings
PORT = int(os.environ.get("KIEK_PORT", "8080"))
TOKEN = os.environ.get("KIEK_TOKEN", "")  # optional shared secret
DATA_DIR = Path(os.environ.get("KIEK_DATA", str(Path.home() / ".kiek")))
UPLOAD_DIR = DATA_DIR / "uploads"
SOCK = os.environ.get("KIEK_SOCKET", "/tmp/kiek-mpv.sock")
SPAWN = os.environ.get("KIEK_NO_SPAWN", "") == ""  # tests set this to use a fake player
MAX_HEIGHT = os.environ.get("KIEK_MAX_HEIGHT", "1080")
UPLOAD_KEEP_HOURS = 24
STATIC = Path(__file__).with_name("static")
KIOSK = os.environ.get("KIEK_KIOSK", "cage --").split()  # one-window Wayland kiosk
BROWSER = os.environ.get("KIEK_BROWSER", "")
TV_UI = os.environ.get("KIEK_TV_UI", "1") != "0"
CDP_PORT = int(os.environ.get("KIEK_CDP_PORT", "9222"))
HOME_URL = f"http://127.0.0.1:{PORT}/tv"
BROWSER_HOSTS = [h for h in os.environ.get(
    "KIEK_BROWSER_HOSTS",
    "netflix.com,primevideo.com,disneyplus.com,max.com,videoland.com,npo.nl,npostart.nl,spotify.com",
).split(",") if h]

# The Pi 4 hardware-decodes H.264 and HEVC, not VP9/AV1, so prefer avc1.
YTDL_FORMAT = (
    f"bv*[height<={MAX_HEIGHT}][vcodec^=avc1]+ba[acodec^=mp4a]/"
    f"bv*[height<={MAX_HEIGHT}][vcodec^=avc1]+ba/"
    f"b[height<={MAX_HEIGHT}]/bv*[height<={MAX_HEIGHT}]+ba/b"
)
MPV_BASE = [
    "mpv", "--idle=yes", "--fullscreen=yes", "--keep-open=no", "--hwdec=auto-safe",
    f"--input-ipc-server={SOCK}", f"--ytdl-format={YTDL_FORMAT}",
    "--script-opts=ytdl_hook-ytdl_path=yt-dlp", "--osd-font-size=40",
    "--cache=yes", "--demuxer-max-bytes=150MiB", "--really-quiet",
]
MPV_EXTRA = os.environ.get("KIEK_MPV_EXTRA", "").split()

URL_RE = re.compile(r"(https?://[^\s<>\"']+|rtsp://[^\s<>\"']+)", re.I)


def device_id():
    """Stable id for this Pi (Home Assistant uses it to recognise the device)."""
    import hashlib
    for f in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        try:
            return hashlib.sha1(Path(f).read_text().strip().encode()).hexdigest()[:12]
        except OSError:
            continue
    return hashlib.sha1(socket.gethostname().encode()).hexdigest()[:12]


def lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))  # no packets are sent
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def extract_url(text):
    m = URL_RE.search(text or "")
    return m.group(1).rstrip(").,;") if m else None


YT_ID = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/))([\w-]{11})")


def thumb_for(url):
    """A preview picture for YouTube links (other sources have none)."""
    m = YT_ID.search(url or "")
    return f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg" if m else None


def wants_browser(url):
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in BROWSER_HOSTS)


# ---------------------------------------------------------------- browser / TV screen
def find_browser():
    if BROWSER:
        return BROWSER.split()
    for name in ("google-chrome-stable", "google-chrome", "firefox", "firefox-esr", "chromium", "chromium-browser"):
        path = shutil.which(name)
        if path:
            return [path]
    return None


def browser_cmd(url):
    base = find_browser()
    if "firefox" in Path(base[0]).name:
        profile = DATA_DIR / "firefox"
        profile.mkdir(parents=True, exist_ok=True)
        return base + ["--kiosk", "--profile", str(profile), url]
    return base + [
        "--kiosk", "--start-fullscreen", "--ozone-platform=wayland",
        f"--user-data-dir={DATA_DIR / 'chrome'}", "--password-store=basic",
        f"--remote-debugging-port={CDP_PORT}",
        "--no-first-run", "--no-default-browser-check", "--noerrdialogs",
        "--hide-crash-restore-bubble", "--disable-features=Translate",
        "--overscroll-history-navigation=0", "--disable-pinch",
        "--autoplay-policy=no-user-gesture-required", url,
    ]


class TvScreen:
    """Keeps the full-screen browser (home screen, Netflix ...) running."""

    def __init__(self):
        base = find_browser()
        kiosk_ok = not KIOSK or shutil.which(KIOSK[0]) is not None
        self.enabled = TV_UI and bool(base) and kiosk_ok
        self.chrome = bool(base) and "firefox" not in Path(base[0]).name
        self.run_dir = DATA_DIR / "run"
        self.ready = threading.Event()
        self.proc = None
        self.start_url = HOME_URL
        self.next_url = None
        self.current = HOME_URL  # used when the browser can't be asked (Firefox, tests)

    def env(self, for_clients=False):
        env = dict(os.environ, XDG_RUNTIME_DIR=str(self.run_dir), LIBSEAT_BACKEND="seatd",
                   MOZ_ENABLE_WAYLAND="1", WLR_LIBINPUT_NO_DEVICES="1")
        env.pop("WAYLAND_DISPLAY", None)  # cage must not think it runs nested
        if for_clients:
            env["WAYLAND_DISPLAY"] = "wayland-0"
        return env

    def start(self):
        if not self.enabled:
            return
        if not SPAWN:
            self.ready.set()
            return
        threading.Thread(target=self._supervise, daemon=True).start()

    def _supervise(self):
        while True:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.run_dir, 0o700)
            for f in ("wayland-0", "wayland-0.lock"):
                (self.run_dir / f).unlink(missing_ok=True)
            print("starting TV screen:", self.start_url, flush=True)
            self.current = self.start_url
            self.proc = subprocess.Popen(KIOSK + browser_cmd(self.start_url), env=self.env(),
                                         start_new_session=True)
            sock = self.run_dir / "wayland-0"
            for _ in range(300):
                if sock.exists() or self.proc.poll() is not None:
                    break
                time.sleep(0.1)
            if self.proc.poll() is None:
                time.sleep(1)
                self.ready.set()
            self.proc.wait()
            self.ready.clear()
            self.start_url, self.next_url = (self.next_url or HOME_URL), None
            if self.start_url == HOME_URL:
                print(f"TV screen exited ({self.proc.returncode}); restarting", flush=True)
                time.sleep(2)

    def _cdp(self, path, method="GET"):
        with urlopen(Request(f"http://127.0.0.1:{CDP_PORT}{path}", method=method), timeout=4) as r:
            body = r.read()
            return json.loads(body) if body.strip().startswith((b"{", b"[")) else None

    def _pages(self):
        return [t for t in self._cdp("/json/list") or [] if t.get("type") == "page"]

    def current_url(self):
        if not self.enabled:
            return None
        if self.chrome and SPAWN:
            try:
                pages = self._pages()
                if pages:
                    return pages[0].get("url")
            except Exception:
                pass
        return self.current

    def navigate(self, url):
        if not self.enabled:
            raise RuntimeError("The TV browser isn't installed on the Pi (see README)")
        self.current = url
        if not SPAWN:
            return
        if self.chrome:
            try:
                old = self._pages()
                new = self._cdp("/json/new?" + url, "PUT")
                self._cdp(f"/json/activate/{new['id']}")
                for t in old:
                    self._cdp(f"/json/close/{t['id']}")
                return
            except Exception as e:  # noqa: BLE001
                print("DevTools navigation failed, restarting browser:", e, flush=True)
        # Firefox (or Chrome not answering): restart the browser on the new page
        self.next_url = url
        if self.proc and self.proc.poll() is None:
            try:
                os.killpg(self.proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


tv = TvScreen()


# ---------------------------------------------------------------- mpv
class Mpv:
    """Talks to mpv over its JSON IPC socket and keeps it running."""

    def __init__(self):
        self.proc = None
        self.lock = threading.Lock()
        self.req = 0

    def start(self):
        if SPAWN:
            threading.Thread(target=self._supervise, daemon=True).start()

    def _supervise(self):
        while True:
            if tv.enabled:
                tv.ready.wait()
                args = MPV_BASE + ["--vo=gpu", "--gpu-context=wayland", "--force-window=no"]
                env = tv.env(for_clients=True)
            else:
                args = MPV_BASE + ["--vo=gpu", "--gpu-context=drm", "--force-window=yes"]
                env = None
            try:
                os.unlink(SOCK)
            except FileNotFoundError:
                pass
            print("starting mpv", flush=True)
            self.proc = subprocess.Popen(args + MPV_EXTRA, env=env)
            self.proc.wait()
            print(f"mpv exited ({self.proc.returncode}); restarting", flush=True)
            time.sleep(2)

    def command(self, *args, timeout=5.0):
        with self.lock:
            self.req += 1
            rid = self.req
        msg = json.dumps({"command": list(args), "request_id": rid}) + "\n"
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            s.connect(SOCK)
            s.sendall(msg.encode())
            buf = b""
            while True:
                chunk = s.recv(65536)
                if not chunk:
                    raise ConnectionError("mpv closed the connection")
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        data = json.loads(line)
                    except ValueError:
                        continue
                    if data.get("request_id") == rid:
                        if data.get("error") not in (None, "success"):
                            raise RuntimeError(data["error"])
                        return data.get("data")
        finally:
            s.close()

    def get(self, prop, default=None):
        try:
            return self.command("get_property", prop)
        except Exception:
            return default

    def ready(self):
        try:
            self.command("get_property", "idle-active", timeout=1)
            return True
        except Exception:
            return False

    def wait_ready(self, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            if self.ready():
                return True
            time.sleep(0.3)
        return False


mpv = Mpv()
tv_input = TvInput()


# ---------------------------------------------------------------- history
class History:
    def __init__(self):
        self.path = DATA_DIR / "history.json"
        self.lock = threading.Lock()
        try:
            self.items = json.loads(self.path.read_text())
        except Exception:
            self.items = []

    def _save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, indent=1))
        tmp.replace(self.path)

    def add(self, url, kind, title=None):
        with self.lock:
            old = next((i for i in self.items if i["url"] == url), None)
            self.items = [i for i in self.items if i["url"] != url]
            title = title or (old or {}).get("title") or ""
            self.items.insert(0, {"url": url, "kind": kind, "title": title, "time": int(time.time())})
            del self.items[30:]
            self._save()

    def set_title(self, url, title):
        with self.lock:
            for i in self.items:
                if i["url"] == url and not i["title"] and title and title != url:
                    i["title"] = title
                    self._save()

    def list(self):
        with self.lock:
            keep = [i for i in self.items if i["kind"] != "file" or Path(i["url"]).exists()]
            if len(keep) != len(self.items):
                self.items = keep
                self._save()
            return [dict(i, index=n, thumb=thumb_for(i["url"])) for n, i in enumerate(keep)]


history = History()


def load_apps():
    for f in (DATA_DIR / "apps.json", STATIC / "apps.json"):
        try:
            return json.loads(f.read_text())
        except Exception:
            continue
    return []


# ---------------------------------------------------------------- what's on screen
def screen():
    """'player' (video on top), 'web' (a website), 'home' or 'plain' (no TV browser)."""
    if not tv.enabled:
        return "plain"
    if mpv.get("idle-active", True) is False and mpv.get("vid") not in (None, False, "no"):
        return "player"
    url = tv.current_url() or HOME_URL
    return "home" if url.startswith(HOME_URL) else "web"


def display_name(path):
    if path.startswith(str(UPLOAD_DIR)):
        return Path(path).name.split("_", 1)[-1]
    return path


def status():
    s = {"ok": True, "tv_ui": tv.enabled, "screen": screen(), "address": f"http://{lan_ip()}:{PORT}"}
    if sleep_timer.at:
        s["sleep_at"] = int(sleep_timer.at)
    if s["screen"] == "web":
        s["web_url"] = tv.current_url()
    if not mpv.ready():
        s.update(player_ready=False, idle=True, playlist=[])
        return s
    playlist = mpv.get("playlist", []) or []
    s.update(
        player_ready=True,
        idle=bool(mpv.get("idle-active", True)),
        title=display_name(mpv.get("media-title") or ""),
        thumb=thumb_for(mpv.get("path") or ""),
        paused=bool(mpv.get("pause", False)),
        position=mpv.get("time-pos") or 0,
        duration=mpv.get("duration") or 0,
        volume=mpv.get("volume") or 0,
        muted=bool(mpv.get("mute", False)),
        has_video=mpv.get("vid") not in (None, False, "no"),
        buffering=bool(mpv.get("paused-for-cache", False)),
        playlist=[{"index": i, "title": display_name(it.get("title") or it.get("filename", "")),
                   "current": bool(it.get("current"))} for i, it in enumerate(playlist)],
    )
    return s


# ---------------------------------------------------------------- actions
def _load(target, mode):
    """mode: 'now' replaces what plays, 'queue' appends, 'next' plays after current."""
    if mode == "queue":
        mpv.command("loadfile", target, "append-play")
    elif mode == "next":
        mpv.command("loadfile", target, "append-play")
        count = mpv.get("playlist-count", 1)
        pos = mpv.get("playlist-pos", -1)
        if pos is not None and pos >= 0 and count - 1 > pos + 1:
            mpv.command("playlist-move", count - 1, pos + 1)
    else:
        mpv.command("loadfile", target, "replace")
        mpv.command("set_property", "pause", False)


def _leave_web():
    """Leaving Netflix & co. before playing something else, so they stop playing."""
    if tv.enabled and screen() == "web":
        tv.navigate(HOME_URL)
        time.sleep(1.0)  # give the browser a moment to let go of the sound device


def open_site(url):
    if not tv.enabled:
        raise RuntimeError("The TV browser isn't installed on the Pi (see README)")
    try:
        mpv.command("stop")
    except Exception:
        pass
    tv.navigate(url)
    history.add(url, "site", urlparse(url).hostname.replace("www.", "") if urlparse(url).hostname else url)
    return "web"


def cast_link(url, mode="now"):
    """Play a link: DRM sites open in the TV browser, everything else in mpv."""
    if mode == "browser" or wants_browser(url):
        return open_site(url)
    _leave_web()
    _load(url, mode)
    history.add(url, "link")
    return "player"


def youtube_search(query, mode="now"):
    _leave_web()
    target = "ytdl://ytsearch1:" + query
    _load(target, mode)
    history.add(target, "link", f"YouTube: {query}")
    return "player"


def play_file(path, mode="now"):
    _leave_web()
    _load(str(path), mode)
    history.add(str(path), "file", display_name(str(path)))


def play_history(index):
    items = history.list()
    if not 0 <= index < len(items):
        raise ValueError("That item isn't in the recent list any more")
    item = items[index]
    if item["kind"] == "site":
        return open_site(item["url"])
    if item["kind"] == "file":
        play_file(item["url"])
        return "player"
    _leave_web()
    _load(item["url"], "now")
    history.add(item["url"], item["kind"])
    return "player"


def open_app(name):
    apps = load_apps()
    key = name.strip().lower()
    app = next((a for a in apps if a["name"].lower() == key), None) or \
        next((a for a in apps if key in a["name"].lower()), None)
    if not app:
        raise ValueError(f"No app called {name!r}. Apps: " + ", ".join(a["name"] for a in apps))
    return open_site(app["url"])


def go_home():
    try:
        mpv.command("stop")
    except Exception:
        pass
    if tv.enabled and not (tv.current_url() or HOME_URL).startswith(HOME_URL):
        tv.navigate(HOME_URL)


def go_back():
    sc = screen()
    if sc == "player":
        go_home()
    elif sc == "web":
        tv_input.key("alt+left")
    elif sc == "home":
        tv_input.key("esc")


def control(action, value=None):
    c = mpv.command
    if action == "toggle":
        c("cycle", "pause")
    elif action == "pause":
        c("set_property", "pause", True)
    elif action == "play":
        c("set_property", "pause", False)
    elif action == "stop":
        c("stop")
    elif action == "next":
        c("playlist-next", "force")
    elif action == "prev":
        c("playlist-prev", "force")
    elif action == "seek":
        c("seek", float(value), "relative")
    elif action == "seekto":
        c("seek", float(value), "absolute")
    elif action == "volume":
        c("set_property", "volume", max(0, min(130, float(value))))
    elif action == "volrel":
        c("add", "volume", float(value))
    elif action == "mute":
        c("cycle", "mute")
    elif action == "subs":
        c("cycle", "sub")
    elif action == "audio":
        c("cycle", "audio")
    elif action == "playindex":
        c("playlist-play-index", int(value))
    elif action == "remove":
        c("playlist-remove", int(value))
    elif action == "clear":
        c("playlist-clear")
    else:
        raise ValueError(f"unknown action {action!r}")


# ---------------------------------------------------------------- sleep timer
class SleepTimer:
    """Stops playback and goes home after N minutes, fading the player's volume over the last 30 s."""
    FADE = 30

    def __init__(self):
        self.at = None
        self.lock = threading.Lock()
        self.cancel = threading.Event()

    def set(self, minutes):
        minutes = float(minutes or 0)
        if not 0 <= minutes <= 24 * 60:
            raise ValueError("Minutes must be between 0 and 1440")
        with self.lock:
            self.cancel.set()  # stop the old timer (it restores the volume if it was fading)
            self.cancel = threading.Event()
            self.at = time.time() + minutes * 60 if minutes else None
            if self.at:
                threading.Thread(target=self._run, args=(self.at, self.cancel), daemon=True).start()
        return self.at

    def _run(self, at, cancel):
        start_vol = None
        try:
            while not cancel.is_set():
                left = at - time.time()
                if left <= 0:
                    break
                if left <= self.FADE:
                    if start_vol is None:
                        start_vol = mpv.get("volume")
                    if start_vol:
                        try:
                            mpv.command("set_property", "volume", start_vol * left / self.FADE)
                        except Exception:
                            pass
                cancel.wait(min(1.0, left))
            else:
                return
            print("sleep timer: stopping playback", flush=True)
            go_home()
        finally:
            if start_vol is not None:
                try:
                    mpv.command("set_property", "volume", start_vol)
                except Exception:
                    pass
            with self.lock:
                if self.cancel is cancel:
                    self.at = None


sleep_timer = SleepTimer()


def tv_key(key):
    """Remote buttons. In the player they map to mpv; elsewhere to keys in the browser."""
    sc = screen()
    if key == "home":
        return go_home()
    if key == "back":
        return go_back()
    if key in ("volup", "voldown"):  # phone volume buttons
        if sc == "web":
            return tv_input.key("up" if key == "volup" else "down")
        return control("volrel", 5 if key == "volup" else -5)
    if sc in ("player", "plain"):
        mapping = {"enter": ("toggle", None), "space": ("toggle", None), "left": ("seek", -10),
                   "right": ("seek", 30), "up": ("volrel", 5), "down": ("volrel", -5)}
        if key in mapping:
            return control(*mapping[key])
    tv_input.key(key)


# ---------------------------------------------------------------- updates
UPDATE_DIR = Path(os.environ.get("KIEK_UPDATE_DIR", "/var/lib/kiek"))


def version():
    try:
        return (Path(__file__).with_name("VERSION")).read_text().strip()
    except OSError:
        return "dev"


def update_status():
    st = {"state": "never", "message": "No update has run yet"}
    try:
        st = json.loads((UPDATE_DIR / "update-status.json").read_text())
    except Exception:
        pass
    st["version"] = version()
    st["available"] = UPDATE_DIR.is_dir() and os.access(UPDATE_DIR, os.W_OK)
    st["auto_update"] = os.environ.get("KIEK_AUTO_UPDATE", "1") == "1"
    st["source"] = os.environ.get("KIEK_REPO", "")
    if st.get("latest"):  # written by update.sh after each fetch (same format as VERSION)
        st["update_available"] = st["latest"].split(" · ")[0] != st["version"].split(" · ")[0]
    return st


def request_update(check_only=False):
    """Asks the root updater (kiek-update.path) to run. Kiek restarts if there is a new version.
    check_only: only fetch and report the newest version ("latest") without installing it."""
    if not (UPDATE_DIR.is_dir() and os.access(UPDATE_DIR, os.W_OK)):
        raise RuntimeError("Updates aren't installed on this Pi. Re-run install.sh")
    (UPDATE_DIR / "update-request").write_text(("check " if check_only else "") + str(time.time()))


def clean_uploads():
    cutoff = time.time() - UPLOAD_KEEP_HOURS * 3600
    current = {it.get("filename") for it in (mpv.get("playlist", []) or [])}
    for f in UPLOAD_DIR.glob("*"):
        if f.stat().st_mtime < cutoff and str(f) not in current:
            f.unlink(missing_ok=True)


def _watcher():
    """Learns titles for the recent list; shows a 'ready' banner in plain mode."""
    was_idle = None
    while True:
        time.sleep(2)
        if not mpv.ready():
            continue
        path, title = mpv.get("path"), mpv.get("media-title")
        if path and title:
            history.set_title(path, title)
        if tv.enabled:
            continue
        idle = mpv.get("idle-active")
        if idle and was_idle is not True:
            try:
                mpv.command("show-text", f"Kiek ready\nOpen http://{lan_ip()}:{PORT} on your phone", 86_400_000)
            except Exception:
                pass
        elif idle is False and was_idle:
            try:
                mpv.command("show-text", "", 1)
            except Exception:
                pass
        was_idle = idle


def start():
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    tv.start()
    mpv.start()
    threading.Thread(target=_watcher, daemon=True).start()
