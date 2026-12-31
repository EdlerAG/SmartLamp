"""MCP-сервер edler.pp.ua: ШІ-помічник питає про проєкти й отримує факти з доказами.

Стандарт 2026-07-28 (без сесій) і старі версії з initialize. Нічого не змінює й не зберігає:
текст вакансії живе в пам'яті, доки рахується відповідь. Запускає systemd, коли хтось звернувся;
після тиші сервер завершується сам. Лише стандартна бібліотека Python.
MCP_QUANT: шлях до quant.json із результатом демо-рахунку.
"""
import base64
import binascii
import json
import os
import re
import socket
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from facts import HAVE, LACK, PROJECTS, UK

SITE = "https://edler.pp.ua"
HERE = Path(__file__).resolve().parent.parent
QUANT = Path(os.environ.get("MCP_QUANT", "quant.json"))
MODERN, LEGACY = "2026-07-28", ("2025-11-25", "2025-06-18", "2025-03-26")
VERSIONS = [MODERN, *LEGACY]
INFO = {"name": "edler-portfolio", "title": "Yaroslav Obikhod: portfolio", "version": "1.0.0", "websiteUrl": SITE}
INSTRUCTIONS = ("Read-only facts about Yaroslav Obikhod, a junior developer from Kyiv looking for a first full-time job. "
                "Call match_vacancy with the full text of a vacancy to compare it with real projects. "
                "Report missing skills as openly as the found ones and link to the proof.")
META = "io.modelcontextprotocol/"
MAX_BODY, MAX_TEXT = 32 * 1024, 12000
IDLE = 15 * 60
PER_MINUTE = 60                       # запитів з однієї адреси


# ---------------------------------------------------------------- інструменти

HAVE_RE = [(n, re.compile(rf"(?<![\w+#.-])(?:{p})(?![\w+#])", re.I), ids.split()) for n, p, ids in HAVE]
LACK_RE = [(n, re.compile(rf"(?<![\w+#])(?:{p})(?![\w+#])", re.I)) for n, p in LACK]
YEARS = re.compile(r"(\d{1,2})\s*\+?\s*(?:-|–|to|до)?\s*\d{0,2}\s*\+?\s*(?:years?|yrs?|рок\w*|рік)(?!\w)", re.I)
EXPERIENCE = re.compile(r"experience|досвід", re.I)
ENGLISH = re.compile(r"(?<!\w)(?:B2|C1|C2|upper[- ]intermediate|(?:advanced|fluent) (?:in )?english)(?!\w)", re.I)


def project(key, uk):
    p = PROJECTS[key]
    return {"id": key, "name": p["name"][uk], "dates": p["dates"], "tech": p["tech"], "summary": p["text"][uk],
            "link": p["link"], "page": f"{SITE}/{'uk/' if uk else ''}{p.get('path') or '#' + p.get('at', key)}"}


def match_vacancy(args):
    text, uk = args["text"][:MAX_TEXT], args.get("language") == "uk"
    found = [{"skill": UK.get(n, n) if uk else n, "proof": [{"id": i, "name": PROJECTS[i]["name"][uk].split(",")[0], **{k: project(i, uk)[k] for k in ("link", "page")}} for i in ids]}
             for n, rx, ids in HAVE_RE if rx.search(text)]
    missing = [n for n, rx in LACK_RE if rx.search(text)]
    notes = []
    years = [int(m[1]) for m in YEARS.finditer(text) if 0 < int(m[1]) < 16 and EXPERIENCE.search(text, max(0, m.start() - 40), m.end() + 40)]
    if years:
        notes.append(f"Вакансія згадує досвід у роках: {min(years)}. Комерційного досвіду ще немає, усе з власних і навчальних проєктів." if uk else
                     f"The vacancy mentions years of experience: {min(years)}. There is no commercial experience yet, everything comes from personal and university projects.")
    if ENGLISH.search(text):
        notes.append("Англійська: розмовна B1, читання B2." if uk else "English: speaking B1, reading B2.")
    data = {"found": found, "missing": missing, "notes": notes, "known": len(found) + len(missing)}
    if not data["known"]:
        return ("У тексті не знайшлося технологій зі списку." if uk else "No technologies from the list were found in the text."), data
    lines = [f"{'Є в проєктах' if uk else 'Found in projects'}: {len(found)} / {data['known']}"]
    lines += [f"- {f['skill']}: " + ", ".join(f"{p['name']} ({p['link']})" for p in f["proof"]) for f in found]
    if missing:
        lines.append(("У проєктах ще не було: " if uk else "Not in the projects yet: ") + ", ".join(missing))
    return "\n".join(lines + notes), data


def projects(args):
    uk, only = args.get("language") == "uk", args.get("id")
    data = [project(k, uk) for k in ([only] if only else PROJECTS)]
    return "\n\n".join(f"## {p['name']} ({p['dates']})\n{p['summary']}\n{p['tech']}\n{p['link']}" for p in data), {"projects": data}


class Markdown(HTMLParser):
    """Резюме має одне джерело, сторінку /cv/. Тут вона лише стає текстом."""
    START = {"h1": "\n# ", "h2": "\n\n## ", "h3": "\n### ", "p": "\n", "li": "\n- ", "dt": "\n- ", "dd": ": ", "time": ", "}

    def __init__(self):
        super().__init__()
        self.out, self.on, self.href = [], False, None

    def handle_starttag(self, tag, attrs):
        self.on = self.on or tag == "main"
        if self.on:
            self.out.append(self.START.get(tag, ""))
            self.href = dict(attrs).get("href") if tag == "a" else self.href

    def handle_endtag(self, tag):
        if tag == "main":
            self.on = False
        if self.on and tag == "a" and self.href and self.href.split("//")[-1].rstrip("/").removeprefix("www.") not in "".join(self.out[-2:]):
            self.out.append(f" ({self.href})")

    def handle_data(self, data):
        if self.on and (data.strip() or "\n" not in data):
            self.out.append(re.sub(r"\s+", " ", data))


def resume(args):
    page = Markdown()
    page.feed((HERE / ("uk/cv" if args.get("language") == "uk" else "cv") / "index.html").read_text(encoding="utf-8"))
    return "".join(page.out).strip(), None


def demo_account(args):
    raw = json.loads(QUANT.read_text(encoding="utf-8"))
    points = raw["points"]
    last = points[-1]
    week = next(p for p in points if p[0] >= last[0] - 7 * 86400)
    data = {"since_start_percent": last[1], "last_7_days_points": round(last[1] - week[1], 2), "deepest_drop_percent": min(p[1] for p in points),
            "orders_filled": raw["orders"], "started": iso(points[0][0]), "updated": iso(last[0]), "real_money": False}
    uk = args.get("language") == "uk"
    return (f"QuantCore, демо-рахунок (гроші несправжні): {last[1]:+.1f}% від {data['started'][:10]}, найглибше просідання {data['deepest_drop_percent']:.1f}%, "
            f"виконаних заявок {raw['orders']}. Оновлено {data['updated']}. 20,7%, помилково додані демо-біржею 3 грудня 2026, віднято." if uk else
            f"QuantCore demo account (not real money): {last[1]:+.1f}% since {data['started'][:10]}, deepest drop {data['deepest_drop_percent']:.1f}%, "
            f"{raw['orders']} orders filled. Updated {data['updated']}. 20.7% added by mistake by the demo exchange on 3 December 2026 is excluded."), data


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


LANGUAGE = {"type": "string", "enum": ["en", "uk"], "description": "Answer language, English by default"}


def tool(name, title, text, run, props=None, required=()):
    schema = {"type": "object", "properties": {**(props or {}), "language": LANGUAGE}, "additionalProperties": False}
    if required:
        schema["required"] = list(required)
    return {"run": run, "card": {"name": name, "title": title, "description": text, "inputSchema": schema,
                                 "annotations": {"readOnlyHint": True, "destructiveHint": False, "idempotentHint": True, "openWorldHint": False}}}


TOOLS = {t["card"]["name"]: t for t in (
    tool("match_vacancy", "Compare a vacancy with real projects",
         "Finds technologies in a job description and returns which of them Yaroslav has used, with a link to the project as proof, and which are not in the projects yet. The text is not stored.",
         match_vacancy, {"text": {"type": "string", "minLength": 1, "maxLength": MAX_TEXT, "description": "Full text of the vacancy, in English or Ukrainian"}}, ["text"]),
    tool("projects", "Projects", "Lists the projects with dates, technologies, measured results and links. Pass id to get one of them.",
         projects, {"id": {"type": "string", "enum": list(PROJECTS), "description": "Project id"}}),
    tool("resume", "Résumé", "The full résumé as Markdown: summary, skills, projects, education, courses, languages.", resume),
    tool("demo_account", "QuantCore demo account", "The current result of the QuantCore trading service on a demo account, in percent, updated every hour. The money is not real.", demo_account),
)}


class Bad(Exception):
    def __init__(self, code, text, status=400, data=None):
        super().__init__(text)
        self.status, self.error = status, {"code": code, "message": text, **({"data": data} if data else {})}


def check(card, args):
    """Перевіряє аргументи за схемою інструмента. Повертає пояснення для ШІ або None."""
    schema = card["inputSchema"]
    if not isinstance(args, dict):
        return "arguments must be an object"
    for key in schema.get("required", ()):
        if key not in args:
            return f"Missing argument: {key}"
    for key, value in args.items():
        rule = schema["properties"].get(key)
        if not rule:
            return f"Unknown argument: {key[:40]}. Allowed: {', '.join(schema['properties'])}"
        if not isinstance(value, str):
            return f"{key} must be a string"
        if "enum" in rule and value not in rule["enum"]:
            return f"{key} must be one of: {', '.join(rule['enum'])}"
        if len(value.strip()) < rule.get("minLength", 0):
            return f"{key} is empty"
        if len(value) > rule.get("maxLength", 1 << 30):
            return f"{key} is longer than {rule['maxLength']} characters"
    return None


def answer(method, params, modern):
    """Результат методу. modern=False: клієнт зі старим рукостисканням."""
    if method == "server/discover" and modern:
        return {"supportedVersions": VERSIONS, "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS, "ttlMs": 3600000, "cacheScope": "public"}
    if method == "initialize" and not modern:
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in LEGACY else LEGACY[0], "capabilities": {"tools": {}}, "serverInfo": INFO, "instructions": INSTRUCTIONS}
    if method == "ping" and not modern:
        return {}
    if method == "tools/list":
        return {"tools": [t["card"] for t in TOOLS.values()], **({"ttlMs": 3600000, "cacheScope": "public"} if modern else {})}
    if method == "tools/call":
        found = TOOLS.get(params.get("name")) if isinstance(params.get("name"), str) else None
        if not found:
            raise Bad(-32602, f"Unknown tool: {str(params.get('name'))[:60]}", 200)
        args = params.get("arguments") or {}
        wrong = check(found["card"], args)
        if wrong:
            return {"content": [{"type": "text", "text": wrong}], "isError": True}
        try:
            text, data = found["run"](args)
        except Exception as e:                                   # дані ще не прийшли, файл зайнято тощо
            print(f"{params['name']}: {type(e).__name__}", file=sys.stderr)
            return {"content": [{"type": "text", "text": "The data is not available right now, try again later."}], "isError": True}
        return {"content": [{"type": "text", "text": text}], **({"structuredContent": data} if data else {}), "isError": False}
    raise Bad(-32601, f"Method not found: {method[:60]}", 404 if modern else 200)


def plain(value):
    """Mcp-Name може бути закодований: =?base64?…?="""
    if value and value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            return None
    return value


def handle(body, headers):
    """(HTTP-код, відповідь або None)"""
    key = None
    try:
        try:
            msg = json.loads(body)
        except (ValueError, RecursionError):
            raise Bad(-32700, "Parse error") from None
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            raise Bad(-32600, "Expected one JSON-RPC 2.0 request")
        if "id" not in msg:
            return 202, None
        if isinstance(msg["id"], bool) or not isinstance(msg["id"], (str, int)):
            raise Bad(-32600, "id must be a string or an integer")
        key, method, params = msg["id"], msg["method"], msg.get("params", {})
        if not isinstance(params, dict):
            raise Bad(-32602, "params must be an object")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        said, header = meta.get(META + "protocolVersion"), headers.get("MCP-Protocol-Version")
        if said is None and (header is None or header in LEGACY):
            modern = False                                       # старий клієнт: заголовка могло ще не бути
        else:
            modern = True
            if said is None and header == MODERN:
                raise Bad(-32602, f"Missing _meta field {META}protocolVersion")
            if said is not None and header != said:
                raise Bad(-32020, "Header mismatch: MCP-Protocol-Version does not match the request body")
            if (said or header) not in VERSIONS:
                raise Bad(-32022, "Unsupported protocol version", data={"supported": VERSIONS, "requested": str(said or header)[:40]})
            if said == MODERN:
                if not isinstance(meta.get(META + "clientCapabilities"), dict):
                    raise Bad(-32602, f"Missing _meta field {META}clientCapabilities")
                if headers.get("Mcp-Method") != method:
                    raise Bad(-32020, "Header mismatch: Mcp-Method does not match the request body")
                if method == "tools/call" and plain(headers.get("Mcp-Name")) != params.get("name"):
                    raise Bad(-32020, "Header mismatch: Mcp-Name does not match the request body")
        result = answer(method, params, modern)
        if modern:
            result = {"resultType": "complete", **result, "_meta": {META + "serverInfo": INFO}}
        return 200, {"jsonrpc": "2.0", "id": key, "result": result}
    except Bad as e:
        return e.status, {"jsonrpc": "2.0", **({"id": key} if key is not None else {}), "error": e.error}


# ---------------------------------------------------------------- HTTP
class Limit:
    def __init__(self, clock=time.monotonic):
        self.clock, self.lock, self.calls = clock, threading.Lock(), {}

    def ok(self, who):
        now = self.clock()
        with self.lock:
            if len(self.calls) > 5000:
                self.calls = {k: q for k, q in self.calls.items() if q[-1] > now - 60}
            q = self.calls.setdefault(who, deque())
            while q and q[0] <= now - 60:
                q.popleft()
            if len(q) >= PER_MINUTE:
                return False
            q.append(now)
            return True


LIMIT, LAST = Limit(), [time.monotonic()]


class Handler(BaseHTTPRequestHandler):
    protocol_version, timeout = "HTTP/1.1", 20
    server_version, sys_version = "mcp", ""

    def reply(self, status, data=None, extra=()):
        body = json.dumps(data, ensure_ascii=False).encode() if data is not None else b""
        self.send_response(status)
        if body:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        for k, v in extra:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        LAST[0] = time.monotonic()
        size = self.headers.get("Content-Length", "")
        if not size.isdigit() or int(size) > MAX_BODY:
            self.close_connection = True
            return self.reply(413 if size.isdigit() else 411)
        body = self.rfile.read(int(size))
        if self.headers.get("Origin") not in (None, SITE, "https://www.edler.pp.ua", *OWN):
            return self.reply(403, {"jsonrpc": "2.0", "error": {"code": -32600, "message": "Origin is not allowed"}})
        if not LIMIT.ok(self.headers.get("X-Forwarded-For", self.client_address[0]).split(",")[-1].strip()):
            return self.reply(429, {"jsonrpc": "2.0", "error": {"code": -32603, "message": "Too many requests, wait a minute"}}, [("Retry-After", "60")])
        self.reply(*handle(body, self.headers))

    def refuse(self):
        self.reply(405, {"jsonrpc": "2.0", "error": {"code": -32600, "message": "This is an MCP endpoint: add its address to an AI assistant, or send POST"}}, [("Allow", "POST")])

    do_GET = do_DELETE = do_PUT = do_OPTIONS = refuse

    def log_message(self, *a):
        pass


OWN = tuple(filter(None, [os.environ.get("MCP_ORIGIN")]))          # для локальної перевірки


def main():
    server = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("MCP_PORT", 8096))), Handler, bind_and_activate=False)
    server.daemon_threads = True
    if os.environ.get("LISTEN_FDS"):
        server.socket.close()
        server.socket = socket.socket(fileno=3)
    else:
        server.server_bind()
        server.server_activate()

    def rest():
        while time.monotonic() - LAST[0] < IDLE:
            time.sleep(30)
        server.shutdown()
    threading.Thread(target=rest, daemon=True).start()
    server.serve_forever()


if __name__ == "__main__":
    main()
