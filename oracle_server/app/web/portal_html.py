# Файл: oracle_server/app/web/portal_html.py
"""Сторінка Студії.

Підставляє в portal.html версію сервера та відбиток статичних файлів. Відбиток змінюється разом
із вмістом, тож браузер і service worker ніколи не показують стару сторінку після оновлення.
"""
import hashlib
from pathlib import Path

from app.core.config import settings

_STATIC_DIR = Path(__file__).resolve().parent / "static"


def _asset_fingerprint() -> str:
    digest = hashlib.sha256()
    for name in ("portal.html", "portal.css", "portal.js", "sw.js", "fonts/onest.woff2"):
        path = _STATIC_DIR / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


ASSET_VERSION: str = f"{settings.VERSION}-{_asset_fingerprint()}"


def render_static(name: str) -> str:
    """Текстовий файл зі static/ з підставленими версіями."""
    raw = (_STATIC_DIR / name).read_text(encoding="utf-8")
    return raw.replace("{{APP_VERSION}}", settings.VERSION).replace("{{ASSET_VERSION}}", ASSET_VERSION)


PORTAL_HTML: str = render_static("portal.html")
