"""What is new on the home media server (Jellyfin): films and series added lately.

Set up with two lines in ~/jarvis/.env:
    JELLYFIN_URL=http://<address of the server>:8096
    JELLYFIN_API_KEY=<a key made in Jellyfin: Dashboard, API Keys>
Optional: JELLYFIN_USER=<user name> picks whose "seen" marks are used; default is the first user.
Without the two lines the tool is not offered to the model at all.
"""
import json
import os
import time
import urllib.parse
import urllib.request

DECLARATIONS = [
    {
        "name": "new_to_watch",
        "description": "Films and TV series added to the home media server (Jellyfin) lately, newest first. Use it when "
                       "the user asks if there is anything new to watch, any new films, or new episodes of their series.",
        "parameters": {"type": "OBJECT", "properties": {
            "kind": {"type": "STRING", "enum": ["films", "series", "both"], "description": "What they asked about; default both"},
            "days": {"type": "INTEGER", "description": "How far back to look, in days; default 14"},
        }},
    },
]


def ready():
    return bool(os.environ.get("JELLYFIN_URL") and os.environ.get("JELLYFIN_API_KEY"))


def get(path, **params):
    url = os.environ["JELLYFIN_URL"].rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Authorization": f'MediaBrowser Token="{os.environ["JELLYFIN_API_KEY"]}"'})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def user_id():
    users = get("/Users")
    want = (os.environ.get("JELLYFIN_USER") or "").casefold()
    return next((u["Id"] for u in users if u["Name"].casefold() == want), users[0]["Id"])


def added(item):
    return (item.get("DateCreated") or "")[:10]


def new_to_watch(kind="both", days=14):
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - int(days or 14) * 86400))
    uid = user_id()
    latest = lambda types, limit: get("/Items", userId=uid, includeItemTypes=types, recursive="true", sortBy="DateCreated",
                                      sortOrder="Descending", limit=limit, fields="DateCreated", enableUserData="true")["Items"]
    out = {"since": since}
    if kind in ("films", "both", None, ""):
        out["films"] = [{"title": m["Name"], "year": m.get("ProductionYear"), "added": added(m),
                         "seen": bool((m.get("UserData") or {}).get("Played"))}
                        for m in latest("Movie", 15) if added(m) >= since]
    if kind in ("series", "both", None, ""):
        shows = {}
        for e in latest("Episode", 80):
            if added(e) < since:
                continue
            s = shows.setdefault(e.get("SeriesName") or e["Name"], {"new_episodes": 0, "unseen": 0, "added": added(e)})
            s["new_episodes"] += 1
            s["unseen"] += 0 if (e.get("UserData") or {}).get("Played") else 1
            if "latest" not in s and e.get("ParentIndexNumber") is not None and e.get("IndexNumber") is not None:
                s["latest"] = f"season {e['ParentIndexNumber']} episode {e['IndexNumber']}"       # newest comes first
        out["series"] = [dict(series=name, **s) for name, s in shows.items()]
    if not out.get("films") and not out.get("series"):
        out["note"] = f"nothing was added in the last {int(days or 14)} days"
    return out


def call(name, args):
    """Run the tool. Never raises: the model gets the error as text."""
    try:
        return new_to_watch(**args)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import sys
    print(json.dumps(call("new_to_watch", {"kind": sys.argv[1] if len(sys.argv) > 1 else "both"}), ensure_ascii=False, indent=1))
