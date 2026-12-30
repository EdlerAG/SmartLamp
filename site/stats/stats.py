"""Статистика edler.pp.ua: рахує відвідування і пише про них у Telegram.

Без cookies. IP-адреса живе лише в пам'яті, змішана з випадковим ключем, який
щодня змінюється: так видно, що це той самий відвідувач. На диск вона не потрапляє.
Працює, лише коли треба: systemd запускає її, щойно хтось зайшов на сайт, і раз на
добу заради звіту. Після пів години тиші вона завершується сама.
Лише стандартна бібліотека Python. Налаштування через змінні середовища:
STATS_DB, STATS_ENV (файл із TG_BOT_TOKEN і TG_ADMIN_ID).
"""
import hashlib
import json
import os
import re
import secrets
import socket
import sqlite3
import sys
import threading
import time
import urllib.request
from collections import Counter
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from zoneinfo import ZoneInfo

KYIV = ZoneInfo("Europe/Kyiv")
PROJECTS = {"smartlamp": "лампа", "hems": "HEMS", "iron": "паяльник", "quantcore": "QuantCore",
            "storage": "розподілене сховище", "drones": "дрони", "more": "ще код", "about": "про мене"}
ACTIONS = {"lamp": "клацали лампу", "plan": "вимикали світло в HEMS", "play": "вмикали паяльник", "joint": "запаяли плату",
           "cluster": "ламали сховище", "field": "планували обліт", "match": "перевіряли вакансію", "mcp": "копіювали адресу MCP", "cv": "відкрили резюме", "pdf": "завантажили PDF",
           "github": "перейшли на GitHub", "linkedin": "перейшли в LinkedIn"}
EVENTS = {"open", "bye", *PROJECTS, *ACTIONS}
SOURCES = (("linkedin", "LinkedIn"), ("lnkd.in", "LinkedIn"), ("github", "GitHub"), ("google", "Google"),
           ("t.me", "Telegram"), ("telegram", "Telegram"), ("edler.pp.ua", "сайту лампи"))
ROBOTS = re.compile(r"bot|crawl|spider|preview|headless|lighthouse|python|curl", re.I)
IDLE = 5 * 60            # стільки тиші, і відвідування закінчилося
SAME = 30 * 60           # повернулися раніше: це те саме відвідування
MAX_VISITS = 2000        # за день, щоб ніхто не забив диск
MAX_NOTES = 10           # повідомлень про посилання за день
KEEP = 366 * 86400


def plural(n, one, few, many):
    if n % 10 == 1 and n % 100 != 11:
        return f"{n} {one}"
    return f"{n} {few if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else many}"


def source(host):
    host = str(host or "").lower()[:100]
    if not re.fullmatch(r"[a-z0-9.-]+", host):
        return ""
    return next((name for part, name in SOURCES if part in host), host.removeprefix("www."))


class Stats:
    def __init__(self, path, send, clock=time.time):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS visits(id INTEGER PRIMARY KEY, started REAL, last REAL, tag TEXT,
                source TEXT, phone INTEGER, seen TEXT, told INTEGER DEFAULT 0);
            CREATE INDEX IF NOT EXISTS by_start ON visits(started);
            CREATE TABLE IF NOT EXISTS notes(name TEXT PRIMARY KEY, value TEXT);""")
        self.send, self.clock, self.lock = send, clock, threading.Lock()
        self.people, self.day, self.salt, self.count = {}, None, b"", 0
        self.born, self.latest = clock(), 0

    # ------------------------------------------------------------ відвідування
    def event(self, ip, agent, data):
        """Повертає True, якщо подію зараховано."""
        e, tag = str(data.get("e")), str(data.get("v") or "").strip().lower()
        if e not in EVENTS or not agent or ROBOTS.search(agent):
            return False
        if not re.fullmatch(r"[\w-]{1,40}", tag):
            tag = ""
        if e == "open" and "/cv" in str(data.get("p")):
            e = "cv"
        now = self.clock()
        with self.lock:
            day = datetime.fromtimestamp(now, KYIV).date()
            if day != self.day:
                self.day, self.salt, self.count = day, secrets.token_bytes(16), 0
                self.people.clear()
            who = hashlib.blake2b(f"{ip}|{agent}".encode(), key=self.salt).digest()
            visit = self.people.get(who)
            if not visit or now - visit["last"] > SAME or (tag and tag != visit["tag"]):
                if e == "bye" or self.count >= MAX_VISITS:
                    return False
                self.count += 1
                phone = int(bool(re.search("mobi|android|iphone", agent, re.I)))
                cur = self.db.execute("INSERT INTO visits(started,last,tag,source,phone,seen) VALUES(?,?,?,?,?,'')",
                                      (now, now, tag, source(data.get("r")), phone))
                visit = self.people[who] = {"id": cur.lastrowid, "last": now, "tag": tag, "seen": []}
            visit["last"] = self.latest = now
            if e not in ("open", "bye") and e not in visit["seen"]:
                visit["seen"].append(e)
            self.db.execute("UPDATE visits SET last=?, seen=? WHERE id=?", (now, " ".join(visit["seen"]), visit["id"]))
            self.db.commit()
        return True

    def idle(self):
        """Пора завершуватися: пів години ніхто не заходив або запуск був лише заради звіту."""
        return self.clock() - (self.latest + SAME if self.latest else self.born + 50) > 0

    # ------------------------------------------------------------ повідомлення
    def tick(self):
        now = self.clock()
        local = datetime.fromtimestamp(now, KYIV)
        with self.lock:
            midnight = local.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
            told = self.db.execute("SELECT count(*) FROM visits WHERE told=1 AND started>=?", (midnight,)).fetchone()[0]
            ended = self.db.execute("SELECT id,started,last,tag,phone,seen FROM visits WHERE tag<>'' AND told=0 AND last<?"
                                    " ORDER BY id LIMIT ?", (now - IDLE, max(0, MAX_NOTES - told))).fetchall()
        for row in ended:
            if not self.send(self.visit_text(*row[1:])):
                return
            self.mark("UPDATE visits SET told=1 WHERE id=?", row[0])
        self.report(local)

    def mark(self, sql, *args):
        with self.lock:
            self.db.execute(sql, args)
            self.db.commit()

    @staticmethod
    def visit_text(started, last, tag, phone, seen):
        seen, spent = seen.split(), round((last - started) / 60)
        lines = [f"🔗 Відкрили посилання «{tag}»",
                 f"{datetime.fromtimestamp(started, KYIV):%d.%m о %H:%M}, {'з телефона' if phone else 'з комп’ютера'}, "
                 + (f"приблизно {spent} хв" if spent else "менше хвилини")]
        projects = [PROJECTS[x] for x in seen if x in PROJECTS]
        if projects:
            lines.append("Дивилися: " + ", ".join(projects))
        did = [ACTIONS[x] for x in seen if x in ACTIONS]
        if did:
            lines.append("Ще " + ", ".join(did))
        return "\n".join(lines)

    def report(self, local):
        """Щопонеділка після 10:00, за минулі понеділок-неділю. Пропущений надішле пізніше."""
        monday = (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
        if local < monday.replace(hour=10):
            return
        with self.lock:
            done = self.db.execute("SELECT value FROM notes WHERE name='report'").fetchone()
        week = monday.date().isoformat()
        if done and done[0] >= week:
            return
        if done and not self.send(self.week_text(monday - timedelta(days=7), monday)):
            return
        # найперший запуск: минулого тижня ще нічого не рахували
        self.mark("INSERT OR REPLACE INTO notes VALUES('report',?)", week)
        self.mark("DELETE FROM visits WHERE started<?", self.clock() - KEEP)

    def week_text(self, start, end):
        with self.lock:
            rows = self.db.execute("SELECT tag,source,seen FROM visits WHERE started>=? AND started<?",
                                   (start.timestamp(), end.timestamp())).fetchall()
        head = f"📊 Сайт за тиждень, {start:%d.%m} – {end - timedelta(days=1):%d.%m}"
        if not rows:
            return head + "\nВідвідувань не було."
        seen = Counter(x for r in rows for x in r[2].split())
        froms = Counter(r[1] for r in rows if r[1]).most_common(4)
        tags = Counter(r[0] for r in rows if r[0]).most_common(10)
        lines = [head, plural(len(rows), "відвідування", "відвідування", "відвідувань")
                 + "".join(f", {n} з {name}" for name, n in froms)]
        top = [(PROJECTS[k], n) for k, n in seen.most_common() if k in PROJECTS][:3]
        if top:
            lines.append("Найчастіше дивилися: " + ", ".join(f"{name} {n}" for name, n in top))
        did = [f"{ACTIONS[k]} {n}" for k, n in seen.most_common() if k in ACTIONS]
        if did:
            lines.append("Також: " + ", ".join(did))
        if tags:
            lines.append("Посилання: " + ", ".join(f"{name} {n}" for name, n in tags))
        return "\n".join(lines)


def telegram(env_file):
    def send(text, quiet=False):
        try:
            with open(env_file, encoding="utf-8") as f:
                env = dict(line.strip().split("=", 1) for line in f if "=" in line and not line.startswith("#"))
            get = lambda k: env[k].strip().strip("'\"")
            body = json.dumps({"chat_id": get("TG_ADMIN_ID"), "text": text, "disable_notification": quiet}).encode()
            req = urllib.request.Request(f"https://api.telegram.org/bot{get('TG_BOT_TOKEN')}/sendMessage", body,
                                         {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=15) as r:
                return r.status == 200
        except Exception as err:      # адреса містить ключ бота, тому пишемо лише вид помилки
            print("Telegram:", type(err).__name__, file=sys.stderr, flush=True)
            return False
    return send


def server(stats, listener):
    class Handler(BaseHTTPRequestHandler):
        timeout = 10

        def do_POST(self):
            size = self.headers.get("Content-Length", "")
            ok = self.path == "/seen" and size.isdigit() and int(size) <= 600 \
                and self.headers.get("Sec-Fetch-Site", "same-origin") == "same-origin"
            if ok:
                try:
                    data = json.loads(self.rfile.read(int(size)))
                    ip = self.headers.get("X-Forwarded-For", "").split(",")[-1].strip()
                    if isinstance(data, dict):
                        stats.event(ip, self.headers.get("User-Agent", "")[:300], data)
                except ValueError:
                    pass
            self.send_response(204)
            self.send_header("Connection", "close")
            self.end_headers()

        def log_message(self, *args):
            pass

    srv = ThreadingHTTPServer(listener.getsockname(), Handler, bind_and_activate=False)
    srv.socket.close()
    srv.socket = listener
    return srv


def main():
    stats = Stats(os.environ["STATS_DB"], telegram(os.environ["STATS_ENV"]))
    if sys.argv[1:] == ["--test"]:
        sys.exit(not stats.send("✅ Статистику сайту ввімкнено. Звіт приходитиме щопонеділка о 10:00."))
    srv = server(stats, socket.socket(fileno=3))          # порт відкриває systemd, edler-stats.socket
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    while not stats.idle():
        try:
            stats.tick()
        except Exception as err:
            print("Помилка:", type(err).__name__, err, file=sys.stderr, flush=True)
        time.sleep(30)
    srv.shutdown()


if __name__ == "__main__":
    main()
