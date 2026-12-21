"""What each person in the house likes to hear: a local count of what was played, by whom and when.

Every time Jarvis starts music or a radio station, it is counted here for the person
who asked (as guessed from the voice) and for the part of the day. The favourites go
into the model's instructions, so "put some music on" can pick something that person
usually wants at that time. The file is ~/jarvis/taste.json and can be read and edited by hand.
"""
import json
import os
import time

PATH = "~/jarvis/taste.json"
ANYONE = "someone"      # the voice did not tell who it was
PARTS = [(5, "morning"), (10, "daytime"), (17, "evening"), (22, "night")]


def part_of_day(hour=None):
    hour = time.localtime().tm_hour if hour is None else hour
    name = "night"
    for start, label in PARTS:
        if hour >= start:
            name = label
    return name


class Taste:
    def __init__(self, path=PATH):
        self.path = os.path.expanduser(path)
        try:
            self.data = json.load(open(self.path))
        except (OSError, ValueError):
            self.data = {}

    def played(self, who, name, kind, hour=None):
        """Count one play. kind is playlist, album, artist, track or radio."""
        if not name:
            return
        entry = self.data.setdefault(who or ANYONE, {}).setdefault(f"{kind}: {name}", {"plays": 0, "parts": {}})
        part = part_of_day(hour)
        entry["plays"] += 1
        entry["parts"][part] = entry["parts"].get(part, 0) + 1
        entry["last"] = time.strftime("%Y-%m-%d")
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def favourites(self, who, hour=None, top=5):
        """(most played overall, most played at this time of day) for one person; played at least twice."""
        mine = self.data.get(who) or {}
        part = part_of_day(hour)
        overall = sorted((k for k, v in mine.items() if v["plays"] >= 2), key=lambda k: -mine[k]["plays"])[:top]
        now = sorted((k for k, v in mine.items() if v["parts"].get(part, 0) >= 2), key=lambda k: -mine[k]["parts"][part])[:3]
        return overall, now

    def for_prompt(self, hour=None):
        lines = []
        for who in self.data:
            overall, now = self.favourites(who, hour)
            if overall:
                line = f"- {who.capitalize()}: " + "; ".join(overall)
                if now:
                    line += f". Usually at this time of day ({part_of_day(hour)}): " + "; ".join(now)
                lines.append(line)
        return "\n".join(lines)
