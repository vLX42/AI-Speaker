"""Timers and alarms for Jarvis, kept on the Pi.

The model sets them with tools; they are stored in ~/jarvis/timers.json as absolute
times, so they survive a restart. The assistant asks due() what should ring now,
plays the chime, and tells the next conversation which one just rang.
"""
import json
import os
import threading
import time

import numpy as np

PATH = "~/jarvis/timers.json"
KEEP_RUNG = 120         # seconds a rung timer is still mentioned to the model

DECLARATIONS = [
    {
        "name": "set_timer",
        "description": "Start a countdown timer that rings on the speaker when it runs out. Convert what the user "
                       "said to seconds: 'ti minutter' is 600, 'halvanden time' is 5400. When the user only says what "
                       "it is for ('a soft-boiled egg', 'the pasta', 'a power nap'), choose a sensible length yourself, "
                       "put what it is for in name, and tell them the length you chose.",
        "parameters": {"type": "OBJECT", "required": ["seconds"], "properties": {
            "seconds": {"type": "INTEGER", "description": "Length of the timer in seconds"},
            "name": {"type": "STRING", "description": "What it is for, if the user said so, e.g. 'pasta'"},
        }},
    },
    {
        "name": "set_alarm",
        "description": "Set an alarm that rings on the speaker at a clock time. Without days_ahead it rings the next "
                       "time the clock shows that time (today, or tomorrow if it has passed).",
        "parameters": {"type": "OBJECT", "required": ["time"], "properties": {
            "time": {"type": "STRING", "description": "Clock time, 24 hours, as HH:MM, e.g. '07:15'"},
            "days_ahead": {"type": "INTEGER", "description": "0 today, 1 tomorrow, 2 the day after, and so on"},
            "name": {"type": "STRING", "description": "What it is for, if the user said so"},
        }},
    },
    {
        "name": "list_timers",
        "description": "The timers and alarms that are running, with the time left on each.",
    },
    {
        "name": "cancel_timer",
        "description": "Cancel a timer or alarm. With one running, no name is needed. Use name 'all' to cancel every one.",
        "parameters": {"type": "OBJECT", "properties": {
            "name": {"type": "STRING", "description": "Its name, its length or time as the user says it, or 'all'"},
        }},
    },
]


def chime(rate=24000):
    """A soft three-note bell, about 1.3 s, as 16-bit mono PCM."""
    out = np.zeros(int(rate * 1.3), dtype=np.float32)
    for start, freq in ((0.0, 880.0), (0.18, 1108.7), (0.36, 1318.5)):         # A5, C#6, E6
        t = np.arange(int(rate * 0.9)) / rate
        note = (np.sin(2 * np.pi * freq * t) + 0.35 * np.sin(2 * np.pi * 2 * freq * t) + 0.15 * np.sin(2 * np.pi * 3 * freq * t))
        note *= np.exp(-t * 5.0) * np.minimum(1.0, t / 0.004)                    # quick strike, slow ring-out
        i = int(start * rate)
        out[i:i + len(note)] += note[:len(out) - i]
    return (out / np.abs(out).max() * 0.6 * 32767).astype("<i2").tobytes()


def spoken(seconds):
    seconds = int(round(seconds))
    h, m, s = seconds // 3600, seconds % 3600 // 60, seconds % 60
    parts = [f"{h} h" if h else "", f"{m} min" if m else "", f"{s} s" if s and not h else ""]
    return " ".join(p for p in parts if p) or "0 s"


class Timers:
    def __init__(self, path=PATH):
        self.path = os.path.expanduser(path)
        self.lock = threading.Lock()
        try:
            self.items = json.load(open(self.path))
        except (OSError, ValueError):
            self.items = []
        self.rung = []                                     # (when, description) of the ones that rang lately

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.items, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    @staticmethod
    def describe(it):
        what = f"timer of {spoken(it['length'])}" if it["kind"] == "timer" else f"alarm at {time.strftime('%H:%M', time.localtime(it['at']))}"
        return what + (f" called '{it['name']}'" if it.get("name") else "")

    def view(self, it, now=None):
        now = now or time.time()
        return {"kind": it["kind"], "name": it.get("name") or "", "rings_at": time.strftime("%a %H:%M:%S", time.localtime(it["at"])),
                "time_left": spoken(max(0, it["at"] - now))}

    # ---- the tools

    def set_timer(self, seconds, name=None):
        seconds = int(seconds)
        if not 1 <= seconds <= 24 * 3600:
            return {"set": False, "reason": "a timer is between 1 second and 24 hours; use an alarm for a clock time"}
        it = {"kind": "timer", "at": time.time() + seconds, "length": seconds, "name": (name or "").strip()}
        with self.lock:
            self.items.append(it)
            self.save()
        return {"set": True, **self.view(it)}

    def set_alarm(self, time=None, days_ahead=None, name=None, _now=None):
        import time as clock
        now = _now or clock.time()
        try:
            hh, mm = (int(x) for x in str(time).replace(".", ":").split(":")[:2])
            assert 0 <= hh < 24 and 0 <= mm < 60
        except Exception:
            return {"set": False, "reason": f"'{time}' is not a clock time, use HH:MM"}
        day = clock.localtime(now)
        at = clock.mktime((day.tm_year, day.tm_mon, day.tm_mday + int(days_ahead or 0), hh, mm, 0, 0, 0, -1))
        if days_ahead is None and at <= now:
            at = clock.mktime((day.tm_year, day.tm_mon, day.tm_mday + 1, hh, mm, 0, 0, 0, -1))
        if at <= now:
            return {"set": False, "reason": "that time has already passed"}
        it = {"kind": "alarm", "at": at, "name": (name or "").strip()}
        with self.lock:
            self.items.append(it)
            self.save()
        return {"set": True, **self.view(it, now)}

    def list_timers(self):
        with self.lock:
            return {"running": [self.view(it) for it in sorted(self.items, key=lambda i: i["at"])]}

    def cancel_timer(self, name=None):
        key = (name or "").casefold().strip()
        with self.lock:
            if not self.items:
                return {"cancelled": [], "reason": "nothing is running"}
            if key in ("all", "alle", "alt"):
                gone = list(self.items)
            elif not key:
                if len(self.items) > 1:
                    return {"cancelled": [], "reason": "several are running, say which", "running": [self.view(it) for it in self.items]}
                gone = list(self.items)
            else:
                gone = [it for it in self.items if key in (it.get("name") or "").casefold()
                        or key in self.describe(it).casefold() or key in it["kind"]]
                if not gone:
                    return {"cancelled": [], "reason": f"none matches '{name}'", "running": [self.view(it) for it in self.items]}
            self.items = [it for it in self.items if it not in gone]
            self.save()
        return {"cancelled": [self.describe(it) for it in gone]}

    # ---- for the assistant

    def due(self):
        """Take out and return the ones whose time has come."""
        now = time.time()
        with self.lock:
            ready = [it for it in self.items if it["at"] <= now]
            if ready:
                self.items = [it for it in self.items if it["at"] > now]
                self.save()
                self.rung += [(now, self.describe(it)) for it in ready]
        return ready

    def just_rang(self):
        """What rang in the last couple of minutes, for the next conversation's prompt. Read once."""
        now = time.time()
        with self.lock:
            recent, self.rung = [d for t, d in self.rung if now - t < KEEP_RUNG], []
        return recent

    def call(self, name, args):
        tools = {"set_timer": self.set_timer, "set_alarm": self.set_alarm, "list_timers": self.list_timers,
                 "cancel_timer": self.cancel_timer}
        try:
            return tools[name](**args)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
