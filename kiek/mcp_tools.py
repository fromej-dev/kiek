"""MCP (Model Context Protocol) server for Kiek, so Claude can control the TV.

Served by the Pi at /mcp (Streamable HTTP, JSON responses). Claude Code can
connect to it directly; Claude Desktop connects through kiek_mcp_bridge.py.
"""
import json

import core

PROTOCOLS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

INSTRUCTIONS = (
    "Kiek controls a TV (Raspberry Pi). Videos from links play in a media player; "
    "Netflix and other streaming sites open in a full-screen browser on the TV. "
    "Check get_status first when unsure what is on screen. To find something on Netflix, "
    "open https://www.netflix.com/search?q=<query>; the user picks and presses play with "
    "their phone, or use press_key/type_text. For YouTube, use play_youtube_search."
)


def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


MODE = {"type": "string", "enum": ["now", "next", "queue"],
        "description": "now = play immediately, next = after the current item, queue = at the end"}

TOOLS = [
    {"name": "get_status",
     "description": "What the TV shows now (home screen, player or a website), what is playing, position, volume and the queue.",
     "inputSchema": _obj({}), "annotations": {"readOnlyHint": True}},
    {"name": "cast",
     "description": "Play a link on the TV: YouTube, Vimeo, Twitch, direct video/audio/stream URLs and most video sites "
                    "(a video that was stopped halfway resumes where it was). "
                    "Netflix, Prime Video, Disney+, Videoland, NPO Start and Spotify links open in the TV browser instead.",
     "inputSchema": _obj({"url": {"type": "string"}, "mode": MODE}, ["url"])},
    {"name": "play_youtube_search",
     "description": "Search YouTube and play the top result on the TV.",
     "inputSchema": _obj({"query": {"type": "string"}, "mode": MODE}, ["query"])},
    {"name": "player_control",
     "description": "Control the media player: play, pause, toggle, stop, next, previous, mute (toggle), "
                    "subtitles (cycle), audio_track (cycle), clear_queue.",
     "inputSchema": _obj({"action": {"type": "string", "enum": [
         "play", "pause", "toggle", "stop", "next", "previous", "mute", "subtitles", "audio_track", "clear_queue"]}},
         ["action"])},
    {"name": "set_track",
     "description": "Choose the subtitle or audio track of the playing video. get_status lists the tracks "
                    "(id, language, title, selected). For subtitles, track \"off\" turns them off.",
     "inputSchema": _obj({"kind": {"type": "string", "enum": ["subtitles", "audio"]},
                          "track": {"type": ["integer", "string"],
                                    "description": "Track id from get_status, or \"off\" (subtitles only)"}},
                         ["kind", "track"])},
    {"name": "seek",
     "description": "Jump in the playing video. relative=true moves by that many seconds (negative = back); "
                    "relative=false goes to that position in seconds.",
     "inputSchema": _obj({"seconds": {"type": "number"}, "relative": {"type": "boolean", "default": True}}, ["seconds"])},
    {"name": "set_volume",
     "description": "Player volume. Give level (0-100) to set it, or change (e.g. 10 or -10) to adjust it. "
                    "For Netflix and other websites use press_key up/down instead.",
     "inputSchema": _obj({"level": {"type": "number"}, "change": {"type": "number"}})},
    {"name": "list_apps",
     "description": "The apps (streaming sites) on the TV home screen.",
     "inputSchema": _obj({}), "annotations": {"readOnlyHint": True}},
    {"name": "open_app",
     "description": "Open an app from the home screen on the TV, by name (e.g. Netflix, YouTube).",
     "inputSchema": _obj({"name": {"type": "string"}}, ["name"])},
    {"name": "open_website",
     "description": "Open any web page full screen in the TV browser (e.g. https://www.netflix.com/search?q=dark).",
     "inputSchema": _obj({"url": {"type": "string"}}, ["url"])},
    {"name": "go_home",
     "description": "Stop what is playing and show the Kiek home screen.",
     "inputSchema": _obj({})},
    {"name": "list_recent",
     "description": "Recently played links, files and sites, newest first, with an index for play_recent.",
     "inputSchema": _obj({}), "annotations": {"readOnlyHint": True}},
    {"name": "play_recent",
     "description": "Play an item from list_recent again. Videos resume where they were stopped "
                    "(see resume_from in list_recent) unless from_start=true.",
     "inputSchema": _obj({"index": {"type": "integer"}, "from_start": {"type": "boolean", "default": False}},
                         ["index"])},
    {"name": "press_key",
     "description": "Press a remote/keyboard key on the TV: up, down, left, right, enter, back, home, space, esc, tab, "
                    "f (full screen), or combos like alt+left. On the home screen arrows move between tiles; in Netflix "
                    "space = play/pause, left/right = 10 s back/forward, up/down = volume.",
     "inputSchema": _obj({"key": {"type": "string"}, "times": {"type": "integer", "default": 1}}, ["key"])},
    {"name": "get_update_status",
     "description": "Kiek's installed version and the result of the last over-the-air update.",
     "inputSchema": _obj({}), "annotations": {"readOnlyHint": True}},
    {"name": "update_kiek",
     "description": "Make the Pi check its git repository for a new Kiek version and install it. "
                    "If there is one, Kiek restarts (about a minute) and rolls back by itself if the new "
                    "version doesn't start. Call get_update_status afterwards to see the result.",
     "inputSchema": _obj({})},
    {"name": "type_text",
     "description": "Type text into the focused field in the TV browser (e.g. a search box). enter=true presses Enter after.",
     "inputSchema": _obj({"text": {"type": "string"}, "enter": {"type": "boolean", "default": False}}, ["text"])},
]

_CONTROL = {"previous": "prev", "subtitles": "subs", "audio_track": "audio", "clear_queue": "clear"}


def _summary(s):
    out = {"screen": s.get("screen")}
    if s.get("web_url"):
        out["website"] = s["web_url"]
    if s.get("player_ready") and not s.get("idle"):
        out["now_playing"] = {k: s.get(k) for k in ("title", "paused", "position", "duration")}
        tr = s.get("tracks") or {}
        out["now_playing"]["subtitle_tracks"] = [
            {k: t[k] for k in ("id", "lang", "title", "selected")} for t in tr.get("sub", [])]
        out["now_playing"]["audio_tracks"] = [
            {k: t[k] for k in ("id", "lang", "title", "selected")} for t in tr.get("audio", [])]
    if s.get("player_ready"):
        out["volume"] = s.get("volume")
        out["queue"] = [p["title"] for p in s.get("playlist", [])]
    return out


def call_tool(name, a):
    if name == "get_status":
        return _summary(core.status())
    if name == "cast":
        url = core.extract_url(a.get("url", ""))
        if not url:
            raise ValueError("That doesn't look like a link")
        where = core.cast_link(url, a.get("mode", "now"))
        return f"Opened on the TV in the {'browser' if where == 'web' else 'player'}: {url}"
    if name == "play_youtube_search":
        core.youtube_search(a["query"], a.get("mode", "now"))
        return f"Playing the top YouTube result for {a['query']!r}"
    if name == "player_control":
        core.control(_CONTROL.get(a["action"], a["action"]))
        return "Done"
    if name == "set_track":
        track = a.get("track")
        if a.get("kind") == "audio":
            core.control("set_audio", int(track))
        else:
            core.control("set_sub", "no" if str(track).lower() in ("off", "no", "none") else int(track))
        return "Done"
    if name == "seek":
        core.control("seek" if a.get("relative", True) else "seekto", a["seconds"])
        return "Done"
    if name == "set_volume":
        if a.get("level") is not None:
            core.control("volume", a["level"])
        elif a.get("change") is not None:
            core.control("volrel", a["change"])
        else:
            raise ValueError("Give level or change")
        return f"Volume is now {round(core.mpv.get('volume') or 0)}"
    if name == "list_apps":
        return [{"name": x["name"], "url": x["url"]} for x in core.load_apps()]
    if name == "open_app":
        core.open_app(a["name"])
        return f"Opened {a['name']} on the TV"
    if name == "open_website":
        url = core.extract_url(a.get("url", ""))
        if not url:
            raise ValueError("That doesn't look like a link")
        core.open_site(url)
        return f"Opened {url} on the TV"
    if name == "go_home":
        core.go_home()
        return "Showing the home screen"
    if name == "list_recent":
        return [dict({"index": i["index"], "title": i["title"] or i["url"], "kind": i["kind"]},
                     **({"resume_from": core.fmt_time(i["pos"])} if i.get("pos") else {}))
                for i in core.history.list()]
    if name == "play_recent":
        items, idx = core.history.list(), int(a["index"])
        item = items[idx] if 0 <= idx < len(items) else {}
        core.play_history(idx, bool(a.get("from_start")))
        if item.get("pos") and not a.get("from_start"):
            return f"Resuming it on the TV from {core.fmt_time(item['pos'])}"
        return "Playing it on the TV"
    if name == "press_key":
        for _ in range(max(1, min(int(a.get("times", 1)), 20))):
            core.tv_key(a["key"].lower())
        return "Done"
    if name == "get_update_status":
        return core.update_status()
    if name == "update_kiek":
        core.request_update()
        return "Update check started. If there is a new version, Kiek restarts within a minute; ask get_update_status after that."
    if name == "type_text":
        skipped = core.tv_input.type(a["text"])
        if a.get("enter"):
            core.tv_input.key("enter")
        return "Typed" + (f" ({skipped} characters could not be typed)" if skipped else "")
    raise KeyError(name)


def _result(id_, result):
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _error(id_, code, message):
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def handle(msg):
    """Handle one JSON-RPC message. Returns a response dict, or None for notifications."""
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid request")
    method, id_, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
    if id_ is None:
        return None  # notification (e.g. notifications/initialized)
    if method == "initialize":
        asked = params.get("protocolVersion")
        return _result(id_, {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[1],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "kiek", "title": "Kiek TV", "version": "1.1.0"},
            "instructions": INSTRUCTIONS,
        })
    if method == "ping":
        return _result(id_, {})
    if method == "tools/list":
        return _result(id_, {"tools": TOOLS})
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name not in {t["name"] for t in TOOLS}:
            return _error(id_, -32602, f"Unknown tool: {name}")
        try:
            out = call_tool(name, args)
            text = out if isinstance(out, str) else json.dumps(out, ensure_ascii=False)
            return _result(id_, {"content": [{"type": "text", "text": text}], "isError": False})
        except (ConnectionError, FileNotFoundError, TimeoutError, OSError) as e:
            if getattr(e, "filename", None) == "/dev/uinput":
                msg = "The TV's virtual keyboard isn't available (/dev/uinput). Reboot the Pi once after installing."
            else:
                msg = "The player isn't ready yet (it may be restarting). Try again in a moment."
            return _result(id_, {"content": [{"type": "text", "text": msg}], "isError": True})
        except Exception as e:  # noqa: BLE001
            return _result(id_, {"content": [{"type": "text", "text": str(e)}], "isError": True})
    return _error(id_, -32601, f"Method not found: {method}")
