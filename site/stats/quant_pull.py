"""Забирає quant.json із торгового сервера, щоб графік на сайті не залежав від нього.

QUANT_FROM: адреса сервера. Якщо він не відповів або надіслав не те, лишається попередній файл.
Запуск: quant_pull.py /var/lib/edler-quant/quant.json
"""
import json
import os
import sys
import urllib.request
from pathlib import Path


def good(raw: bytes) -> bytes:
    """Лише числа у відомій формі: усе інше на сайт не потрапить."""
    data = json.loads(raw)
    points = [[int(t), float(v)] for t, v in data["points"]]
    if len(points) < 2 or any(a[0] >= b[0] for a, b in zip(points, points[1:])) or any(abs(v) > 1000 for _, v in points):
        raise ValueError("дивні дані")
    return json.dumps({"points": points, "orders": int(data["orders"])}, separators=(",", ":")).encode()


def pull(target: Path, source: str) -> None:
    request = urllib.request.Request(f"http://{source}/quant.json", headers={"Host": "quant.internal"})
    with urllib.request.urlopen(request, timeout=20) as r:
        raw = r.read(200_000)
    fresh = target.with_suffix(".new")
    fresh.write_bytes(good(raw))
    os.chmod(fresh, 0o644)
    os.replace(fresh, target)


if __name__ == "__main__":
    pull(Path(sys.argv[1]), os.environ["QUANT_FROM"])
