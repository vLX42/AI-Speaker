"""Switch an LG webOS TV on and off over the network, and open apps on it.

The TV has to say yes once: `python tv.py pair` finds it and puts a question on its screen, and the key it gives after
"Yes" is kept in ~/jarvis/tv.json (only readable by this user). Jarvis asks to switch it, to
see which apps there are and to open them, and nothing else.
The TV is recognised by the id it announces on the network, so it may get a new address at any time.
Switching it on is a wake-on-LAN packet to its hardware address, which needs "Turn on via Wi-Fi" (or LAN) in the
TV's settings.
"""
import difflib
import json
import os
import re
import socket
import ssl
import sys
import time

from websockets.exceptions import ConnectionClosed
from websockets.sync.client import connect

SETTINGS = "~/jarvis/tv.json"
PORT = 3001
LIVE_TV = "com.webos.app.livetv"                           # built in, and not in the list the TV gives
SEARCH = ("239.255.255.250", 1900)
WAKE = ("255.255.255.255", 9)
SERVICE = "urn:lge-com:service:webos-second-screen:1"


def search(wanted=None, wait=2.0):
    """(address, id) of the LG TV on the network, or of the one with the wanted id. None when it does not answer."""
    ask = f'M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\nMX: 1\r\nST: {SERVICE}\r\n\r\n'
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        for _ in range(2):                                 # a question can get lost, so ask twice
            s.sendto(ask.encode(), SEARCH)
            end = time.monotonic() + wait / 2
            while (left := end - time.monotonic()) > 0:
                s.settimeout(left)
                try:
                    data, (host, _port) = s.recvfrom(4096)
                except TimeoutError:
                    break
                found = re.search(rb"(?i)usn: *uuid:([\w-]+)::" + SERVICE.encode(), data)
                if found and wanted in (None, found[1].decode()):
                    return host, found[1].decode()
    return None


class Tv:
    def __init__(self, settings=SETTINGS, port=PORT):
        self.path, self.port = os.path.expanduser(settings), port
        try:
            saved = json.load(open(self.path))
        except (OSError, ValueError):
            saved = {}
        self.host, self.key, self.id = saved.get("host", ""), saved.get("key", ""), saved.get("id")
        self.macs = saved.get("macs", [])                  # the newest first; wifi and cable each have their own

    @property
    def ready(self):
        return bool(self.id and self.key)

    def open(self):
        lan = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)      # the TV signs its own certificate, so there is nothing to check
        lan.check_hostname, lan.verify_mode = False, ssl.CERT_NONE
        return connect(f"wss://{self.host}:{self.port}", ssl=lan, open_timeout=4, close_timeout=1)

    def register(self, ws, wait):
        """Say who we are. Without a key the TV shows its question, and the answer brings the key."""
        payload = {"pairingType": "PROMPT", "manifest": {"manifestVersion": 1,
                   "permissions": ["CONTROL_POWER", "READ_POWER_STATE", "LAUNCH", "READ_INSTALLED_APPS"]}}
        if self.key:
            payload["client-key"] = self.key
        ws.send(json.dumps({"id": "register", "type": "register", "payload": payload}))
        end = time.monotonic() + wait
        while True:
            m = json.loads(ws.recv(timeout=max(0.1, end - time.monotonic())))
            if m.get("type") == "registered":
                return m["payload"]["client-key"]
            if m.get("type") == "error":
                raise RuntimeError(m.get("error", "the TV said no"))

    def reachable(self):
        try:
            socket.create_connection((self.host, self.port), timeout=1).close()
            return True
        except OSError:
            return False

    def ask(self, ws, uri, wait=4, payload=None):
        ws.send(json.dumps({"id": uri, "type": "request", "uri": uri, "payload": payload or {}}))
        while True:
            m = json.loads(ws.recv(timeout=wait))
            if m.get("id") == uri:
                break
        if m.get("type") == "error" or not m.get("payload", {}).get("returnValue", True):
            raise RuntimeError(m.get("error") or "the TV refused")
        return m.get("payload", {})

    def is_on(self, ws, wait=4):
        p = self.ask(ws, "ssap://com.webos.service.tvpower/power/getPowerState", wait)
        return p["state"] not in ("Active Standby", "Suspend", "Power Off") and "Off" not in p.get("processing", "")

    def note_mac(self):
        """Remember the hardware address while the TV is on: it is the only way to reach it when it is off."""
        for line in open("/proc/net/arp"):
            part = line.split()
            if part[0] == self.host and part[3] != "00:00:00:00:00:00" and self.macs[:1] != [part[3]]:
                self.macs = [part[3]] + [m for m in self.macs if m != part[3]][:2]
                self.save()

    def save(self):
        with os.fdopen(os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump({"host": self.host, "id": self.id, "key": self.key, "macs": self.macs}, f)

    def wake(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            for mac in self.macs:
                s.sendto(b"\xff" * 6 + bytes.fromhex(mac.replace(":", "")) * 16, WAKE)

    def on(self, app=None, wait=12):
        """Switch it on, wait until it answers, and open an app when one is named."""
        end, state = time.monotonic() + wait, None
        while True:
            self.wake()                                    # does nothing to a TV that is on
            found = search(self.id, 1.0)
            if found:
                self.host = found[0]
                try:
                    with self.open() as ws:
                        self.register(ws, 4)
                        if self.is_on(ws, 2):
                            self.note_mac()
                            return {"on": True, **(self.launch(ws, app) if app else {})}
                        state = "standby"
                except (OSError, TimeoutError, ConnectionClosed):
                    pass                                   # it is still starting
            if time.monotonic() > end:
                return {"on": False, "error": "the TV did not wake up. 'Turn on via Wi-Fi' has to be on in its settings"
                        if state is None else "the TV is in standby and did not wake up"}
            time.sleep(0.5)

    def launch(self, ws, name):
        try:
            apps = {a["title"]: a["id"] for a in self.ask(ws, "ssap://com.webos.applicationManager/listLaunchPoints")["launchPoints"]}
            apps.setdefault("Live TV", LIVE_TV)
            def plain(text):                               # "TV2" and "TV 2 PLAY", "DR TV" and "DRTV"
                return "".join(c for c in text.casefold() if c.isalnum())
            low, want = {plain(t): t for t in apps}, plain(name)
            starts = {t[:len(want) + 1]: t for t in low}   # a misheard name is compared with how the titles start
            def fits(title):                               # from the start of a word: HBO is not in "dashboard"
                words = title.split()
                return want.startswith(plain(title)) or any(plain("".join(words[i:])).startswith(want) for i in range(len(words)))
            hit = (want if want in low else next((plain(t) for t in apps if fits(t)), None)
                   or starts.get(next(iter(difflib.get_close_matches(want, starts, 1, 0.75)), None)))
            if not want or not hit:
                return {"app": None, "error": f"no app called '{name}' on the TV", "apps": sorted(apps)}
            self.ask(ws, "ssap://system.launcher/launch", payload={"id": apps[low[hit]]})
            return {"app": low[hit]}
        except (RuntimeError, KeyError) as e:
            return {"app": None, "error": f"the TV would not open it: {e}"}

    def off(self):
        """Look first: the same command wakes a TV that is in standby."""
        found = search(self.id)
        if found:
            self.host = found[0]                           # otherwise the address it had when it was paired
        if not self.reachable():
            return {"off": True, "note": "the TV does not answer on the network, so it is most likely off already"}
        with self.open() as ws:
            self.register(ws, 4)
            if not self.is_on(ws):
                return {"off": True, "note": "it was off already"}
            self.note_mac()
            self.ask(ws, "ssap://system/turnOff")
            try:
                for _ in range(8):
                    if not self.is_on(ws, wait=1.5):
                        return {"off": True}
                    time.sleep(0.5)
            except (ConnectionClosed, TimeoutError):       # it hangs up while it switches off
                return {"off": True}
        return {"off": False, "error": "the TV took the command but is still on"}

    def pair(self, wait=60):
        found = search()
        if not found:
            raise RuntimeError("no LG TV answers on the network, is it on?")
        (self.host, self.id), self.key = found, ""
        with self.open() as ws:
            self.key = self.register(ws, wait)
        self.save()
        self.note_mac()


if __name__ == "__main__":
    if sys.argv[1:] == ["pair"]:
        print("Look at the TV and choose Yes. Waiting for a minute.")
        Tv().pair()
        print("Paired.")
    else:
        sys.exit("usage: python tv.py pair")
