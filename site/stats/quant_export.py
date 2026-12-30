"""Результат демо-рахунку QuantCore для графіка на edler.pp.ua.

Працює на торговому сервері щогодини (quant-export.timer) і лише читає базу бота. Назовні йдуть тільки
відсотки від початкової суми та кількість виконаних заявок: ні грошей, ні монет, ні позицій.

    python quant_export.py <тека бота> <файл quant.json>

3 грудня 2026 року демо-біржа помилково додала гроші до рахунку. Бот знає цю суму (DEMO_GLITCH_EQUITY_OFFSET_USD
у його .env), тут її теж віднято. Годину, коли зайві гроші вже частково були на рахунку, пропущено.
"""
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

GLITCH = ("2026-12-03 11:30", "2026-12-03 12:30")
LIMIT = 400


def read(path: Path, tries: int = 5) -> tuple:
    """Читає базу, нічого не створюючи поруч. База в режимі WAL: доки бот її тримає, поруч лежить -wal.
    Коли він її закрив, файлу немає, і звичайне відкриття захотіло б створити свій, а тека для нас лише на читання."""
    for left in range(tries, 0, -1):
        still = "" if Path(f"{path}-wal").exists() else "&immutable=1"
        db = None
        try:
            db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro{still}", uri=True, timeout=10)
            return (db.execute("SELECT timestamp, total_equity FROM equity_snapshots WHERE is_artifact = 0 ORDER BY id").fetchall(),
                    db.execute("SELECT count(*) FROM v2_executions WHERE order_status = 'FILLED'").fetchone()[0])
        except sqlite3.Error:                      # бот саме відкривав або закривав базу
            if left == 1:
                raise
            time.sleep(2)
        finally:
            if db:
                db.close()


def collect(bot: Path) -> dict:
    env = (bot / ".env").read_text(encoding="utf-8")
    if re.search(r"^USE_DEMO_TRADING\s*=\s*[\"']?(false|0|no)", env, re.M | re.I):
        raise SystemExit("рахунок уже не демонстраційний, нічого не публікую")
    found = re.search(r"^DEMO_GLITCH_EQUITY_OFFSET_USD\s*=\s*[\"']?([\d.]+)", env, re.M)
    extra = float(found.group(1)) if found else 0.0
    rows, orders = read(bot / "storage" / "trading_history.db")
    start = rows[0][1]
    points = []
    for at, equity in rows:
        if GLITCH[0] <= at < GLITCH[1]:
            continue
        clean = equity - (extra if at >= GLITCH[1] else 0.0)
        stamp = int(datetime.fromisoformat(at).replace(tzinfo=timezone.utc).timestamp())
        points.append([stamp, round((clean / start - 1) * 100, 2)])
    return {"points": thin(points), "orders": orders}


def thin(points: list, limit: int = LIMIT) -> list:
    """Рідшає точки, але лишає найвищу й найнижчу кожного відрізка, щоб просідання не зникли."""
    if len(points) <= limit:
        return points
    size = -(-len(points) * 2 // limit)
    kept = {0, len(points) - 1}
    for i in range(0, len(points), size):
        part = range(i, min(i + size, len(points)))
        kept |= {min(part, key=lambda k: points[k][1]), max(part, key=lambda k: points[k][1])}
    return [points[k] for k in sorted(kept)]


if __name__ == "__main__":
    target = Path(sys.argv[2])
    fresh = target.with_suffix(".new")
    fresh.write_text(json.dumps(collect(Path(sys.argv[1])), separators=(",", ":")), encoding="utf-8")
    os.chmod(fresh, 0o644)
    os.replace(fresh, target)
