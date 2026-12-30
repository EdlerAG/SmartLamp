# Файл: oracle_server/main.py
import os

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MALLOC_TRIM_THRESHOLD_"] = "65536"
os.environ["MALLOC_ARENA_MAX"] = "2"

import asyncio
import gzip
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.datastructures import Headers
from starlette.responses import FileResponse, Response

from app.core.config import settings, validate_security_keys
from app.core.lamp import for_lamp
from app.core.logger import logger
from app.core.http_client import http_pool
from app.core.memory_guard import memory_guard
from app.api.router import api_router
from app.services.database_service import db_service
from app.services.lamp_service import lamp_service
from app.services.state_service import state_service
from app.services.blackout_service import blackout_service
from app.services.bot_service import bot_service
from app.services.reminder_service import reminder_service
from app.services.note_service import note_service


async def _supervised_bot_loop() -> None:
    """Супервізор фонового циклу Telegram-бота з експоненційним backoff і захистом від CPU-спіну."""
    if not settings.SERVER_MANAGES_BOT or len(settings.TG_BOT_TOKEN) < 15:
        logger.info("🤖 Telegram bot supervisor idle (bot disabled or token not set)")
        return
    backoff = 3.0
    while True:
        try:
            await bot_service.polling_loop()
            backoff = 3.0
            await asyncio.sleep(5.0)
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error("Telegram bot task crashed: %s. Restarting in %.1fs...", e, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2.0, 60.0)


async def _maintenance_scheduler_loop() -> None:
    """Фоновий планувальник: щоденний rollup клімату/блекаутів + щотижневий бекап БД у Telegram."""
    from app.services.maintenance_service import maintenance_service
    from app.services.google_calendar_service import KYIV_TZ
    import datetime as _dt
    await asyncio.sleep(120.0)
    while True:
        try:
            now_k = _dt.datetime.now(KYIV_TZ)
            today_key = now_k.strftime("%Y-%m-%d")
            if now_k.hour == 3 and db_service.get_setting("last_rollup_day", "") != today_key:
                yesterday = (now_k - _dt.timedelta(days=1)).date()
                for lamp_id in lamp_service.ids():
                    with for_lamp(lamp_id):
                        await asyncio.to_thread(maintenance_service.calculate_and_save_daily_rollup, yesterday)
                db_service.set_setting("last_rollup_day", today_key)
            week_key = now_k.strftime("%Y-W%W")
            if now_k.weekday() == 6 and now_k.hour == 4 and db_service.get_setting("last_backup_week", "") != week_key:
                if await maintenance_service.send_weekly_backup_to_admin():
                    db_service.set_setting("last_backup_week", week_key)
        except asyncio.CancelledError:
            break
        except Exception as err:
            logger.debug("Maintenance scheduler error: %s", err)
        await asyncio.sleep(1800.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Валідація ключів безпеки при старті
    validate_security_keys()
    db_service.cleanup_expired_sessions()
    purged_stubs = db_service.purge_climate_stubs()
    if purged_stubs > 0:
        logger.info(f"🧹 Purged {purged_stubs} climate stub points (750 mmHg / 22°C)")
    memory_guard.recalculate_disk_usage()
    memory_guard.trim_ram()

    # Запуск супервізора Telegram бота, планувальника обслуговування та сервісу нагадувань
    bot_task = asyncio.create_task(_supervised_bot_loop(), name="tg_bot_supervisor")
    maint_task = asyncio.create_task(_maintenance_scheduler_loop(), name="maintenance_scheduler")
    reminder_service.start()
    note_service.start()

    yield

    reminder_service.stop()
    note_service.stop()
    maint_task.cancel()
    bot_task.cancel()
    blackout_service.shutdown()
    db_service.close()
    await http_pool.close()
    memory_guard.trim_ram()


app = FastAPI(
    title=settings.PROJECT_NAME,
    version=settings.VERSION,
    lifespan=lifespan,
    # Перелік усіх адрес сервера стороннім не показуємо
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)

app.add_middleware(GZipMiddleware, minimum_size=1000)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    resp.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto", "").lower() == "https":
        resp.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return resp


app.include_router(api_router)

class CachedStaticFiles(StaticFiles):
    """Скрипт і стилі стискаємо один раз. Адреса з версією (?v=…) міняється разом із файлом, тож її браузер тримає в себе рік."""
    _packed: dict = {}

    async def get_response(self, path: str, scope):
        resp = await super().get_response(path, scope)
        versioned = b"v=" in scope.get("query_string", b"")
        if path.endswith((".css", ".js", ".svg", ".png", ".woff2")):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable" if versioned else "public, max-age=3600"
        if resp.status_code != 200 or scope["method"] != "GET" or not path.endswith((".css", ".js")):
            return resp
        if "gzip" not in Headers(scope=scope).get("accept-encoding", ""):
            return resp
        etag = resp.headers.get("etag", "")
        packed = self._packed.get(path)
        if packed is None or packed[0] != etag:
            body = await asyncio.to_thread(lambda: gzip.compress(Path(resp.path).read_bytes(), 9))
            packed = self._packed[path] = (etag, body)
        headers = {k: v for k, v in resp.headers.items() if k not in ("content-length", "accept-ranges")}
        return Response(packed[1], headers={**headers, "Content-Encoding": "gzip", "Vary": "Accept-Encoding"})


# Підключення статичних ресурсів (CSS, JS, PWA icons, SW)
STATIC_DIR = Path(__file__).resolve().parent / "app" / "web" / "static"
if STATIC_DIR.exists():
    app.mount("/static", CachedStaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.api_route("/manifest.json", methods=["GET", "HEAD"], include_in_schema=False)
    async def get_manifest():
        return FileResponse(
            STATIC_DIR / "manifest.json",
            media_type="application/manifest+json",
            headers={"Cache-Control": "public, max-age=86400"},
        )

    @app.api_route("/sw.js", methods=["GET", "HEAD"], include_in_schema=False)
    async def get_sw():
        from fastapi.responses import Response
        from app.web.portal_html import render_static
        sw_body = render_static("sw.js")
        return Response(
            content=sw_body,
            media_type="application/javascript",
            headers={
                "Cache-Control": "no-cache, no-store, must-revalidate",
                "Service-Worker-Allowed": "/",
            },
        )

    @app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
    async def get_favicon():
        png_icon = STATIC_DIR / "icon-192.png"
        if png_icon.exists():
            return FileResponse(
                png_icon,
                media_type="image/png",
                headers={"Cache-Control": "public, max-age=604800"},
            )
        return FileResponse(
            STATIC_DIR / "icon-192.svg",
            media_type="image/svg+xml",
            headers={"Cache-Control": "public, max-age=604800"},
        )


@app.get("/health", tags=["System"])
async def health_check():
    return {
        "status": "ok",
        "version": settings.VERSION,
        "online": state_service.is_online(),
        "queued_commands": len(state_service.command_queue),
        **memory_guard.get_telemetry(),
    }
