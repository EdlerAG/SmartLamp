"""Сторож сайту й сервера лампи: кожні п'ять хвилин перевіряє їх і пише в Telegram, лише коли щось зламалося або відновилося.

Про біду каже після двох невдач поспіль, щоб перезапуск служби не здавався аварією. Уночі пише без звуку.
Чи працює сам цей сервер, перевіряє GitHub: .github/workflows/watch.yml.
WATCH_STATE: файл, де він пам'ятає, про що вже сказав. STATS_ENV: файл із TG_BOT_TOKEN і TG_ADMIN_ID.
"""
import json
import os
import shutil
import socket
import ssl
import subprocess
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from stats import KYIV, telegram

SITE, LAMP = "https://edler.pp.ua", "https://lampa.edler.pp.ua"
SERVICES = ("smartlamp", "caddy", "edler-stats.socket", "edler-mcp.socket")
AGAIN = 24 * 3600                    # про те саме нагадуємо раз на добу


def fetch(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "edler-watch"}), timeout=15) as r:
        return r.geturl(), r.read(200_000).decode("utf-8", "replace")


def page(url, sign):
    def check():
        where, text = fetch(url)
        if where != url or sign not in text:
            return "відкривається не те, що треба"
    return check


def chart(now=time.time):
    hours = (now() - json.loads(fetch(SITE + "/result.json")[1])["points"][-1][0]) / 3600
    if hours > 4:
        return f"дані не оновлювалися {hours:.0f} год"


def certificate(host):
    def check():
        with socket.create_connection((host, 443), 15) as raw, ssl.create_default_context().wrap_socket(raw, server_hostname=host) as s:
            days = (ssl.cert_time_to_seconds(s.getpeercert()["notAfter"]) - time.time()) / 86400
        if days < 14:
            return f"закінчується через {days:.0f} дн., а сам не оновився"
    return check


def services():
    states = subprocess.run(["systemctl", "is-active", *SERVICES], capture_output=True, text=True, timeout=15).stdout.split()
    off = [name for name, state in zip(SERVICES, states) if state != "active"]
    if off or len(states) != len(SERVICES):
        return "не працює " + ", ".join(off or SERVICES)


def disk():
    d = shutil.disk_usage("/")
    if d.used / d.total > 0.9:
        return f"зайнято {d.used / d.total:.0%}"


CHECKS = {
    "Сайт edler.pp.ua": page(SITE + "/", 'id="quant-live"'),
    "Живі блоки сайту": page(SITE + "/js/result.js", "/result.json"),
    "Графік QuantCore": chart,
    "Сервер лампи": page(LAMP + "/health", '"ok"'),
    "Вхід для Claude": page(LAMP + "/.well-known/oauth-authorization-server", LAMP),
    "Сертифікат сайту": certificate("edler.pp.ua"),
    "Сертифікат лампи": certificate("lampa.edler.pp.ua"),
    "Служби на сервері": services,
    "Місце на диску": disk,
}


def attempt(check):
    """Опис біди або None."""
    try:
        return check()
    except Exception as err:
        code = getattr(err, "code", None)
        return f"помилка {code}" if code else f"не відповідає ({type(err).__name__})"


def span(seconds):
    minutes = max(1, round(seconds / 60))
    return f"{minutes} хв" if minutes < 90 else f"{round(minutes / 60)} год" if minutes < 2880 else f"{round(minutes / 1440)} дн."


def step(state, troubles, now):
    """Новий стан і рядки, які варто надіслати."""
    fresh, lines = {}, []
    for name, trouble in troubles.items():
        old = state.get(name)
        if trouble:
            item = {"since": now, "times": 0, "told": 0, **(old or {})}
            item["times"] += 1
            if item["times"] >= 2 and (not item["told"] or now - item["told"] >= AGAIN):
                lines.append(f"🔴 {name}: {trouble}" + (f". Уже {span(now - item['since'])}" if item["told"] else ""))
                item["told"] = now
            fresh[name] = item
        elif old and old["told"]:
            lines.append(f"🟢 {name}: знову працює, перерва {span(now - old['since'])}")
    return fresh, lines


def main():
    if "--test" in sys.argv:
        sys.exit(not telegram(os.environ["STATS_ENV"])("✅ Сторожа сайту й сервера лампи ввімкнено. Писатиме, лише коли щось зламається.", quiet=True))
    with ThreadPoolExecutor(len(CHECKS)) as pool:
        troubles = dict(zip(CHECKS, pool.map(attempt, CHECKS.values())))
    for name, trouble in troubles.items():
        if trouble or "--show" in sys.argv:
            print(f"{name}: {trouble or 'гаразд'}", flush=True)
    if "--show" in sys.argv:
        return
    path, send = Path(os.environ["WATCH_STATE"]), telegram(os.environ["STATS_ENV"])
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    fresh, lines = step(state, troubles, time.time())
    if lines and not send("\n".join(lines), quiet=not 8 <= datetime.now(KYIV).hour < 23):
        return                       # не дійшло: лишаємо старий стан і за п'ять хвилин скажемо знову
    temp = path.with_suffix(".new")
    temp.write_text(json.dumps(fresh, ensure_ascii=False), encoding="utf-8")
    temp.replace(path)


if __name__ == "__main__":
    main()
