"""One-time TickTick login for Jarvis. Run it on the Pi with a tunnel from your own computer:

    ssh -t -L 8765:127.0.0.1:8765 pi@<the Pi> '~/jarvis/venv/bin/python ~/jarvis/ticktick_login.py'

It registers Jarvis as an app with TickTick, prints a link, and waits. Open the link in the
browser on your own computer, log in and approve. The browser is then sent to
http://127.0.0.1:8765, which the tunnel carries to this script, and the token is saved in
~/jarvis/ticktick_token.json, readable only by this user. The token is never printed.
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
REDIRECT = f"http://127.0.0.1:{PORT}/callback"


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
        sys.exit(f"{url} answered HTTP {e.code}: {e.read().decode('utf-8', 'replace')[:300]}")


def main():
    tt = TickTick()
    url = tt.cfg["url"]
    base = url.rstrip("/")
    resource = get(base + "/.well-known/oauth-protected-resource")
    try:
        server = get(base + "/.well-known/oauth-authorization-server")
    except (OSError, ValueError):
        server = get(resource["authorization_servers"][0].rstrip("/") + "/.well-known/oauth-authorization-server")
    scope = " ".join(resource.get("scopes_supported") or [])

    saved = tt.login() or {}
    client = {k: saved[k] for k in ("client_id", "client_secret") if saved.get(k)} if saved.get("redirect") == REDIRECT else {}
    if not client:
        reg = post(server["registration_endpoint"], {
            "client_name": "Jarvis speaker", "redirect_uris": [REDIRECT], "grant_types": ["authorization_code"],
            "response_types": ["code"], "token_endpoint_auth_method": "none", "scope": scope})
        client = {k: reg[k] for k in ("client_id", "client_secret") if reg.get(k)}
        print("Registered Jarvis as an app with TickTick.")

    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    link = server["authorization_endpoint"] + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": client["client_id"], "redirect_uri": REDIRECT, "scope": scope,
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256", "resource": resource.get("resource", url)})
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
            ok = "code" in q
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.end_headers()
            self.wfile.write(("<h2>Jarvis is connected to TickTick.</h2>You can close this tab." if ok else
                              "<h2>TickTick did not approve the login.</h2>" + q.get("error", "")).encode())

    httpd = HTTPServer(("127.0.0.1", PORT), Callback)
    httpd.timeout = 1
    deadline = time.time() + 600
    while not got and time.time() < deadline:
        httpd.handle_request()
    httpd.server_close()
    if "code" not in got:
        sys.exit("No approval arrived: " + (got.get("error_description") or got.get("error") or "gave up after 10 minutes"))

    form = {"grant_type": "authorization_code", "code": got["code"], "redirect_uri": REDIRECT,
            "client_id": client["client_id"], "code_verifier": verifier, "resource": resource.get("resource", url)}
    if client.get("client_secret"):
        form["client_secret"] = client["client_secret"]
    token = post(server["token_endpoint"], form, form=True)
    if not token.get("access_token"):
        sys.exit("TickTick gave no token: " + ", ".join(token.keys()))
    keep = {**client, "redirect": REDIRECT, "token_endpoint": server["token_endpoint"], "saved": time.time(),
            **{k: token[k] for k in ("access_token", "refresh_token", "expires_in", "scope") if k in token}}
    fd = os.open(tt.token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(keep, f)
    life = f"valid for {token['expires_in'] / 86400:.0f} days" if token.get("expires_in") else "no end date given"
    print(f"\nLogged in. Token saved ({life}; renewable: {'yes' if token.get('refresh_token') else 'no'}).")
    n = tt.refresh_tools(force=True)
    print(f"TickTick offers {n} tools: " + ", ".join(t["name"] for t in tt.offered()))
    print("Jarvis picks them up at its next conversation.")


if __name__ == "__main__":
    main()
