"""Constants for Local.Cast."""
from datetime import timedelta

DOMAIN = "localcast"
DEFAULT_PORT = 8080
CONF_TOKEN = "token"
SCAN_INTERVAL = timedelta(seconds=2)
HOME_SOURCE = "Home screen"

# Remote commands (remote.send_command) and the names they also accept
KEY_ALIASES = {
    "ok": "enter", "select": "enter", "center": "enter",
    "play_pause": "space", "playpause": "space",
    "volume_up": "volup", "volume_down": "voldown",
    "return": "back",
}
