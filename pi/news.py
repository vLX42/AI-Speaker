"""News for Jarvis: the latest from the public feeds of DR and Ingeniøren, ing.dk (free, no key, no account).

The feeds carry the headline and mostly a line or two about each story. For more, the
model looks it up with web search when it has that.
"""
import html
import json
import re
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

FEEDS = {"latest": "senestenyt", "denmark": "indland", "world": "udland", "money": "penge", "politics": "politik",
         "science": "viden", "culture": "kultur"}        # no sport: nobody in this house wants it
ING = {"technology": 12, "latest": 4, "science": 4}        # how many of Ingeniøren's go with a topic; technology is only theirs
TOPICS = [*FEEDS, "technology"]

DECLARATIONS = [
    {
        "name": "get_news",
        "description": "The latest news from DR and Ingeniøren (ing.dk, technology and engineering), newest first, with the "
                       "time of each. Use it when the user "
                       "asks for the news, a news briefing, or what is happening. For tech news, or when they say Ingeniøren "
                       "or ing.dk, use the topic technology. Give at most five as a short briefing, "
                       "one sentence each, and offer to say more about one. Leave out sport headlines.",
        "parameters": {"type": "OBJECT", "properties": {
            "topic": {"type": "STRING", "enum": TOPICS, "description": "Which news; default latest"},
        }},
    },
]


def read_feed(url, count):
    with urllib.request.urlopen(url, timeout=10) as r:
        items = ET.parse(r).getroot().findall("./channel/item")
    out = []
    for it in items[:count]:
        when = it.findtext("pubDate") or ""
        try:
            when = parsedate_to_datetime(when).astimezone().strftime("%a %H:%M")
        except (TypeError, ValueError):
            pass
        story = {"headline": (it.findtext("title") or "").strip(), "time": when}
        about = re.sub(r"<[^>]+>", " ", html.unescape(it.findtext("description") or "")).strip()
        if about and about != story["headline"]:
            story["about"] = about[:240]
        out.append(story)
    return out


def get_news(topic="latest"):
    topic = topic if topic in TOPICS else "latest"
    wanted = []
    if topic in FEEDS:
        wanted.append(("DR", f"https://www.dr.dk/nyheder/service/feeds/{FEEDS[topic]}", 12))
    if topic in ING:
        wanted.append(("Ingeniøren", "https://ing.dk/rss", ING[topic]))
    out, errors = {"topic": topic}, {}
    for source, url, count in wanted:
        try:
            out[source] = read_feed(url, count)
        except Exception as e:                             # one of them down: the other still gives the news
            errors[source] = f"{type(e).__name__}: {e}"
    if len(errors) == len(wanted):
        return {"error": "; ".join(f"{k}: {v}" for k, v in errors.items())}
    return out


def call(name, args):
    """Run the tool. Never raises: the model gets the error as text."""
    try:
        return get_news(**args)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import sys
    print(json.dumps(call("get_news", {"topic": sys.argv[1] if len(sys.argv) > 1 else "latest"}), ensure_ascii=False, indent=1))
