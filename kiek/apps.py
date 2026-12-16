"""Apps on the Kiek home screen: the built-in ones plus web apps you add yourself.

Adding a site ("install") works like "Add to home screen" on a phone:
- if the site is a PWA (it links a web app manifest), its name, start page,
  icon and colours come from that manifest;
- otherwise it becomes a bookmark with the page title and the best icon the
  page offers (apple-touch-icon, the largest <link rel=icon>, /favicon.ico).

Installed apps live in DATA_DIR/installed-apps.json and their icons in
DATA_DIR/app-icons/, so Kiek updates never touch them. They open full screen
in the TV browser, just like Netflix. Standard library only.

The home screen layout (the order of all apps, and which built-in apps are
hidden) lives in DATA_DIR/home-layout.json. Apps it doesn't mention, such as
a newly added app or a new built-in one after an update, go at the end.
"""
import base64
import colorsys
import gzip
import hashlib
import json
import re
import threading
import time
import zlib
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote_to_bytes, urljoin, urlparse
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core import DATA_DIR, STATIC

INSTALLED = DATA_DIR / "installed-apps.json"
LAYOUT = DATA_DIR / "home-layout.json"
ICON_DIR = DATA_DIR / "app-icons"
USER_AGENT = ("Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/131.0 Safari/537.36 Kiek/1")
TIMEOUT = 6
PAGE_LIMIT = 1_500_000
MANIFEST_LIMIT = 512_000
ICON_LIMIT = 2_000_000
# Sites whose links should keep playing in the video player even when added as an app.
PLAYER_HOSTS = ("youtube.com", "youtu.be", "vimeo.com", "twitch.tv", "dailymotion.com", "soundcloud.com")
ICON_TYPES = {
    "image/png": "png", "image/jpeg": "jpg", "image/jpg": "jpg", "image/webp": "webp", "image/gif": "gif",
    "image/svg+xml": "svg", "image/x-icon": "ico", "image/vnd.microsoft.icon": "ico", "image/ico": "ico",
}
ICON_MIME = {"png": "image/png", "jpg": "image/jpeg", "webp": "image/webp", "gif": "image/gif",
             "svg": "image/svg+xml", "ico": "image/x-icon"}
ICON_NAME = re.compile(r"^[a-z0-9][a-z0-9-]{0,80}\.(png|jpg|webp|gif|svg|ico)$")

_lock = threading.Lock()


# ---------------------------------------------------------------- storage
def _builtin_id(a):
    return str(a.get("id") or re.sub(r"[^a-z0-9]+", "-", a["name"].lower()).strip("-") or "app")


def builtin():
    """The built-in apps (or your own copy in DATA_DIR/apps.json, which replaces them), each with an id."""
    for f in (DATA_DIR / "apps.json", STATIC / "apps.json"):
        try:
            items = [a for a in json.loads(f.read_text()) if isinstance(a, dict) and a.get("name") and a.get("url")]
        except Exception:
            continue
        return [dict(a, id=_builtin_id(a)) for a in items]
    return []


def installed():
    try:
        items = json.loads(INSTALLED.read_text())
        return [a for a in items if isinstance(a, dict) and a.get("name") and a.get("url")]
    except Exception:
        return []


def _save(items):
    INSTALLED.parent.mkdir(parents=True, exist_ok=True)
    tmp = INSTALLED.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, indent=1, ensure_ascii=False))
    tmp.replace(INSTALLED)


def layout():
    """{"order": [app ids], "hidden": [built-in app ids]}"""
    try:
        d = json.loads(LAYOUT.read_text())
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    clean = lambda v: [str(x) for x in v if isinstance(x, str)] if isinstance(v, list) else []  # noqa: E731
    return {"order": clean(d.get("order")), "hidden": clean(d.get("hidden"))}


def _save_layout(d):
    LAYOUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = LAYOUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1))
    tmp.replace(LAYOUT)


def all_apps(include_hidden=False):
    """The home screen apps in their saved order, without hidden built-in ones."""
    lay = layout()
    hidden = set(lay["hidden"])
    items = [a for a in builtin() if include_hidden or a["id"] not in hidden]
    items += [dict(a, installed=True) for a in installed()]
    pos = {k: i for i, k in enumerate(lay["order"])}
    # sorted() is stable: apps the layout doesn't know keep their default order, after the rest
    return sorted(items, key=lambda a: pos.get(a.get("id"), len(pos)))


def hidden_apps():
    """Built-in apps that were removed from the home screen (and can be put back)."""
    hidden = layout()["hidden"]
    return [a for a in builtin() if a["id"] in hidden]


def _find(items, key):
    key = str(key or "").strip()
    return next((a for a in items if a.get("id") == key), None) or \
        next((a for a in items if a["name"].lower() == key.lower()), None)


def set_order(ids):
    """Save the home screen order: a list of app ids, first to last."""
    if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
        raise ValueError("Give the app ids in their new order")
    with _lock:
        known = [a["id"] for a in all_apps(include_hidden=True)]
        order = list(dict.fromkeys(x for x in ids if x in known))
        order += [x for x in known if x not in order]  # anything left out keeps its place at the end
        d = layout()
        d["order"] = order
        _save_layout(d)
    return all_apps()


def move(key, position):
    """Move one app to a place on the home screen (1 = first). Returns the app."""
    try:
        position = int(position)
    except (TypeError, ValueError):
        raise ValueError("Give the new position as a number (1 = first)") from None
    with _lock:
        items = all_apps()
        app = _find(items, key)
        if not app:
            raise ValueError(f"No app called {key!r} on the home screen")
        ids = [a["id"] for a in items if a is not app]
        ids.insert(max(0, min(len(ids), position - 1)), app["id"])
    set_order(ids)
    return app


def restore(key=None):
    """Put hidden built-in apps back on the home screen: one (by id or name) or, without a key, all."""
    with _lock:
        d = layout()
        if key:
            app = _find(hidden_apps(), key)
            if not app:
                raise ValueError(f"{key!r} isn't a hidden built-in app")
            back = [app]
        else:
            back = hidden_apps()
        d["hidden"] = [x for x in d["hidden"] if x not in {a["id"] for a in back}]
        _save_layout(d)
    return back


def browser_hosts():
    """Hosts of installed apps: links to them open in the TV browser, not the video player."""
    out = set()
    for a in installed():
        h = (urlparse(a["url"]).hostname or "").lower().removeprefix("www.")
        if h and not any(h == p or h.endswith("." + p) for p in PLAYER_HOSTS):
            out.add(h)
    return out


def icon_file(name):
    """Path of an installed icon, or None for anything that isn't a plain icon file name."""
    if not ICON_NAME.match(name or ""):
        return None
    p = (ICON_DIR / name).resolve()
    if p.parent != ICON_DIR.resolve() or not p.is_file():
        return None
    return p, ICON_MIME[p.suffix[1:]]


def remove(key):
    """Remove an app by id or name. An added app is deleted; a built-in one is hidden
    (restore() puts it back)."""
    key = str(key or "").strip()
    if not key:
        raise ValueError("Say which app to remove")
    with _lock:
        items = installed()
        hit = _find(items, key)
        if not hit:
            app = _find(builtin(), key)
            if not app:
                raise ValueError(f"No app called {key!r}")
            d = layout()
            if app["id"] not in d["hidden"]:
                d["hidden"].append(app["id"])
                _save_layout(d)
            return dict(app, hidden=True)
        _save([a for a in items if a is not hit])
    icon = hit.get("icon", "")
    if icon.startswith("/app-icons/"):
        found = icon_file(icon.split("?")[0].rsplit("/", 1)[-1])
        if found:
            found[0].unlink(missing_ok=True)
    return hit


# ---------------------------------------------------------------- fetching
def _fetch(url, limit, accept="*/*"):
    """GET a URL. Returns (bytes, content type, final URL, charset)."""
    if urlparse(url).scheme not in ("http", "https"):
        raise ValueError("Only http and https links can be added")
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept,
                                "Accept-Language": "en,nl;q=0.8", "Accept-Encoding": "gzip"})
    with urlopen(req, timeout=TIMEOUT) as r:
        if urlparse(r.geturl()).scheme not in ("http", "https"):
            raise ValueError("The site redirected somewhere Kiek can't follow")
        body = r.read(limit + 1)
        if r.headers.get("Content-Encoding", "").lower() == "gzip":
            body = gzip.decompress(body) if len(body) <= limit else b""
        elif r.headers.get("Content-Encoding", "").lower() == "deflate":
            body = zlib.decompress(body)
        return body[:limit], r.headers.get_content_type(), r.geturl(), r.headers.get_content_charset()


def _data_url(url, limit):
    """Decode a data: URL (some sites inline their icons)."""
    head, _, data = url[5:].partition(",")
    mime = head.split(";")[0].lower() or "text/plain"
    raw = base64.b64decode(data) if head.endswith(";base64") else unquote_to_bytes(data)
    if len(raw) > limit:
        raise ValueError("icon too big")
    return raw, mime


class _PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.metas, self.base = [], {}, None
        self.title, self._in_title = "", False

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "link" and a.get("href"):
            a["rel"] = a.get("rel", "").lower().split()
            self.links.append(a)
        elif tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key and "content" in a:
                self.metas.setdefault(key, a["content"].strip())
        elif tag == "base" and a.get("href") and self.base is None:
            self.base = a["href"]
        elif tag == "title" and not self.title:
            self._in_title = True

    def handle_endtag(self, tag):
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data


def _sizes(s):
    """'192x192 512x512' -> 512; 'any' (SVG) -> 1024; unknown -> 0."""
    best = 0
    for part in (s or "").lower().split():
        if part == "any":
            return 1024
        m = re.match(r"(\d+)x(\d+)", part)
        if m:
            best = max(best, min(int(m.group(1)), int(m.group(2))))
    return best


def pick_manifest_icon(icons, base):
    """The best manifest icon: purpose 'any' over 'maskable', at least 192 px, close to 512 px."""
    cands = []
    for ic in icons or []:
        if not isinstance(ic, dict) or not ic.get("src"):
            continue
        purposes = str(ic.get("purpose") or "any").lower().split()
        if "any" in purposes:
            rank = 0
        elif "maskable" in purposes:
            rank = 1
        else:
            continue  # monochrome icons only make sense as masks
        size = _sizes(ic.get("sizes"))
        if not size and (str(ic.get("type", "")).endswith("svg") or str(ic["src"]).lower().split("?")[0].endswith(".svg")):
            size = 1024
        big = size >= 192
        cands.append(((0 if big else 1), rank, abs(size - 512) if big else -size, urljoin(base, ic["src"])))
    return [c[3] for c in sorted(cands)]


def page_icons(p, base):
    """Icon candidates from a page without a manifest, best first."""
    touch, other = [], []
    for ln in p.links:
        rel = ln["rel"]
        url = urljoin(base, ln["href"])
        if any(r.startswith("apple-touch-icon") for r in rel):
            touch.append((_sizes(ln.get("sizes")) or 180, url))
        elif "icon" in rel and "mask-icon" not in rel:
            size = _sizes(ln.get("sizes")) or (1024 if ln.get("type", "").endswith("svg") or url.endswith(".svg") else 16)
            other.append((size, url))
    out = [u for _, u in sorted(touch, reverse=True)] + [u for _, u in sorted(other, reverse=True)]
    out.append(urljoin(base, "/favicon.ico"))
    return out


# ---------------------------------------------------------------- colours
def _hex(c):
    """CSS colour -> '#rrggbb', or None if we can't read it."""
    c = str(c or "").strip().lower()
    m = re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})(?:[0-9a-f]{2})?", c) or re.fullmatch(r"#([0-9a-f]{3})[0-9a-f]", c)
    if m:
        h = m.group(1)
        return "#" + ("".join(x * 2 for x in h) if len(h) == 3 else h)
    m = re.fullmatch(r"rgba?\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+).*\)", c)
    if m:
        return "#" + "".join(f"{min(255, int(x)):02x}" for x in m.groups())
    named = {"black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000", "blue": "#0000ff",
             "navy": "#000080", "purple": "#800080", "teal": "#008080", "orange": "#ffa500", "gray": "#808080"}
    return named.get(c)


def _tile_colour(*cands, seed=""):
    """A tile background that white text is readable on: the first colour that is dark
    enough (but not black), else the first colour darkened, else one made from the seed."""
    rgbs = []
    for c in cands:
        h = _hex(c)
        if h:
            rgb = tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
            rgbs.append((rgb, (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255))
    for (r, g, b), lum in rgbs:
        if 0.1 <= lum <= 0.42:
            return f"#{r:02x}{g:02x}{b:02x}"
    for (r, g, b), lum in rgbs:
        if lum > 0.42 and max(r, g, b) - min(r, g, b) > 24:  # a light but real colour: darken it
            f = 0.42 / lum
            return f"#{int(r * f):02x}{int(g * f):02x}{int(b * f):02x}"
    hue = int(hashlib.sha1(seed.encode()).hexdigest()[:4], 16) / 65535
    r, g, b = colorsys.hls_to_rgb(hue, 0.28, 0.45)
    return "#" + "".join(f"{int(x * 255):02x}" for x in (r, g, b))


# ---------------------------------------------------------------- install
def _slug(name, url):
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:32] or "app"
    return f"{s}-{hashlib.sha1(url.encode()).hexdigest()[:6]}"


def _save_icon(urls, app_id):
    """Download the first icon that works. Returns '/app-icons/<file>' or None."""
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    for url in urls:
        try:
            if url.startswith("data:"):
                body, ctype = _data_url(url, ICON_LIMIT)
            else:
                body, ctype, _, _ = _fetch(url, ICON_LIMIT, "image/*")
            ext = ICON_TYPES.get(ctype)
            if not ext:  # some servers say octet-stream; sniff the bytes
                ext = ("png" if body.startswith(b"\x89PNG") else "jpg" if body.startswith(b"\xff\xd8")
                       else "gif" if body.startswith(b"GIF8") else "webp" if body[8:12] == b"WEBP"
                       else "ico" if body.startswith(b"\x00\x00\x01\x00")
                       else "svg" if b"<svg" in body[:2000].lower() else None)
            if not ext or len(body) < 16 or len(body) >= ICON_LIMIT:
                continue
            for old in ICON_DIR.glob(app_id + ".*"):
                old.unlink(missing_ok=True)
            (ICON_DIR / f"{app_id}.{ext}").write_bytes(body)
            return f"/app-icons/{app_id}.{ext}?v={int(time.time())}"
        except Exception:
            continue
    return None


def inspect(url):
    """Look at a site and describe the app it would become (doesn't save anything)."""
    url = url.strip()
    if re.match(r"^[a-z][a-z0-9+.-]*:", url, re.I) and not re.match(r"^https?://", url, re.I) \
            and not re.match(r"^[\w.-]+:\d+(/|$)", url):
        raise ValueError("Only http and https links can be added")
    accept = "text/html,application/xhtml+xml,*/*;q=0.8"
    try:
        if re.match(r"^https?://", url, re.I):
            body, ctype, final, charset = _fetch(url, PAGE_LIMIT, accept)
        else:  # typed without http(s)://: try https first, then plain http
            try:
                url = "https://" + url
                body, ctype, final, charset = _fetch(url, PAGE_LIMIT, accept)
            except HTTPError:
                raise
            except OSError:
                url = "http://" + url[8:]
                body, ctype, final, charset = _fetch(url, PAGE_LIMIT, accept)
    except HTTPError:
        root = urljoin(url, "/")
        if root == url:
            raise
        body, ctype, final, charset = _fetch(root, PAGE_LIMIT, accept)  # e.g. a page that needs a login
    p = _PageParser()
    if "html" in ctype or body.lstrip()[:20].lower().startswith((b"<!doctype", b"<html")):
        try:
            p.feed(body.decode(charset or "utf-8", errors="replace"))
        except Exception:
            pass
    base = urljoin(final, p.base) if p.base else final
    host = (urlparse(final).hostname or "").removeprefix("www.")

    manifest, manifest_url = None, None
    link = next((ln for ln in p.links if "manifest" in ln["rel"]), None)
    if link:
        manifest_url = urljoin(base, link["href"])
        try:
            mbody, _, manifest_url, mcs = _fetch(manifest_url, MANIFEST_LIMIT,
                                                 "application/manifest+json,application/json,*/*;q=0.5")
            manifest = json.loads(mbody.decode(mcs or "utf-8-sig", errors="replace"))
            if not isinstance(manifest, dict):
                manifest = None
        except Exception:
            manifest = None

    title = re.sub(r"\s+", " ", p.title).strip()
    if manifest:
        start = urljoin(manifest_url, str(manifest.get("start_url") or "")) if manifest.get("start_url") else final
        if urlparse(start).netloc != urlparse(final).netloc or urlparse(start).scheme not in ("http", "https"):
            start = final  # the spec ignores a start_url on another origin
        scope = urljoin(manifest_url, str(manifest.get("scope") or ".")) if manifest.get("scope") else urljoin(start, ".")
        name = str(manifest.get("short_name") or manifest.get("name") or "").strip()
        if len(name) > 18 and manifest.get("short_name"):
            name = str(manifest["short_name"]).strip()
        name = name or p.metas.get("application-name") or title or host
        icons = pick_manifest_icon(manifest.get("icons"), manifest_url) + page_icons(p, base)
        colour = _tile_colour(manifest.get("theme_color"), manifest.get("background_color"),
                              p.metas.get("theme-color"), seed=host)
        info = {"kind": "pwa", "name": name, "url": start, "scope": scope,
                "theme_color": _hex(manifest.get("theme_color")),
                "background_color": _hex(manifest.get("background_color")),
                "description": str(manifest.get("description") or "")[:200]}
    else:
        name = (p.metas.get("application-name") or p.metas.get("apple-mobile-web-app-title")
                or p.metas.get("og:site_name") or title or host)
        icons = page_icons(p, base)
        colour = _tile_colour(p.metas.get("theme-color"), seed=host)
        info = {"kind": "bookmark", "name": name, "url": final,
                "theme_color": _hex(p.metas.get("theme-color"))}
    info["name"] = re.sub(r"\s+", " ", str(info["name"])).strip()[:40] or host
    info["color"] = colour
    return info, icons


def install(url):
    """Add a site to the home screen. Returns the new app (with 'kind': 'pwa' or 'bookmark')."""
    if not url or not str(url).strip():
        raise ValueError("Give the link of the site to add")
    try:
        info, icons = inspect(str(url))
    except ValueError:
        raise
    except Exception as e:  # noqa: BLE001
        raise ValueError(f"Couldn't open that site ({getattr(e, 'reason', None) or e})") from e
    with _lock:
        items = installed()
        same = next((a for a in items if a["url"] == info["url"]), None)
        app_id = same["id"] if same else _slug(info["name"], info["url"])
        taken = {a["name"].lower() for a in builtin()} | {a["name"].lower() for a in items if a is not same}
        name, n = info["name"], 2
        while name.lower() in taken:
            name, n = f"{info['name']} {n}", n + 1
        app = {"id": app_id, "name": name, "url": info["url"], "color": info["color"], "kind": info["kind"],
               "source": str(url).strip(), "added": int(time.time())}
        for k in ("scope", "theme_color", "background_color", "description"):
            if info.get(k):
                app[k] = info[k]
    icon = _save_icon(icons, app_id)  # outside the lock: it's network I/O
    if icon:
        app["icon"] = icon
    with _lock:
        items = [a for a in installed() if a.get("id") != app_id]
        items.append(app)
        _save(items)
    return dict(app, installed=True)
