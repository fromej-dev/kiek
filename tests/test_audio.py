"""Sound output: the TV, or a paired Bluetooth speaker whenever it is on (kiek/audio.py).
pactl and bluetoothctl are replaced by FakeSystem."""
import pytest

import audio as audio_mod
import core
from audio import Audio

TV0 = "alsa_output.platform-fef00700.hdmi.hdmi-stereo"
TV1 = "alsa_output.platform-fef05700.hdmi.hdmi-stereo"
MAC = "AA:BB:CC:DD:EE:01"
BT = "bluez_output.AA_BB_CC_DD_EE_01.1"


class FakeSystem:
    def __init__(self):
        self.sinks = [TV0, TV1]
        self.default = TV1
        self.streams = ["41", "42"]
        self.moved = []
        self.devices = {MAC: {"name": "JBL Go", "audio": True, "paired": False, "on": True},
                        "11:22:33:44:55:66": {"name": "Pixel 8", "audio": False, "paired": False, "on": True}}
        self.connected = set()
        self.calls = []

    def __call__(self, cmd, timeout=8):
        self.calls.append(cmd)
        if cmd[0] == "pactl":
            sub = cmd[1:]
            if sub == ["list", "short", "sinks"]:
                return 0, "".join(f"{i}\t{s}\tPipeWire\ts16le 2ch 48000Hz\tSUSPENDED\n" for i, s in enumerate(self.sinks))
            if sub == ["get-default-sink"]:
                return 0, self.default + "\n"
            if sub[0] == "set-default-sink":
                self.default = sub[1]
                return 0, ""
            if sub == ["list", "short", "sink-inputs"]:
                return 0, "".join(f"{s}\t0\t10\tPipeWire\tfloat32le\n" for s in self.streams)
            if sub[0] == "move-sink-input":
                self.moved.append((sub[1], sub[2]))
                return 0, ""
            return 0, ""
        if cmd[0] == "bluetoothctl":
            sub = [c for c in cmd[1:] if c not in ("--timeout", "10")]
            if sub[0] == "devices":
                return 0, "".join(f"Device {m} {d['name']}\n" for m, d in self.devices.items())
            mac = sub[1] if len(sub) > 1 else None
            d = self.devices.get(mac)
            if sub[0] == "info":
                if not d:
                    return 1, ""
                return 0, (f"Device {mac}\n\tName: {d['name']}\n\tIcon: {'audio-card' if d['audio'] else 'phone'}\n"
                           f"\tPaired: {'yes' if d['paired'] else 'no'}\n\tConnected: {'yes' if mac in self.connected else 'no'}\n")
            if sub[0] == "pair" and d and d["on"]:
                d["paired"] = True
                return 0, ""
            if sub[0] == "connect" and d and d["on"] and d["paired"]:
                self.connect(mac)
                return 0, ""
            if sub[0] == "disconnect" and d:
                self.disconnect(mac)
            if sub[0] == "remove" and d:
                d["paired"] = False
                self.disconnect(mac)
            return (0 if sub[0] in ("power", "scan", "trust", "remove", "disconnect") else 1), ""
        return 1, ""

    def connect(self, mac):
        self.connected.add(mac)
        name = "bluez_output." + mac.replace(":", "_") + ".1"
        if name not in self.sinks:
            self.sinks.append(name)

    def disconnect(self, mac):
        self.connected.discard(mac)
        self.sinks = [s for s in self.sinks if not s.startswith("bluez_output." + mac.replace(":", "_"))]


@pytest.fixture
def fake(tmp_path, monkeypatch):
    sysm = FakeSystem()
    monkeypatch.setattr(Audio, "pipewire", lambda self: True)
    monkeypatch.setattr(Audio, "bluetooth", lambda self: True)
    monkeypatch.setattr(audio_mod, "HDMI_PORT", "0")
    a = Audio(tmp_path, spawn=False, run=sysm)
    return a, sysm


def test_tv_is_the_default_output(fake):
    a, sysm = fake
    assert a.route() == "tv"
    assert sysm.default == TV0  # the HDMI port the TV is on, not the other one
    assert sysm.moved == [("41", TV0), ("42", TV0)]
    assert a.status()["speaker"] is None and a.status()["output"] == "tv"


def test_scan_lists_speakers_first(fake):
    a, _ = fake
    devs = a.scan()
    assert [d["name"] for d in devs] == ["JBL Go", "Pixel 8"]
    assert devs[0]["audio"] is True and devs[1]["audio"] is False


def test_pair_moves_the_sound_and_is_remembered(fake, tmp_path):
    a, sysm = fake
    st = a.pair(MAC)
    assert st["speaker"] == {"mac": MAC, "name": "JBL Go", "connected": True}
    assert st["output"] == "speaker" and sysm.default == BT
    assert ("41", BT) in sysm.moved
    assert Audio(tmp_path, spawn=False, run=sysm).settings["speaker"]["mac"] == MAC


def test_speaker_off_falls_back_to_tv_and_reconnects(fake, monkeypatch):
    a, sysm = fake
    a.pair(MAC)
    sysm.devices[MAC]["on"] = False
    sysm.disconnect(MAC)
    assert a.route() == "tv" and sysm.default == TV0
    assert a.status()["speaker"]["connected"] is False
    a._last_try = 0
    a._reconnect()  # still off: nothing happens
    assert a.route() == "tv"
    sysm.devices[MAC]["on"] = True  # switched on again
    a._last_try = 0
    a._reconnect()
    assert a.route() == "speaker" and sysm.default == BT


def test_reconnect_waits_between_tries(fake):
    a, sysm = fake
    a.pair(MAC)
    sysm.disconnect(MAC)
    a.route()
    a._last_try = 0
    a._reconnect()
    n = len(sysm.calls)
    a._reconnect()  # too soon
    assert len(sysm.calls) == n


def test_connect_button(fake):
    a, sysm = fake
    a.pair(MAC)
    sysm.disconnect(MAC)
    a.set_mode("tv")
    st = a.connect()  # also right after a try, and it means: use the speaker
    assert st["output"] == "speaker" and st["mode"] == "auto" and sysm.default == BT
    assert st["speaker"]["connected"] is True


def test_connect_starts_over_when_linked_without_sound(fake, monkeypatch):
    a, sysm = fake
    monkeypatch.setattr(audio_mod, "SINK_WAIT", 0)
    a.pair(MAC)
    sysm.sinks.remove(BT)  # the link is up, but the phone has the sound
    real = sysm.connect
    monkeypatch.setattr(sysm, "connect", lambda mac: None if mac in sysm.connected else real(mac))
    assert a.connect()["output"] == "speaker"
    assert ["bluetoothctl", "disconnect", MAC] in sysm.calls


def test_connect_fails_clearly(fake):
    a, sysm = fake
    with pytest.raises(ValueError, match="paired"):
        a.connect()
    a.pair(MAC)
    a.set_mode("tv")
    sysm.devices[MAC]["on"] = False
    sysm.disconnect(MAC)
    with pytest.raises(RuntimeError, match="JBL Go"):
        a.connect()
    assert a.settings["mode"] == "tv"  # a failed try changes nothing
    assert not a.busy.locked()


def test_mode_tv_keeps_the_sound_on_the_tv(fake):
    a, sysm = fake
    a.pair(MAC)
    st = a.set_mode("tv")
    assert st["output"] == "tv" and sysm.default == TV0 and st["mode"] == "tv"
    assert a.set_mode("auto")["output"] == "speaker"
    with pytest.raises(ValueError):
        a.set_mode("loud")


def test_forget(fake):
    a, sysm = fake
    a.pair(MAC)
    st = a.forget()
    assert st["speaker"] is None and st["output"] == "tv" and sysm.default == TV0
    assert sysm.devices[MAC]["paired"] is False


def test_pair_fails_when_speaker_is_not_in_pairing_mode(fake):
    a, sysm = fake
    sysm.devices[MAC]["on"] = False
    with pytest.raises(RuntimeError, match="pairing mode"):
        a.pair(MAC)
    with pytest.raises(ValueError):
        a.pair("not-a-mac")


def test_players_use_pipewire_only_when_it_runs(fake, monkeypatch):
    a, _ = fake
    assert a.mpv_args() == ["--ao=pipewire,alsa", "--audio-device=auto"]
    assert a.alsa_device("hdmi:CARD=vc4hdmi0,DEV=0") == "pipewire"
    assert "PULSE_SERVER" in a.env()
    monkeypatch.setattr(Audio, "pipewire", lambda self: False)
    assert a.mpv_args() == [] and a.env() == {}
    assert a.alsa_device("hdmi:CARD=vc4hdmi0,DEV=0") == "hdmi:CARD=vc4hdmi0,DEV=0"


# ------------------------------------------------------------ API and MCP (no PipeWire in tests)
def test_api_without_pipewire(client):
    code, body, _ = client.get("/api/audio")
    assert code == 200 and body["ok"] and body["available"] is False and body["output"] == "tv"
    assert body["reason"]
    code, body, _ = client.post("/api/audio", {"action": "scan"})
    assert code == 400 and body["ok"] is False
    assert client.post("/api/audio", {"action": "nope"})[0] == 400


def test_api_mode_and_mcp(client, fake, monkeypatch):
    a, sysm = fake
    monkeypatch.setattr(core, "audio", a)
    a.pair(MAC)
    code, body, _ = client.post("/api/audio", {"action": "mode", "mode": "tv"})
    assert code == 200 and body["mode"] == "tv" and body["output"] == "tv"
    code, body, _ = client.post("/api/audio", {"action": "connect"})
    assert code == 200 and body["ok"] and body["output"] == "speaker"
    a.set_mode("tv")
    import mcp_tools
    text = mcp_tools.call_tool("sound_output", {"output": "speaker"})
    assert "JBL Go" in text and sysm.default == BT
    assert "speaker whenever" in mcp_tools.call_tool("sound_output", {"output": "status"})
