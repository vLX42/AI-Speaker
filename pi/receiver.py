"""Receiver tools for Jarvis: is the music audible, and switch to it when it is not.

The receiver is an Onkyo/Pioneer one that speaks eISCP on port 60128, the same
connection the receiver-volume bridge uses. Its address and the input this Pi is
plugged into are read from that bridge's own settings, ~/jarvis/player/receiver-volume.env
(RECEIVER and INPUT), so there is nothing new to set up.

After music or radio starts, check() says whether the receiver is on and on the
Pi's input. When it is not, the model asks the user before switching. An LG TV
that is paired (tv.py) is switched off over the network. Otherwise it goes through
the receiver's "control TV over HDMI" command; that one gives no answer, and on a
Pioneer VSX-933 it does nothing.
"""
import os
import socket
import struct
import threading
import time

from tv import Tv

SETTINGS = "~/jarvis/player/receiver-volume.env"
PORT = 60128
TV_INPUT = "12"

# input codes as the receiver reports them (SLI); the names are the ones printed on most models
INPUTS = {"00": "STB/DVR", "01": "CBL/SAT", "02": "GAME", "03": "AUX", "04": "GAME2", "05": "PC", "10": "BD/DVD",
          "11": "STRM BOX", "12": "TV", "22": "PHONO", "23": "CD", "24": "FM", "25": "AM", "26": "TUNER",
          "27": "MUSIC SERVER", "28": "INTERNET RADIO", "29": "USB", "2B": "NET", "2D": "AIRPLAY", "2E": "BLUETOOTH"}

DECLARATIONS = [
    {
        "name": "receiver_to_music",
        "description": "Turn the living-room receiver on if it is off and switch it to the input the music and radio "
                       "come in on. Call it only after the user said yes, or when your memory says they always want it.",
    },
    {
        "name": "tv_off",
        "description": "Switch the TV off. Call it only after the user said yes or asked for it. Say it is off only "
                       "when the result says off is true.",
    },
    {
        "name": "tv_on",
        "description": "Switch the TV on and the receiver to the TV's sound, and open an app on the TV when the user names "
                       "one (YouTube, Jellyfin, Live TV, DR ...). Pauses the music by itself. Takes up to 15 seconds.",
        "parameters": {"type": "OBJECT", "properties": {"app": {"type": "STRING", "description": "the app to open, only "
                       "when the user named one"}}},
    },
    {
        "name": "receiver_state",
        "description": "Whether the living-room receiver is on and which input it is on.",
    },
]


def packet(command):
    data = b"!1" + command.encode() + b"\r"
    return b"ISCP" + struct.pack(">II", 16, len(data)) + b"\x01\x00\x00\x00" + data


def read_messages(sock, until):
    """Yield the receiver's messages ('PWR01', 'SLI02', ...) until the time runs out."""
    buf = b""
    while time.monotonic() < until:
        sock.settimeout(max(0.05, until - time.monotonic()))
        try:
            chunk = sock.recv(4096)
        except socket.timeout:
            return
        if not chunk:
            return
        buf += chunk
        while len(buf) >= 16 and buf[:4] == b"ISCP":
            head, size = struct.unpack(">II", buf[4:12])
            if len(buf) < head + size:
                break
            body, buf = buf[head:head + size], buf[head + size:]
            yield body[2:].rstrip(b"\x1a\r\n\x00").decode("ascii", "replace")      # drop the leading '!1'


class Receiver:
    def __init__(self, settings=SETTINGS, host=None, music_input=None, port=PORT):
        env = {}
        try:
            for line in open(os.path.expanduser(settings)):
                key, sep, value = line.strip().partition("=")
                if sep and not key.startswith("#"):
                    env[key.strip()] = value.strip().strip("'\"")
        except OSError:
            pass
        self.host = host or env.get("RECEIVER") or ""
        self.port = port
        self.music_input = (music_input or env.get("INPUT") or "").upper()
        self.pause_music = None                            # set by the assistant when there is a music player
        self.was_elsewhere = False                         # the receiver was in use for something else when music started

    @property
    def ready(self):
        return bool(self.host and self.music_input)

    def talk(self, *commands, wait=1.5):
        """Send commands and return the answers by their three-letter code: {'PWR': '01', 'SLI': '12'}.
        A command the receiver does not answer (or does not know) is simply missing."""
        want = {c[:3] for c in commands if c.endswith("QSTN")}
        got = {}
        with socket.create_connection((self.host, self.port), timeout=3) as s:
            for c in commands:
                s.sendall(packet(c))
                time.sleep(0.05)                           # the receiver drops commands sent back to back
            for msg in read_messages(s, time.monotonic() + wait):
                got[msg[:3]] = msg[3:]
                if want and want <= set(got):
                    break
        return got

    def state(self):
        try:
            got = self.talk("PWRQSTN", "SLIQSTN")
        except OSError:                                    # off at the wall, or not on the network yet
            got = {}
        if "PWR" not in got:
            return {"error": "the receiver did not answer"}
        code = got.get("SLI", "").upper()
        on = got["PWR"] == "01"
        return {"on": on, "input": INPUTS.get(code, code or "unknown"), "on_music_input": on and code == self.music_input}

    def check(self):
        """Called right after music or radio started: what the model should know, or None when all is well."""
        st = self.state()
        if "error" in st or st["on_music_input"]:
            return None
        self.was_elsewhere = st["on"]
        if not st["on"]:
            return {"audible": False, "why": "the receiver is switched off",
                    "do": "ask the user whether you should turn it on (receiver_to_music), unless your memory says "
                          "they always want that: then just do it"}
        return {"audible": False, "why": f"the receiver is on its {st['input']} input, so someone may be using the TV",
                "do": "ask the user whether you should switch the receiver to the music (receiver_to_music), unless "
                      "your memory says they always want that: then just do it"}

    def receiver_to_music(self):
        before = self.state()
        if "error" in before:
            return before
        if not before["on"]:
            self.talk("PWR01", wait=0.3)
            time.sleep(2.0)                                # it ignores the input command while it wakes up
        self.talk("SLI" + self.music_input, wait=0.3)
        after = self.state()
        out = {"ok": bool(after.get("on_music_input")), "receiver": after}
        if out["ok"] and before["on"] and self.was_elsewhere:
            out["tv"] = ("the TV was probably in use and is still on: ask the user whether you should switch it off "
                         "(tv_off), unless your memory says what they want")
        self.was_elsewhere = False
        return out

    def tv_on(self, app=None):
        tv = Tv()
        if not tv.ready:
            return {"on": False, "error": "no TV is paired"}
        if self.pause_music:
            self.pause_music()
        result = tv.on(app)
        now = self.state()
        if "error" in now:                                 # the TV's own answer still counts
            return {**result, "note": "the receiver does not answer, so the sound may come from the TV itself"}
        if not now["on"]:                                  # often the TV has switched it on already
            self.talk("PWR01", wait=0.3)
            time.sleep(2.0)
        self.talk("SLI" + TV_INPUT, wait=0.3)
        return {**result, "receiver": self.state()}

    def stay_on(self):
        """A TV that goes off takes the receiver with it over HDMI. The music was on, so turn that back on."""
        for _ in range(6):
            time.sleep(1.5)
            try:
                if self.state().get("on") is False:
                    self.receiver_to_music()
                    return
            except OSError:
                pass                                       # it can be off the network for a moment

    def tv_off(self):
        tv = Tv()
        if tv.ready:
            music = self.state().get("on_music_input")
            result = tv.off()
            if music and result.get("off"):
                threading.Thread(target=self.stay_on, daemon=True).start()
            return result
        self.talk("CTVPWROFF", wait=0.3)
        return {"sent": True, "note": "the receiver passed the off command to the TV; the TV does not confirm"}

    def call(self, name, args):
        """Run one tool by name. Never raises: the model gets the error as text."""
        try:
            return {"receiver_to_music": self.receiver_to_music, "tv_off": self.tv_off, "tv_on": self.tv_on,
                    "receiver_state": self.state}[name](**args)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import json
    import sys
    print(json.dumps(Receiver().call(sys.argv[1] if len(sys.argv) > 1 else "receiver_state", {}), indent=1))
