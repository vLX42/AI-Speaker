"""Log Jarvis in to TickTick with its official login (OAuth). The settings page does this with a button.

Without the settings page, run it on the Pi with a tunnel from your own computer:

    ssh -t -L 8765:127.0.0.1:8765 pi@<the Pi> '~/jarvis/venv/bin/python ~/jarvis/ticktick_login.py'

It registers Jarvis as an app with TickTick and gives a link. When you have logged in and approved, TickTick sends the
browser back to us with a code, which is traded for a token. That is saved in ~/jarvis/ticktick_token.json, readable
only by this user, and never printed.
"""
import base64
import hashlib
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

from ticktick import TickTick

PORT = 8765


class Refused(Exception):
    """TickTick said no. The text is TickTick's own."""


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/json"}), timeout=15) as r:
        return json.load(r)


def post(url, body, form=False):
    data = urllib.parse.urlencode(body).encode() if form else json.dumps(body).encode()
    kind = "application/x-www-form-urlencoded" if form else "application/json"
    req = urllib.request.Request(url, data=data, headers={"Content-Type": kind, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise Refused(f"HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")


def begin(tt, redirect):
    """(link to open, state, what finish() needs). The browser comes back to redirect with that state."""
    url = tt.cfg["url"]
    base = url.rstrip("/")
    resource = get(base + "/.well-known/oauth-protected-resource")
    try:
        server = get(base + "/.well-known/oauth-authorization-server")
    except (OSError, ValueError):
        server = get(resource["authorization_servers"][0].rstrip("/") + "/.well-known/oauth-authorization-server")
    scope = " ".join(resource.get("scopes_supported") or [])

    saved = tt.login() or {}
    client = {k: saved[k] for k in ("client_id", "client_secret") if saved.get(k)} if saved.get("redirect") == redirect else {}
    if not client:
        reg = post(server["registration_endpoint"], {
            "client_name": "Jarvis speaker", "redirect_uris": [redirect], "grant_types": ["authorization_code"],
            "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": scope})
        client = {k: reg[k] for k in ("client_id", "client_secret") if reg.get(k)}

    verifier, state, target = secrets.token_urlsafe(48), secrets.token_urlsafe(24), resource.get("resource", url)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    link = server["authorization_endpoint"] + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client["client_id"], "redirect_uri": redirect, "scope": scope,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "resource": target})
    return link, state, {"client": client, "redirect": redirect, "verifier": verifier, "resource": target,
                         "token_endpoint": server["token_endpoint"]}


def finish(tt, login, code):
    """Trade the code for a token and save it. Returns how many seconds it lasts, or None when TickTick does not say."""
    token = post(login["token_endpoint"], {
        "grant_type": "authorization_code", "code": code, "redirect_uri": login["redirect"],
        "code_verifier": login["verifier"], "resource": login["resource"], **login["client"]}, form=True)
    if not token.get("access_token"):
        raise Refused("no token in the answer")
    keep = {**login["client"], "redirect": login["redirect"], "token_endpoint": login["token_endpoint"], "saved": time.time(),
            **{k: token[k] for k in ("access_token", "refresh_token", "expires_in", "scope") if k in token}}
    fd = os.open(tt.token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(keep, f)
    return token.get("expires_in")


def main():
    tt = TickTick()
    link, state, login = begin(tt, f"http://127.0.0.1:{PORT}/callback")
    print("\nOpen this link in the browser on your own computer, log in to TickTick and approve:\n\n" + link + "\n\nWaiting ...", flush=True)
    got = {}

    class Callback(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
            if not self.path.startswith("/callback") or q.get("state") != state:
                self.send_response(400); self.end_headers(); self.wfile.write(b"Not the answer this login is waiting for.")
                return
            got.update(q)
            self.send_response(200); self.send_header("Content-Type", "text/plain; charset=utf-8"); self.end_headers()
            self.wfile.write(b"Done. The rest is in the terminal, you can close this tab.")

    httpd = HTTPServer(("127.0.0.1", PORT), Callback)
    httpd.timeout = 1
    deadline = time.time() + 600
    while not got and time.time() < deadline:
        httpd.handle_request()
    httpd.server_close()
    if "code" not in got:
        sys.exit("No approval arrived: " + (got.get("error_description") or got.get("error") or "gave up after 10 minutes"))
    lasts = finish(tt, login, got["code"])
    print(f"\nLogged in. Token saved ({f'valid for {lasts / 86400:.0f} days' if lasts else 'no end date given'}).")
    n = tt.refresh_tools(force=True)
    print(f"TickTick offers {n} tools: " + ", ".join(t["name"] for t in tt.offered()))
    print("Jarvis picks them up at its next conversation.")


if __name__ == "__main__":
    try:
        main()
    except Refused as no:
        sys.exit(f"TickTick did not accept that. {no}")
