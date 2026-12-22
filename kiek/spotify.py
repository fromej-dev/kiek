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

Spotify refuses to give librespot the key of any song for some accounts (librespot
issue 1649). librespot then connects fine but skips song after song without a sound,
and only its log says why. Kiek reads that log, so the remote and the TV can tell.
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
KEY_ERROR = "error audio key"  # librespot's log line when Spotify refuses a song's key
REFUSED_AFTER = 2     # songs refused in a row before Kiek says so (one can be a hiccup)
REFUSED_GAP = 60      # seconds: refusals further apart than this don't count as "in a row"
REFUSED_SHOW = 300    # seconds the message stays after the last refusal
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
    def __init__(self, data_dir, spawn=True, on_play=None, device=None):
        self.data_dir = Path(data_dir)
        self.device = device or _device  # the sound output: the TV, or PipeWire (see audio.py)
        self.spawn = spawn
        self.on_play = on_play or (lambda: None)
        self.lock = threading.Lock()
        self.proc = None
        self.binary = shutil.which(LIBRESPOT) if ENABLED else None
        self._clear()
        self._forget_refusals()

    # ------------------------------------------------------------ state
    def _clear(self):
        self.track = None      # {name, artist, album, cover, duration, uri}
        self.playing = False   # sound is coming out (not paused)
        self.paused = False
        self.loading = False   # the next song is being fetched
        self.position = 0.0
        self.pos_at = time.time()
        self.client = ""       # the phone or computer that controls it
        self.volume = None

    @property
    def available(self):
        return bool(self.binary)

    def _forget_refusals(self):
        self._refusals = 0
        self._refused_at = 0.0

    def _is_refused(self):
        return self._refusals >= REFUSED_AFTER and time.time() - self._refused_at < REFUSED_SHOW

    @property
    def refused(self):
        """Spotify won't let this account play here: song after song was refused."""
        with self.lock:
            return self._is_refused()

    def log_line(self, line):
        """One line of librespot's log: counts the songs Spotify refuses to hand over."""
        if KEY_ERROR not in line:
            return
        with self.lock:
            if (self.playing or self.paused) and not self.loading:
                return  # only the song after this one, fetched early; this one plays fine
            now = time.time()
            self._refusals = self._refusals + 1 if now - self._refused_at < REFUSED_GAP or self._is_refused() else 1
            self._refused_at = now
            if self._is_refused():
                self.track, self.playing, self.paused = None, False, False  # the last song is over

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
                if kind in ("playing", "paused"):
                    self.loading = False
                if kind == "playing":
                    self.playing, self.paused, claim = True, False, True
                    self._forget_refusals()
                elif kind == "paused":
                    self.playing, self.paused = False, True
            elif kind == "loading":
                self.loading = True
                # Songs that are refused never make a sound, so they don't get to close Netflix & co.
                claim = not self._is_refused()
            elif kind == "sink":
                claim = ev.get("SINK_STATUS") == "running"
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
        if claim:
            self.on_play()  # free the sound output before librespot opens it
        return kind

    # ------------------------------------------------------------ librespot
    def args(self):
        cache = self.data_dir / "spotify"
        return [self.binary or LIBRESPOT, "--name", NAME, "--device-type", "tv",
                "--backend", "alsa", "--device", self.device(), "--bitrate", "320",
                "--initial-volume", "70", "--cache", str(cache), "--disable-audio-cache",
                "--emit-sink-events", "--onevent", f"{sys.executable} {EVENT_SCRIPT}", "--quiet"]

    def start(self):
        if self.available and self.spawn:
            threading.Thread(target=self._supervise, daemon=True, name="kiek-spotify").start()

    def _supervise(self):
        delay = 2
        while True:
            (self.data_dir / "spotify").mkdir(parents=True, exist_ok=True)
            print("starting Spotify Connect as", repr(NAME), flush=True)
            started = time.time()
            self.proc = subprocess.Popen(self.args(), start_new_session=True, stderr=subprocess.PIPE,
                                         text=True, encoding="utf-8", errors="replace")
            for line in self.proc.stderr:  # until it exits; still ends up in Kiek's own log
                print(line, end="", file=sys.stderr, flush=True)
                self.log_line(line)
            self.proc.wait()
            with self.lock:
                self._clear()
            # back off when it keeps failing (no network, sound output missing)
            delay = 2 if time.time() - started > 60 else min(delay * 2, 60)
            print(f"Spotify Connect exited ({self.proc.returncode}); restarting in {delay}s", flush=True)
            time.sleep(delay)

    def stop(self):
        """Stop Spotify playing here; the phone keeps the queue and can pick the TV again."""
        with self.lock:
            had = bool(self.track)
            self._clear()
            self._forget_refusals()
        proc = self.proc
        if proc and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
        return had

    def release(self):
        """Kiek is about to play something else: stop Spotify if it is making sound, or
        skipping through songs it isn't allowed to play."""
        with self.lock:
            busy = self.playing or self._is_refused()
        if busy:
            self.stop()
            time.sleep(0.5)  # let librespot close the sound output
        return busy
