"""Spotify Connect: the TV shows up as a speaker in the Spotify app.

librespot (installed by install.sh from the raspotify package) does the
Spotify side. Kiek runs it, like mpv, and learns what it plays from its
--onevent hook: spotify_event.py posts every event to /api/spotify/event.

Only one thing can use the TV's sound output at a time. librespot runs the
hook for "sink running" and waits for it *before* it opens the sound output,
so Kiek stops mpv and leaves Netflix & co. first (on_play). The other way
round, when Kiek plays something while Spotify plays, it restarts librespot:
librespot has no way to be paused from outside, and a restart hands playback
back to the phone. While Spotify is paused it has the sound output closed,
so it is left alone.
"""
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

LIBRESPOT = os.environ.get("KIEK_LIBRESPOT", "librespot")
ENABLED = os.environ.get("KIEK_SPOTIFY", "1") != "0"
NAME = os.environ.get("KIEK_SPOTIFY_NAME", "").strip() or "Kiek"
EVENT_SCRIPT = Path(__file__).with_name("spotify_event.py")


def _device():
    """The same sound output mpv uses: the TV's HDMI port."""
    if os.environ.get("KIEK_SPOTIFY_DEVICE"):
        return os.environ["KIEK_SPOTIFY_DEVICE"]
    port = os.environ.get("HDMI_PORT", "").strip()
    return f"hdmi:CARD=vc4hdmi{port},DEV=0" if port.isdigit() else "default"


def _num(value, scale=1.0):
    try:
        return float(value) / scale
    except (TypeError, ValueError):
        return None


class SpotifyConnect:
    def __init__(self, data_dir, spawn=True, on_play=None):
        self.data_dir = Path(data_dir)
        self.spawn = spawn
        self.on_play = on_play or (lambda: None)
        self.lock = threading.Lock()
        self.proc = None
        self.sink_open = False  # librespot has the TV's sound output open (nothing else can use it)
        self.binary = shutil.which(LIBRESPOT) if ENABLED else None
        self._clear()

    # ------------------------------------------------------------ state
    def _clear(self):
        self.track = None      # {name, artist, album, cover, duration, uri}
        self.playing = False   # sound is coming out (not paused)
        self.paused = False
        self.position = 0.0
        self.pos_at = time.time()
        self.client = ""       # the phone or computer that controls it
        self.volume = None

    @property
    def available(self):
        return bool(self.binary)

    def now_playing(self):
        """What Spotify plays here, or None. Position counts forward while playing."""
        with self.lock:
            if not self.track or not (self.playing or self.paused):
                return None
            pos = self.position + (time.time() - self.pos_at if self.playing else 0)
            dur = self.track.get("duration") or 0
            if dur:
                pos = min(pos, dur)
            return dict(self.track, paused=self.paused, position=round(pos, 1),
                        client=self.client, volume=self.volume)

    def handle(self, ev):
        """One librespot event (the environment librespot gave spotify_event.py)."""
        kind = str(ev.get("PLAYER_EVENT", ""))
        claim = False
        with self.lock:
            if kind == "track_changed":
                artists = ev.get("ARTISTS") or ev.get("SHOW_NAME") or ""
                covers = [c for c in str(ev.get("COVERS", "")).split("\n") if c.strip()]
                self.track = {
                    "name": ev.get("NAME") or "",
                    "artist": ", ".join(a.strip() for a in str(artists).split("\n") if a.strip()),
                    "album": ev.get("ALBUM") or "",
                    "cover": covers[0].strip() if covers else "",
                    "duration": round(_num(ev.get("DURATION_MS"), 1000) or 0, 1),
                    "uri": ev.get("URI") or "",
                }
            elif kind in ("playing", "paused", "seeked", "position_correction"):
                pos = _num(ev.get("POSITION_MS"), 1000)
                if pos is None and kind == "paused" and self.playing:  # stop the clock where it is
                    pos = self.position + time.time() - self.pos_at
                if pos is not None:
                    self.position, self.pos_at = pos, time.time()
                if kind == "playing":
                    self.playing, self.paused, claim = True, False, True
                elif kind == "paused":
                    self.playing, self.paused = False, True
            elif kind == "loading":
                claim = True
            elif kind == "sink":
                self.sink_open = ev.get("SINK_STATUS") == "running"
                claim = self.sink_open
            elif kind == "volume_changed":
                vol = _num(ev.get("VOLUME"), 65535 / 100)
                self.volume = round(vol) if vol is not None else None
            elif kind == "session_client_changed":
                self.client = ev.get("CLIENT_NAME") or ""
            elif kind in ("stopped", "session_disconnected"):
                client, volume = self.client, self.volume
                self._clear()
                if kind == "stopped":
                    self.client, self.volume = client, volume
        if kind in ("track_changed", "playing", "paused", "stopped", "unavailable", "sink",
                    "session_connected", "session_disconnected"):
            extra = ev.get("SINK_STATUS") or ev.get("NAME") or ev.get("CLIENT_NAME") or ""
            print("Spotify:", kind, extra, flush=True)
        if claim:
            self.on_play()  # free the sound output before librespot opens it
        return kind

    # ------------------------------------------------------------ librespot
    def args(self):
        cache = self.data_dir / "spotify"
        return [self.binary or LIBRESPOT, "--name", NAME, "--device-type", "tv",
                "--backend", "alsa", "--device", _device(), "--bitrate", "320",
                "--initial-volume", "70", "--cache", str(cache), "--disable-audio-cache",
                "--emit-sink-events", "--onevent", f"{sys.executable} {EVENT_SCRIPT}"]
        # no --quiet: librespot's own errors (login, a track it can't load, the sound output
        # it can't open) go to Kiek's log, journalctl -u kiek

    def start(self):
        if self.available and self.spawn:
            threading.Thread(target=self._supervise, daemon=True, name="kiek-spotify").start()

    def _supervise(self):
        delay = 2
        while True:
            (self.data_dir / "spotify").mkdir(parents=True, exist_ok=True)
            print("starting Spotify Connect as", repr(NAME), flush=True)
            started = time.time()
            self.proc = subprocess.Popen(self.args(), start_new_session=True)
            self.proc.wait()
            with self.lock:
                self._clear()
                self.sink_open = False
            # back off when it keeps failing (no network, sound output missing)
            delay = 2 if time.time() - started > 60 else min(delay * 2, 60)
            print(f"Spotify Connect exited ({self.proc.returncode}); restarting in {delay}s", flush=True)
            time.sleep(delay)

    def stop(self):
        """Stop Spotify playing here; the phone keeps the queue and can pick the TV again."""
        with self.lock:
            had = bool(self.track)
            self._clear()
            self.sink_open = False
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        return had

    def release(self):
        """Kiek is about to play something else: stop Spotify if it is making sound, or still
        holds the sound output (the TV's HDMI sound can only be used by one program at a time)."""
        with self.lock:
            busy = self.playing or self.sink_open
        if busy:
            self.stop()
            time.sleep(0.5)  # let librespot close the sound output
        return busy
