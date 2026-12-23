"""Spotify Connect: librespot's events (spotify_event.py -> /api/spotify/event) and how
Spotify and Kiek's own player hand the TV's sound output to each other."""
import os
import subprocess
import sys

import pytest

import core
import mcp_tools
import server
from conftest import ROOT

YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
TRACK = {"PLAYER_EVENT": "track_changed", "NAME": "Song", "ARTISTS": "Ann\nBob", "ALBUM": "Album",
         "COVERS": "https://i.scdn.co/image/big\nhttps://i.scdn.co/image/small", "DURATION_MS": "200000",
         "URI": "spotify:track:1", "ITEM_TYPE": "Track"}


def play(client, position_ms=0):
    client.post("/api/spotify/event", {"PLAYER_EVENT": "session_client_changed", "CLIENT_NAME": "Pixel"})
    client.post("/api/spotify/event", TRACK)
    return client.post("/api/spotify/event", {"PLAYER_EVENT": "playing", "POSITION_MS": str(position_ms)})


def test_nothing_from_spotify(client):
    body = client.get("/api/status")[1]
    assert "spotify" not in body and body["idle"] is True
    assert body["spotify_connect"] is False  # librespot isn't installed here


def test_spotify_shows_as_playing(client):
    code, body, _ = play(client, 30000)
    assert code == 200 and body == {"ok": True, "event": "playing"}
    s = client.get("/api/status")[1]
    assert s["source"] == "spotify" and s["player_ready"] is True and s["idle"] is False
    assert s["title"] == "Song – Ann, Bob" and s["artist"] == "Ann, Bob" and s["album"] == "Album"
    assert s["thumb"] == "https://i.scdn.co/image/big"
    assert s["paused"] is False and s["duration"] == 200 and 30 <= s["position"] < 32
    assert s["has_video"] is False and s["screen"] == "home"
    assert s["spotify"]["client"] == "Pixel"


def test_pause_and_stop(client):
    play(client, 10000)
    client.post("/api/spotify/event", {"PLAYER_EVENT": "paused", "POSITION_MS": "12000"})
    s = client.get("/api/status")[1]
    assert s["paused"] is True and s["position"] == 12
    client.post("/api/spotify/event", {"PLAYER_EVENT": "stopped"})
    assert "spotify" not in client.get("/api/status")[1]


def test_volume_and_disconnect(client):
    play(client)
    client.post("/api/spotify/event", {"PLAYER_EVENT": "volume_changed", "VOLUME": "32768"})
    assert client.get("/api/status")[1]["spotify"]["volume"] == 50
    client.post("/api/spotify/event", {"PLAYER_EVENT": "session_disconnected"})
    assert "spotify" not in client.get("/api/status")[1]


def test_episode_uses_show_name(client):
    client.post("/api/spotify/event", {"PLAYER_EVENT": "track_changed", "NAME": "Ep 1",
                                       "SHOW_NAME": "The Show", "ITEM_TYPE": "Episode", "DURATION_MS": "1000"})
    client.post("/api/spotify/event", {"PLAYER_EVENT": "playing", "POSITION_MS": "0"})
    assert client.get("/api/status")[1]["title"] == "Ep 1 – The Show"


def test_spotify_starting_stops_the_player(client, fake_mpv):
    client.post("/api/cast", {"url": YT})
    assert client.get("/api/status")[1]["screen"] == "player"
    # librespot asks before it opens the sound output
    client.post("/api/spotify/event", {"PLAYER_EVENT": "sink", "SINK_STATUS": "running"})
    assert fake_mpv.sent("stop") and fake_mpv.current() is None
    assert core.history.list()[0]["url"] == YT  # still in Recent


def test_spotify_starting_leaves_websites(client):
    client.post("/api/app", {"name": "Netflix"})
    assert client.get("/api/status")[1]["screen"] == "web"
    play(client)
    assert core.tv.current == core.HOME_URL


def test_casting_hands_spotify_back(client, monkeypatch):
    play(client)
    stopped = []
    monkeypatch.setattr(core.spotify, "stop", lambda: stopped.append(1) or core.spotify._clear())
    client.post("/api/cast", {"url": YT})
    assert stopped
    s = client.get("/api/status")[1]
    assert s["screen"] == "player" and "source" not in s


def test_casting_leaves_paused_spotify_alone(client, monkeypatch):
    play(client)
    client.post("/api/spotify/event", {"PLAYER_EVENT": "paused", "POSITION_MS": "1000"})
    monkeypatch.setattr(core.spotify, "stop", lambda: pytest.fail("paused Spotify has no sound output open"))
    client.post("/api/cast", {"url": YT})
    s = client.get("/api/status")[1]
    assert s["title"] == YT and s["spotify"]["paused"] is True  # mpv wins, Spotify stays behind it


def test_pause_and_home_stop_spotify(client, fake_mpv):
    play(client)
    client.post("/api/control", {"action": "toggle"})
    assert "spotify" not in client.get("/api/status")[1]
    assert not fake_mpv.sent("cycle")  # mpv was idle; the pause went to Spotify
    play(client)
    client.post("/api/home", {})
    assert "spotify" not in client.get("/api/status")[1]


def test_other_controls_still_reach_mpv(client, fake_mpv):
    play(client)
    client.post("/api/control", {"action": "volume", "value": 40})
    assert fake_mpv.props["volume"] == 40
    assert client.get("/api/status")[1]["source"] == "spotify"


def test_events_only_from_the_pi(client, monkeypatch):
    monkeypatch.setattr(server.Handler, "_local", lambda self: False)
    from conftest import TOKEN
    code, _, _ = client.post("/api/spotify/event", TRACK, headers={"X-Kiek-Token": TOKEN})
    assert code == 403


def test_mcp_status_mentions_spotify(client):
    play(client)
    out = mcp_tools.call_tool("get_status", {})
    assert out["now_playing"]["artist"] == "Ann, Bob"
    assert out["now_playing"]["source"].startswith("Spotify")


def test_event_hook_posts_to_kiek(client, http_server):
    env = dict(os.environ, KIEK_PORT=str(http_server.server_address[1]), **TRACK)
    subprocess.run([sys.executable, str(ROOT / "kiek" / "spotify_event.py")], env=env, check=True, timeout=10)
    assert core.spotify.track["name"] == "Song"


def test_event_hook_without_kiek_exits_quietly():
    env = dict(os.environ, KIEK_PORT="1", PLAYER_EVENT="playing")
    p = subprocess.run([sys.executable, str(ROOT / "kiek" / "spotify_event.py")], env=env, timeout=10)
    assert p.returncode == 0


def test_librespot_arguments(monkeypatch):
    monkeypatch.setenv("HDMI_PORT", "1")
    args = core.spotify.args()
    assert args[args.index("--device") + 1] == "hdmi:CARD=vc4hdmi1,DEV=0"
    assert args[args.index("--name") + 1] == "Kiek"
    assert "--emit-sink-events" in args and "--disable-audio-cache" in args
    hook = args[args.index("--onevent") + 1].split()
    assert hook == [sys.executable, str(ROOT / "kiek" / "spotify_event.py")]


# ------------------------------------------------------------ Spotify refuses the account
KEY_ERROR = "[2026-12-22T11:42:01Z ERROR librespot_core::audio_key] error audio key 0 1\n"


def refuse(client, songs=2):
    for _ in range(songs):
        client.post("/api/spotify/event", {"PLAYER_EVENT": "loading"})
        core.spotify.log_line(KEY_ERROR)
        client.post("/api/spotify/event", {"PLAYER_EVENT": "unavailable"})


def test_refused_songs_are_reported(client):
    refuse(client, 1)
    assert "spotify_refused" not in client.get("/api/status")[1]  # one can be a hiccup
    refuse(client, 1)
    s = client.get("/api/status")[1]
    assert s["spotify_refused"] is True and s["idle"] is True
    assert "spotify_problem" in mcp_tools.call_tool("get_status", {})
    client.post("/api/spotify/event", {"PLAYER_EVENT": "session_disconnected"})
    assert client.get("/api/status")[1]["spotify_refused"] is True  # still there to read
    play(client)
    assert "spotify_refused" not in client.get("/api/status")[1]


def test_refused_after_a_song_that_played(client):
    play(client)
    refuse(client)
    s = client.get("/api/status")[1]
    assert s["spotify_refused"] is True and "spotify" not in s


def test_refusal_of_a_song_fetched_early_does_not_count(client):
    play(client)
    for _ in range(3):
        core.spotify.log_line(KEY_ERROR)
    s = client.get("/api/status")[1]
    assert "spotify_refused" not in s and s["source"] == "spotify"


def test_refusals_far_apart_and_old_ones(client, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr("spotify.time.time", lambda: now[0])
    core.spotify.log_line(KEY_ERROR)
    now[0] += 61
    core.spotify.log_line(KEY_ERROR)
    assert not core.spotify.refused
    core.spotify.log_line(KEY_ERROR)
    assert core.spotify.refused
    now[0] += 301
    assert not core.spotify.refused


def test_opening_the_spotify_app_after_a_refusal(client):
    refuse(client)
    client.post("/api/spotify/event", {"PLAYER_EVENT": "loading"})
    client.post("/api/app", {"name": "Spotify"})
    s = client.get("/api/status")[1]
    assert s["screen"] == "web" and "spotify_refused" not in s


def test_refused_songs_do_not_close_a_website(client):
    refuse(client)
    core.tv.navigate("https://www.netflix.com/")
    client.post("/api/spotify/event", {"PLAYER_EVENT": "loading"})
    assert client.get("/api/status")[1]["screen"] == "web"


def test_reads_librespots_log(tmp_path, monkeypatch, capfd):
    from spotify import SpotifyConnect
    sp = SpotifyConnect(tmp_path, spawn=False)
    script = tmp_path / "librespot"
    script.write_text(f"#!/bin/sh\necho '{KEY_ERROR.strip()}' >&2\necho '{KEY_ERROR.strip()}' >&2\n")
    script.chmod(0o755)
    monkeypatch.setattr(sp, "args", lambda: [str(script)])

    class Done(Exception):
        pass

    def stop(_):
        raise Done
    monkeypatch.setattr("spotify.time.sleep", stop)
    with pytest.raises(Done):
        sp._supervise()
    assert sp.refused
    assert capfd.readouterr().err.count("error audio key") == 2  # still in Kiek's log
