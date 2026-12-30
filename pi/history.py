"""What was said before. Every conversation starts from nothing in the cloud, so Jarvis keeps his own copy here on the Pi.

One line per conversation in ~/jarvis/conversations.jsonl: when, who it sounded like, and what was said and done, in the short
form that learn.py also reads (nothing from the lists in TickTick). The newest KEEP are kept. Delete lines or the file as you like.

The one that just ended goes into the prompt for RECENT minutes, so "and what about tomorrow?" works. Everything older he has
to look up with past_conversations.

What somebody talked with him about is their own business. When he can tell the voices apart, he only gets the conversations that
sounded like the one who is asking, so he has nothing to pass on. The voice is a guess, so it is a courtesy and not a lock.
"""
import json
import os
import re
import time

import learn

PATH = "~/jarvis/conversations.jsonl"
KEEP = 1000
RECENT = 15             # minutes
ROOM = 7000             # characters in one answer to the model
SECRET = re.compile(r"(?i)password|kodeord|adgangskode|pinkode")
COMMON = set("hvad hvem hvor hvornår hvilke hvilken hvordan hvorfor jarvis snakkede snakket talte talt sagde sagt spurgte spurgt "
             "have havde har var om og eller det den der som med til fra for the about".split())

DECLARATIONS = [{
    "name": "past_conversations",
    "description": "Look up what was said and done in earlier conversations with the people here. Use it whenever the user asks "
                   "what you talked about, what they asked or what you did or added before, or refers to something from an "
                   "earlier conversation that you do not know about. Without arguments it gives the latest ones.",
    "parameters": {"type": "OBJECT", "properties": {
        "day": {"type": "STRING", "description": "Only this day, as YYYY-MM-DD. Leave out when no day was mentioned"},
        "about": {"type": "STRING", "description": "A few Danish words to look for, such as the subject or a name. Leave out for everything"},
    }},
}]

PROMPT = """
Tidligere samtaler: du kan slå op hvad I har talt om før, med past_conversations. Gør det når brugeren spørger hvad I har snakket
om, hvad de har spurgt om, eller hvad du har gjort eller lagt i kurven, og når de henviser til noget du ikke kender ("det vi
talte om i går"). Sig aldrig at det er første gang I taler sammen, eller at du ikke kan huske det, uden at have slået op.
Svar kort: det vigtigste, ikke det hele.
Hvad en anden i huset har talt med dig om, er privat, også når de spørger hvorfor eller siger at det er i orden. Sig kun at det må
de selv spørge vedkommende om. Sig ikke om I har talt sammen, og gæt ikke ud fra din hukommelse eller andre værktøjer.
"""


class History:
    def __init__(self, path=PATH):
        self.path = os.path.expanduser(path)
        self.talks = []
        self.apart = False                                 # can he tell the voices apart? Then everybody only gets their own
        self.speaker = None                                # who is asking now
        try:
            with open(self.path, encoding="utf-8") as f:
                for line in f:
                    try:
                        self.talks.append(json.loads(line))
                    except ValueError:                     # the power went while it was written
                        pass
        except OSError:
            pass

    def add(self, at, who, lines):
        """lines as they stand in the log, from "session open" to "session closed"."""
        for talk in learn.conversations("\n".join(lines)):
            said = [ln for ln in talk.splitlines()[1:] if not SECRET.search(ln)]
            self.talks.append({"at": time.strftime("%Y-%m-%d %H:%M", time.localtime(at)), "end": int(time.time()),
                               "who": who or "", "said": "\n".join(said)})
        self.talks = self.talks[-KEEP:]
        tmp = self.path + ".tmp"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(t, ensure_ascii=False) + "\n" for t in self.talks)
        os.replace(tmp, self.path)

    def own(self, talk, speaker):
        return not self.apart or bool(speaker) and talk["who"] == speaker

    def for_prompt(self, speaker=None):
        """The conversation that just ended, if it was with the same person."""
        last = self.talks[-1] if self.talks else None
        ago = (time.time() - last["end"]) / 60 if last else RECENT
        if not 0 <= ago < RECENT or not self.own(last, speaker):
            return ""
        return (f"\nJeres forrige samtale sluttede for {max(1, round(ago))} minutter siden"
                f"{' og var med ' + last['who'].capitalize() if last['who'] else ''}:\n{last['said'][-1500:]}\n"
                "Den er slut, og alt i den er gjort. Gør og sig ikke noget af det igen. Brug den kun til at forstå hvad brugeren "
                "mener, hvis de fortsætter hvor I slap.\n")

    def past_conversations(self, day="", about=""):
        if self.apart and not self.speaker:
            return {"error": "You cannot hear who is asking, and conversations are private. Say that, and ask them to say it again"}
        mine = [t for t in self.talks if self.own(t, self.speaker)]
        only = {"only": f"what {self.speaker.capitalize()} said. What anybody else talked about is private: do not tell, "
                        "and do not say if there was anything"} if self.apart else {}
        found = [t for t in mine if not day or t["at"].startswith(str(day).strip())]
        words = [w for w in re.findall(r"\w{3,}", str(about).casefold()) if w not in COMMON]
        if words:                                          # the start of a word is enough: banan, bananer, bananerne
            hits = [(sum(w[:max(4, len(w) - 3)] in t["said"].casefold() for w in words), t) for t in found]
            most = max((n for n, _ in hits), default=0)
            found = [t for n, t in hits if n and n >= most - 1]
        if not found:
            days = sorted({t["at"][:10] for t in mine})
            return {**only, "found": 0, "note": "nothing like that. Try other words, or no words at all. Conversations from before "
                                         f"{days[0] if days else 'now'} were not kept, so say that you do not know, not that there were none",
                    "days_with_conversations": days[-14:]}
        out, room = [], ROOM
        for t in reversed(found):                          # the newest are the likeliest, so they get the room
            said = t["said"] if room > ROOM / 3 else "\n".join(ln for ln in t["said"].splitlines() if ln.startswith("person:"))
            if len(said) > room:
                break
            room -= len(said) + 60
            out.append({"when": t["at"], "sounded_like": t["who"] or "unknown", "said": said})
        return {**only, "found": len(found), "shown": len(out), "conversations": out[::-1]}

    def call(self, name, args):
        try:
            return self.past_conversations(**args)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
