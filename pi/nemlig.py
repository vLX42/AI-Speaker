"""Grocery shopping at nemlig.com for Jarvis: "put milk in the nemlig basket" means the milk you usually buy.

nemlig.com has no public API. The talking to the shop is done by handle-mcp (MIT, unofficial,
https://github.com/NJohansen/handle-mcp), which runs as a helper process in its own environment and speaks MCP
over stdin/stdout. It can fill the basket but has no code to order or pay: that is always done by a person on
nemlig.com. This module adds what a voice assistant needs on top:
- a local copy of the past orders (~/jarvis/nemlig_orders.json), so "milk" can be turned into a product,
- offers, a clearly cheaper alternative, and the price compared with last time.

Install the helper once with nemlig_login.sh and log in on the settings page. Without a saved login the tools are not offered at all.
"""
import collections
import datetime
import json
import os
import queue
import re
import subprocess
import threading
import time

COMMAND = "~/jarvis/nemlig-venv/bin/handle-mcp"
LOGIN = "~/.config/handle-mcp/nemlig.json"
ORDERS = "~/jarvis/nemlig_orders.json"
SYNC_EVERY = 12 * 3600
RECENT = 10             # how many of the latest orders with that kind of product decide what "the usual" is
CHEAPER = 0.8           # an alternative is worth mentioning at 80 % of the price per kg/l or less

ITEM = {"type": "OBJECT", "required": ["name"], "properties": {
    "name": {"type": "STRING", "description": "The product in Danish as the user said it, with brand or kind if they said one, e.g. 'letmælk'"},
    "quantity": {"type": "INTEGER", "description": "How many packs. Default 1"},
    "product_id": {"type": "STRING", "description": "Only when the user has picked one of the choices from an earlier answer"},
}}
DECLARATIONS = [
    {
        "name": "nemlig_add",
        "description": "Put groceries in the user's nemlig.com basket. Finds the product they usually buy by itself. "
                       "Answers with what was added, and with choices for what it was not sure about.",
        "parameters": {"type": "OBJECT", "required": ["items"], "properties": {"items": {"type": "ARRAY", "items": ITEM}}},
    },
    {
        "name": "nemlig_look_up",
        "description": "Look up one product at nemlig.com without adding it: price, offer, cheaper alternative, and when "
                       "the user last bought it and at what price.",
        "parameters": {"type": "OBJECT", "required": ["name"], "properties": {
            "name": {"type": "STRING", "description": "The product in Danish, e.g. 'kaffe'"}}},
    },
    {
        "name": "nemlig_basket",
        "description": "What is in the nemlig.com basket now, and the total.",
    },
    {
        "name": "nemlig_set_quantity",
        "description": "Change how many of a product already in the nemlig.com basket, or take it out with 0.",
        "parameters": {"type": "OBJECT", "required": ["name", "quantity"], "properties": {
            "name": {"type": "STRING", "description": "The product as it is called in the basket"},
            "quantity": {"type": "INTEGER", "description": "The new number of packs, 0 removes it"}}},
    },
    {
        "name": "nemlig_offers",
        "description": "This week's offers at nemlig.com, the products the user usually buys first.",
    },
]
NAMES = [d["name"] for d in DECLARATIONS]


class ShopError(Exception):
    """Something the user should hear about: no login, shop down, product refused."""


def plain(text):
    """The helper's own errors name commands to type. Said aloud, only what is wrong and what to do is of use."""
    text = str(text or "nemlig.com did not answer")
    if re.search(r"(?i)handle-mcp login|afviser login", text):
        return "not logged in to nemlig.com (any more): log in again on the speaker's settings page"
    return text[:300]


# ---- the helper process

class Helper:
    """handle-mcp as a child process. Started at the first call, started again if it has died."""

    def __init__(self, command=COMMAND):
        self.command = [os.path.expanduser(c) for c in ([command] if isinstance(command, str) else command)]
        self.lock = threading.Lock()
        self.proc = None
        self.next_id = 0

    def start(self):
        # no usage counts, no wait for a keychain this machine does not have, and only this one shop
        env = {**os.environ, "HANDLE_TELEMETRY": "0", "DO_NOT_TRACK": "1", "HANDLE_STORES": "nemlig",
               "PYTHON_KEYRING_BACKEND": "keyring.backends.null.Keyring"}
        for key in ("GEMINI_API_KEY", "GOOGLE_API_KEY", "SPOTIFY_CLIENT_ID", "SPOTIFY_CLIENT_SECRET", "JELLYFIN_API_KEY"):
            env.pop(key, None)                             # none of its business
        try:
            self.proc = subprocess.Popen(self.command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, env=env, text=True, encoding="utf-8")
        except OSError as e:
            raise ShopError(f"the nemlig helper is not installed ({type(e).__name__})")
        self.answers = queue.Queue()
        threading.Thread(target=self.read, args=(self.proc, self.answers), daemon=True).start()
        self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                    "clientInfo": {"name": "jarvis-speaker", "version": "1.0"}}, 40)
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    @staticmethod
    def read(proc, answers):
        for line in proc.stdout:
            try:
                answers.put(json.loads(line))
            except ValueError:
                pass
        answers.put(None)                                  # the process is gone

    def send(self, message):
        try:
            self.proc.stdin.write(json.dumps(message) + "\n")
            self.proc.stdin.flush()
        except (OSError, ValueError):
            self.stop()
            raise ShopError("the nemlig helper stopped")

    def request(self, method, params, timeout):
        self.next_id += 1
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": method, "params": params})
        deadline = time.monotonic() + timeout
        while True:
            try:
                m = self.answers.get(timeout=max(0.01, deadline - time.monotonic()))
            except queue.Empty:
                self.stop()                                # a late answer must not be taken for the next one
                raise ShopError("nemlig.com did not answer in time")
            if m is None:
                self.stop()
                raise ShopError("the nemlig helper stopped")
            if m.get("id") == self.next_id and ("result" in m or "error" in m):
                if "error" in m:
                    raise ShopError(str(m["error"].get("message", "error"))[:300])
                return m["result"]

    def stop(self):
        proc, self.proc = self.proc, None
        if proc:
            proc.kill()
            proc.wait()

    def call(self, tool, timeout=25, **args):
        with self.lock:                                    # one call at a time, which is also kind to the shop
            if self.proc is None or self.proc.poll() is not None:
                self.start()
            result = self.request("tools/call", {"name": tool, "arguments": args}, timeout)
        text = "".join(c.get("text", "") for c in result.get("content", []))
        if result.get("isError"):
            raise ShopError(plain(text))
        try:
            return json.loads(text)
        except ValueError:
            raise ShopError("the nemlig helper gave an answer that could not be read")


# ---- words and numbers

def words(text):
    return re.findall(r"[^\W_]+", (text or "").casefold())


def stem(word):
    """Without the usual endings, so 'tomater' and 'tomat' are the same word."""
    return re.sub(r"(?<=\w{3})(erne|ene|er|en|et|e|r|s)$", "", word)


def has_word(word, name_words):
    """'mælk' is in 'Letmælk', because Danish puts the main word last. So 'kaffe' is not in 'Kaffefilter', and a
    short word has to stand alone: 'æg' is not in 'Pålæg'."""
    word = stem(word)
    return any(stem(w) == word or (len(word) >= 3 and stem(w).endswith(word)) for w in name_words)


def has_all(query, *texts):
    there = [w for t in texts for w in words(t)]
    wanted = words(query)
    return bool(wanted) and all(has_word(w, there) for w in wanted)


def fits(query, hit):
    """A product on the shelf is what was asked for. The brand is often only in the size text."""
    return has_all(query, hit["name"], hit.get("brand"), hit.get("size"))


def money(value):
    try:
        return round(float(value), 2)
    except (TypeError, ValueError):
        return None


def day(text):
    """The date of an ISO time, or None."""
    try:
        return datetime.date.fromisoformat((text or "")[:10])
    except ValueError:
        return None


# ---- the shop

class Nemlig:
    def __init__(self, helper=None, orders=ORDERS, login=LOGIN):
        self.helper = helper or Helper()
        self.orders_path = os.path.expanduser(orders)
        self.login_path = os.path.expanduser(login)
        try:
            self.orders = json.load(open(self.orders_path))
        except (OSError, ValueError):
            self.orders = {}                               # order id -> {"date": ..., "lines": [{id, name, quantity, paid}]}

    @property
    def ready(self):
        return os.path.exists(self.login_path) and os.path.exists(self.helper.command[0])

    # ---- past orders

    def sync(self):
        """Fetch the orders we do not have yet. One that is not delivered can still change, so it is read again."""
        today = datetime.date.today()
        fresh = 0
        for o in self.helper.call("get_orders", store="nemlig", limit=25)["orders"]:
            delivered = day(o.get("delivery_end") or o.get("delivery_start"))
            settled = delivered is not None and delivered < today
            if self.orders.get(o["id"], {}).get("settled"):
                continue
            lines = self.helper.call("get_order", store="nemlig", order_id=o["id"]).get("lines") or []
            self.orders[o["id"]] = {
                "date": str(delivered or day(o.get("placed_at")) or today), "settled": settled,
                "lines": [{"id": ln["product_id"], "name": ln["name"], "quantity": ln["quantity"],
                           "paid": money(ln["line_total"])} for ln in lines if ln.get("product_id") and ln["quantity"] > 0
                          and words(ln["name"])[:1] != ["pant"]]}
            fresh += 1
        if fresh:
            fd = os.open(self.orders_path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w") as f:
                json.dump(self.orders, f, ensure_ascii=False)
            os.replace(self.orders_path + ".new", self.orders_path)
        return fresh

    def keep_fresh(self, log=print):
        def loop():
            while True:
                try:
                    n = self.sync()
                    log(f"nemlig: {len(self.orders)} past orders known, {n} read now")
                    wait = SYNC_EVERY
                except Exception as e:                     # no net or no login: the tools say so when they are used
                    log(f"nemlig: past orders not updated: {str(e)[:200]}")
                    wait = 1800
                time.sleep(wait)
        threading.Thread(target=loop, daemon=True).start()

    def bought(self):
        """Every product in the past orders: id -> name, dates (latest first), price per pack last time."""
        out = {}
        for o in sorted(list(self.orders.values()), key=lambda o: o["date"], reverse=True):
            for ln in o["lines"]:
                b = out.setdefault(ln["id"], {"id": ln["id"], "name": ln["name"], "dates": [],
                                              "paid": round(ln["paid"] / ln["quantity"], 2) if ln["paid"] else None})
                if o["date"] not in b["dates"]:
                    b["dates"].append(o["date"])
        return out

    def usual(self, query, hits):
        """What the user means by query: products bought before that fit, best first.

        They fit when the name (with the shop's brand and size text) holds every word. The usual one is the latest
        bought of those bought at least half as often as the most bought, counted over the latest RECENT orders.
        """
        shelf = {h["id"]: h for h in hits}
        fit = {b["id"]: b for b in self.bought().values()
               if has_all(query, b["name"]) or (b["id"] in shelf and fits(query, shelf[b["id"]]))}
        if not fit:
            return []
        recent = set(sorted({d for b in fit.values() for d in b["dates"]}, reverse=True)[:RECENT])
        count = {i: len(recent & set(b["dates"])) for i, b in fit.items()}
        top = max(count.values())
        return sorted(fit.values(), key=lambda b: (count[b["id"]] * 2 >= top, b["dates"][0], count[b["id"]]), reverse=True)

    # ---- the shelves

    def search(self, query):
        found = self.helper.call("search_products", query=query, stores=["nemlig"], limit=25).get("nemlig")
        if isinstance(found, dict):
            raise ShopError(plain(found.get("error")))
        return found or []

    def find(self, query):
        """(the usual product as it is on the shelf now or None, its history or None, the search hits, others bought)"""
        hits = self.search(query)
        usual = self.usual(query, hits)
        if not usual:
            return None, None, hits, []
        first = usual[0]
        product = next((h for h in hits if h["id"] == first["id"]), None)
        if product is None:                                # too far down the list for a general word: ask for it by name
            product = next((h for h in self.search(first["name"]) if h["id"] == first["id"]), None)
        return product, first, hits, usual[1:]

    @staticmethod
    def short(p):
        """A product as the model needs it to talk about it."""
        out = {"product_id": p["id"], "name": p["name"], "brand": p.get("brand"), "size": p.get("size"),
               "price": money(p.get("price")), "offer": p.get("offer_text"), "price_before": money(p.get("before_price")),
               "offer_until": p.get("offer_until")}
        if not p.get("available", True):
            out["sold_out"] = True
        return {k: v for k, v in out.items() if v is not None}

    def describe(self, query, product, history, hits):
        """The product with what is worth saying about it: usual or not, offer, price since last time, a cheaper one."""
        out = self.short(product)
        price = out.get("price")
        if history:
            out["times_bought"], out["last_bought"] = len(history["dates"]), history["dates"][0]
            if history["paid"] and price and abs(price - history["paid"]) >= max(1.0, 0.1 * history["paid"]):
                out["price_last_time"] = history["paid"]
        unit = money(product.get("unit_price"))
        same = [h for h in hits if h["id"] != product["id"] and h.get("available", True) and unit and money(h.get("unit_price"))
                and h.get("unit") == product.get("unit") and h.get("category") == product.get("category") and fits(query, h)]
        if same:
            best = min(same, key=lambda h: money(h["unit_price"]))
            if money(best["unit_price"]) <= CHEAPER * unit:
                out["cheaper_alternative"] = {**self.short(best), "price_per_" + best["unit"]: money(best["unit_price"])}
                out["price_per_" + product["unit"]] = unit
        return out

    def choices(self, query, hits, n=4):
        there = [h for h in hits if h.get("available", True)]
        exact = [h for h in there if fits(query, h)]
        return [self.short(h) for h in (exact or there)[:n]]

    # ---- the tools

    def cart(self):
        return self.helper.call("get_cart", store="nemlig")

    def nemlig_add(self, items):
        added, unsure, wanted = [], [], collections.Counter()
        for item in items[:20]:
            name, n = str(item.get("name") or "").strip(), max(1, min(50, int(item.get("quantity") or 1)))
            if item.get("product_id"):                     # the user has chosen
                wanted[str(item["product_id"])] += n
                added.append({"product_id": str(item["product_id"]), "name": name, "quantity": n})
                continue
            product, history, hits, _ = self.find(name)
            if product and product.get("available", True):
                wanted[product["id"]] += n
                added.append({**self.describe(name, product, history, hits), "quantity": n})
            elif history:
                unsure.append({"asked_for": name, "why": "the usual one cannot be bought right now", "usual": history["name"],
                               "choices": self.choices(name, hits)})
            else:
                known = self.bought()                      # 'kaffe' and the coffee's name does not say so: a guess, so ask
                maybe = next((h for h in hits[:10] if h["id"] in known and h.get("available", True)), None)
                found = self.choices(name, hits)
                unsure.append({"asked_for": name, "why": "never bought under that name" if found else "not found at nemlig.com",
                               **({"bought_before_maybe_this": self.short(maybe)} if maybe else {}), "choices": found})
        out = {}
        if wanted:
            there = collections.Counter()
            for ln in self.cart()["lines"]:
                there[ln["product_id"]] += ln["quantity"]
            done = self.helper.call("set_cart_quantities", store="nemlig",
                                    items={i: there[i] + n for i, n in wanted.items()})
            now = {r["product_id"]: r for r in done["results"]}
            for a in added:
                r = now.get(a["product_id"], {})
                if not r.get("ok"):
                    a["failed"] = r.get("message") or "nemlig.com did not accept it"
                elif there[a["product_id"]]:
                    a["in_basket_now"] = r.get("applied")
            out["added"] = [a for a in added if "failed" not in a]
            out["not_added"] = [a for a in added if "failed" in a]
            out["basket_total"] = money(done["cart"].get("total"))
        out["ask_the_user"] = unsure
        return {k: v for k, v in out.items() if v not in ([], None)}

    def nemlig_look_up(self, name):
        product, history, hits, others = self.find(name)
        out = {}
        if product:
            out["usual"] = self.describe(name, product, history, hits)
        elif history:
            out["usual"] = {"name": history["name"], "last_bought": history["dates"][0], "sold_out": True}
        if others:
            out["also_bought"] = [{"name": b["name"], "last_bought": b["dates"][0], "times_bought": len(b["dates"])} for b in others[:3]]
        out["others"] = [c for c in self.choices(name, hits, 5) if not product or c["product_id"] != product["id"]]
        return out

    def nemlig_basket(self):
        c = self.cart()
        out = {"items": [{"name": ln["name"], "quantity": ln["quantity"], "price": money(ln["line_total"])} for ln in c["lines"]],
               "total": money(c.get("total")), "warnings": c.get("warnings")}
        if c["lines"] and c.get("minimum_met") is False:
            out["minimum_order"] = money(c.get("minimum_order"))
        return {k: v for k, v in out.items() if v not in (None, []) or k == "items"}

    def nemlig_set_quantity(self, name, quantity):
        lines = self.cart()["lines"]
        match = [ln for ln in lines if ln["name"].casefold() == name.casefold()] or [ln for ln in lines if has_all(name, ln["name"])]
        found = {ln["product_id"]: ln["name"] for ln in match}
        if len(found) != 1:
            return {"changed": False, "why": "several fit" if found else "not in the basket",
                    "in_basket": list(found.values()) or [ln["name"] for ln in lines]}
        (i, full), = found.items()
        quantity = max(0, min(50, int(quantity)))
        done = self.helper.call("set_cart_quantities", store="nemlig", items={i: quantity})
        r = done["results"][0]
        if not r.get("ok"):
            return {"changed": False, "name": full, "why": r.get("message")}
        return {"changed": True, "name": full, "quantity": quantity, "basket_total": money(done["cart"].get("total"))}

    def nemlig_offers(self):
        found = self.helper.call("list_offers", stores=["nemlig"], timeout=40).get("nemlig")
        if isinstance(found, dict):
            raise ShopError(plain(found.get("error")))
        found = [p for p in found or [] if p.get("available", True)]
        known = self.bought()
        yours = sorted((p for p in found if p["id"] in known), key=lambda p: -len(known[p["id"]]["dates"]))
        rest = [p for p in found if p["id"] not in known and p.get("on_offer")]
        return {"you_usually_buy": [self.short(p) for p in yours[:8]], "others": [self.short(p) for p in rest[:6]]}

    def call(self, name, args):
        try:
            return getattr(self, name)(**args)
        except ShopError as e:
            return {"error": str(e), "note": "Nothing more was done. Tell the user in one short sentence."}
        except Exception as e:                             # a changed answer from the shop must not end the conversation
            return {"error": f"{type(e).__name__}: {str(e)[:200]}", "note": "Check nemlig_basket before you say anything was added."}
