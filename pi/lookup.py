"""Look-it-up tools for Jarvis, so facts come from a source and not from the model's memory.

All four are free and need no key or account:
- wikipedia:      the opening of the best matching articles, Danish Wikipedia first, English as a fallback
- health_info:    plain-language health topics from MedlinePlus (US National Library of Medicine), in English
- calculate:      arithmetic done here on the Pi
- exchange_rate:  the European Central Bank's daily reference rates (through frankfurter.dev)
Only the search words leave the house.
"""
import ast
import html
import json
import math
import operator
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

AGENT = {"User-Agent": "jarvis-speaker/1.0 (home voice assistant)"}

DECLARATIONS = [
    {
        "name": "wikipedia",
        "description": "Look a subject up in Wikipedia and get the opening of the best matching articles. Use it to check "
                       "facts before you answer: people, places, history, science, dates, numbers, how something works. "
                       "Search with the name of the thing, not with the whole question.",
        "parameters": {"type": "OBJECT", "required": ["query"], "properties": {
            "query": {"type": "STRING", "description": "Name of the subject, e.g. 'Storebæltsbroen' or 'Marie Curie'"},
            "language": {"type": "STRING", "enum": ["da", "en"],
                         "description": "da (default) or en. English has more and longer articles: use it when Danish gives too little."},
        }},
    },
    {
        "name": "health_info",
        "description": "Look up a health subject (an illness, a symptom, a treatment, a medicine) in MedlinePlus from the "
                       "US National Library of Medicine. Use it for every health question instead of answering from "
                       "memory. Search in English. The answer is general information, not a diagnosis.",
        "parameters": {"type": "OBJECT", "required": ["query"], "properties": {
            "query": {"type": "STRING", "description": "The subject in English, e.g. 'migraine' or 'ibuprofen'"},
        }},
    },
    {
        "name": "calculate",
        "description": "Work out arithmetic exactly. Use it for anything beyond a trivial sum: percentages, unit "
                       "conversions, prices, dates in days. Functions: sqrt, round, abs, min, max, log, sin, cos, tan; "
                       "constants pi and e.",
        "parameters": {"type": "OBJECT", "required": ["expression"], "properties": {
            "expression": {"type": "STRING", "description": "e.g. '1249 * 0.8' or 'sqrt(2) * 150'"},
        }},
    },
    {
        "name": "exchange_rate",
        "description": "Convert an amount between currencies with the European Central Bank's latest daily rate.",
        "parameters": {"type": "OBJECT", "required": ["amount", "from_currency", "to_currency"], "properties": {
            "amount": {"type": "NUMBER"},
            "from_currency": {"type": "STRING", "description": "Three-letter code, e.g. 'EUR'"},
            "to_currency": {"type": "STRING", "description": "Three-letter code, e.g. 'DKK'"},
        }},
    },
]
NAMES = {d["name"] for d in DECLARATIONS}


def fetch(url, params):
    req = urllib.request.Request(url + "?" + urllib.parse.urlencode(params), headers=AGENT)
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read()


def wikipedia(query, language="da"):
    def search(lang):
        data = json.loads(fetch(f"https://{lang}.wikipedia.org/w/api.php", {
            "action": "query", "format": "json", "generator": "search", "gsrsearch": query, "gsrlimit": 3,
            "prop": "extracts", "exintro": 1, "explaintext": 1, "exchars": 1200}))
        pages = sorted((data.get("query") or {}).get("pages", {}).values(), key=lambda p: p.get("index", 99))
        return [{"title": p["title"], "text": " ".join((p.get("extract") or "").split())} for p in pages if p.get("extract")]
    lang = language if language in ("da", "en") else "da"
    hits = search(lang)
    if not hits and lang == "da":
        lang, hits = "en", search("en")
    if not hits:
        return {"found": False, "note": "no article matched: try the name of the thing itself, or English"}
    return {"found": True, "source": f"Wikipedia ({lang})", "articles": hits}


def plain(text):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", html.unescape(text or ""))).split())


def health_info(query):
    root = ET.fromstring(fetch("https://wsearch.nlm.nih.gov/ws/query", {"db": "healthTopics", "term": query, "retmax": 2}))
    topics = []
    for doc in root.iter("document"):
        field = {c.get("name"): c.text for c in doc.findall("content")}
        topics.append({"title": plain(field.get("title")), "summary": plain(field.get("FullSummary"))[:1800], "url": doc.get("url")})
    if not topics:
        return {"found": False, "note": "no health topic matched: search for the illness or medicine by its English name"}
    return {"found": True, "source": "MedlinePlus, US National Library of Medicine", "topics": topics,
            "note": "general information, not a diagnosis: say so briefly, and send the user to their own doctor "
                    "(or 112 when it sounds urgent) for anything about their own case"}


OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
       ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
       ast.USub: operator.neg, ast.UAdd: operator.pos}
FUNCS = {"sqrt": math.sqrt, "round": round, "abs": abs, "min": min, "max": max, "log": math.log, "log10": math.log10,
         "sin": math.sin, "cos": math.cos, "tan": math.tan}
CONSTS = {"pi": math.pi, "e": math.e}


def evaluate(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in OPS:
        a, b = evaluate(node.left), evaluate(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 200 or abs(a) > 1e6):
            raise ValueError("too large a power")
        return OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in OPS:
        return OPS[type(node.op)](evaluate(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCS and not node.keywords:
        return FUNCS[node.func.id](*[evaluate(x) for x in node.args])
    if isinstance(node, ast.Name) and node.id in CONSTS:
        return CONSTS[node.id]
    raise ValueError("only numbers, + - * / // % **, brackets and the listed functions")


def calculate(expression):
    text = str(expression).replace("^", "**").replace(",", ".").replace("×", "*").replace("÷", "/")
    value = evaluate(ast.parse(text, mode="eval").body)
    return {"expression": text, "result": round(value, 6) if isinstance(value, float) else value}


def exchange_rate(amount, from_currency, to_currency):
    a, b = str(from_currency).upper().strip(), str(to_currency).upper().strip()
    data = json.loads(fetch("https://api.frankfurter.dev/v1/latest", {"base": a, "symbols": b}))
    rate = data["rates"][b]
    return {"amount": amount, "from": a, "to": b, "rate": rate, "result": round(float(amount) * rate, 2),
            "rate_date": data["date"], "source": "European Central Bank reference rate"}


def call(name, args):
    """Run one tool by name. Never raises: the model gets the error as text."""
    try:
        return {"wikipedia": wikipedia, "health_info": health_info, "calculate": calculate,
                "exchange_rate": exchange_rate}[name](**args)
    except Exception as e:
        return {"error": f"{type(e).__name__}: {e}"}


if __name__ == "__main__":
    import sys
    print(json.dumps(call(sys.argv[1], json.loads(sys.argv[2])), ensure_ascii=False, indent=1))
