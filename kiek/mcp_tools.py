"""MCP (Model Context Protocol) server for Kiek, so Claude can control the TV.

Served by the Pi at /mcp (Streamable HTTP, JSON responses). Claude Code can
connect to it directly; Claude Desktop connects through kiek_mcp_bridge.py.
"""
import json
import time

import apps
import core

PROTOCOLS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]

INSTRUCTIONS = (
    "Kiek controls a TV (Raspberry Pi). Videos from links play in a media player; "
    "Netflix and other streaming sites open in a full-screen browser on the TV. "
    "Check get_status first when unsure what is on screen. To find something on Netflix, "
    "open https://www.netflix.com/search?q=<query>; the user picks and presses play with "
    "their phone, or use press_key/type_text. For YouTube, use youtube_search to see the results "
    "and cast the one that fits best, or play_youtube_search to play the top result straight away. "
    "The TV is also a Spotify Connect speaker: music from Spotify is started from the Spotify app, "
    "not from here. While Spotify plays, get_status shows it; pause or stop hands it back to the phone."
)


def _obj(props, required=()):
    return {"type": "object", "properties": props, "required": list(required)}


MODE = {"type": "string", "enum": ["now", "next", "queue"],
        "description": "now = play immediately, next = after the current item, queue = at the end"}

TOOLS = [
    {"name": "get_status",
     "description": "What the TV shows now (home screen, player or a website), what is playing, position, volume and the queue. "
                    "On a website (Netflix, YouTube, Spotify ...) web_media says what plays there.",
     "inputSchema": _obj({}), "annotations": {"readOnlyHint": True}},
    {"name": "cast",
     "description": "Play a link on the TV: YouTube, Vimeo, Twitch, direct video/audio/stream URLs and most video sites "
                    "(a video that was stopped halfway resumes where it was). "
                    "Netflix, Prime Video, Disney+, Videoland, NPO Start and Spotify links open in the TV browser instead.",
     "inputSchema": _obj({"url": {"type": "string"}, "mode": MODE}, ["url"])},
    {"name": "youtube_search",
     "description": "Search YouTube without playing anything. Returns up to `limit` videos with url, title, channel, "
                    "duration (seconds) and whether it is live. Play one with cast(url).",
     "inputSchema": _obj({"query": {"type": "string"}, "limit": {"type": "integer", "default": 10}}, ["query"]),
     "annotations": {"readOnlyHint": True}},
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
     "description": "The apps (streaming sites and web apps) on the TV home screen, in their order. "
                    "installed=true marks apps the user added; hidden lists built-in apps that were "
                    "removed and that restore_app can put back.",
     "inputSchema": _obj({}), "annotations": {"readOnlyHint": True}},
    {"name": "open_app",
     "description": "Open an app from the home screen on the TV, by name (e.g. Netflix, YouTube).",
     "inputSchema": _obj({"name": {"type": "string"}}, ["name"])},
    {"name": "install_app",
     "description": "Add a website to the TV home screen as an app. If the site is a PWA (has a web app manifest) "
                    "its name, icon and colours are used; otherwise it becomes a bookmark with the site's icon. "
                    "current=true adds the site that is open on the TV right now.",
     "inputSchema": _obj({"url": {"type": "string"}, "current": {"type": "boolean", "default": False}})},
    {"name": "remove_app",
     "description": "Remove an app from the TV home screen. An app the user added is deleted; "
                    "a built-in one (Netflix, YouTube, ...) is hidden and restore_app can put it back.",
     "inputSchema": _obj({"name": {"type": "string"}}, ["name"])},
    {"name": "move_app",
     "description": "Move an app to another place on the TV home screen. position 1 is the first app.",
     "inputSchema": _obj({"name": {"type": "string"}, "position": {"type": "integer", "minimum": 1}},
                         ["name", "position"])},
    {"name": "restore_app",
     "description": "Put a hidden built-in app back on the TV home screen. Without a name, all of them.",
     "inputSchema": _obj({"name": {"type": "string"}})},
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
                    "version doesn't start. Call get_update_status afterwards to see the result. "
                    "check_only=true only looks for a new version (get_update_status then shows latest "
                    "and update_available) without installing it.",
     "inputSchema": _obj({"check_only": {"type": "boolean", "default": False}})},
    {"name": "sleep_timer",
     "description": "Sleep timer: after this many minutes the TV fades out the player, stops playback and shows the "
                    "home screen. 0 cancels the timer. get_status shows when it goes off (sleep_at).",
     "inputSchema": _obj({"minutes": {"type": "number", "minimum": 0, "maximum": 1440}}, ["minutes"])},
    {"name": "tv_power",
     "description": "Switch the TV on or off, or ask whether it is on. 'off' stops playback and blacks out "
                    "the screen; if the TV has HDMI-CEC it also goes to standby. 'on' (or casting anything) "
                    "switches it back on and, with CEC, switches the TV's input to the Pi.",
     "inputSchema": _obj({"action": {"type": "string", "enum": ["on", "off", "status"]}}, ["action"])},
    {"name": "sound_output",
     "description": "Where the TV's sound goes. 'status' says whether it plays on the TV or the paired Bluetooth "
                    "speaker. 'speaker' (= auto) uses the Bluetooth speaker whenever it is on and the TV otherwise; "
                    "'tv' always uses the TV. Pairing a new speaker is done from the remote's Settings.",
     "inputSchema": _obj({"output": {"type": "string", "enum": ["status", "speaker", "tv"]}}, ["output"])},
    {"name": "type_text",
     "description": "Type text into the focused field in the TV browser (e.g. a search box). enter=true presses Enter after.",
     "inputSchema": _obj({"text": {"type": "string"}, "enter": {"type": "boolean", "default": False}}, ["text"])},
]

_CONTROL = {"previous": "prev", "subtitles": "subs", "audio_track": "audio", "clear_queue": "clear"}


def _summary(s):
    out = {"screen": s.get("screen")}
    if s.get("sleep_at"):
        out["sleep_at"] = time.strftime("%H:%M", time.localtime(s["sleep_at"]))
    if s.get("web_url"):
        out["website"] = s["web_url"]
    if s.get("spotify_refused"):
        out["spotify_problem"] = ("Spotify refuses to play songs from this account over Spotify Connect. "
                                  "Open the Spotify app on the TV instead (open_app).")
    if s.get("player_ready") and not s.get("idle"):
        out["now_playing"] = {k: s.get(k) for k in ("title", "paused", "position", "duration")}
        if s.get("source") == "spotify":  # Spotify Connect: the phone picked the TV as its speaker
            out["now_playing"].update(source="Spotify (controlled from the Spotify app)",
                                      artist=s.get("artist"), album=s.get("album"))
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
    if name == "youtube_search":
        return [{k: r[k] for k in ("url", "title", "channel", "duration", "live")}
                for r in core.youtube_results(a["query"], a.get("limit", 10))]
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
    if name == "sound_output":
        out = a.get("output", "status")
        st = core.audio.status() if out == "status" else core.audio.set_mode("tv" if out == "tv" else "auto")
        if not st["available"]:
            return f"Only the TV can play sound now: {st['reason']}"
        sp = st["speaker"]
        where = f"the Bluetooth speaker ({sp['name']})" if st["output"] == "speaker" else "the TV"
        mode = ("Mode: the speaker whenever it's on, otherwise the TV." if st["mode"] == "auto"
                else "Mode: always the TV.")
        if not sp:
            mode += " No Bluetooth speaker is paired yet (pair one under Settings on the remote)."
        elif st["mode"] == "auto" and not sp["connected"]:
            mode += f" {sp['name']} is off or out of range; it is used as soon as it's switched on."
        return f"Sound plays on {where}. {mode}"
    if name == "set_volume":
        if a.get("level") is not None:
            core.control("volume", a["level"])
        elif a.get("change") is not None:
            core.control("volrel", a["change"])
        else:
            raise ValueError("Give level or change")
        return f"Volume is now {round(core.mpv.get('volume') or 0)}"
    if name == "list_apps":
        return {"apps": [dict({"position": i + 1, "name": x["name"], "url": x["url"]},
                              **({"installed": True, "kind": x.get("kind")} if x.get("installed") else {}))
                         for i, x in enumerate(core.load_apps())],
                "hidden": [x["name"] for x in apps.hidden_apps()]}
    if name == "install_app":
        if a.get("current"):
            url = core.tv.current_url()
            if not url or url.startswith(core.HOME_URL):
                raise ValueError("There's no website open on the TV")
        else:
            url = a.get("url") or ""
        app = apps.install(url)
        how = "as a web app (PWA)" if app["kind"] == "pwa" else "as a bookmark (the site has no web app manifest)"
        return f"Added {app['name']} to the TV home screen {how}. It opens {app['url']}."
    if name == "remove_app":
        gone = apps.remove(a["name"])
        if gone.get("hidden"):
            return f"Hid {gone['name']} from the TV home screen (restore_app puts it back)"
        return f"Removed {gone['name']} from the TV home screen"
    if name == "move_app":
        app = apps.move(a["name"], a.get("position"))
        order = ", ".join(x["name"] for x in core.load_apps())
        return f"Moved {app['name']}. The home screen is now: {order}"
    if name == "restore_app":
        back = apps.restore(a.get("name"))
        return ("Put back " + ", ".join(x["name"] for x in back)) if back else "No built-in apps were hidden"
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
        if a.get("check_only"):
            core.request_update(check_only=True)
            return "Looking for a new version (nothing is installed). Ask get_update_status in a few seconds."
        core.request_update()
        return "Update check started. If there is a new version, Kiek restarts within a minute; ask get_update_status after that."
    if name == "tv_power":
        action = a["action"]
        if action == "status":
            if core.cec.state()["cec"] and not core.power.off:
                core.cec.query_power()
            return f"The TV is {core.power.state()}"
        if action not in ("on", "off"):
            raise ValueError("action must be on, off or status")
        core.power.set(action)
        return "Turning the TV on" if action == "on" else "Stopped playback and turned the TV off"
    if name == "sleep_timer":
        at = core.sleep_timer.set(a.get("minutes", 0))
        if not at:
            return "Sleep timer off"
        return f"The TV stops at {time.strftime('%H:%M', time.localtime(at))} ({round((at - time.time()) / 60)} min from now)"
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
            "serverInfo": {"name": "kiek", "title": "Kiek TV", "version": core.APP_VERSION},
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
