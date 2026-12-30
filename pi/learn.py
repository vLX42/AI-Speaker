"""Jarvis learns from the day: once a night he reads his own conversations again and notes what to do differently.

The idea is from Hermes Agent by Nous Research (https://github.com/NousResearch/hermes-agent): a talking model is busy
answering and forgets to save what it was told, so let another one look back in peace. Here that is one question a night
to Google's text model, with what was said that day (the same words Google's voice model already heard).

A lesson becomes a note in memory.json and is in the prompt from the next conversation. It only counts when it quotes something
a person said, there is room for LIMIT of them, and only his own lessons are ever changed, never a note somebody asked for.
memory.json.bak is how it was before. "Hvad har du lært?" and "glem det" work, they are ordinary notes.
What a note cannot fix, like a song that was not found, is written to ~/jarvis/improve.md for whoever works on the code.

    ~/jarvis/venv/bin/python ~/jarvis/learn.py          # show what he would learn since last time, save nothing
"""
import json
import os
import re
import threading
import time

from lookup import SEARCH_MODEL as MODEL

LOG = "~/jarvis/assistant.log"
STATE = "~/jarvis/learned.json"                            # how far in the log he has read, and the day he did it
IMPROVE = "~/jarvis/improve.md"
HOUR = 4                # not before this hour of the day
LIMIT = 25              # lessons in memory
PER_NIGHT = 3
LISTS = ("get_project_with_undone_tasks", "search_task", "list_undone_tasks_by_time_query")
SECRET = re.compile(r"(?i)https?:|@|\d{5,}|password|kodeord|adgangskode|login|pinkode")

ASK = """You help a Danish voice assistant called Jarvis, a speaker in a living room, to get better. Below are his instructions, his notes and
today's conversations. Find what he should do differently from now on, for the people in this home.

Start with moments: every place where a person corrected him, had to ask again, complained, or told him how they want something. For each, say
what went wrong and what would have been right.
Then make a lesson of each moment that can come up again and that he could have got right by knowing better: what a word or a nickname
means here, how much "a bit" is, when a word is a mood and not the name of a song, what to leave alone. Not every day has one.

Never make a lesson of:
- something his instructions or notes already say
- one-off things, a song somebody happened to ask for, or something that worked
- words that make no sense: the microphone also hears the TV, and half sentences are often misheard
- health, moods, quarrels, or anything private about a person
- passwords, addresses or numbers

Each lesson: note is one short sentence in Danish to Jarvis, saying what to do ("Når nogen siger X, så gør Y"). quote is what the person said, copied
word for word from a "person:" line. replaces is the exact text of an older lesson (marked "selv lært") that this one makes wrong or repeats, else empty.

problems is for the programmer: things that went wrong that no note can fix, such as a tool that gave the wrong result. One English sentence each,
with a quote in the same way. Also usually empty."""

ONE = {"type": "OBJECT", "required": ["note", "quote"], "properties": {k: {"type": "STRING"} for k in ("note", "quote", "replaces")}}
ANSWER = {"type": "OBJECT", "required": ["moments", "lessons", "problems"], "property_ordering": ["moments", "lessons", "problems"], "properties": {
    "moments": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["quote", "wrong", "right"], "properties": {
        k: {"type": "STRING"} for k in ("quote", "wrong", "right")}}},
    "lessons": {"type": "ARRAY", "items": ONE},
    "problems": {"type": "ARRAY", "items": {"type": "OBJECT", "required": ["problem", "quote"], "properties": {
        "problem": {"type": "STRING"}, "quote": {"type": "STRING"}}}}}}


def conversations(text):
    """The part of the log where people talked with him. What stood on their lists is left out."""
    out, now, lists = [], [], False
    for line in text.splitlines():
        m = re.search(r"(\d\d:\d\d):\d\d  (session open|session closed|you: +|jarvis: +|tool call: |tool result: )(.*)", line)
        if not m:
            continue
        what, rest = m[2].strip(), m[3].strip()
        if what in ("session open", "session closed"):
            if any(ln.startswith("person:") for ln in now):
                out.append("\n".join(now))
            now, lists = [f"--- {m[1]}"], False
        elif what == "you:":
            now.append("person: " + rest)
        elif what == "tool call:":
            lists = lists or rest.startswith(LISTS)
            now.append("jarvis used " + rest[:200])
        elif what == "jarvis:" and not lists:
            now.append("jarvis: " + rest[:300])
        elif what == "tool result:":
            try:
                result = json.loads(rest)
            except ValueError:
                continue
            if isinstance(result.get("playing"), dict):
                now.append(f"started: {result['playing'].get('name')} by {result['playing'].get('by')}")
            elif result.get("error") and not lists:
                now.append("that failed: " + str(result["error"])[:150])
    return out


def simple(text):
    return " ".join(re.findall(r"\w+", str(text).casefold()))


def said(quote, talks):
    """Did a person really say this today?"""
    quote = simple(quote)
    return len(quote) >= 8 and any(quote in simple(ln[7:]) for t in talks for ln in t.splitlines() if ln.startswith("person:"))


def ask_model(talks, rules):
    from google import genai
    client = genai.Client()                                # kept in a name: it closes its connection when it is dropped
    r = client.models.generate_content(
        model=MODEL, contents=f"HIS INSTRUCTIONS AND NOTES\n{rules}\n\nTODAY'S CONVERSATIONS\n" + "\n".join(talks)[-60000:],
        config={"system_instruction": ASK, "response_mime_type": "application/json", "response_schema": ANSWER, "temperature": 0.2,
                "thinking_config": {"thinking_level": "low"}})     # as good, and thinking was most of the bill
    return json.loads(r.text), r.usage_metadata.total_token_count


def review(talks, memory, rules, save=True, ask=ask_model):
    """Returns (lessons, problems, tokens). lessons are (new note, note it replaces or None)."""
    answer, tokens = ask(talks, rules)
    lessons, own = [], {n["note"]: n for n in memory.notes if n.get("learned")}
    room = LIMIT - len(own)
    for one in answer.get("lessons", []):
        note, old = " ".join(str(one.get("note", "")).split()), own.get(str(one.get("replaces") or "").strip())
        if len(lessons) == PER_NIGHT or not 10 <= len(note) <= 200 or SECRET.search(note) or not said(one.get("quote"), talks):
            continue
        if not old and room <= 0:
            continue
        near, score = memory.closest(note)
        if not old and near and score >= 0.8:              # he knows that already
            continue
        room -= not old
        lessons.append((note, old and old["note"]))
        if old:
            own.pop(old["note"])
    problems = [" ".join(p["problem"].split())[:300] for p in answer.get("problems", [])
                if said(p.get("quote"), talks) and not SECRET.search(p.get("problem", ""))][:PER_NIGHT]
    if save and lessons:
        with open(memory.path + ".bak", "w") as f:
            json.dump(memory.notes, f, ensure_ascii=False, indent=1)
        for note, old in lessons:
            memory.notes[:] = [n for n in memory.notes if not (n.get("learned") and n["note"] == old)]
            memory.notes.append({"note": note, "when": time.strftime("%Y-%m-%d"), "learned": True})
        memory.save()
    if save and problems:
        with open(os.path.expanduser(IMPROVE), "a") as f:
            f.writelines(f"- {time.strftime('%Y-%m-%d')} {p}\n" for p in problems)
    return lessons, problems, tokens


def unread():
    """(what is new in the log, where it ends now, the day of the last review)"""
    try:
        state = json.load(open(os.path.expanduser(STATE)))
    except (OSError, ValueError):
        state = {}
    path = os.path.expanduser(LOG)
    size, start = os.path.getsize(path), state.get("offset", 0)
    with open(path, "rb") as f:
        f.seek(start if start <= size else 0)              # a shorter log is a new one
        return f.read(size).decode("utf-8", "replace"), size, state.get("day")


def keep_learning(memory, rules, busy, log=print):
    """Once a day, when nobody is talking to him. rules() gives his instructions as they are now."""
    def loop():
        while True:
            time.sleep(600)
            try:
                text, end, day = unread()
                today = time.strftime("%Y-%m-%d")
                if day == today or time.localtime().tm_hour < HOUR or busy():
                    continue
                talks = conversations(text)
                if talks:
                    lessons, problems, tokens = review(talks, memory, rules())
                    for note, old in lessons:
                        log(f"learned: {note}" + (f"  (instead of: {old})" if old else ""))
                    log(f"looked back at {len(talks)} conversations: {len(lessons)} lessons, {len(problems)} problems noted, {tokens} tokens")
                with open(os.path.expanduser(STATE), "w") as f:
                    json.dump({"offset": end, "day": today}, f)
            except Exception as e:                         # no net: the same conversations are read next time
                log(f"could not look back at the day: {type(e).__name__}: {str(e)[:200]}")
                time.sleep(3000)
    threading.Thread(target=loop, daemon=True).start()


if __name__ == "__main__":
    import sys

    from assistant import live_config, load_env, parse_args
    from memory import Memory
    load_env("~/jarvis/.env")
    notes = Memory()
    seen = conversations(open(sys.argv[1], encoding="utf-8", errors="replace").read() if sys.argv[1:] else unread()[0])
    new, wrong, used = review(seen, notes, live_config(parse_args([]), notes).system_instruction, save=False)
    print(f"{len(seen)} conversations, {used} tokens")
    print("\n".join([f"lesson:  {n}" + (f"  (instead of: {o})" if o else "") for n, o in new] + [f"problem: {p}" for p in wrong]) or "nothing to learn")
