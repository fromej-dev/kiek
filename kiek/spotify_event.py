#!/usr/bin/env python3
"""librespot's --onevent hook: hands one Spotify event to Kiek and exits.

librespot sets PLAYER_EVENT and friends in the environment and waits for this
program, sometimes before it opens the sound output, so it must be quick.
Kiek trusts requests from the Pi itself, so no password is needed.
"""
import json
import os
import urllib.request

KEYS = ("PLAYER_EVENT", "TRACK_ID", "URI", "NAME", "ARTISTS", "ALBUM", "COVERS", "DURATION_MS",
        "POSITION_MS", "VOLUME", "ITEM_TYPE", "SHOW_NAME", "CLIENT_NAME", "SINK_STATUS")


def main():
    event = {k: os.environ[k] for k in KEYS if k in os.environ}
    if not event.get("PLAYER_EVENT"):
        return
    req = urllib.request.Request(
        f"http://127.0.0.1:{os.environ.get('KIEK_PORT', '8080')}/api/spotify/event",
        data=json.dumps(event).encode(), headers={"Content-Type": "application/json"}, method="POST")
    try:
        urllib.request.urlopen(req, timeout=5).read()
    except Exception:  # noqa: BLE001 - Kiek restarting must never stop the music
        pass


if __name__ == "__main__":
    main()
