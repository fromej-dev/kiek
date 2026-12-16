"""Constants for Kiek."""
from datetime import timedelta

DOMAIN = "kiek"
DEFAULT_PORT = 8080
CONF_TOKEN = "token"
SCAN_INTERVAL = timedelta(seconds=2)  # while the live event stream is down
PUSH_SCAN_INTERVAL = timedelta(seconds=30)  # safety net while it is up
HOME_SOURCE = "Home screen"

# Remote commands (remote.send_command) and the names they also accept
KEY_ALIASES = {
    "ok": "enter", "select": "enter", "center": "enter",
    "play_pause": "space", "playpause": "space",
    "volume_up": "volup", "volume_down": "voldown",
    "return": "back",
}
