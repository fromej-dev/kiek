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

from audio import Audio
from cec import cec
from spotify import SpotifyConnect
from spotify import _device as spotify_device
from tvinput import TvInput
from webmedia import WebMedia

# ---------------------------------------------------------------- settings
# The Pi app's release number: the one place to bump when the Pi app changes.
# (version() below is the git build stamp that update.sh writes.)
APP_VERSION = "1.13"
PORT = int(os.environ.get("KIEK_PORT", "8080"))
# Shared secret for the remote, the app, Home Assistant and MCP. The installer
# generates one; "off" (or empty, on installs from before 1.3) turns it off.
TOKEN = os.environ.get("KIEK_TOKEN", "").strip()
if TOKEN.lower() in ("off", "none", "no", "0", "false"):
    TOKEN = ""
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
# Turning the TV off also switches the Pi's HDMI signal off (with wlopm, when installed), so TVs
# without HDMI-CEC see "no signal" and many of them go to sleep. 0 keeps a black screen instead.
DISPLAY_OFF = os.environ.get("KIEK_DISPLAY_OFF", "1") != "0"
CDP_PORT = int(os.environ.get("KIEK_CDP_PORT", "9222"))
# While Chrome starts (several seconds on a Pi 4), the TV keeps showing the Kiek logo from the
# boot screen instead of going black. KIEK_BOOT=0 turns it off.
SPLASH = STATIC / "splash.png"
SPLASH_ON = os.environ.get("KIEK_BOOT", "1") != "0"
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


def wait_for_network(timeout=120):
    """Waits until the Pi has a network address (Kiek starts before the network at boot)."""
    end = time.time() + timeout
    while lan_ip() == "127.0.0.1" and time.time() < end:
        time.sleep(1)


def extract_url(text):
    m = URL_RE.search(text or "")
    if not m:
        return None
    url = m.group(1)
    # drop trailing punctuation, but keep a ")" that closes a "(" in the URL itself
    while url and url[-1] in ").,;" and not (url[-1] == ")" and url.count("(") >= url.count(")")):
        url = url[:-1]
    return url


YT_ID = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?(?:.*&)?v=|shorts/|live/|embed/))([\w-]{11})")


def thumb_for(url):
    """A preview picture for YouTube links (other sources have none)."""
    m = YT_ID.search(url or "")
    return f"https://i.ytimg.com/vi/{m.group(1)}/hqdefault.jpg" if m else None


def wants_browser(url):
    import apps  # web apps you added count as browser sites too
    host = (urlparse(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in [*BROWSER_HOSTS, *apps.browser_hosts()])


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
        self.splash = None
        self.page_shown = threading.Event()  # set by the home screen once it has drawn itself

    def env(self, for_clients=False):
        env = dict(os.environ, XDG_RUNTIME_DIR=str(self.run_dir), LIBSEAT_BACKEND="seatd",
                   MOZ_ENABLE_WAYLAND="1", WLR_LIBINPUT_NO_DEVICES="1", **audio.env())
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
        audio.wait_ready()  # the browser's sound should go through PipeWire when it's there
        while True:
            self.run_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.run_dir, 0o700)
            for f in ("wayland-0", "wayland-0.lock"):
                (self.run_dir / f).unlink(missing_ok=True)
            print("starting TV screen:", self.start_url, flush=True)
            self.current = self.start_url
            home = self.start_url == HOME_URL
            self.page_shown.clear()
            # #boot: the home screen starts with the same logo as the splash and fades it out
            url = self.start_url + ("#boot" if home and SPLASH_ON else "")
            self.proc = subprocess.Popen(KIOSK + browser_cmd(url), env=self.env(),
                                         start_new_session=True)
            sock = self.run_dir / "wayland-0"
            for _ in range(300):
                if sock.exists() or self.proc.poll() is not None:
                    break
                time.sleep(0.1)
            if self.proc.poll() is None:
                if home:
                    self._show_splash()
                time.sleep(1)
                self.ready.set()
            self.proc.wait()
            self.ready.clear()
            self._hide_splash()
            self.start_url, self.next_url = (self.next_url or HOME_URL), None
            if self.start_url == HOME_URL:
                print(f"TV screen exited ({self.proc.returncode}); restarting", flush=True)
                time.sleep(2)

    def _show_splash(self):
        """Shows the Kiek logo full screen (a second window under Chrome's) until the home screen
        has drawn itself, so the TV doesn't go black while Chrome starts."""
        if not (SPLASH_ON and SPLASH.exists() and shutil.which("mpv")):
            return
        self._hide_splash()
        try:
            proc = subprocess.Popen(
                ["mpv", "--no-config", "--really-quiet", "--vo=gpu,wlshm", "--gpu-context=wayland",
                 "--hwdec=no", "--fullscreen", "--no-audio", "--image-display-duration=inf",
                 "--keep-open=yes", "--osc=no", "--osd-level=0", "--no-input-default-bindings",
                 "--input-vo-keyboard=no", "--cursor-autohide=always", "--title=Kiek", str(SPLASH)],
                env=self.env(for_clients=True), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError as e:
            print("splash failed:", e, flush=True)
            return
        self.splash = proc

        def wait_for_home():  # never longer than 2 minutes, even if the home screen never says so
            self.page_shown.wait(120)
            time.sleep(0.3)  # Chrome's frame is on screen by now
            self._hide_splash(proc)
        threading.Thread(target=wait_for_home, daemon=True).start()

    def _hide_splash(self, only=None):
        proc = self.splash
        if proc is None or (only is not None and proc is not only):
            return
        self.splash = None
        try:
            proc.terminate()
        except ProcessLookupError:
            pass
        threading.Thread(target=proc.wait, daemon=True).start()

    def shown(self):
        """The home screen has drawn itself (it says so from tv.html)."""
        self.page_shown.set()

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

    def page(self):
        """The TV's page as DevTools lists it (url, webSocketDebuggerUrl), or None."""
        if not (self.enabled and self.chrome and SPAWN):
            return None
        pages = self._pages()
        return pages[0] if pages else None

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


audio = Audio(DATA_DIR, spawn=SPAWN)
tv = TvScreen()
web_media = WebMedia(lambda: tv.page())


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
        audio.wait_ready()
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
            if audio.pipewire():
                env = dict(env or os.environ, **audio.env())
            self.proc = subprocess.Popen(args + MPV_EXTRA + audio.mpv_args(), env=env)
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

    def loadfile(self, target, flags, options=None):
        """loadfile with per-file options (e.g. start=). mpv 0.38 added an index
        argument before the options, so pick the layout by version and fall back."""
        if not options:
            return self.command("loadfile", target, flags)
        m = re.search(r"0\.(\d+)", str(self.get("mpv-version", "")))
        new = not m or int(m.group(1)) >= 38
        # all options first; if this mpv rejects one (e.g. an older version), just start=
        tries = [options] + ([{"start": options["start"]}] if "start" in options and len(options) > 1 else [])
        for o in tries:
            opts = ",".join(f"{k}={v}" for k, v in o.items())
            for extra in ([(-1, opts), (opts,)] if new else [(opts,), (-1, opts)]):
                try:
                    return self.command("loadfile", target, flags, *extra)
                except RuntimeError:
                    continue
        return self.command("loadfile", target, flags)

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
            item = {"url": url, "kind": kind, "title": title, "time": int(time.time())}
            for k in ("pos", "dur"):  # keep the resume point
                if old and k in old:
                    item[k] = old[k]
            self.items.insert(0, item)
            del self.items[30:]
            self._save()

    def set_title(self, url, title):
        with self.lock:
            for i in self.items:
                if i["url"] == url and not i["title"] and title and title != url:
                    i["title"] = title
                    self._save()

    def set_position(self, url, pos, dur):
        """Remember where playback of url got to; forget it near the start or end,
        for live streams/unknown durations and for short clips."""
        with self.lock:
            item = next((i for i in self.items if i["url"] == url), None)
            if not item or item["kind"] == "site":
                return
            keep = (dur and dur >= RESUME_MIN_DURATION and pos is not None
                    and RESUME_MIN_POS <= pos < dur - max(RESUME_END_SECONDS, dur * RESUME_END_FRACTION))
            if keep:
                pos, dur = int(pos), int(dur)
                if item.get("pos") == pos and item.get("dur") == dur:
                    return
                item.update(pos=pos, dur=dur)
            elif "pos" in item or "dur" in item:
                item.pop("pos", None)
                item.pop("dur", None)
            else:
                return
            self._save()

    def resume_point(self, url):
        with self.lock:
            item = next((i for i in self.items if i["url"] == url), None)
            return (item or {}).get("pos") or 0

    def list(self):
        with self.lock:
            keep = [i for i in self.items if i["kind"] != "file" or Path(i["url"]).exists()]
            if len(keep) != len(self.items):
                self.items = keep
                self._save()
            return [dict(i, index=n, thumb=thumb_for(i["url"])) for n, i in enumerate(keep)]


RESUME_MIN_DURATION = 180   # shorter items always start from the beginning
RESUME_MIN_POS = 10         # stopped in the first seconds: start over next time
RESUME_END_SECONDS = 60     # within the last minute (or 5%) counts as watched
RESUME_END_FRACTION = 0.05
history = History()


_last_seen = [None]  # (path, pos, dur) the watcher saw last; saved when playback stops or changes


def save_position():
    """Store where the current item is (called before it gets replaced or stopped)."""
    path, pos, dur = mpv.get("path"), mpv.get("time-pos"), mpv.get("duration")
    if path and pos is not None and dur is not None:  # no duration yet: still loading
        history.set_position(path, pos, dur)
        _last_seen[0] = None  # newer than what the watcher has


def load_apps(include_hidden=False):
    """The home screen apps in their saved order: built-in ones plus the ones you added (see apps.py)."""
    import apps
    return apps.all_apps(include_hidden)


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
    s = {"ok": True, "tv_ui": tv.enabled, "screen": screen(), "address": f"http://{lan_ip()}:{PORT}",
         "spotify_connect": spotify.available}
    if sleep_timer.at:
        s["sleep_at"] = int(sleep_timer.at)
    if power.off:
        s["screen_off"] = True
    if s["screen"] == "web":
        s["web_url"] = tv.current_url()
        media = web_media.now_playing()
        if media:
            s["web_media"] = media  # Netflix, YouTube ... in the TV browser (see webmedia.py)
    if not mpv.ready():
        s.update(player_ready=False, idle=True, playlist=[])
        return _with_spotify(s)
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
    s["tracks"] = tracks() if not s["idle"] else {"audio": [], "sub": []}
    return _with_spotify(s)


def _with_spotify(s):
    """While Spotify plays here (and mpv doesn't), report it as what plays, so the remote,
    the TV, Home Assistant and Claude show it without knowing about Spotify."""
    if spotify.refused:
        s["spotify_refused"] = True  # Spotify won't let this account play over Connect (see spotify.py)
    sp = spotify.now_playing()
    if not sp:
        return s
    s["spotify"] = sp
    if s.get("player_ready") and not s.get("idle"):
        return s  # mpv plays (Spotify is paused behind it)
    s.update(player_ready=True, idle=False, source="spotify",
             title=" – ".join(x for x in (sp["name"], sp["artist"]) if x) or "Spotify",
             artist=sp["artist"], album=sp["album"], thumb=sp["cover"] or None,
             paused=sp["paused"], position=sp["position"], duration=sp["duration"],
             has_video=False, buffering=False, playlist=[], tracks={"audio": [], "sub": []})
    s.setdefault("volume", 0)
    s.setdefault("muted", False)
    return s


LANGS = {"en": "English", "eng": "English", "nl": "Dutch", "nld": "Dutch", "dut": "Dutch",
         "de": "German", "deu": "German", "ger": "German", "fr": "French", "fra": "French", "fre": "French",
         "es": "Spanish", "spa": "Spanish", "it": "Italian", "ita": "Italian", "pt": "Portuguese",
         "por": "Portuguese", "ja": "Japanese", "jpn": "Japanese", "und": ""}


def tracks(track_list=None):
    """Audio and subtitle tracks of what plays: id, lang, title, label, selected."""
    if track_list is None:
        track_list = mpv.get("track-list", []) or []
    out = {"audio": [], "sub": []}
    for t in track_list:
        kind = t.get("type")
        if kind not in out:
            continue
        lang, title = t.get("lang") or "", t.get("title") or ""
        name = LANGS.get(lang.lower(), lang)
        if title and name and name.lower() not in title.lower() and lang.lower() not in title.lower():
            label = f"{title} ({name})"
        else:
            label = title or name or f"Track {t.get('id')}"
        if t.get("forced"):
            label += " (forced)"
        out[kind].append({"id": t.get("id"), "lang": lang, "title": title, "label": label,
                          "selected": bool(t.get("selected"))})
    for kind in out:  # labels must be unique (Home Assistant picks by label)
        seen = {}
        for tr in out[kind]:
            seen[tr["label"]] = seen.get(tr["label"], 0) + 1
        for tr in out[kind]:
            if seen[tr["label"]] > 1:
                tr["label"] += f" #{tr['id']}"
    return out


# ---------------------------------------------------------------- actions
def fmt_time(sec):
    sec = int(sec or 0)
    h, m, x = sec // 3600, sec % 3600 // 60, sec % 60
    return f"{h}:{m:02d}:{x:02d}" if h else f"{m}:{x:02d}"


def _load(target, mode, start=0):
    """mode: 'now' replaces what plays, 'queue' appends, 'next' plays after current.
    start: resume position in seconds (only used with 'now')."""
    spotify.release()
    _on_play()  # screen and TV on + switch to the Pi (in the background)
    if mode == "queue":
        mpv.command("loadfile", target, "append-play")
    elif mode == "next":
        mpv.command("loadfile", target, "append-play")
        count = mpv.get("playlist-count", 1)
        pos = mpv.get("playlist-pos", -1)
        if pos is not None and pos >= 0 and count - 1 > pos + 1:
            mpv.command("playlist-move", count - 1, pos + 1)
    else:
        save_position()
        opts = None
        if start and start > 0:
            opts = {"start": int(start), "osd-playing-msg": f"Resuming from {fmt_time(start)}",
                    "osd-playing-msg-duration": 4000}
        mpv.loadfile(target, "replace", opts)
        mpv.command("set_property", "pause", False)


def _leave_web():
    """Leaving Netflix & co. before playing something else, so they stop playing."""
    if tv.enabled and screen() == "web":
        tv.navigate(HOME_URL)
        time.sleep(1.0)  # give the browser a moment to let go of the sound device


def open_site(url):
    if not tv.enabled:
        raise RuntimeError("The TV browser isn't installed on the Pi (see README)")
    spotify.release()
    _on_play()
    try:
        mpv.command("stop")
    except Exception:
        pass
    tv.navigate(url)
    history.add(url, "site", urlparse(url).hostname.replace("www.", "") if urlparse(url).hostname else url)
    return "web"


def cast_link(url, mode="now", resume=True):
    """Play a link: DRM sites open in the TV browser, everything else in mpv.
    Casting a link that's in Recent with a saved position resumes it."""
    if mode == "browser" or wants_browser(url):
        return open_site(url)
    _leave_web()
    _load(url, mode, history.resume_point(url) if resume else 0)
    history.add(url, "link")
    return "player"


def youtube_search(query, mode="now"):
    _leave_web()
    target = "ytdl://ytsearch1:" + query
    _load(target, mode)
    history.add(target, "link", f"YouTube: {query}")
    return "player"


YTDLP = os.environ.get("KIEK_YTDLP", "yt-dlp")
_yt_cache = {}  # (query, limit) -> (time, results)
_yt_cache_lock = threading.Lock()
YT_CACHE_SECONDS = 600


def youtube_results(query, limit=10):
    """Search YouTube without playing: [{id, url, title, channel, duration, thumb, live}]."""
    query = " ".join(str(query or "").split())
    if not query:
        raise ValueError("Type what to search for")
    limit = max(1, min(int(limit or 10), 25))
    key = (query.lower(), limit)
    with _yt_cache_lock:
        hit = _yt_cache.get(key)
        if hit and time.time() - hit[0] < YT_CACHE_SECONDS:
            return hit[1]
    try:
        p = subprocess.run([YTDLP, "--flat-playlist", "-J", "--no-warnings", "--ignore-config",
                            f"ytsearch{limit}:{query}"], capture_output=True, text=True, timeout=30)
    except FileNotFoundError:
        raise RuntimeError("yt-dlp isn't installed on the Pi") from None
    except subprocess.TimeoutExpired:
        raise RuntimeError("YouTube took too long to answer, try again") from None
    if p.returncode != 0:
        err = (p.stderr or "").strip().splitlines()
        raise RuntimeError("YouTube search failed" + (f": {err[-1]}" if err else ""))
    try:
        entries = json.loads(p.stdout).get("entries") or []
    except ValueError:
        raise RuntimeError("YouTube search gave an unreadable answer") from None
    results = []
    for e in entries:
        vid = (e or {}).get("id")
        if not vid:
            continue
        url = e.get("url") or ""
        if not url.startswith("http"):
            url = f"https://www.youtube.com/watch?v={vid}"
        dur = e.get("duration")
        results.append({
            "id": vid, "url": url, "title": e.get("title") or url,
            "channel": e.get("channel") or e.get("uploader") or "",
            "duration": int(dur) if isinstance(dur, (int, float)) else None,
            "thumb": thumb_for(url) or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
            "live": e.get("live_status") == "is_live",
        })
    with _yt_cache_lock:
        now = time.time()
        for k in [k for k, v in _yt_cache.items() if now - v[0] >= YT_CACHE_SECONDS]:
            del _yt_cache[k]
        if len(_yt_cache) >= 50:
            _yt_cache.pop(next(iter(_yt_cache)))
        _yt_cache[key] = (now, results)
    return results


def play_file(path, mode="now", start=0):
    _leave_web()
    _load(str(path), mode, start)
    history.add(str(path), "file", display_name(str(path)))


def play_history(index, from_start=False):
    """Play a recent item again, from where it was left unless from_start."""
    items = history.list()
    if not 0 <= index < len(items):
        raise ValueError("That item isn't in the recent list any more")
    item = items[index]
    if item["kind"] == "site":
        return open_site(item["url"])
    start = 0 if from_start else item.get("pos") or 0
    if item["kind"] == "file":
        play_file(item["url"], start=start)
        return "player"
    _leave_web()
    _load(item["url"], "now", start)
    history.add(item["url"], item["kind"])
    return "player"


def open_app(name):
    apps = load_apps(include_hidden=True)  # a hidden built-in app still opens by name
    key = name.strip().lower()
    app = next((a for a in apps if a["name"].lower() == key or a.get("id") == key), None) or \
        next((a for a in apps if key in a["name"].lower()), None)
    if not app:
        raise ValueError(f"No app called {name!r}. Apps: " + ", ".join(a["name"] for a in apps))
    return open_site(app["url"])


def go_home():
    spotify.stop()
    save_position()
    try:
        mpv.command("stop")
    except Exception:
        pass
    if tv.enabled and not (tv.current_url() or HOME_URL).startswith(HOME_URL):
        tv.navigate(HOME_URL)


# ---------------------------------------------------------------- Spotify Connect
def _spotify_claim():
    """Spotify is about to make sound: stop mpv and leave Netflix & co. so the sound output is free.
    librespot waits for this (see spotify.py), so it returns once the output is let go."""
    _on_play()
    try:
        if mpv.get("idle-active", True) is False:
            save_position()
            mpv.command("stop")
    except Exception:
        pass
    if tv.enabled and screen() == "web":
        _leave_web()


def spotify_only():
    """Spotify plays here and mpv doesn't."""
    return bool(spotify.now_playing()) and mpv.get("idle-active", True) is not False


spotify = SpotifyConnect(DATA_DIR, spawn=SPAWN, on_play=_spotify_claim,
                         device=lambda: audio.alsa_device(spotify_device()))


def go_back():
    sc = screen()
    if sc == "player":
        go_home()
    elif sc == "web":
        tv_input.key("alt+left")
    elif sc == "home":
        tv_input.key("esc")


def control(action, value=None):
    # Kiek can't pause Spotify from here (librespot has no remote control), so pause and stop
    # hand it back to the phone. Everything else goes to mpv, which is idle anyway.
    if action in ("toggle", "pause", "stop") and spotify_only():
        spotify.stop()
        return
    # A website plays (Netflix, YouTube ...): play and pause its video.
    if action in ("toggle", "pause", "play") and screen() == "web" and web_media.control(action):
        return
    c = mpv.command
    if action == "toggle":
        c("cycle", "pause")
    elif action == "pause":
        c("set_property", "pause", True)
    elif action == "play":
        c("set_property", "pause", False)
    elif action == "stop":
        save_position()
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
    elif action == "set_sub":
        off = value in (None, "", "no", "off", False, 0, "0")
        c("set_property", "sid", "no" if off else int(value))
    elif action == "set_audio":
        c("set_property", "aid", int(value))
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
    """Remote buttons. In the player they map to mpv; elsewhere to keys in the browser.
    While the TV is off, the first key only switches it back on."""
    if power.off:
        return power.set("on")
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


# ---------------------------------------------------------------- on/off
class Power:
    """Off: stops what plays, goes home and blacks out the screen (tv.html turns black and the HDMI
    signal goes off when wlopm can do that). With HDMI-CEC the TV itself goes to standby as well.
    Anything that starts playing, or a remote key, switches it back on."""

    def __init__(self):
        self.off = False

    def set(self, action):
        if action == "off":
            sleep_timer.set(0)
            go_home()
            self.off = True
            _display(False)
            cec.request("off")
        else:
            self.wake()
            cec.request("on")
        return "standby" if self.off else "on"

    def wake(self):
        if self.off:
            self.off = False
            _display(True)

    def state(self):
        """'on' or 'standby': what the TV reports over HDMI-CEC when it can, else what Kiek did."""
        if self.off:
            return "standby"
        return cec.state()["tv_power"] or "on"


def _display(on):
    """Switches the HDMI signal on or off (wlr output power management; quietly does nothing
    without wlopm or the TV browser)."""
    if not (DISPLAY_OFF and SPAWN and tv.enabled and shutil.which("wlopm")):
        return

    def go():
        try:
            subprocess.run(["wlopm", "--on" if on else "--off", "*"], env=tv.env(for_clients=True),
                           capture_output=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            print("wlopm failed:", e, flush=True)
    threading.Thread(target=go, daemon=True).start()


power = Power()


def _on_play():
    """Something was cast, opened or started on Spotify: screen on, TV on and switched to the Pi."""
    power.wake()
    cec.on_play()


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
    st["app_version"] = APP_VERSION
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
    """Learns titles and resume positions for the recent list; shows a 'ready' banner in plain mode."""
    was_idle = None
    saved_at = 0
    banner_ip = None  # the address in the banner; Kiek starts before the network, so it can change
    while True:
        time.sleep(2)
        if not mpv.ready():
            continue
        path, title = mpv.get("path"), mpv.get("media-title")
        if path and title:
            history.set_title(path, title)
        pos = mpv.get("time-pos") if path else None
        last = _last_seen[0]
        if last and last[0] != path:
            history.set_position(*last)  # it stopped or something else started
            _last_seen[0] = None
        dur = mpv.get("duration") if pos is not None else None
        if path and pos is not None and dur is not None and not mpv.get("seeking", False):
            _last_seen[0] = (path, pos, dur)
            if time.time() - saved_at >= 10:
                history.set_position(path, pos, dur)
                saved_at = time.time()
        if tv.enabled:
            continue
        idle = mpv.get("idle-active")
        ip = lan_ip() if idle else banner_ip
        if idle and (was_idle is not True or ip != banner_ip):
            banner_ip = ip
            try:
                mpv.command("show-text", f"Kiek ready\nOpen http://{ip}:{PORT} on your phone", 86_400_000)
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
    if SPAWN:  # librespot picks its sound output once: wait for PipeWire like the players do.
        # Kiek starts before the network is up (for a quick boot); librespot announces itself on the
        # network when it starts, so it waits for an address too.
        threading.Thread(target=lambda: (audio.wait_ready(), wait_for_network(), spotify.start()),
                         daemon=True).start()
    else:
        spotify.start()
    cec.start()
    audio.start()
    threading.Thread(target=_watcher, daemon=True).start()
