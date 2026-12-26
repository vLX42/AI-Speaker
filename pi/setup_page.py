"""The settings page: fill in Jarvis's keys from a browser, http://<the Pi>:8080.

It writes ~/jarvis/.env and restarts Jarvis when no conversation is running. Saved keys are never sent back to the
browser, only whether they are there and whether the service accepts them. The first visit chooses a password; forgot
it? Delete ~/jarvis/setup_password.json and choose a new one. It is plain http, so keep it on the home network.

/record is for everybody in the house and asks for no password: it records people saying "Jarvis" (takes.py), for training
the wake word. It can start and stop a recording on the Pi, but not play, fetch or delete one.

/spotify connects the Spotify account of each person (spotify_login.py), so Jarvis knows what they usually listen to.
nemlig.com and TickTick are logged in to on the front page. The nemlig password is used for that one login and not saved.
"""
import base64
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import secrets
import socket
import subprocess
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import nemlig
import spotify_login
import takes
import ticktick_login
from ticktick import LoginNeeded, TickTick

HOME = os.path.expanduser(os.environ.get("JARVIS_HOME", "~/jarvis"))
ENV, PASSWORD, LOG = (os.path.join(HOME, n) for n in (".env", "setup_password.json", "assistant.log"))
PORT = int(os.environ.get("SETUP_PORT", 8080))
PAGE = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "setup_page.html"), encoding="utf-8").read()

# id, title, what it is for, where to get it, fields (name, label, secret, hint)
GROUPS = [
    ("gemini", "Voice", "Understands you and talks back. Jarvis can't answer without it.",
     ("https://aistudio.google.com/apikey", "Get a key in Google AI Studio"),
     [("GEMINI_API_KEY", "Gemini API key", True, "")]),
    ("spotify", "Spotify search", "Finds any song or artist. Without it Jarvis only knows your own library.",
     ("https://developer.spotify.com/dashboard", "Create an app in Spotify's developer dashboard"),
     [("SPOTIFY_CLIENT_ID", "Client ID", True, ""), ("SPOTIFY_CLIENT_SECRET", "Client secret", True, "")]),
    ("jellyfin", "Films and series", "Tells you what is new on your Jellyfin server.",
     (None, "Make a key in Jellyfin under Dashboard, API Keys"),
     [("JELLYFIN_URL", "Server address", False, "http://192.168.1.10:8096"), ("JELLYFIN_API_KEY", "API key", True, ""),
      ("JELLYFIN_USER", "User name, if there are several", False, "")]),
]
KNOWN = {f[0]: f for g in GROUPS for f in g[4]}
LINE = re.compile(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)")


# ---- the file

def read_env():
    try:
        lines = open(ENV, encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        return {}
    return {m[1]: m[2].strip().strip("'\"") for m in map(LINE.match, lines) if m}


def private_write(path, text):
    """Replace a file in one go, readable by this user only."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path))      # mkstemp makes it 0600
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def write_env(changes):
    """changes: name -> new value, or None to remove it. Comments and other lines stay as they are."""
    try:
        lines = open(ENV, encoding="utf-8").read().splitlines()
    except FileNotFoundError:
        lines = []
    left, out = dict(changes), []
    for line in lines:
        m = LINE.match(line)
        if m and m[1] in changes:
            value = left.pop(m[1], None)
            if value is not None:
                out.append(f"{m[1]}={value}")
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in left.items() if v is not None]
    private_write(ENV, "\n".join(out) + "\n")


def problem(name, value):
    if len(value) > 500 or not value.isprintable() or value[0] in "'\"" or value[-1] in "'\"":
        return "has characters that don't belong there. Copy it again, without quotes"
    if name in KNOWN and KNOWN[name][2] and " " in value:
        return "has a space in it. Copy it again"
    if name.endswith("_URL") and not re.fullmatch(r"https?://[^\s/]+(/\S*)?", value):
        return "should start with http://, like http://192.168.1.10:8096"
    return None


# ---- does the service accept it

def fetch(url, headers, data=None):
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers, data=data), timeout=8) as r:
        return json.load(r)


def check(group, env):
    """(state, text): off, ok, bad (the service said no) or unknown (no answer)."""
    fields = next(g[4] for g in GROUPS if g[0] == group)
    need = [f for f in fields if f[0] != "JELLYFIN_USER"]
    missing = [f[1] for f in need if not env.get(f[0])]
    if len(missing) == len(need):
        return "off", "Not set up"
    if missing:
        return "bad", f"{missing[0]} is missing"
    try:
        if group == "gemini":
            fetch("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1", {"x-goog-api-key": env["GEMINI_API_KEY"]})
        elif group == "spotify":
            pair = base64.b64encode(f"{env['SPOTIFY_CLIENT_ID']}:{env['SPOTIFY_CLIENT_SECRET']}".encode()).decode()
            token = fetch("https://accounts.spotify.com/api/token", {"Authorization": "Basic " + pair},
                          b"grant_type=client_credentials")["access_token"]
            song = fetch("https://api.spotify.com/v1/search?type=track&limit=1&q=Thunderstruck", {"Authorization": "Bearer " + token})
            return "ok", f"Works. Found {song['tracks']['items'][0]['name']}"
        else:
            server = fetch(env["JELLYFIN_URL"].rstrip("/") + "/System/Info",
                           {"Authorization": f'MediaBrowser Token="{env["JELLYFIN_API_KEY"]}"'})
            return "ok", f"Works. Connected to {server.get('ServerName') or 'Jellyfin'}"
        return "ok", "Works"
    except urllib.error.HTTPError as e:
        if e.code in (400, 401, 403):
            return "bad", "Not accepted. Copy the key again" if group != "spotify" else "Not accepted. Copy both again"
        return "unknown", f"Could not check it (error {e.code})"
    except Exception:
        return "unknown", "No answer. Check the address" if group == "jellyfin" else "No answer. Is the Pi online?"


# ---- Jarvis himself

class Jarvis:
    def __init__(self):
        self.waiting = False
        self.lock = threading.Lock()

    def talking(self):
        try:
            with open(LOG, "rb") as f:
                f.seek(max(0, os.path.getsize(LOG) - 200_000))
                marks = re.findall(rb"session open|session closed|listening for", f.read())
            return bool(marks) and marks[-1] == b"session open"
        except OSError:
            return False

    def restart(self):
        with self.lock:
            if self.waiting:
                return
            self.waiting = True
        threading.Thread(target=self._restart, daemon=True).start()

    def _restart(self):
        try:
            end = time.monotonic() + 600                       # a session never lasts longer than this
            while self.talking() and time.monotonic() < end:
                time.sleep(1)
            subprocess.run(["systemctl", "--user", "restart", "jarvis"], timeout=60)
        finally:
            self.waiting = False

    def state(self):
        if self.waiting:
            return "Restarting when he is done talking" if self.talking() else "Restarting"
        r = subprocess.run(["systemctl", "--user", "is-active", "jarvis"], capture_output=True, text=True)
        return "Listening" if r.stdout.strip() == "active" else "Not running"


# ---- recording for the wake word

def people():
    try:
        saved = json.load(open(os.path.join(HOME, "voices.json"), encoding="utf-8"))
        names = [saved[k] for k in ("low", "high") if isinstance(saved.get(k), str) and saved[k]]
    except (OSError, ValueError):
        names = []
    return names or ["Me", "Someone else"]


def record_page():
    e = html.escape
    names = "".join(f'<button type="button" class="who" data-who="{e(n)}">{e(n[:1].upper() + n[1:])}</button>' for n in people())
    return ('<div id="ready"><h2>Teach him your voice</h2><p>Press your name. Walk around the living room and say "Jarvis" or "Hej Jarvis", '
            'with a few seconds between. Press Stop when you are done. Two or three minutes is plenty.</p>'
            f'<div class="names">{names}</div><h2>Teach him what to ignore</h2><p>The TV, music or talk, without his name in it.</p>'
            '<div class="names"><button type="button" class="who" data-who="other">TV and talk</button></div>'
            '<p id="told" aria-live="polite"></p></div>'
            '<div id="running" hidden><p id="whose"></p><p id="clock"></p><button type="button" id="stop">Stop</button>'
            '<p>His own microphones are recording. You can put the phone away.</p></div>')


def take_state():
    try:
        now = json.load(open(takes.STATE))
    except (OSError, ValueError):
        return {"state": "ready"}
    age = time.time() - now["at"]
    if now["state"] == "recording" and age > 3:                # the assistant was restarted in the middle of it
        now["state"] = "failed"
    return {**now, "age": age}


# ---- Spotify accounts

waiting = {}                                                   # state -> (who, when): logins that were started here


def spotify_accounts():
    """name -> Spotify id, for everybody in the house. The id is None when it is not known yet."""
    try:
        return json.load(open(os.path.join(HOME, "spotify.json"), encoding="utf-8")).get("accounts") or dict.fromkeys(people())
    except (OSError, ValueError):
        return dict.fromkeys(people())


def shown(name):
    return name[:1].upper() + name[1:]


def spotify_page(message="", error=False):
    e, env, connected = html.escape, read_env(), spotify_login.connections()
    note = f'<p class="note{" error" if error else ""}" role="{"alert" if error else "status"}">{e(message)}</p>' if message else ""
    back = '<p class="other"><a href="/">Back to settings</a></p>'
    if not env.get("SPOTIFY_CLIENT_ID") or not env.get("SPOTIFY_CLIENT_SECRET"):
        return '<h2>Connect Spotify</h2><p class="note">Fill in Spotify\'s Client ID and Client secret in the settings first.</p>' + back
    rows = []
    for name in spotify_accounts():
        now = connected.get(name)
        state, text = (("", "Not connected") if not now else ("bad", "Connect again") if now.get("problem")
                       else ("ok", "Connected"))
        off = (f'<form method="post" action="/spotify"><input type="hidden" name="off" value="{e(name)}">'
               f'<button class="test">Disconnect</button></form>' if now else "")
        rows.append(f'<div class="person"><a class="who" href="/spotify/login?who={urllib.parse.quote(name)}" target="_blank" '
                    f'rel="noopener">{e(shown(name))}</a><p class="state" data-state="{state}">{text}</p>{off}</div>')
    top = (f'{note}<section><h2>Connect Spotify</h2><p>Then Jarvis knows the songs you play, also on your phone, and picks the version '
           'you like. He sees your last and your most played songs, nothing else.</p></section>')
    once = ('<section><h2>Only the first time</h2><p>In <a href="https://developer.spotify.com/dashboard" target="_blank" '
            'rel="noreferrer noopener">Spotify\'s dashboard</a>, open your app and its settings. Add this under Redirect URIs, exactly '
            f'like this:</p><p class="copy">{spotify_login.REDIRECT}</p><p>Then add everybody else in the house under User Management, '
            'with their name and the email of their Spotify account.</p></section>')
    steps = (f'<section><h2>1. Press your name and log in</h2><p>If Spotify shows the other person, choose "Not you?" there.</p>'
             f'{"".join(rows)}</section>'
             '<section><h2>2. Copy the address back</h2><p>After you agree, you get a page that does not load. That is how it should be. '
             'Copy its whole address, it starts with 127.0.0.1, and paste it here.</p>'
             '<form method="post" action="/spotify"><div class="field"><label for="address">The address</label>'
             '<input id="address" name="address" type="text" required autocomplete="off" autocapitalize="off" spellcheck="false"></div>'
             '<button class="after">Connect</button></form></section>')
    return top + (steps + once if connected else once + steps) + back


def spotify_connect(address):
    """The address from the page that did not load. Returns (message, is it an error)."""
    query = urllib.parse.parse_qs(urllib.parse.urlsplit(address.strip()).query)
    one = lambda n: query.get(n, [""])[0]
    who, when = waiting.get(one("state"), (None, 0))
    if not one("state") or not (one("code") or one("error")):
        return "That is not the whole address. Copy all of it, it has \"code=\" in it.", True
    if not who or time.monotonic() - when > 3600:
        return "That address is from an earlier try. Press your name again.", True
    if one("error"):
        return "Spotify was told no. Press your name again and choose Agree.", True
    waiting.pop(one("state"))
    env, accounts = read_env(), spotify_accounts()
    try:
        _, songs = spotify_login.connect(env.get("SPOTIFY_CLIENT_ID", ""), env.get("SPOTIFY_CLIENT_SECRET", ""), who, one("code"),
                                         accounts.get(who))
    except spotify_login.Refused as no:
        if no.args[0] == "other":
            other = next((shown(n) for n, user in accounts.items() if user == no.args[1]), "somebody else")
            return (f"Spotify was logged in as {other}, not {shown(who)}. Press {shown(who)} again and choose \"Not you?\" on "
                    "Spotify's page."), True
        said = f" Spotify said: {no.args[1]}" if len(no.args) > 1 else ""
        return {"code": "Spotify did not accept that address. Press your name again and use the new one.",
                "not added": f"Spotify does not let {shown(who)} in yet. Add {shown(who)} under User Management in the dashboard, "
                             "then press the name again."}.get(no.args[0], "Spotify did not answer properly. Try again in a minute.") + said, True
    except (OSError, ValueError, KeyError):
        return "No answer from Spotify. Is the Pi online?", True
    return f"{shown(who)} is connected." + (f" The last song was {songs[-1]['name']}." if songs else ""), False


# ---- nemlig.com and TickTick

ACCOUNTS = ("nemlig", "ticktick")
NEMLIG = os.path.expanduser(nemlig.LOGIN)
asked = {}                                                     # state -> (login, when): TickTick logins started here


def ticktick():
    return TickTick(*(os.path.join(HOME, n) for n in ("ticktick.json", "ticktick_token.json", "ticktick_tools.json")))


def day(seconds):
    t = time.localtime(seconds)
    return f"{t.tm_mday} {time.strftime('%B %Y', t)}"


def check_account(which, thorough):
    """Like check(). nemlig is only asked when thorough: it takes a while and starts the helper."""
    try:
        if which == "ticktick":
            tt = ticktick()
            login = tt.login()
            if not login:
                return "off", "Not connected"
            tt.rpc("tools/list")
            return "ok", "Works" + (f" until {day(login['saved'] + login['expires_in'])}" if login.get("expires_in") else "")
        if not os.path.exists(NEMLIG):
            return "off", "Not logged in"
        if not thorough:
            return "ok", f"Logged in {day(os.path.getmtime(NEMLIG))}"
        helper = nemlig.Helper()
        try:
            n = len(helper.call("get_cart", store="nemlig")["lines"])
        finally:
            helper.stop()
        return "ok", f"Works. {n or 'Nothing'} in the basket"
    except LoginNeeded:
        return "bad", "Has run out. Connect again"
    except nemlig.ShopError as no:
        return ("bad", "Has run out. Log in again") if "not logged in" in str(no) else ("unknown", "nemlig.com did not answer")
    except Exception:
        return "unknown", "No answer. Is the Pi online?"


def nemlig_login(email, password):
    """Returns (message, is it an error). What the helper prints is never shown or saved."""
    if not email or not password:
        return "Fill in both the email and the password for nemlig.com.", True
    command = os.path.expanduser(nemlig.COMMAND)
    if not os.path.exists(command):
        return "The nemlig helper is not installed. Run this on the Pi first: bash ~/jarvis/nemlig_login.sh --install-only", True
    env = {"HOME": os.path.expanduser("~"), "PATH": os.environ.get("PATH", ""), "LANG": "C.UTF-8", "HANDLE_TELEMETRY": "0",
           "DO_NOT_TRACK": "1", "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring",
           "HANDLE_NEMLIG_EMAIL": email, "HANDLE_NEMLIG_PASSWORD": password}
    try:
        r = subprocess.run([command, "login", "nemlig", "--from-env"], env=env, capture_output=True, timeout=60)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return "No answer from nemlig.com. Try again in a minute.", True
    if r.returncode == 0:
        jarvis.restart()                                       # he looks for the login when he starts
        return "Logged in to nemlig.com. Jarvis is restarting and reads your past orders.", False
    if "Tjek email og kodeord" in r.stderr.decode("utf-8", "replace"):
        return "nemlig.com did not accept that email and password.", True
    return "nemlig.com did not let him in. It may be busy, so try again in a minute.", True


def ticktick_connect(query):
    """TickTick sent the browser back here. Returns (message, is it an error)."""
    login, when = asked.pop(query.get("state", [""])[0], (None, 0))
    if not login or time.monotonic() - when > 3600:
        return "That login is from an earlier try. Press Connect again.", True
    if not query.get("code"):
        return "TickTick was told no. Press Connect again and approve it.", True
    try:
        tt = ticktick()
        ticktick_login.finish(tt, login, query["code"][0])
        tt.refresh_tools(force=True)
    except (ticktick_login.Refused, LoginNeeded):
        return "TickTick did not accept the login. Press Connect again.", True
    except Exception:
        return "TickTick did not answer properly. Try again in a minute.", True
    return "TickTick is connected.", False


def accounts_page():
    def section(which, title, what, inside):
        return (f'<section data-group="{which}"><header><h2>{title}</h2><p class="state" aria-live="polite">Checking</p></header>'
                f'<p>{what}</p>{inside}</section>')

    def off(which):
        return (f'<form method="post" action="/{which}"><input type="hidden" name="off" value="1">'
                '<button class="test">Disconnect</button></form>')

    if os.path.exists(NEMLIG):
        shop = '<div class="buttons"><button type="button" class="test" data-test>Test nemlig</button>' + off("nemlig") + "</div>"
    else:
        shop = ('<form method="post" action="/nemlig"><div class="field"><label for="email">Email</label>'
                '<input id="email" name="email" type="text" inputmode="email" required autocomplete="off" autocapitalize="off" '
                'spellcheck="false"></div><div class="field"><label for="shop">Password</label><input id="shop" name="password" '
                'type="password" required autocomplete="new-password"></div><button class="after">Log in to nemlig</button></form>')
    todo = bool(ticktick().login())
    lists = (f'<div class="buttons"><a class="button" href="/ticktick/login">{"Connect again" if todo else "Connect TickTick"}</a>'
             + (off("ticktick") if todo else "") + "</div>")
    return ('<div class="accounts">'
            + section("nemlig", "Groceries", "Puts what you usually buy in your basket at nemlig.com. He can't order or pay. "
                      "Your password is used once and not saved.", shop)
            + section("ticktick", "Lists", "Reads and adds to your shopping list and to-dos in TickTick.", lists) + "</div>")


# ---- who may come in

class Door:
    def __init__(self):
        self.sessions, self.wrong, self.closed_until = {}, 0, 0.0
        self.lock = threading.Lock()

    @property
    def has_password(self):
        return os.path.exists(PASSWORD)

    @staticmethod
    def scramble(password, salt):
        return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1).hex()

    def choose(self, password):
        with self.lock:
            if self.has_password:
                return False
            salt = secrets.token_bytes(16)
            private_write(PASSWORD, json.dumps({"salt": salt.hex(), "hash": self.scramble(password, salt)}))
            return True

    def try_password(self, password):
        """None when right, otherwise what to tell the user."""
        with self.lock:                                        # one at a time, so guessing in parallel does not help
            if time.monotonic() < self.closed_until:
                return "Too many wrong tries. Wait a minute."
            saved = json.load(open(PASSWORD))
            if hmac.compare_digest(self.scramble(password, bytes.fromhex(saved["salt"])), saved["hash"]):
                self.wrong = 0
                return None
            self.wrong += 1
            if self.wrong >= 5:
                self.wrong, self.closed_until = 0, time.monotonic() + 60
            return "That is not the password."

    def new_session(self):
        now = time.monotonic()
        self.sessions = {k: t for k, t in self.sessions.items() if t > now}
        key = secrets.token_urlsafe(32)
        self.sessions[key] = now + 12 * 3600
        return key

    def knows(self, key):
        return self.sessions.get(key, 0) > time.monotonic()


jarvis, door = Jarvis(), Door()


# ---- the page

def lights():
    """The ring on top of the speaker: twelve lights, shared by the parts."""
    import math
    out, parts = [], [g[0] for g in GROUPS for _ in range(2)] + [a for a in ACCOUNTS for _ in range(3)]
    for i in range(12):
        a = math.radians(i * 30 - 75)
        out.append(f'<circle class="led" data-group="{parts[i]}" cx="{150 + 118 * math.cos(a):.1f}" '
                   f'cy="{150 + 118 * math.sin(a):.1f}" r="8"/>')
    return "".join(out)


def field(name, label, secret, hint, env, typed):
    e, has = html.escape, bool(env.get(name))
    value = typed.get(name, "" if secret else env.get(name, ""))
    place = "Saved. Type a new one to replace it" if secret and has else hint
    remove = (f'<label class="remove"><input type="checkbox" name="remove" value="{e(name)}"> Remove</label>'
              if secret and has else "")
    return (f'<div class="field"><label for="{e(name)}">{e(label)}</label><div class="row">'
            f'<input id="{e(name)}" name="{e(name)}" type="{"password" if secret else "text"}" value="{"" if secret else e(value)}" '
            f'placeholder="{e(place)}" autocomplete="{"new-password" if secret else "off"}" autocapitalize="off" spellcheck="false">'
            f'{remove}</div></div>')


def settings_form(message="", error=False, typed=None):
    e, env, typed = html.escape, read_env(), typed or {}
    parts = []
    for gid, title, what, (url, where), fields in GROUPS:
        link = f'<a href="{e(url)}" target="_blank" rel="noreferrer noopener">{e(where)}</a>' if url else e(where)
        parts.append(f'<section data-group="{gid}"><header><h2>{e(title)}</h2><p class="state" aria-live="polite">Checking</p></header>'
                     f'<p>{e(what)} {link}.</p>' + "".join(field(*f, env, typed) for f in fields)
                     + f'<button type="button" class="test" data-test>Test {e(title.lower().replace("spotify", "Spotify"))}</button>'
                     + ('<p class="other"><a href="/spotify">Connect your Spotify accounts</a></p>' if gid == "spotify" else "") + "</section>")
    others = [n for n in env if n not in KNOWN]
    if others:
        parts.append('<section><header><h2>Other settings</h2></header><p>Also in the file, not used by the parts above.</p>'
                     + "".join(field(n, n, True, "", env, typed) for n in others) + "</section>")
    note = f'<p class="note{" error" if error else ""}" role="{"alert" if error else "status"}">{e(message)}</p>' if message else ""
    return (f'{note}<form method="post" action="/save">{"".join(parts)}<div class="save"><button>Save and restart Jarvis</button>'
            f'<p>Empty fields keep what is saved.</p></div></form>{accounts_page()}<p class="other"><a href="/record">Record your voices</a></p>')


def password_form(message=""):
    first = not door.has_password
    title, what, button, path = (
        ("Choose a password", "You need it each time you open this page. At least 8 characters.", "Save password", "/choose") if first
        else ("Settings", "Enter the password for this page.", "Open settings", "/login"))
    note = f'<p class="note error" role="alert">{html.escape(message)}</p>' if message else ""
    return (f'<form method="post" action="{path}" class="door"><h2>{title}</h2><p>{what}</p>{note}<div class="field">'
            f'<label for="password">Password</label><input id="password" name="password" type="password" required autofocus '
            f'autocomplete="{"new-password" if first else "current-password"}"{" minlength=8" if first else ""}></div>'
            f'<button>{button}</button><p class="other"><a href="/record">Record your voices instead</a></p></form>')


class Handler(BaseHTTPRequestHandler):
    timeout = 15
    server_version, sys_version = "Jarvis", ""

    def log_message(self, *args):
        pass

    def own_address(self):
        """Only answer to the Pi's own names, so another web page cannot point its own name at this one."""
        host = urllib.parse.urlsplit("//" + self.headers.get("Host", "")).hostname or ""
        name = socket.gethostname().lower()
        try:
            ipaddress.ip_address(host)
            return True
        except ValueError:
            return host in ("localhost", name, name + ".local", name + ".lan")

    def signed_in(self):
        m = re.search(r"(?:^|;\s*)jarvis=([\w-]+)", self.headers.get("Cookie", ""))
        return bool(m) and door.knows(m[1])

    def send(self, status, body, kind="text/html; charset=utf-8", headers=()):
        nonce = secrets.token_urlsafe(16)
        data = body.replace("{{nonce}}", nonce).encode()
        self.send_response(status)
        for k, v in (("Content-Type", kind), ("Content-Length", str(len(data))), ("Cache-Control", "no-store"),
                     ("X-Content-Type-Options", "nosniff"), ("Referrer-Policy", "same-origin"),
                     ("Content-Security-Policy", f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
                      "connect-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"), *headers):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def page(self, content, status=200, headers=(), inside=None):
        self.send(status, PAGE.replace("{{lights}}", lights()).replace("{{inside}}", inside or "no")
                  .replace("{{content}}", content), headers=headers)

    def go_home(self, headers=()):
        self.send(303, "", headers=(("Location", "/"), *headers))

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if not self.own_address():
            return self.send(403, "Open this page with the Pi's own address.")
        if path == "/":
            return self.page(settings_form(), inside="yes") if self.signed_in() else self.page(password_form())
        if path == "/record":
            return self.page(record_page(), inside="record")
        if path == "/record/state":
            return self.send(200, json.dumps({**take_state(), "talking": jarvis.talking()}), "application/json")
        if path == "/spotify" and "state=" in self.path:       # straight from Spotify, when 127.0.0.1:8080 leads here (ssh -L).
            message, error = spotify_connect(self.path)        # The browser sends no cookie then; the state is the ticket
            return self.page(f'<h2>{"Not connected" if error else "Done"}</h2><p class="note{" error" if error else ""}">'
                             f'{html.escape(message)}</p><p class="other"><a href="/spotify">Back to the Spotify page</a></p>',
                             400 if error else 200, inside="spotify")
        if path == "/ticktick" and "state=" in self.path:      # from TickTick's page: no cookie here either
            message, error = ticktick_connect(urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query))
            return self.page(f'<h2>{"Not connected" if error else "Done"}</h2><p class="note{" error" if error else ""}">'
                             f'{html.escape(message)}</p><p class="other"><a href="/">Back to settings</a></p>',
                             400 if error else 200, inside="account")
        if path == "/spotify" and not self.signed_in():
            return self.go_home()
        if not self.signed_in():
            return self.send(403, "Sign in first.")
        if path == "/spotify":
            return self.page(spotify_page(), inside="spotify")
        if path == "/spotify/login":
            who = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).get("who", [""])[0]
            client = read_env().get("SPOTIFY_CLIENT_ID")
            if who not in spotify_accounts() or not client:
                return self.send(404, "There is nothing here.")
            for old in [k for k, (_, t) in waiting.copy().items() if time.monotonic() - t > 3600]:
                waiting.pop(old, None)
            state = secrets.token_urlsafe(24)
            waiting[state] = who, time.monotonic()
            return self.send(303, "", headers=(("Location", spotify_login.login_url(client, state)),))
        if path == "/ticktick/login":
            for old in [k for k, (_, t) in asked.copy().items() if time.monotonic() - t > 3600]:
                asked.pop(old, None)
            try:
                link, state, login = ticktick_login.begin(ticktick(), f"http://{self.headers['Host']}/ticktick")
            except Exception:
                return self.page(settings_form("TickTick did not answer. Try again in a minute.", True), 502, inside="yes")
            asked[state] = login, time.monotonic()
            return self.send(303, "", headers=(("Location", link),))
        if path[1:].startswith("check/") and path[7:] in ACCOUNTS:
            state, text = check_account(path[7:], False)
            return self.send(200, json.dumps({"state": state, "text": text}), "application/json")
        if path == "/jarvis":
            return self.send(200, json.dumps({"state": jarvis.state()}), "application/json")
        if path.startswith("/check/") and path[7:] in {g[0] for g in GROUPS}:
            state, text = check(path[7:], read_env())
            return self.send(200, json.dumps({"state": state, "text": text}), "application/json")
        self.send(404, "There is nothing here.")

    def do_POST(self):
        origin = urllib.parse.urlsplit(self.headers.get("Origin", "")).netloc
        try:
            size = int(self.headers.get("Content-Length", ""))
        except ValueError:
            size = -1
        if not self.own_address() or origin != self.headers.get("Host") or not 0 <= size <= 16384:
            self.close_connection = True
            return self.send(403, "Send this from the settings page itself.")
        form = urllib.parse.parse_qs(self.rfile.read(size).decode("utf-8", "replace"), keep_blank_values=True)
        one = lambda n: form.get(n, [""])[0]
        if self.path == "/record":
            if one("who") not in (*people(), "other") and not one("stop"):
                return self.send(400, "{}", "application/json")
            takes.write(takes.ASK, {"stop": True} if one("stop") else {"who": one("who"), "at": time.time()})
            return self.send(200, "{}", "application/json")
        if self.path in ("/choose", "/login"):
            if self.path == "/choose":
                if len(one("password")) < 8:
                    return self.page(password_form("Use at least 8 characters."), 400)
                if not door.choose(one("password")):
                    return self.go_home()
            elif not door.has_password:
                return self.go_home()
            elif wrong := door.try_password(one("password")):
                return self.page(password_form(wrong), 401)
            return self.go_home([("Set-Cookie", f"jarvis={door.new_session()}; HttpOnly; SameSite=Strict; Path=/; Max-Age=43200")])
        if not self.signed_in():
            return self.go_home()
        if self.path.startswith("/check/") and self.path[7:] in {g[0] for g in GROUPS}:      # what is typed, else what is saved
            env = read_env()
            for name, _label, _secret, _hint in next(g[4] for g in GROUPS if g[0] == self.path[7:]):
                value = one(name).strip()
                if value and (wrong := problem(name, value)):
                    return self.send(200, json.dumps({"state": "bad", "text": f"{KNOWN[name][1]} {wrong}"}), "application/json")
                env[name] = value or env.get(name, "")
            state, text = check(self.path[7:], env)
            return self.send(200, json.dumps({"state": state, "text": text}), "application/json")
        if self.path == "/check/nemlig":
            state, text = check_account("nemlig", True)
            return self.send(200, json.dumps({"state": state, "text": text}), "application/json")
        if self.path in ("/nemlig", "/ticktick"):
            if self.path == "/nemlig" and not one("off"):
                message, error = nemlig_login(one("email").strip(), one("password"))
                return self.page(settings_form(message, error), 400 if error else 200, inside="yes")
            if one("off"):
                saved = NEMLIG if self.path == "/nemlig" else ticktick().token_path
                if os.path.exists(saved):
                    os.remove(saved)
                    if self.path == "/nemlig":
                        jarvis.restart()
                    return self.page(settings_form(f"{'nemlig.com' if self.path == '/nemlig' else 'TickTick'} is disconnected."), inside="yes")
            return self.go_home()
        if self.path == "/spotify":
            if one("off"):
                with spotify_login.changing() as data:
                    gone = data.pop(one("off"), None)
                return self.page(spotify_page(f"{shown(one('off'))} is disconnected. The songs he already knew are kept." if gone else ""),
                                 inside="spotify")
            message, error = spotify_connect(one("address"))
            return self.page(spotify_page(message, error), 400 if error else 200, inside="spotify")
        if self.path != "/save":
            return self.send(404, "There is nothing here.")
        env, changes, typed = read_env(), {}, {}
        for name in {**KNOWN, **env}:
            secret = name not in KNOWN or KNOWN[name][2]
            value = one(name).strip()
            if not secret:
                typed[name] = value
            if name in form.get("remove", []) and not value:
                changes[name] = None
            elif value and value != env.get(name):
                if wrong := problem(name, value):
                    label = KNOWN[name][1] if name in KNOWN else name
                    return self.page(settings_form(f"Nothing saved. {label} {wrong}.", True, typed), 400, inside="yes")
                changes[name] = value
            elif not value and not secret and name in form and env.get(name):
                changes[name] = None                           # a visible field that was emptied
        changes = {k: v for k, v in changes.items() if v is not None or k in env}
        if not changes:
            return self.page(settings_form("Nothing changed, so nothing was saved."), inside="yes")
        write_env(changes)
        jarvis.restart()
        self.page(settings_form("Saved. Jarvis is restarting to use it."), inside="yes")


if __name__ == "__main__":
    os.umask(0o077)
    ThreadingHTTPServer.daemon_threads = True
    ThreadingHTTPServer(("", PORT), Handler).serve_forever()
