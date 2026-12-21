"""News for Jarvis: the latest headlines from DR's public feeds (free, no key, no account).

The feeds carry headlines only. For the story behind one, the model looks it up
with web search when it has that.
"""
import json
import urllib.request
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime

FEEDS = {"latest": "senestenyt", "denmark": "indland", "world": "udland", "money": "penge", "politics": "politik",
         "science": "viden", "culture": "kultur"}        # no sport: nobody in this house wants it

DECLARATIONS = [
    {
        "name": "get_news",
        "description": "The latest news headlines from DR, newest first, with the time of each. Use it when the user "
                       "asks for the news, a news briefing, or what is happening. Give at most five as a short briefing, "
                       "one sentence each, and offer to say more about one. Leave out sport headlines.",
        "parameters": {"type": "OBJECT", "properties": {
            "topic": {"type": "STRING", "enum": list(FEEDS), "description": "Which news; default latest"},
        }},
    },
]


def get_news(topic="latest"):
    feed = FEEDS.get(topic or "latest", FEEDS["latest"])
    with urllib.request.urlopen(f"https://www.dr.dk/nyheder/service/feeds/{feed}", timeout=10) as r:
        items = ET.parse(r).getroot().findall("./channel/item")
    out = []
    for it in items[:12]:
        when = it.findtext("pubDate") or ""
        try:
            when = parsedate_to_datetime(when).astimezone().strftime("%a %H:%M")
        except (TypeError, ValueError):
            pass
        out.append({"headline": (it.findtext("title") or "").strip(), "time": when})
    return {"source": "DR", "topic": topic or "latest", "headlines": out}


def call(name, args):
    """Run the tool. Never raises: the model gets the error as text."""
    try:
        return get_news(**args)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import sys
    print(json.dumps(call("get_news", {"topic": sys.argv[1] if len(sys.argv) > 1 else "latest"}), ensure_ascii=False, indent=1))
