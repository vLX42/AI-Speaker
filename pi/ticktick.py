"""TickTick for Jarvis, through TickTick's own MCP server (https://mcp.ticktick.com).

The server speaks MCP over HTTP and wants an OAuth login. ticktick_login.py does that
login once and saves the token in ~/jarvis/ticktick_token.json. This module then
- asks the server which tools it has and hands them to the model as they are,
- runs a tool when the model calls one.
Nothing about TickTick is hard-coded: when TickTick adds or changes a tool, Jarvis follows.

Settings (optional) in ~/jarvis/ticktick.json:
    {"url": "https://mcp.ticktick.com/", "tools": null, "max_result": 6000,
     "shopping": {"name": "Shopping", "project_id": "<id of that list>"}}
"tools" is the list of tool names offered to the model; null offers all of them. TickTick has over
60 tools and their definitions are sent with every conversation, so the default is a short list.
"fields" keeps only the named fields of a large input object (by its name in the server's schema), and "texts" says in fewer words
what a tool or a field is for. Both save money: all of it is paid for again every time Jarvis answers.
"shopping" is the TickTick list that "indkøbslisten" means; without it the model looks the list up by name.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

SETTINGS = "~/jarvis/ticktick.json"
TOKEN = "~/jarvis/ticktick_token.json"
TOOLS = "~/jarvis/ticktick_tools.json"
DEFAULTS = {"url": "https://mcp.ticktick.com/", "max_result": 6000,
            "tools": ["list_projects", "get_project_with_undone_tasks", "create_task", "update_task", "complete_task",
                      "search_task", "list_undone_tasks_by_time_query"],
            "fields": {"TaskInput": ["projectId", "title", "content", "dueDate", "isAllDay", "priority", "reminders", "repeatFlag"],
                       "TaskUpdateInput": ["projectId", "title", "content", "dueDate", "isAllDay", "priority", "reminders", "repeatFlag"]},
            "texts": {"get_project_with_undone_tasks": "The open tasks in a list", "search_task": "Search tasks by keyword",
                      "create_task": "Create a task", "update_task": "Change a task. Leave out what stays the same, null clears a field",
                      "list_projects": "The user's lists", "complete_task": "Mark a task as completed",
                      "list_undone_tasks_by_time_query": "Open tasks by time", "task": "", "title": "", "isAllDay": "",
                      "projectId": "Id of the list. Left out, a new task goes to the inbox", "content": "Longer text",
                      "dueDate": "With the Danish offset, like 2026-01-31T10:00:00+01:00 (+02:00 in summer)",
                      "priority": "0 none, 1 low, 3 medium, 5 high",
                      "reminders": "When asked to be reminded: TRIGGER:PT0S is at the due time, TRIGGER:-PT60M an hour before",
                      "repeatFlag": "RRULE:FREQ=DAILY or RRULE:FREQ=WEEKLY;BYDAY=MO,WE"},
            "shopping": None}
PROTOCOL = "2025-06-18"
MAX_AGE = 6 * 3600      # seconds before the tool list is asked for again


class LoginNeeded(Exception):
    pass


def slim(schema, defs, fields, texts={}):
    """A tool's input schema made small for the model: references filled in, 'this or null' flattened,
    titles and defaults dropped, large objects cut down to the fields named in the settings."""
    if not isinstance(schema, dict):
        return schema
    keep = None
    if "$ref" in schema:
        name = schema["$ref"].split("/")[-1]
        schema, keep = {**defs.get(name, {}), **{k: v for k, v in schema.items() if k != "$ref"}}, fields.get(name)
    options = [o for o in schema.get("anyOf", []) if o.get("type") != "null"]
    if len(options) == 1:
        schema = {**{k: v for k, v in schema.items() if k != "anyOf"}, **options[0]}
        if "$ref" in schema:
            return slim(schema, defs, fields, texts)
    out = {}
    for k, v in schema.items():
        if k in ("title", "default", "$defs", "$schema", "additionalProperties") or k == "description" and not v:
            continue
        if k == "properties":
            out[k] = {name: slim({**sub, "description": texts[name]} if name in texts else sub, defs, fields, texts)
                      for name, sub in v.items() if keep is None or name in keep}
        elif k == "required":
            out[k] = [name for name in v if keep is None or name in keep]
        elif k == "items":
            out[k] = slim(v, defs, fields, texts)
        elif k == "anyOf":
            out[k] = [slim(o, defs, fields, texts) for o in v]
        else:
            out[k] = v
    return out


def compact(text):
    """TickTick answers with long JSON full of empty fields. Keep only the fields that say something."""
    def strip(v):
        if isinstance(v, dict):
            return {k: w for k, w in ((k, strip(w)) for k, w in v.items() if k not in ("sortOrder", "etag"))
                    if w not in (None, "", [], {})}
        if isinstance(v, list):
            return [strip(w) for w in v]
        return v
    try:
        return json.dumps(strip(json.loads(text)), ensure_ascii=False, separators=(",", ":"))
    except ValueError:
        return text


class TickTick:
    def __init__(self, settings=SETTINGS, token=TOKEN, tools=TOOLS):
        self.cfg = dict(DEFAULTS)
        try:
            self.cfg.update(json.load(open(os.path.expanduser(settings))))
        except (OSError, ValueError):
            pass
        self.token_path = os.path.expanduser(token)
        self.tools_path = os.path.expanduser(tools)
        self.tools, self.tools_seen = {"fetched": 0, "tools": []}, None
        self.load_tools()
        self.lock = threading.Lock()
        self.session = None                                # Mcp-Session-Id, when the server gives one
        self.version = None
        self.next_id = 0

    # ---- login state

    def login(self):
        try:
            return json.load(open(self.token_path))
        except (OSError, ValueError):
            return None

    @property
    def ready(self):
        return bool((self.login() or {}).get("access_token"))

    def renew(self, login):
        """Trade the refresh token for a new access token, if the server gave one. True when it worked."""
        if not login.get("refresh_token") or not login.get("token_endpoint"):
            return False
        form = {"grant_type": "refresh_token", "refresh_token": login["refresh_token"], "client_id": login["client_id"]}
        try:
            req = urllib.request.Request(login["token_endpoint"], data=urllib.parse.urlencode(form).encode(),
                                         headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                fresh = json.load(r)
        except (OSError, ValueError):
            return False
        if not fresh.get("access_token"):
            return False
        login.update({k: fresh[k] for k in ("access_token", "refresh_token", "expires_in") if k in fresh}, saved=time.time())
        fd = os.open(self.token_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(login, f)
        return True

    # ---- MCP over HTTP

    def post(self, message, token):
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "Authorization": "Bearer " + token}
        if self.session:
            headers["Mcp-Session-Id"] = self.session
        if self.version:
            headers["MCP-Protocol-Version"] = self.version
        req = urllib.request.Request(self.cfg["url"], data=json.dumps(message).encode(), headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            self.session = r.headers.get("Mcp-Session-Id") or self.session
            if "id" not in message:                        # a notification has no answer
                return None
            if "text/event-stream" in (r.headers.get("Content-Type") or ""):
                data = []
                for raw in r:                              # the answer comes as one event among possibly several
                    line = raw.decode("utf-8", "replace").rstrip("\r\n")
                    if line.startswith("data:"):
                        data.append(line[5:].lstrip())
                    elif not line and data:
                        reply, data = json.loads("\n".join(data)), []
                        if reply.get("id") == message["id"]:
                            return reply
                raise OSError("the server closed the stream without an answer")
            return json.load(r)

    def request(self, method, params=None, token=None):
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": self.next_id, "method": method}
        if params is not None:
            message["params"] = params
        reply = self.post(message, token)
        if "error" in reply:
            raise RuntimeError(f"TickTick said: {reply['error'].get('message', reply['error'])}")
        return reply["result"]

    def open(self, token):
        self.session, self.version = None, None
        hello = self.request("initialize", {"protocolVersion": PROTOCOL, "capabilities": {},
                                            "clientInfo": {"name": "jarvis-speaker", "version": "1.0"}}, token)
        self.version = hello.get("protocolVersion", PROTOCOL)
        self.post({"jsonrpc": "2.0", "method": "notifications/initialized"}, token)

    def rpc(self, method, params=None):
        """One request to the server, logging in to MCP first when needed. Renews the token once on a 401."""
        login = self.login()
        if not login or not login.get("access_token"):
            raise LoginNeeded("TickTick is not connected yet: it is done on the speaker's settings page")
        with self.lock:
            for attempt in range(3):
                try:
                    if self.version is None:
                        self.open(login["access_token"])
                    return self.request(method, params, login["access_token"])
                except urllib.error.HTTPError as e:
                    self.session, self.version = None, None
                    if e.code == 401:
                        if attempt == 0 and self.renew(login):
                            continue
                        raise LoginNeeded("the TickTick login has run out: connect it again on the speaker's settings page")
                    if e.code in (400, 404) and attempt < 2:   # the server forgot our session: start a new one
                        continue
                    raise

    # ---- tools

    def load_tools(self):
        """Read the saved tool list again when the file has changed (the login script writes it too)."""
        try:
            stamp = os.stat(self.tools_path).st_mtime
            if stamp != self.tools_seen:
                self.tools, self.tools_seen = json.load(open(self.tools_path)), stamp
        except (OSError, ValueError):
            pass

    def refresh_tools(self, force=False):
        """Ask the server for its tools and save them. Returns how many are offered to the model."""
        if force or time.time() - self.tools.get("fetched", 0) > MAX_AGE:
            found, cursor = [], None
            while True:
                page = self.rpc("tools/list", {"cursor": cursor} if cursor else None)
                found += page.get("tools", [])
                cursor = page.get("nextCursor")
                if not cursor:
                    break
            self.tools = {"fetched": time.time(), "tools": found}
            with open(self.tools_path, "w") as f:
                json.dump(self.tools, f)
        return len(self.offered())

    def keep_fresh(self):
        def loop():
            while True:
                try:
                    if self.ready:
                        self.refresh_tools()
                except Exception:
                    pass                                   # no network or no login: the saved list stays in use
                time.sleep(600)
        threading.Thread(target=loop, daemon=True).start()

    def offered(self):
        self.load_tools()
        only = self.cfg.get("tools")
        return [t for t in self.tools.get("tools", []) if not only or t["name"] in only]

    @property
    def names(self):
        return {t["name"] for t in self.offered()} if self.ready else set()

    def declarations(self):
        """The server's tools in the shape the Gemini session wants."""
        if not self.ready:
            return []
        out, texts = [], self.cfg.get("texts") or {}
        for t in self.offered():
            d = {"name": t["name"], "description": ("TickTick: " + (texts.get(t["name"]) or t.get("description") or t.get("title") or t["name"]))[:1000]}
            schema = t.get("inputSchema") or {}
            if schema.get("properties"):
                d["parameters_json_schema"] = slim(schema, schema.get("$defs") or {}, self.cfg.get("fields") or {}, texts)
            out.append(d)
        return out

    def call(self, name, args):
        """Run one tool. Never raises: the model gets the error as text."""
        try:
            result = self.rpc("tools/call", {"name": name, "arguments": args or {}})
        except LoginNeeded as e:
            return {"error": str(e)}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}
        text = compact("\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"))
        limit = self.cfg["max_result"]
        if len(text) > limit:
            text = text[:limit] + f"\n... cut here, {len(text) - limit} more characters. Ask for less at a time."
        out = {"error": text or "the tool failed"} if result.get("isError") else {"result": text}
        if not text and result.get("structuredContent") is not None:
            out = {"result": json.dumps(result["structuredContent"], ensure_ascii=False)[:limit]}
        return out


if __name__ == "__main__":
    import sys
    tt = TickTick()
    if len(sys.argv) < 2:                                  # no arguments: show the tools, never the token
        n = tt.refresh_tools(force=True)
        print(f"{n} tools offered to Jarvis:")
        for t in tt.offered():
            print(f"  {t['name']:32} {(t.get('description') or '').splitlines()[0][:90] if t.get('description') else ''}")
    else:
        print(json.dumps(tt.call(sys.argv[1], json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}), ensure_ascii=False, indent=1))
