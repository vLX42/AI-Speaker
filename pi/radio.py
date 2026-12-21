"""Live radio for Jarvis: DR's channels, played on the same HDMI output as the music.

The streams are DR's own public ones. A player program does the playing: mpv when
it is installed, otherwise ffmpeg straight to ALSA (sudo apt install ffmpeg). The
sound device is the one the Spotify player uses, read from ~/jarvis/player/config.yml.

Only one program can hold that device, so Spotify is paused before the radio starts
and the radio stops before Spotify plays. During a conversation the radio is silent:
it is stopped when Jarvis wakes and started again when the conversation is over, so
the mics hear the person and not the radio host.

Optional settings in ~/jarvis/radio.json:
    {"p4": "sjaelland", "stations": {"My station": "https://example.org/stream.mp3"},
     "command": ["mpv", "--no-video", "--really-quiet", "{url}"]}
"p4" picks the regional P4 (kobenhavn, bornholm, fyn, midtvest, nordjylland, sjaelland, syd, trekanten,
ostjylland, esbjerg; default kobenhavn). "command" replaces the player command; {url} and {device} are filled in.
"""
import difflib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request

SETTINGS = "~/jarvis/radio.json"
PLAYER_CONFIG = "~/jarvis/player/config.yml"
DR = "https://live-icy.dr.dk/A/{}H.mp3"                 # DR's own MP3 streams; each one names itself in its headers
REGIONS = {"kobenhavn": "A08", "bornholm": "A06", "fyn": "A07", "midtvest": "A09", "nordjylland": "A10",
           "sjaelland": "A11", "syd": "A12", "trekanten": "A13", "ostjylland": "A14", "esbjerg": "A15"}

DECLARATIONS = [
    {
        "name": "play_radio",
        "description": "Play a live radio station on the living-room speakers. Known stations: DR P1 (talk and news), "
                       "P2 (classical), P3 (pop, young), P4 (regional, hits and news), P5 (older hits), P6 Beat "
                       "(alternative), P8 Jazz. It starts when the conversation is over.",
        "parameters": {"type": "OBJECT", "required": ["station"], "properties": {
            "station": {"type": "STRING", "description": "Station name as the user said it, e.g. 'P3' or 'P8 Jazz'"},
        }},
    },
    {
        "name": "stop_radio",
        "description": "Stop the radio.",
    },
]


def key(text):
    k = re.sub(r"[^a-z0-9]+", "", text.casefold())
    return k[2:] if k.startswith("dr") and len(k) > 2 else k      # "DR P3" and "P3" are the same station


class Radio:
    def __init__(self, settings=SETTINGS, player_config=PLAYER_CONFIG):
        cfg = {}
        try:
            cfg = json.load(open(os.path.expanduser(settings)))
        except (OSError, ValueError):
            pass
        p4 = REGIONS.get(cfg.get("p4"), REGIONS["kobenhavn"])
        self.stations = {"P1": DR.format("A03"), "P2": DR.format("A04"), "P3": DR.format("A05"), "P4": DR.format(p4),
                         "P5": DR.format("A25"), "P6 Beat": DR.format("A29"), "P8 Jazz": DR.format("A22")}
        self.stations.update(cfg.get("stations") or {})
        self.device = "default"
        try:
            for line in open(os.path.expanduser(player_config)):
                m = re.match(r'\s*audio_device:\s*"?([^"#\n]+)"?', line)
                if m:
                    self.device = m.group(1).strip()
        except OSError:
            pass
        self.command = cfg.get("command")
        self.proc = None
        self.station = None                                # what is playing, or waiting to play
        self.talking = False                               # a conversation is running: stay silent
        self.before_play = None                            # called before the device is taken, to pause Spotify

    @property
    def playing(self):
        return self.proc is not None and self.proc.poll() is None

    def player(self, url):
        if self.command:
            return [part.format(url=url, device=self.device) for part in self.command]
        if shutil.which("mpv"):
            return ["mpv", "--no-video", "--really-quiet", f"--audio-device=alsa/{self.device}", url]
        if shutil.which("ffmpeg"):
            return ["ffmpeg", "-nostdin", "-loglevel", "error", "-i", url, "-vn", "-f", "alsa", self.device]
        return None

    def find(self, said):
        want = key(said)
        for name in self.stations:
            if key(name) == want or key(name).startswith(want) and len(want) >= 2:
                return name
        close = difflib.get_close_matches(want, [key(n) for n in self.stations], n=1, cutoff=0.7)
        return next((n for n in self.stations if close and key(n) == close[0]), None)

    def _kill(self):
        proc, self.proc = self.proc, None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _start(self):
        """Start the station that is set. Returns None when it runs, or what went wrong."""
        cmd = self.player(self.stations[self.station])
        if cmd is None:
            return "no player program is installed on the speaker (mpv or ffmpeg)"
        if self.before_play:
            self.before_play()
            time.sleep(0.5)                                # give the Spotify player time to let go of the sound device
        self._kill()
        self.proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        time.sleep(2.5)
        if self.proc.poll() is not None:                   # died at once: bad stream or the sound device is taken
            err = (self.proc.stderr.read() or b"").decode("utf-8", "replace").strip()[-300:]
            self.proc = None
            return f"the player stopped at once: {err or 'no message'}"
        return None

    def play_radio(self, station):
        name = self.find(station)
        if not name:
            return {"playing": False, "reason": f"no station called '{station}'", "stations": list(self.stations)}
        if self.player("") is None:
            return {"playing": False, "reason": "no player program is installed on the speaker (mpv or ffmpeg)"}
        try:                                               # the stream has to answer before we promise anything
            urllib.request.urlopen(self.stations[name], timeout=8).close()
        except OSError as e:
            return {"playing": False, "reason": f"the station does not answer: {e}"}
        self.station = name
        if self.talking:
            self._kill()
            return {"playing": True, "station": name, "note": "it starts when this conversation is over"}
        problem = self._start()
        if problem:
            self.station = None
            return {"playing": False, "reason": problem}
        return {"playing": True, "station": name}

    def stop_radio(self):
        was, self.station = self.station, None
        self._kill()
        return {"stopped": bool(was), "station": was}

    def hush(self):
        """A conversation starts: silence, but remember the station."""
        self.talking = True
        self._kill()

    def carry_on(self):
        """The conversation is over: start the station that is set, if any. Returns what went wrong, or None."""
        self.talking = False
        if not self.station:
            return None
        problem = self._start()
        if problem:
            self.station = None
        return problem

    def call(self, name, args):
        """Run one tool by name. Never raises: the model gets the error as text."""
        try:
            return {"play_radio": self.play_radio, "stop_radio": self.stop_radio}[name](**args)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
