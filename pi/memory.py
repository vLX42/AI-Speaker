"""Jarvis's long-term memory: a plain local file of short notes.

The notes are put into the system prompt at the start of every session, and the
model adds to them itself (tool `remember`) when it learns something lasting:
a preference, a correction, what a household phrase means. `forget` removes one.
learn.py adds lessons of its own at night, marked "learned". The file is ~/jarvis/memory.json and can be read and edited by hand.
"""
import difflib
import json
import os
import time

PATH = "~/jarvis/memory.json"
IN_PROMPT = 150         # newest notes that go into the prompt

DECLARATIONS = [
    {
        "name": "remember",
        "description": "Save a short note to long-term memory so it is known in every future conversation. Use it without "
                       "being asked when you learn something lasting: a preference, a correction of something you got "
                       "wrong, what a phrase means in this home, who someone is. One fact per note, with the person's "
                       "name when it is about one person. Not for things that only matter right now.",
        "parameters": {"type": "OBJECT", "required": ["note"], "properties": {
            "note": {"type": "STRING", "description": "The fact, as one short sentence"},
        }},
    },
    {
        "name": "forget",
        "description": "Remove a note from long-term memory, when the user says it is wrong or no longer true.",
        "parameters": {"type": "OBJECT", "required": ["note"], "properties": {
            "note": {"type": "STRING", "description": "The note to remove, or a few words from it"},
        }},
    },
]


class Memory:
    def __init__(self, path=PATH):
        self.path = os.path.expanduser(path)
        try:
            self.notes = json.load(open(self.path))
        except (OSError, ValueError):
            self.notes = []

    def save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.notes, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)                         # never leave a half-written memory behind

    def closest(self, text):
        best, best_score = None, 0.0
        for n in self.notes:
            a, b = text.casefold().strip(), n["note"].casefold()
            score = 1.0 if a and a in b else difflib.SequenceMatcher(None, a, b).ratio()
            if score > best_score:
                best, best_score = n, score
        return best, best_score

    def remember(self, note):
        note = " ".join(str(note).split())
        if not note:
            return {"saved": False, "reason": "empty note"}
        same, score = self.closest(note)
        if same and score >= 0.9:                          # said again, maybe reworded: keep the newer wording
            same.update(note=note, when=time.strftime("%Y-%m-%d"))
        else:
            self.notes.append({"note": note, "when": time.strftime("%Y-%m-%d")})
        self.save()
        return {"saved": True, "notes_in_memory": len(self.notes)}

    def forget(self, note):
        hit, score = self.closest(str(note))
        if not hit or score < 0.6:
            return {"removed": False, "reason": "no such note", "notes": [n["note"] for n in self.notes[-20:]]}
        self.notes.remove(hit)
        self.save()
        return {"removed": True, "note": hit["note"]}

    def for_prompt(self):
        return "\n".join(f"- {n['note']} ({n['when']}{', selv lært' if n.get('learned') else ''})" for n in self.notes[-IN_PROMPT:])

    def call(self, name, args):
        try:
            return {"remember": self.remember, "forget": self.forget}[name](**args)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
