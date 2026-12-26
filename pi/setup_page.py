"""The settings page: fill in Jarvis's keys from a browser, http://<the Pi>:8080.

It writes ~/jarvis/.env and restarts Jarvis when no conversation is running. Saved keys are never sent back to the
browser, only whether they are there and whether the service accepts them. The first visit chooses a password; forgot
it? Delete ~/jarvis/setup_password.json and choose a new one. It is plain http, so keep it on the home network.

/record is for everybody in the house and asks for no password: it records people saying "Jarvis" (takes.py), for training
the wake word. It can start and stop a recording on the Pi, but not play, fetch or delete one.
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

import takes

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
    """The ring on top of the speaker: twelve lights, four for each part."""
    import math
    out = []
    for i in range(12):
        a = math.radians(i * 30 - 75)
        out.append(f'<circle class="led" data-group="{GROUPS[i // 4][0]}" cx="{150 + 118 * math.cos(a):.1f}" '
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
                     + f'<button type="button" class="test">Test {e(title.lower().replace("spotify", "Spotify"))}</button></section>')
    others = [n for n in env if n not in KNOWN]
    if others:
        parts.append('<section><header><h2>Other settings</h2></header><p>Also in the file, not used by the parts above.</p>'
                     + "".join(field(n, n, True, "", env, typed) for n in others) + "</section>")
    note = f'<p class="note{" error" if error else ""}" role="{"alert" if error else "status"}">{e(message)}</p>' if message else ""
    return (f'{note}<form method="post" action="/save">{"".join(parts)}<div class="save"><button>Save and restart Jarvis</button>'
            f'<p>Empty fields keep what is saved.</p></div><p class="other"><a href="/record">Record your voices</a></p></form>')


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
        if not self.signed_in():
            return self.send(403, "Sign in first.")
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
