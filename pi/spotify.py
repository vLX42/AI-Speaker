"""Spotify tools for Jarvis, on top of the Spotify player on this Pi.

The player is go-librespot (the same program the old "Stuen Deluxe" speaker ran),
and its HTTP API does the playing: start anything by its Spotify URI, pause, skip,
and set the volume (which the receiver-volume bridge passes on to the Pioneer).

Where the music is looked up:
0. A song: the last 5000 songs played on this speaker, own account first. People ask for the same songs again, and this
   finds the version they had last time. It is written down here (~/jarvis/spotify_history.json) while the music plays.
   Whoever connected their account on the settings page (spotify_login.py) also has what they heard on their phone in it.
1. The library of the account that is active on the player: playlists, saved albums,
   followed artists, Liked Songs. No Spotify developer app and no extra login.
2. All of Spotify, through Spotify's official Web API search. This needs the user's own
   Spotify developer app: SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET in ~/jarvis/.env.
   Without them only the library is searched.
When nothing matches by spelling, the names of the user's own playlists are handed to the
model, so it can pick by meaning ("julemusik" -> "Christmas Classics").

Two accounts: the player holds whichever account last picked it in a Spotify app.
Each time an account is active, its library is saved here, so both libraries can be
searched whoever is active. Playback always runs under the active account, so a private
playlist of the other account may refuse to start.

Settings (optional) in ~/jarvis/spotify.json:
    {"speaker": "http://127.0.0.1:3678", "accounts": {"anna": "<her Spotify username>", "bo": "<his Spotify username>"},
     "default": null, "market": "DK"}
"accounts" names an account by its Spotify username; without it there are no named accounts. "default" is the username used when
no account is named; null means whoever is using Spotify on the speaker right now (if an
account without a name has been seen, the most recent of those instead).
"""
import base64
import collections
import difflib
import functools
import json
import math
import os
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import spotify_login

SETTINGS = "~/jarvis/spotify.json"
CACHE = "~/jarvis/spotify_cache.json"
HISTORY = "~/jarvis/spotify_history.json"
REMEMBER = 5000         # songs per account
DEFAULTS = {"speaker": "http://127.0.0.1:3678", "accounts": {},
            "default": None, "market": "DK",
            "spotify_api": "https://api.spotify.com", "spotify_accounts": "https://accounts.spotify.com"}
MAX_AGE = 600           # seconds before the active account's library is fetched again


def account_names(settings=SETTINGS):
    """The names given to Spotify accounts in the settings file, for the assistant's instructions."""
    try:
        return list(json.load(open(os.path.expanduser(settings))).get("accounts") or {})
    except (OSError, ValueError):
        return list(DEFAULTS["accounts"])
KINDS = ["playlist", "album", "artist", "track"]

_KIND = {"type": "STRING", "enum": KINDS + ["mood", "liked"],
         "description": "What the user asked for, when their wording tells you: playlist, album, artist, track, "
                        "liked for their Liked Songs, or mood when they describe music without naming any: a feeling, genre, "
                        "decade, tempo or occasion. Leave empty when unsure."}
_ACCOUNT = {"type": "STRING", "description": "Whose library to look in first. Leave empty and the library of the person "
                                             "speaking is used (recognised by voice), or else of whoever is using "
                                             "Spotify on the speaker. "
                                             "When the user says whose playlists they mean, use that person's "
                                             "account name (the known names are in your instructions)."}
DECLARATIONS = [
    {
        "name": "play_music",
        "description": "Find music and start playing it on the living-room speaker: a playlist, album, artist or song. "
                       "It looks in the songs they played lately and in their own Spotify library first, then in all of "
                       "Spotify. Say kind track when they ask for a song, and put the artist in the query if they said it. For kind mood the "
                       "query is two to four English words that such a playlist would be called: 'feel good hits' for 'noget glad "
                       "musik'. Danish words only for Danish music. If they did not like the song you started, look in "
                       "other_versions. Pass what you heard, "
                       "matching is fuzzy. If nothing matches clearly, nothing is played and you get candidates plus the "
                       "names of the user's own playlists: pick the one that fits what they meant (for example a "
                       "Christmas playlist for 'julemusik') and call this again with that exact name, or ask the user.",
        "parameters": {"type": "OBJECT", "required": ["query"], "properties": {
            "query": {"type": "STRING", "description": "Name of the playlist, album, artist or song, or a mood or genre"},
            "kind": _KIND, "account": _ACCOUNT,
            "shuffle": {"type": "BOOLEAN", "description": "true to shuffle, false to play in order; omit to keep the current setting"},
        }},
    },
    {
        "name": "find_music",
        "description": "Search for music without playing anything: the user's library and, when available, all of "
                       "Spotify. Also use it to tell the user which playlists they have.",
        "parameters": {"type": "OBJECT", "required": ["query"], "properties": {
            "query": {"type": "STRING", "description": "Words to look for; empty string lists the user's own playlists"},
            "kind": _KIND, "account": _ACCOUNT,
        }},
    },
    {
        "name": "music_control",
        "description": "Control what is playing on the living-room speaker.",
        "parameters": {"type": "OBJECT", "required": ["action"], "properties": {
            "action": {"type": "STRING", "enum": ["pause", "resume", "next", "previous"]},
        }},
    },
    {
        "name": "set_volume",
        "description": "Set the music volume on the living-room receiver. Give either level or change. It is heard at once, so "
                       "answer with a word or two.",
        "parameters": {"type": "OBJECT", "properties": {
            "level": {"type": "INTEGER", "description": "Absolute volume, 0 to 100"},
            "change": {"type": "INTEGER", "description": "Relative change: 15 for louder (also 'a bit'), 25 for a lot louder, "
                       "10 for a tiny bit. Negative for quieter"},
        }},
    },
    {
        "name": "now_playing",
        "description": "What is playing on the living-room speaker right now, and the current volume.",
    },
]


# what is added to a song's name when it is not the one people mean
VERSION = re.compile(r"\b(live|acoustic|akustisk|demo|remix|mix|karaoke|originally performed|made famous|tribute|cover|instrumental|"
                     r"afro house|sped up|slowed|nightcore|lullaby|8d)\b", re.I)
PLAIN = {"music", "musik", "playlist", "songs", "song", "hits", "mix", "the", "og", "and"}      # says nothing about the mood
CHRISTMAS = re.compile(r"\bjul|christmas|x-?mas|weihnacht|holiday", re.I)


@functools.lru_cache(maxsize=50000)
def norm(text):
    """Lower case, Danish letters and accents folded, punctuation dropped: 'Søndags-Hygge!' -> 'sondags hygge'."""
    text = text.casefold().replace("æ", "ae").replace("ø", "o").replace("å", "a")
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def word_score(w, x):
    """How well a spoken word is found in a word of the name. A shared beginning counts,
    because Danish glues words together: 'julemusik' should find 'Jul' and 'Julehits'."""
    ratio = difflib.SequenceMatcher(None, w, x).ratio()
    common = len(os.path.commonprefix([w, x]))
    if common >= 3 and common >= 0.75 * min(len(w), len(x)):
        ratio = max(ratio, 0.8)
    return ratio


def match_score(query, name):
    """0..1. Tolerates misheard words and a query that is only part of the name."""
    a, b = norm(query), norm(name)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    whole = difflib.SequenceMatcher(None, a, b).ratio()
    words = b.split()
    per_word = [max(word_score(w, x) for x in words) for w in a.split()]
    covered = sum(per_word) / len(per_word)                # how well each spoken word is found in the name
    return max(whole, 0.92 * covered * (0.85 + 0.15 * min(1.0, len(a) / len(b))))


def song_score(query, song):
    """0..1, strict: is this the song they said? 'Thunderstruck' and 'AC/DC Thunderstruck' are, 'Hallelujah Leonard Cohen'
    is not when the one we know is by somebody else."""
    said = f" {norm(query)} "
    for artist in sorted(map(norm, song["by"]), key=len, reverse=True):
        if artist and f" {artist} " in said and said.strip() != artist:
            said = said.replace(f" {artist} ", " ", 1)
    said = re.sub(r"^(af|by|med|the) | (af|by|med|with)$", "", said.strip())
    if not said:
        return 0.0
    whole = norm(song["name"])
    short = norm(re.split(r" - | \(| \[", song["name"])[0])  # without "2012 Remaster" and "(feat. ...)"
    best = 0.0
    for name in {whole, short} - {""}:
        m = difflib.SequenceMatcher(None, said, re.sub("^the ", "", name))
        if m.real_quick_ratio() >= 0.8 and m.quick_ratio() >= 0.8:     # most songs are nowhere near: do not compare those in full
            best = max(best, m.ratio())
    return best


def version_score(query, song):
    """song_score(), also when they said which version: "Hallelujah live"."""
    return max(song_score(query, song), song_score(VERSION.sub(" ", query), song))


def is_song(query, song):
    """Is this search result what they asked for? Spotify's search always returns something. The artist may be misheard:
    'Hello Adell' and 'Lamb Bee Line' are close enough to name and artist together."""
    said, name, by = norm(query), norm(song["name"]), norm(" ".join(song["by"]))
    return version_score(query, song) >= 0.85 or any(
        difflib.SequenceMatcher(None, said, both).ratio() >= 0.9 for both in (f"{name} {by}", f"{by} {name}"))


def best_first(query, songs):
    """The right name first, then the version they asked for (the plain one, unless they said live or remix), then the best known."""
    extra = lambda p: " ".join(re.split(r" - | \(| \[", p["name"])[1:])
    # "Live and Let Die" is a name, "Hallelujah live" is a wish
    special = VERSION.search(query) and not any(song_score(query, {"name": p["name"], "by": p["artists"]}) >= 0.95 for p in songs if not extra(p))

    def rank(p):
        return (round(version_score(query, {"name": p["name"], "by": p["artists"]}), 1),
                bool(VERSION.search(extra(p))) == bool(special), p.get("popularity") or 0)
    return sorted(songs, key=rank, reverse=True)


class Spotify:
    def __init__(self, settings=SETTINGS, cache=CACHE, history=HISTORY):
        self.cfg = dict(DEFAULTS)
        try:
            self.cfg.update(json.load(open(os.path.expanduser(settings))))
        except (OSError, ValueError):
            pass
        self.cache_path = os.path.expanduser(cache)
        try:
            self.cache = json.load(open(self.cache_path))
        except (OSError, ValueError):
            self.cache = {}
        self.history_path = os.path.expanduser(history)
        try:
            self.history = json.load(open(self.history_path))   # {username: [the song played last, the one before, ...]}
        except (OSError, ValueError):
            self.history = {}
        self.history_lock = threading.Lock()
        self.lock = threading.Lock()
        self.web_token, self.web_token_until = None, 0.0
        self.vol_lock = threading.Lock()
        self.moods = collections.deque(maxlen=5)           # the playlists that were started for a mood, not to repeat them
        self.speaker = None                                # who is talking to Jarvis right now, when the voice tells
        self.duck_now = threading.Event()                  # set when a conversation starts
        self.on_the_way = None                             # where a fade was going when a conversation cut it short
        self.ducked = None                                 # {"restore": level, "low": level} while a conversation runs

    def keep_fresh(self, every=MAX_AGE):
        """Save the active account's library now and then, so both accounts' libraries are known
        without anyone having to ask for music while their account happens to be the active one."""
        def loop():
            while True:
                try:
                    self.refresh()
                except Exception:
                    pass                                   # player off or unreachable: try again next round
                time.sleep(every)
        threading.Thread(target=loop, daemon=True).start()
        threading.Thread(target=self.write_down, daemon=True).start()
        threading.Thread(target=self.follow_accounts, daemon=True).start()

    # ---- the songs played lately

    def write_down(self, every=20):
        """Look now and then what is playing. A song that is skipped at once is mostly missed, which is right."""
        last = None
        while True:
            try:
                st = self.status() or {}
                track = st.get("track") or {}
                now = (st.get("username"), track.get("uri"))
                if all(now) and not st.get("paused") and not st.get("stopped") and now != last:
                    self.remember(now[0], track["uri"], track["name"], track.get("artist_names") or [])
                    last = now
            except Exception:
                pass                                       # the music matters more than the list
            time.sleep(every)

    def follow_accounts(self, every=1800, tops=86400):
        """What the connected people heard, on any device. Every half hour: Spotify only tells the last 50 songs."""
        looked, tops_at = {}, {}                           # (name, connected since) -> when
        while True:
            for name, person in spotify_login.connections().items():
                key, now = (name, person["since"]), time.time()
                if now - looked.get(key, 0) < every:
                    continue
                looked[key] = now
                try:
                    due = now - tops_at.get(key, 0) > tops
                    if self.fetch_account(name, person["user"], due) and due:
                        tops_at[key] = now
                except Exception as e:                     # Spotify away, or no internet: again in five minutes
                    looked[key] = now - every + 300
                    where = urllib.parse.urlsplit(getattr(e, "url", None) or "").path
                    print(f"Spotify history of {name}: {type(e).__name__} {getattr(e, 'code', '')} {where}", flush=True)
            time.sleep(min(every, 30))

    def fetch_account(self, name, user, tops=True):
        access = spotify_login.access(os.environ.get("SPOTIFY_CLIENT_ID", ""), os.environ.get("SPOTIFY_CLIENT_SECRET", ""), name)
        if not access:
            return False
        for s in spotify_login.recent(access):
            self.remember(user, s["uri"], s["name"], s["by"], s["at"], save=False)
        self.save_history(user)
        if tops:
            often = {}
            for s in spotify_login.most_played(access):    # number one counts as 20 plays, number 100 as none
                if 20 - s["rank"] // 5 > often.get(s["uri"], (0,))[0]:
                    often[s["uri"]] = 20 - s["rank"] // 5, s
            with self.history_lock:
                songs = {s["uri"]: s for s in self.history.get(user) or []}
                for uri, (_, s) in often.items():
                    songs.setdefault(uri, {"uri": uri, "name": s["name"], "by": s["by"], "plays": 0, "last": 0})
                self.history[user] = [dict(s, often=often.get(uri, (0,))[0]) for uri, s in songs.items()]
            self.save_history(user)
        return True

    def remember(self, user, uri, name, by, at=None, save=True):
        """at: when it was played, for songs from the account's own list. The same play is in there and was seen here, so
        one that is not clearly later than the last time we know of is not counted again."""
        if not uri.startswith("spotify:track:"):
            return
        with self.history_lock:
            songs = self.history.get(user) or []
            old = next((s for s in songs if s["uri"] == uri), {"plays": 0, "last": 0})
            if at and at < old["last"] + 900:
                return
            song = dict(old, uri=uri, name=name, by=list(by), plays=old["plays"] + 1, last=int(at or time.time()))
            self.history[user] = [song] + [s for s in songs if s["uri"] != uri]
        if save:
            self.save_history(user)

    def save_history(self, user):
        with self.history_lock:
            self.history[user] = sorted(self.history.get(user) or [], key=lambda s: -s["last"])[:REMEMBER]
            fd = os.open(self.history_path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self.history, f, ensure_ascii=False)
            os.replace(self.history_path + ".tmp", self.history_path)

    def played_before(self, user, query, limit=1, loved=False):
        """The songs in this account's list that are the one they said: closest name first, then the one played most,
        then the plain one before a remix. loved: only those on Spotify's list of what they play most. A play alone says
        little: a wrong version that Jarvis started is in the list too, and then won every time after that."""
        songs = self.history.get(user) or []
        hits = [(round(song_score(query, s), 1), s["plays"] + s.get("often", 0), " - " not in s["name"], s["last"], i) for i, s in enumerate(songs)
                if s.get("often") or not loved]
        return [{"kind": "track", "name": songs[i]["name"], "uri": songs[i]["uri"], "by": ", ".join(songs[i]["by"])}
                for score, _, _, _, i in sorted(hits, reverse=True)[:limit] if score >= 0.9]

    # ---- player API

    def api(self, method, path, body=None, timeout=20):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.cfg["speaker"] + path, data=data, method=method,
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                raw = r.read()
                return r.status, (json.loads(raw) if raw else None)
        except urllib.error.HTTPError as e:
            return e.code, None
        except OSError:                                    # player not running or not reachable
            return None, None

    def status(self):
        code, body = self.api("GET", "/status")
        return body if code == 200 else None

    def pages(self, path):
        items, offset = [], 0
        while True:
            code, page = self.api("GET", f"{path}?offset={offset}&limit=500", timeout=60)
            if code != 200:
                return items
            items += page["items"]
            offset += len(page["items"])
            if not page["items"] or offset >= page["total"]:
                return items

    # ---- libraries, one saved copy per account

    def refresh(self, force=False):
        """Save the active account's library. Returns its username, or None without a session."""
        with self.lock:
            return self._refresh(force)

    def _refresh(self, force):
        st = self.status()
        if not st or not st.get("username"):
            return None
        user = st["username"]
        entry = self.cache.get(user)
        if force or not entry or "items" not in entry or time.time() - entry["fetched"] > MAX_AGE:
            items = [{"kind": "playlist", "name": p["name"], "uri": p["uri"], "by": p["owner_username"], "tracks": p["length"]}
                     for p in self.pages("/library/playlists")]
            if items:                                      # albums and artists only once the main listing worked
                items += [{"kind": "album", "name": a["name"], "uri": a["uri"], "by": ", ".join(a["artist_names"])}
                          for a in self.pages("/library/albums")]
                items += [{"kind": "artist", "name": a["name"], "uri": a["uri"], "by": ""}
                          for a in self.pages("/library/artists")]
                self.cache[user] = {"fetched": time.time(), "items": items}
        if user in self.cache:
            self.cache[user]["seen"] = time.time()
            with open(self.cache_path, "w") as f:
                json.dump(self.cache, f)
        return user

    def username_for(self, account, active):
        """Which saved library to search. Returns (username, label) or (None, what went wrong)."""
        named = self.cfg["accounts"]
        key = norm(account or "").replace(" ", "")
        if not key and self.speaker in named and self.library(named[self.speaker]):
            return named[self.speaker], self.speaker       # nobody named: the library of the person speaking
        if key in ("", "default", "standard", "normal"):
            if self.cfg.get("default"):
                return self.cfg["default"], "default"
            unnamed = [u for u in self.cache if u not in named.values()]
            if unnamed:
                return max(unnamed, key=lambda u: self.cache[u].get("seen", 0)), "default"
            if active:
                return active, "active"                    # only named accounts seen so far: use the active one
            if self.cache:                                 # no session either: the library seen last
                return max(self.cache, key=lambda u: self.cache[u].get("seen", 0)), "last used"
            return None, "the speaker has no Spotify session and no library is saved yet"
        for name, user in named.items():
            n = norm(name).replace(" ", "")
            if key in (n, n + "s") or key.startswith(n):   # "anna", "annas", "anna's"
                return user, name
        return None, f"no account called '{account}'; known: default, {', '.join(named)}"

    def library(self, user):
        entry = self.cache.get(user) or {}
        if "items" in entry:
            return entry["items"]
        return [{"kind": "playlist", "name": p["name"], "uri": p["uri"], "by": p["owner"], "tracks": p["tracks"]}
                for p in entry.get("playlists", [])] or None       # a copy saved by the first version

    def search(self, query, account=None, kind=None, limit=5):
        """Fuzzy search in one saved library. Returns (username, label, hits); hits is None when nothing is saved."""
        active = self.refresh()
        user, label = self.username_for(account, active)
        if user is None:
            return None, label, []
        return user, label, self.search_in(user, query, kind, limit)

    def search_in(self, user, query, kind=None, limit=5):
        """Fuzzy search in one saved library. None when that library is not saved."""
        items = self.library(user)
        if items is None:
            return None
        best = {}
        for p in items:
            if kind and p["kind"] != kind:
                continue
            s = match_score(query, p["name"])
            if p["kind"] == "album" and p["by"]:           # "Abbey Road med Beatles"
                s = max(s, 0.97 * match_score(query, p["name"] + " " + p["by"]))
            s += 0.03 if p["by"] == user else 0.0          # the user's own playlists win ties
            if p["uri"] not in best or s > best[p["uri"]][0]:
                best[p["uri"]] = (s, p)
        ranked = sorted(best.values(), key=lambda x: (norm(x[1]["name"]) != norm(query), -x[0]))[:limit]   # the exact name first
        return [dict(p, score=round(min(s, 1.0), 2)) for s, p in ranked if s >= 0.6]

    @staticmethod
    def clear(query, hits):
        """The top hit, when it is good enough to act on without asking. The exact name always is, however many
        others look like it."""
        if not hits:
            return None
        top = hits[0]
        if norm(top["name"]) == norm(query):
            return top
        ok = top["score"] >= 0.75 and (len(hits) == 1 or top["score"] - hits[1]["score"] >= 0.08
                                       or norm(hits[1]["name"]) == norm(top["name"]))
        return top if ok else None

    def others(self, user):
        """The other saved libraries, as (username, what to call it): the household's other accounts."""
        names = {u: n for n, u in self.cfg["accounts"].items()}
        return [(u, names.get(u, "default")) for u in self.cache if u != user and self.library(u)]

    def own_playlists(self, user, limit=300):
        """Playlist names for the model to choose from by meaning: the user's own first, then the ones they
        follow from other people. Spotify's own radios and mixes are left out, there are hundreds."""
        lists = [p for p in self.library(user) or [] if p["kind"] == "playlist" and p["by"] != "spotify"]
        names = [p["name"] for p in lists if p["by"] == user] + [p["name"] for p in lists if p["by"] != user]
        return list(dict.fromkeys(names))[:limit]

    def vocabulary(self, limit=80):
        """Names worth listening for, for the speech recognition: artists, the person's own playlists, then albums,
        from the library of whoever is speaking (else the active account's)."""
        user = self.cfg["accounts"].get(self.speaker or "") or (max(self.cache, key=lambda u: self.cache[u].get("seen", 0)) if self.cache else None)
        items = self.library(user) or [] if user else []
        names = ([p["name"] for p in items if p["kind"] == "artist"]
                 + [p["name"] for p in items if p["kind"] == "playlist" and p["by"] == user]
                 + [p["name"] for p in items if p["kind"] == "album"])
        return [n for n in dict.fromkeys(names) if norm(n) and len(n) <= 60][:limit]

    # ---- all of Spotify, through the official Web API with the user's own developer app

    def catalog(self, query, kinds=None, limit=5, offset=0):
        """Search all of Spotify. Returns hits per kind, or None when no developer app is set up."""
        cid, secret = os.environ.get("SPOTIFY_CLIENT_ID"), os.environ.get("SPOTIFY_CLIENT_SECRET")
        if not cid or not secret:
            return None
        if time.time() > self.web_token_until:
            req = urllib.request.Request(self.cfg["spotify_accounts"] + "/api/token", data=b"grant_type=client_credentials",
                                         headers={"Authorization": "Basic " + base64.b64encode(f"{cid}:{secret}".encode()).decode(),
                                                  "Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=10) as r:
                t = json.load(r)
            self.web_token, self.web_token_until = t["access_token"], time.time() + t.get("expires_in", 3600) - 60
        kinds = kinds or KINDS
        url = self.cfg["spotify_api"] + "/v1/search?" + urllib.parse.urlencode(
            {"q": query, "type": ",".join(kinds), "market": self.cfg["market"], "limit": limit, "offset": offset})
        with urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": "Bearer " + self.web_token}), timeout=10) as r:
            data = json.load(r)
        hits = []
        for kind in kinds:
            for it in (data.get(kind + "s") or {}).get("items") or []:
                if not it:                                 # the API leaves holes for items it will not show
                    continue
                by = ", ".join(a["name"] for a in it.get("artists") or []) or ((it.get("owner") or {}).get("display_name") or "")
                hits.append({"kind": kind, "name": it["name"], "uri": it["uri"], "by": by,
                             "artists": [a["name"] for a in it.get("artists") or []], "popularity": it.get("popularity"),
                             "tracks": (it.get("tracks") or {}).get("total") if kind == "playlist" else None,
                             "about": it.get("description") or ""})
        return hits

    def followers(self, item):
        try:
            url = f"{self.cfg['spotify_api']}/v1/playlists/{item['uri'].split(':')[-1]}?fields=followers.total"
            with urllib.request.urlopen(urllib.request.Request(url, headers={"Authorization": "Bearer " + self.web_token}), timeout=5) as r:
                return json.load(r)["followers"]["total"]
        except Exception:                                  # not worth stopping for
            return 0

    def play_mood(self, query, shuffle=None):
        """A public playlist that fits: its words count most, then how many people follow it and how high Spotify put it."""
        found = self.catalog(query, ["playlist"], limit=10)
        if found is None:
            return None
        found += self.catalog(query, ["playlist"], limit=10, offset=10)    # half of them are holes: Spotify hides its own lists
        xmas = bool(CHRISTMAS.search(query))
        fits = [p for p in found if (p["tracks"] or 0) >= 25 and (xmas or not CHRISTMAS.search(p["name"] + " " + p["about"]))]
        fits = [p for p in fits if p["uri"] not in self.moods] or fits
        if not fits:
            return {"played": False, "reason": "no public playlist fits: call play_music again with kind mood and other English words"}
        words = [w for w in norm(query).split() if w not in PLAIN]

        def fit(p):                                        # a word in the description says less than one in the name
            has = lambda w, text: any(w == x or len(w) > 3 and word_score(w, x) >= 0.8 for x in norm(text).split())
            return sum(1 if has(w, p["name"]) else 0.4 if has(w, p["about"]) else 0 for w in words) / max(1, len(words))
        if words and max(map(fit, fits)) < 0.5:
            return {"played": False, "reason": "no public playlist is called anything like that: call play_music once more with kind "
                                               "mood and more common English words, like 'feel good hits'"}
        best = sorted(((fit(p) - 0.03 * n, p) for n, p in enumerate(fits)), key=lambda x: -x[0])[:6]
        with ThreadPoolExecutor(6) as pool:
            fans = list(pool.map(lambda x: self.followers(x[1]), best))
        pick = max(zip(best, fans), key=lambda x: x[0][0] + math.log10(x[1] + 1) / 12)[0][1]
        out = self.start(pick, "public playlists on Spotify", True if shuffle is None else shuffle)
        if out.get("played"):
            self.moods.append(pick["uri"])
        return out

    @staticmethod
    def brief(p):
        return {k: p[k] for k in ("kind", "name", "by", "tracks") if p.get(k)}

    # ---- the tools

    def find_music(self, query, kind=None, account=None):
        kind = kind if kind in KINDS else None
        user, label, hits = self.search(query, account, kind, limit=8)
        if user is None:
            return {"error": label}
        if hits is None:
            return {"error": f"The {label} account's library is not saved yet. It has to be the active account "
                             f"on the speaker once: pick this speaker in that account's Spotify app."}
        out = {"account": label, "library": [self.brief(p) for p in hits]}
        if known := self.played_before(user, query, 3) if kind in (None, "track") else []:
            out["played_lately"] = [self.brief(p) for p in known]
        if not hits or hits[0]["score"] < 0.75:
            out["own_playlists"] = self.own_playlists(user)
            if not norm(account or ""):                    # no account asked for: show the household's other library too
                for other, name in self.others(user):
                    out.setdefault("other_libraries", {})[name] = {
                        "matches": [self.brief(p) for p in self.search_in(other, query, kind, limit=8) or []],
                        "playlists": self.own_playlists(other, limit=150)}
            out["hint"] = "no close match by name: choose from own_playlists by meaning, or search again with other words for the same thing, also in English"
        try:
            found = self.catalog(query, [kind] if kind else None) if norm(query) else []
        except Exception as e:
            found, out["spotify_search_error"] = [], f"{type(e).__name__}: {e}"
        if found is None:
            out["all_of_spotify"] = "not set up: only the library can be searched"
        elif found:
            out["all_of_spotify"] = [self.brief(p) for p in found]
        return out

    def start(self, item, label, shuffle):
        if not self.status():
            return {"played": False, "reason": "the speaker has no Spotify session; someone has to pick this speaker "
                                               "in a Spotify app once", "found": self.brief(item)}
        if shuffle is not None:
            self.api("POST", "/player/shuffle_context", {"shuffle_context": bool(shuffle)})
        code, _ = self.api("POST", "/player/play", {"uri": item["uri"]})
        if code != 200:
            return {"played": False, "reason": f"the speaker refused to start it (HTTP {code})", "found": self.brief(item)}
        return {"played": True, "playing": self.brief(item), "from": label}

    def play_music(self, query, kind=None, account=None, shuffle=None):
        if kind == "liked" or norm(query) in ("liked songs", "liked", "mine favoritter", "favoritter", "yndlingssange",
                                              "sange jeg kan lide", "de sange jeg kan lide"):
            st = self.status()
            if not st:
                return {"played": False, "reason": "the speaker has no Spotify session"}
            liked = {"kind": "playlist", "name": "Liked Songs", "by": "", "uri": f"spotify:user:{st['username']}:collection"}
            return self.start(liked, "liked songs of the active account", shuffle)
        if kind == "mood":
            try:
                if out := self.play_mood(query, shuffle):
                    return out
            except Exception as e:                         # Spotify's search is away: their own library may still do
                print(f"mood search: {type(e).__name__}: {e}", flush=True)
        kind = kind if kind in KINDS else None
        user, label, hits = self.search(query, account, kind)
        if user is None:
            return {"error": label}
        hits = hits or []
        if kind == "track" or kind is None and not (hits and norm(hits[0]["name"]) == norm(query)):
            for who in [user] + ([] if norm(account or "") else [u for u, _ in self.others(user)]):
                if known := self.played_before(who, query, loved=True):
                    return self.start(known[0], "songs played lately", shuffle)
        if self.clear(query, hits):
            return self.start(hits[0], f"the {label} library", shuffle)
        elsewhere = {}
        if not norm(account or ""):                        # no account asked for: the household's other library is next
            for other, name in self.others(user):
                found = self.search_in(other, query, kind) or []
                if self.clear(query, found):
                    return self.start(found[0], f"the {name} library (nothing matched in the {label} one)", shuffle)
                elsewhere[name] = {"candidates": [self.brief(p) for p in found], "playlists": self.own_playlists(other, limit=150)}
        try:
            found = self.catalog(query, [kind] if kind else None, limit=10)
        except Exception as e:
            return {"played": False, "reason": f"Spotify search failed: {type(e).__name__}: {e}",
                    "candidates": [self.brief(p) for p in hits]}
        songs = best_first(query, [p for p in found or [] if p["kind"] == "track"])
        found = found and songs + [p for p in found if p["kind"] != "track"]
        wrong = [p for p in songs if not is_song(query, {"name": p["name"], "by": p["artists"]})]
        found = found and [p for p in found if p not in wrong]
        if found:
            # Spotify ranks each kind well; across kinds take the name closest to what was said
            order = {"artist": 0, "track": 1, "album": 2, "playlist": 3}
            first = {}
            for p in found:
                first.setdefault(p["kind"], p)
            close = lambda p: max(match_score(query, p["name"]), song_score(query, {"name": p["name"], "by": p["artists"]}) if p["kind"] == "track" else 0)
            pick = max(first.values(), key=lambda p: (round(close(p), 1), -order[p["kind"]]))
            if not wrong or pick["kind"] in ("track", "playlist") or match_score(query, pick["name"] + " " + pick["by"]) >= 0.7:
                out = self.start(pick, "Spotify search", shuffle)
                if pick["kind"] == "track" and (more := {f"{p['name']} by {p['by']}": 1 for p in songs if p not in wrong and p["uri"] != pick["uri"]}):
                    out["other_versions"] = list(more)[:4]
                return out
        if wrong:
            return {"played": False, "candidates": [self.brief(p) for p in ([pick] if found else []) + wrong[:5]],
                    "reason": "Spotify found nothing by that name; the candidates are only what came closest. If you may have misheard "
                              "or misspelled it, call play_music once more with another spelling. Otherwise ask the user."}
        out = {"played": False, "candidates": [self.brief(p) for p in hits], "own_playlists": self.own_playlists(user),
               "reason": "no clear match by name. If they described a mood, call play_music with kind mood and English words. Else pick what fits the request from candidates or own_playlists (think of "
                         "other words for the same thing, also in English) and call play_music again with that exact "
                         "name, or ask the user."}
        if elsewhere:
            out["other_libraries"] = elsewhere
            out["reason"] += " other_libraries holds the household's other Spotify library: those playlists can be played too."
        if found is None:
            out["note"] = "all-of-Spotify search is not set up, so only the user's library can be played"
        return out

    STEP = 10                                              # the smallest change that is worth asking for: 6 dB here

    def fade(self, start, end, seconds, interruptible=False):
        """Move the volume in small steps. The receiver needs about 0.07 s for each. True when it got all the way."""
        steps = max(1, min(abs(end - start), round(seconds / 0.07)))
        for k in range(1, steps + 1):
            if interruptible and self.duck_now.is_set():
                return False
            self.api("POST", "/player/volume", {"volume": round(start + (end - start) * k / steps)})
            if k < steps:
                time.sleep(seconds / steps)
        return True

    def duck(self, points):
        """Fade playing music down for the length of a conversation. Does nothing when nothing plays."""
        self.duck_now.set()                                # a fade back up that is still running stops here
        with self.vol_lock:
            self.duck_now.clear()
            on_the_way, self.on_the_way = self.on_the_way, None
            st = self.status()
            if self.ducked or not st or st.get("paused") or st.get("stopped"):
                if on_the_way:                             # paused while it was fading up: nothing to hear, so go there at once
                    self.api("POST", "/player/volume", {"volume": on_the_way})
                return None
            code, vol = self.api("GET", "/player/volume")
            if code != 200:
                return None
            now, top = on_the_way or vol["value"], vol["max"]
            low = max(min(now, round(0.05 * top)), now - round(points * top / 100))
            if low >= now:
                return None
            self.fade(vol["value"], low, 0.6)              # quick: the user is already talking
            self.ducked = {"restore": now, "low": low}
            return self.ducked

    def unduck(self):
        """Fade the music back up to where it was, or to what the user asked for meanwhile."""
        with self.vol_lock:
            d, self.ducked = self.ducked, None
            if not d:
                return None
            code, vol = self.api("GET", "/player/volume")
            if code != 200 or abs(vol["value"] - d["low"]) > 2:    # someone moved the volume by hand meanwhile: leave it
                return None
            if not self.fade(vol["value"], d["restore"], 2.0, interruptible=True):
                self.on_the_way = d["restore"]             # the next conversation started: that one brings it back
                return d["restore"]
        self.stay_at(d["restore"], d["low"])
        return d["restore"]

    def music_control(self, action):
        path = {"pause": "/player/pause", "resume": "/player/resume", "next": "/player/next", "previous": "/player/prev"}.get(action)
        if not path:
            return {"error": f"unknown action '{action}'"}
        code, _ = self.api("POST", path, {} if action == "next" else None)
        return {"ok": code == 200, "action": action}

    def stay_at(self, target, low):
        """A receiver that was just switched on reports its old volume, the turned-down one, and the bridge follows it.
        So look a few times if it fell back, and put it right. Stops when a conversation or a new volume comes."""
        for _ in range(4):
            if abs(target - low) <= 2 or self.duck_now.wait(1.5):
                return
            with self.vol_lock:
                if self.duck_now.is_set() or self.ducked:
                    return
                code, vol = self.api("GET", "/player/volume")
                if code == 200 and abs(vol["value"] - low) <= 2:
                    self.api("POST", "/player/volume", {"volume": target})

    def set_volume(self, level=None, change=None):
        """Heard at once, also when the music is turned down for the conversation: it goes straight to the new level."""
        if level is None and change is None:
            return {"error": "give level or change"}
        self.duck_now.set()                                # a fade that is still running stops here
        with self.vol_lock:
            self.duck_now.clear()
            code, vol = self.api("GET", "/player/volume")
            if code != 200:
                return {"error": "the speaker did not answer"}
            now, top = vol["value"], vol["max"]
            d, self.ducked = self.ducked, None
            on_the_way, self.on_the_way = self.on_the_way, None
            if d and abs(now - d["low"]) > 2:              # moved by hand meanwhile
                d = None
            if level is not None:
                want = round(int(level) * top / 100)
            else:
                step = int(change)
                step = max(step, self.STEP) if step > 0 else min(step, -self.STEP) if step < 0 else 0
                want = (d["restore"] if d else on_the_way or now) + round(step * top / 100)
            want = max(0, min(top, want))
            if not self.fade(now, want, 0.4, interruptible=True):
                self.on_the_way = want
        if d:
            threading.Thread(target=self.stay_at, args=(want, d["low"]), daemon=True).start()
        return {"ok": True, "volume": round(100 * want / top)}

    def now_playing(self):
        st = self.status()
        if not st:
            return {"playing": False, "reason": "no Spotify session on the speaker"}
        track = st.get("track") or {}
        return {"playing": not st.get("paused") and not st.get("stopped"), "track": track.get("name"),
                "artists": track.get("artist_names"), "album": track.get("album_name"),
                "volume": round(100 * st["volume"] / st["volume_steps"]) if st.get("volume_steps") else None,
                "shuffle": st.get("shuffle_context")}

    def call(self, name, args):
        """Run one tool by name. Never raises: the model gets the error as text."""
        tools = {"play_music": self.play_music, "find_music": self.find_music,
                 "music_control": self.music_control, "set_volume": self.set_volume, "now_playing": self.now_playing}
        try:
            return tools[name](**args)
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import sys
    sp = Spotify()
    print(json.dumps(sp.call(sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}), ensure_ascii=False, indent=1))
