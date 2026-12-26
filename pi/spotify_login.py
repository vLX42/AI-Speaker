"""Spotify's official login, one per person: lets Jarvis see what they listened to lately, also on their phone.

Connect on the settings page, /spotify. It asks for two things only: the last played songs and the most played ones. It
cannot play, change or see anything else. Spotify's page sends the browser on to 127.0.0.1, which is the only plain http
address it allows, so nothing loads there and the address is copied back into the settings page by hand.

Kept in ~/jarvis/spotify_token.json, readable by this user only. Spotify ends a login after 180 days; then connect again.
Only the assistant renews the tokens (spotify.py), because a renewed one can make the one before it useless.
"""
import base64
import contextlib
import fcntl
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

HOME = os.path.expanduser(os.environ.get("JARVIS_HOME", "~/jarvis"))
TOKENS = os.path.join(HOME, "spotify_token.json")
REDIRECT = "http://127.0.0.1:8080/spotify"                 # has to be written exactly like this in Spotify's dashboard
SCOPES = "user-read-recently-played user-top-read"
ACCOUNTS, API = "https://accounts.spotify.com", "https://api.spotify.com/v1"


def connections():
    """name -> {"user": Spotify id, "refresh": token, "since": time, "problem": None, "expired" or "refused"}"""
    try:
        return json.load(open(TOKENS))
    except (OSError, ValueError):
        return {}


@contextlib.contextmanager
def changing():
    """The connections, to change. Saved at the end; the settings page and the assistant take turns."""
    with open(TOKENS + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = connections()
        before = json.dumps(data)
        yield data
        if json.dumps(data) != before:
            fd, tmp = tempfile.mkstemp(dir=os.path.dirname(TOKENS))        # mkstemp makes it 0600
            with os.fdopen(fd, "w") as f:
                json.dump(data, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, TOKENS)


def login_url(client_id, state):
    return ACCOUNTS + "/authorize?" + urllib.parse.urlencode({
        "client_id": client_id, "response_type": "code", "redirect_uri": REDIRECT, "scope": SCOPES, "state": state,
        "show_dialog": "true"})                            # shows who is logged in, so the other person can change it


def token(client_id, secret, **what):
    pair = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    req = urllib.request.Request(ACCOUNTS + "/api/token", data=urllib.parse.urlencode(what).encode(), headers={
        "Authorization": "Basic " + pair, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def get(path, access):
    with urllib.request.urlopen(urllib.request.Request(API + path, headers={"Authorization": "Bearer " + access}), timeout=10) as r:
        return json.load(r)


def connect(client_id, secret, name, code, wanted_user=None):
    """Swap the code from the address for a login and keep it. Returns (Spotify id, last songs); raises Refused."""
    try:
        t = token(client_id, secret, grant_type="authorization_code", code=code, redirect_uri=REDIRECT)
    except urllib.error.HTTPError as e:
        raise Refused("code") from e
    try:
        user = get("/me", t["access_token"])["id"]
        if wanted_user and user != wanted_user:
            raise Refused("other", user)
        songs = recent(t["access_token"])
    except urllib.error.HTTPError as e:
        raise Refused("not added" if e.code == 403 else "error", f"{e.code} {e.read(300).decode('utf-8', 'replace')}") from e
    with changing() as data:
        data[name] = {"user": user, "refresh": t["refresh_token"], "since": int(time.time()), "problem": None}
    return user, songs


class Refused(Exception):
    """args: code, other (and who it was), not added or error (and what Spotify said)"""


def access(client_id, secret, name):
    """A fresh access token for this person, or None when they have to connect again."""
    with changing() as data:
        if name not in data:
            return None
        try:
            t = token(client_id, secret, grant_type="refresh_token", refresh_token=data[name]["refresh"])
        except urllib.error.HTTPError as e:
            if e.code == 400 and b"invalid_grant" in e.read():
                data[name]["problem"] = "expired"
                return None
            raise
        data[name].update(refresh=t.get("refresh_token") or data[name]["refresh"], problem=None)
        return t["access_token"]


def song(track):
    return {"uri": track["uri"], "name": track["name"], "by": [a["name"] for a in track.get("artists") or []]}


def recent(access_token):
    """The last 50 songs, oldest first, each with "at": when it was played. Spotify does not go further back."""
    import datetime
    when = lambda text: int(datetime.datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())
    items = get("/me/player/recently-played?limit=50", access_token)["items"]
    return sorted((dict(song(i["track"]), at=when(i["played_at"])) for i in items if i.get("track")), key=lambda s: s["at"])


def most_played(access_token):
    """The songs they play most, best first per period: the last four weeks, half a year, a year. Spotify cannot make some
    pages (502, every time, for one account): those are left out."""
    out, ill = [], None
    for period in ("short_term", "medium_term", "long_term"):
        for offset in (0, 50):
            try:
                items = get(f"/me/top/tracks?time_range={period}&limit=50&offset={offset}", access_token)["items"]
            except urllib.error.HTTPError as e:
                if e.code < 500:
                    raise
                ill = e
                break
            out += [dict(song(t), rank=offset + i) for i, t in enumerate(items)]
            if len(items) < 50:
                break
    if ill and not out:
        raise ill
    return out
