"""The MCP endpoint (/mcp) and its tools."""
import json

import pytest

import core
import mcp_tools
from conftest import TOKEN

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def rpc(client, method, params=None, id_=1, headers=None):
    msg = {"jsonrpc": "2.0", "method": method}
    if id_ is not None:
        msg["id"] = id_
    if params is not None:
        msg["params"] = params
    return client.post("/mcp", msg, headers=headers)


def call(client, name, **args):
    code, body, _ = rpc(client, "tools/call", {"name": name, "arguments": args})
    assert code == 200
    result = body["result"]
    return result["isError"], result["content"][0]["text"]


def test_initialize(client):
    code, body, _ = rpc(client, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                               "clientInfo": {"name": "pytest", "version": "1"}})
    assert code == 200
    assert body["jsonrpc"] == "2.0" and body["id"] == 1
    r = body["result"]
    assert r["protocolVersion"] == "2025-06-18"
    assert r["serverInfo"]["name"] == "kiek"
    assert "tools" in r["capabilities"]
    assert r["instructions"]


def test_initialize_unknown_protocol_falls_back(client):
    _, body, _ = rpc(client, "initialize", {"protocolVersion": "1999-01-01"})
    assert body["result"]["protocolVersion"] in mcp_tools.PROTOCOLS


def test_notification_gets_202(client):
    code, body, _ = rpc(client, "notifications/initialized", id_=None)
    assert code == 202 and body is None


def test_ping(client):
    assert rpc(client, "ping")[1]["result"] == {}


def test_tools_list(client):
    _, body, _ = rpc(client, "tools/list")
    tools = body["result"]["tools"]
    names = {t["name"] for t in tools}
    assert {"get_status", "cast", "play_youtube_search", "player_control", "press_key"} <= names
    for t in tools:
        assert t["description"] and t["inputSchema"]["type"] == "object"
        assert set(t["inputSchema"].get("required", [])) <= set(t["inputSchema"]["properties"])


def test_every_listed_tool_is_handled(fake_mpv, fake_input):
    """call_tool must know every tool in TOOLS (KeyError means it was forgotten)."""
    for t in mcp_tools.TOOLS:
        try:
            mcp_tools.call_tool(t["name"], {})
        except KeyError as e:
            assert e.args[0] != t["name"], f"{t['name']} is listed but not handled"
        except Exception:
            pass


def test_tools_call_cast(client, fake_mpv):
    is_error, text = call(client, "cast", url=f"play {YT} please")
    assert not is_error and "player" in text
    assert ["loadfile", YT, "replace"] in fake_mpv.commands


def test_tools_call_cast_netflix(client, fake_mpv):
    is_error, text = call(client, "cast", url="https://www.netflix.com/title/80100172")
    assert not is_error and "browser" in text
    assert core.tv.current == "https://www.netflix.com/title/80100172"


def test_tools_call_status_and_volume(client, fake_mpv):
    call(client, "cast", url=YT)
    is_error, text = call(client, "set_volume", level=30)
    assert not is_error and text == "Volume is now 30"
    is_error, text = call(client, "get_status")
    st = json.loads(text)
    assert st["screen"] == "player" and st["volume"] == 30
    assert st["now_playing"]["title"] == YT


def test_tools_call_player_control_maps_names(client, fake_mpv):
    call(client, "cast", url=YT)
    fake_mpv.commands.clear()
    for action in ("previous", "subtitles", "audio_track", "clear_queue"):
        assert call(client, "player_control", action=action) == (False, "Done")
    assert [c[0] for c in fake_mpv.commands] == ["playlist-prev", "cycle", "cycle", "playlist-clear"]


def test_tools_call_press_key_caps_repeats(client, fake_input):
    assert call(client, "press_key", key="TAB", times=500) == (False, "Done")
    assert fake_input.events == [("key", "tab")] * 20


def test_tools_call_errors(client, fake_mpv, monkeypatch):
    is_error, text = call(client, "cast", url="nothing")
    assert is_error and "link" in text
    is_error, text = call(client, "set_volume")
    assert is_error and "level or change" in text
    monkeypatch.setattr(core, "SOCK", fake_mpv.path + ".missing")
    is_error, text = call(client, "player_control", action="pause")
    assert is_error and "isn't ready" in text


def test_tools_call_unknown_tool(client):
    _, body, _ = rpc(client, "tools/call", {"name": "launch_rockets", "arguments": {}})
    assert body["error"]["code"] == -32602


def test_unknown_method(client):
    _, body, _ = rpc(client, "resources/list")
    assert body["error"]["code"] == -32601


def test_invalid_messages(client):
    code, body, _ = client.post("/mcp", raw=b"{not json", headers={"Content-Type": "application/json"})
    assert code == 400 and body["error"]["code"] == -32700
    code, body, _ = client.post("/mcp", {"method": "ping", "id": 1})
    assert body["error"]["code"] == -32600


def test_batch(client):
    code, body, _ = client.post("/mcp", [
        {"jsonrpc": "2.0", "id": 1, "method": "ping"},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
    ])
    assert code == 200 and [r["id"] for r in body] == [1, 2]


@pytest.mark.parametrize("origin", ["https://evil.example", "http://192.168.1.66:8080", "null"])
def test_origin_from_other_site_is_blocked(client, origin):
    code, body, _ = rpc(client, "ping", headers={"Origin": origin})
    assert code == 403


@pytest.mark.parametrize("origin", ["http://localhost:3000", "http://127.0.0.1:8080"])
def test_origin_local_is_allowed(client, origin):
    assert rpc(client, "ping", headers={"Origin": origin})[0] == 200


def test_origin_same_host_is_allowed(client):
    assert rpc(client, "ping", headers={"Origin": "http://kiek.local:8080", "Host": "kiek.local:8080"})[0] == 200


def test_origin_same_ipv6_host_is_allowed(client):
    headers = {"Origin": "http://[fd00::5]:8080", "Host": "[fd00::5]:8080"}
    assert rpc(client, "ping", headers=headers)[0] == 200


def test_mcp_needs_token_from_network(client, monkeypatch):
    import server
    monkeypatch.setattr(server.Handler, "_local", lambda self: False)
    code, _, hdrs = rpc(client, "ping")
    assert code == 401 and hdrs["WWW-Authenticate"] == "Bearer"
    assert rpc(client, "ping", headers={"Authorization": f"Bearer {TOKEN}"})[0] == 200


def test_tools_move_hide_restore_apps(client):
    import apps

    def tool(tool_name, **args):  # call() can't pass an argument called "name"
        body = rpc(client, "tools/call", {"name": tool_name, "arguments": args})[1]
        return body["result"]["isError"], body["result"]["content"][0]["text"]

    apps.LAYOUT.unlink(missing_ok=True)
    try:
        assert tool("remove_app", name="YouTube") == (False, "Hid YouTube from the TV home screen "
                                                                     "(restore_app puts it back)")
        err, text = tool("list_apps")
        listed = json.loads(text)
        assert not err and listed["hidden"] == ["YouTube"] and listed["apps"][0]["position"] == 1
        err, text = tool("move_app", name="Spotify", position=1)
        assert not err and text.startswith("Moved Spotify")
        assert core.load_apps()[0]["name"] == "Spotify"
        assert tool("restore_app") == (False, "Put back YouTube")
        assert tool("move_app", name="Nope", position=1)[0] is True
    finally:
        apps.LAYOUT.unlink(missing_ok=True)
