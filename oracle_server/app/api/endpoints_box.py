# Файл: oracle_server/app/api/endpoints_box.py
import asyncio
import os
import re
import time
from typing import Any, Dict, Optional, Tuple

import orjson
from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response

from app.core.config import settings
from app.core.events import realtime_hub
from app.core.lamp import current_lamp, lamp_file, use_lamp
from app.core.logger import logger
from app.core.security import is_https_request, lamp_link, verify_access, verify_box_download
from app.core.tasks import spawn
from app.domain.schemas import BoxTelemetryPayload
from app.services import mbx
from app.services.blackout_service import blackout_service
from app.services.bot_service import bot_service
from app.services.chimes import chime_url
from app.services.database_service import db_service
from app.services.google_calendar_service import google_calendar_service
from app.services.lamp_service import lamp_service
from app.services.media_service import media_service
from app.services.ota_service import ota_service
from app.services.routine_service import routine_service
from app.services.setup_service import setup_service
from app.services.spotify_service import spotify_service
from app.services.state_service import state_service
from app.services.weather_ai_service import weather_ai_service

router = APIRouter(tags=["ESP32-S3 Box Gateway v5.0"])


_saver_sent: Dict[str, Tuple[str, float]] = {}      # лампа -> (заставка, коли востаннє надіслали)
_SAVER_RETRIGGER_COOLDOWN_SEC = 120.0


# Лампа вибирає піктограму за цим словом. Порядок важливий: «гроза з градом» раніше за «дощ»
_WEATHER_WORDS = (
    ("гроз", "Гроза"), ("сніг", "Сніг"), ("снігопад", "Сніг"), ("крупа", "Сніг"), ("злив", "Злива"),
    ("дощ", "Дощ"), ("мряк", "Дощ"), ("туман", "Туман"), ("паморозь", "Туман"), ("ясн", "Ясно"),
)


def _short_weather(desc: str) -> str:
    low = desc.lower()
    return next((word for part, word in _WEATHER_WORDS if part in low), "Хмарно")


async def _send_art(track_id: str) -> None:
    """Обкладинку малюємо й надсилаємо окремою задачею, щоб команди з кнопок не чекали в черзі."""
    art = await spotify_service.art_for_lamp(track_id)
    if art:
        await realtime_hub.send_bytes_to_box(art)
    else:
        await realtime_hub.push_to_box({"bot_managed": settings.SERVER_MANAGES_BOT, "has_cmd": False, "has_more": False, "no_art": track_id})


def _store_batch_telemetry(points: list, default_light: int = 0) -> int:
    if not points:
        return 0
    now_ts = int(time.time())
    samples = []
    for pt in points:
        t_val = float(pt.get("t", 22.0))
        h_val = float(pt.get("h", 50.0))
        p_val = float(pt.get("p", 0.0))
        is_stub = (p_val <= 0.0) or (abs(t_val - 22.0) < 0.05 and abs(h_val - 50.0) < 0.1 and abs(p_val - 750.0) < 0.05)
        if 650.0 <= p_val <= 850.0 and not is_stub and -30.0 < t_val < 60.0:
            age_sec = max(0, int(pt.get("age_sec", 0)))
            samples.append({
                "ts": max(0, now_ts - age_sec),
                "temp": t_val,
                "hum": h_val,
                "pres": p_val,
                "light": pt.get("l", default_light),
            })
    cnt = db_service.add_climate_batch(samples) if samples else 0
    realtime_hub.emit_to_dashboards({"type": "batch", "count": cnt})
    return cnt


async def build_box_sync_response(
    payload: BoxTelemetryPayload,
    defer_pop: bool = False,
    skip_queue_peek: bool = False,
) -> Tuple[Optional[int], Dict[str, Any]]:
    """
    Уніфікований обробник синхронізації та формування пакету для HTTP та WebSocket.
    При defer_pop=True (WebSocket) повертає (qid, resp) без видалення з черги до підтвердження доставки.
    """
    # 0. Реєстрація секрету прив'язки, якщо переданий платою
    if payload.claim:
        db_service.register_device_claim(payload.claim)

    # 1. Обробка команд плеєра Spotify з кнопок лампи (миттєвий фоновий запуск без блокування WS)
    if payload.sp_act > 0:
        if payload.sp_act == 1:
            spawn(spotify_service.player_action("next"))
        elif payload.sp_act == 2:
            spawn(spotify_service.player_action("previous"))
        elif payload.sp_act == 3:
            spawn(spotify_service.player_action("play"))
        elif payload.sp_act == 4:
            spawn(spotify_service.player_action("pause"))

    # 2. Якщо лампа повідомила про скидання будильника фізичною кнопкою
    if payload.alarm_off:
        routine_service.dismiss_alarm()

    # 3. Таймер показує сама лампа, доки до неї не йде нова команда
    if not any("timer_min" in cmd for cmd in state_service.command_queue):
        routine_service.sync_timer(payload.tmr, payload.tmr_s, payload.tmr_p, payload.tmr_m)

    # 4. Demand-driven опитування Spotify
    await spotify_service.get_sync_state(
        box_screen=payload.scr,
        box_unread=payload.unread,
        box_led_mode=payload.m,
    )

    box_ota_sha = str(payload.ota_sha or "")
    if skip_queue_peek:
        qid = None
        resp = {"bot_managed": settings.SERVER_MANAGES_BOT, "has_cmd": False, "has_more": False}
    elif defer_pop:
        qid, resp = state_service.peek_next_sync_response(box_ota_sha=box_ota_sha)
    else:
        qid = None
        resp = state_service.pop_next_sync_response(box_ota_sha=box_ota_sha)

    resp["sp_linked"] = spotify_service.is_linked()
    resp["spotify"] = spotify_service.lamp_state()

    # 5. Перевірка світанкового будильника
    alarm_st = routine_service.check_alarm_state()
    alarm_key = ""
    if alarm_st.get("active"):
        resp["has_cmd"] = True
        resp["alarm_active"] = True
        if alarm_st.get("phase") == "sunrise":
            resp["set_mode"] = 2  # Бурштиновий схід
            ramp_pct = alarm_st.get("brightness_pct", 25)
            p_idx = "0" if ramp_pct <= 25 else ("1" if ramp_pct <= 50 else ("2" if ramp_pct <= 75 else "3"))
            resp["set_brt"] = p_idx
        elif alarm_st.get("phase") == "alarm_ring":
            resp["set_mode"] = 0  # Теплий затишок 100%
            resp["set_brt"] = "3"
            resp["msg"] = "Доброго ранку!"
            resp["play_url"] = lamp_link(await asyncio.to_thread(chime_url, "alarm"))
            alarm_key = alarm_st["key"]

    # 6. Перевірка тихих годин
    resp["quiet_hours"] = routine_service.is_quiet_hours_now()

    # 7. Перевірка найближчої події календаря для Smart Hub (сервіс кешує її сам)
    resp["cal_event"] = await google_calendar_service.get_next_event()

    # 8. Компактна бітова маска кроків налаштування ('su') та активна тема ('mood')
    resp["su"] = setup_service.get_setup_bitmask()
    resp["mood"] = db_service.get_theme_mood()
    bot_name = bot_service.public_name()
    if bot_name is not None:
        resp["bot"] = bot_name
    resp["ts"] = int(time.time())

    # 9. Погода за вікном для головного циферблата (Screen 1 Climate)
    w_cache = weather_ai_service.get_outdoor_nowait()
    if w_cache:
        resp["out_t"] = round(float(w_cache["outdoor_temp"]), 1)
        resp["out_w"] = _short_weather(str(w_cache.get("weather_desc", "")))
    resp["sp_view"] = int(db_service.get_setting("spotify_view", 0) or 0)
    resp["cl_bg"] = int(db_service.get_setting("climate_bg_style", "0") or 0)

    # 10. Синхронізація постійної заставки Вікна 2 з анти-циклічним cooldown (120 с)
    active_saver_name = db_service.get_setting("active_saver_name", "")
    if (
        active_saver_name
        and payload.sav_f == 0
        and not any(cmd.get("media_name") == active_saver_name for cmd in state_service.command_queue)
    ):
        now_ts = time.time()
        sent_name, sent_at = _saver_sent.get(current_lamp(), ("", 0.0))
        if sent_name != active_saver_name or now_ts - sent_at >= _SAVER_RETRIGGER_COOLDOWN_SEC:
            saver_info = db_service.get_media_by_name(active_saver_name)
            if saver_info and os.path.exists(saver_info.get("file_path", "")):
                _saver_sent[current_lamp()] = (active_saver_name, now_ts)
                media_service.trigger_saved_media(active_saver_name, set_as_saver=True)
    elif payload.sav_f and payload.sav_f > 0:
        _saver_sent.pop(current_lamp(), None)

    # Службове поле для того, хто надсилає відповідь: дзвінок зарахуємо лише після доставки
    if alarm_key:
        resp["_alarm_key"] = alarm_key
    return qid, resp


@router.post("/api/v5/box/sync")
@router.post("/api/v1/box/sync")
async def sync_box(
    request: Request,
    payload: BoxTelemetryPayload,
    wait: float = Query(0.0, ge=0.0, le=25.0, description="Час Long-Poll очікування миттєвої команди (сек)"),
    _: str = Depends(verify_access),
):
    state_service.remember_request_base_url(str(request.base_url))
    prev_seen = state_service.update_telemetry(payload)
    await blackout_service.on_box_ping(prev_seen, ack=bool(payload.ack))

    if not state_service.command_queue and wait > 0:
        await realtime_hub.wait_for_command(timeout=wait)

    _, resp = await build_box_sync_response(payload, defer_pop=False)
    alarm_key = resp.pop("_alarm_key", "")
    if alarm_key:
        routine_service.confirm_alarm_delivered(alarm_key)
    new_key = lamp_service.key_to_issue(current_lamp(), request.headers.get("x-device-key") or "")
    if new_key:
        resp["lamp_key"] = new_key
    return resp


@router.websocket("/ws/box")
async def box_websocket_endpoint(ws: WebSocket):
    """Постійний двосторонній WebSocket-канал для ESP32-S3 (латентність 15 мс, чистий orjson JSON + сирі бінарні вініли)."""
    # Ключ в адресі шле лише прошивка до v8.2
    key = ws.headers.get("x-device-key") or ws.query_params.get("key") or ""
    lamp_id = lamp_service.authenticate(key, ws.headers.get("x-lamp-id") or "")
    if lamp_id is None:
        await ws.close(code=1008)
        return
    use_lamp(lamp_id)

    await realtime_hub.register_box_ws(ws)
    realtime_hub.link.secure = is_https_request(ws)
    await ws.send_text(orjson.dumps({
        "type": "hello",
        "bot_managed": settings.SERVER_MANAGES_BOT,
        "has_cmd": False,
        "has_more": False,
        "v": 1,
        "ts": time.time(),
    }).decode("utf-8"))
    new_key = lamp_service.key_to_issue(lamp_id, key)
    if new_key:
        await realtime_hub.push_to_box({"type": "lamp_key", "lamp_key": new_key, "has_cmd": False, "has_more": False})
    try:
        while True:
            try:
                ws_msg = await asyncio.wait_for(ws.receive(), timeout=60.0)
            except asyncio.TimeoutError:
                logger.debug("Box WebSocket heartbeat timeout (60s) - closing inactive socket")
                break

            if ws_msg.get("type") == "websocket.disconnect":
                break

            raw_bytes = ws_msg.get("bytes")
            raw_text = ws_msg.get("text")
            data = None

            if raw_text is not None:
                try:
                    data = orjson.loads(raw_text)
                except Exception as ex:
                    logger.warning("Box WebSocket JSON parse error: %s (raw len=%d: %.80s)", ex, len(raw_text), raw_text)
                    continue
            elif raw_bytes is not None:
                try:
                    data = orjson.loads(raw_bytes)
                except Exception:
                    continue
            else:
                continue

            if not isinstance(data, dict):
                continue

            msg_type = data.get("type")
            if msg_type in ("pong", "ping"):
                if msg_type == "ping":
                    pong_resp = {
                        "type": "pong",
                        "bot_managed": settings.SERVER_MANAGES_BOT,
                        "has_cmd": False,
                        "v": 1,
                        "ts": time.time(),
                    }
                    await realtime_hub.push_to_box(pong_resp)
                continue

            if msg_type == "get_art":
                spawn(_send_art(str(data.get("t") or "")[:36]))
                continue

            if msg_type == "get_vinyl":         # прошивка до v8.3
                vinyl_data = await spotify_service.ensure_vinyl_ready()
                if vinyl_data:
                    await realtime_hub.send_bytes_to_box(vinyl_data)
                continue

            if msg_type == "batch_telemetry":
                _store_batch_telemetry(data.get("points", []))
                await realtime_hub.push_to_box({"type": "batch_ack", "ok": True})
                continue

            logger.debug(
                "Box WS telemetry received from %s (time=%s, t=%s)",
                ws.client.host if ws.client else "unknown",
                data.get("time"),
                data.get("t"),
            )
            payload = BoxTelemetryPayload(**data)
            prev_seen = state_service.update_telemetry(payload)
            await blackout_service.on_box_ping(prev_seen, ack=bool(payload.ack))

            # Зовнішні HTTP-запити (Spotify/Open-Meteo/Calendar) виконуються ПОЗА drain_lock,
            # щоб не блокувати миттєві команди з Telegram/Studio!
            _, resp = await build_box_sync_response(payload, defer_pop=True, skip_queue_peek=True)
            alarm_key = resp.pop("_alarm_key", "")
            async with realtime_hub.link.drain_lock:
                qid, cmd_resp = state_service.peek_next_sync_response(box_ota_sha=str(payload.ota_sha or ""))
                if qid is not None:
                    resp.update({k: v for k, v in cmd_resp.items() if not (alarm_key and k in ("play_url", "msg"))})
                sent_ok = await realtime_hub.push_to_box(resp)
                if sent_ok and alarm_key:
                    routine_service.confirm_alarm_delivered(alarm_key)
                if sent_ok and qid is not None:
                    state_service.confirm_pop_front(qid)
    except WebSocketDisconnect:
        logger.debug("Box WebSocket disconnected cleanly")
    except Exception as ws_err:
        logger.warning("Box WebSocket runtime error: %s", ws_err)
    finally:
        realtime_hub.unregister_box_ws(ws)


@router.get("/api/v5/spotify/vinyl.rgb565")
async def download_spotify_vinyl(
    t: Optional[str] = Query(None, description="Cache buster track id"),
    track_id: Optional[str] = Query(None, description="Track ID"),
    _: str = Depends(verify_box_download),
):
    """Віддає 36992 байти платівки 136x136 RGB565 з RAM-диска (з авто-відновленням!)."""
    # Перевіряє, що платівка належить саме поточному треку, і за потреби малює нову
    if not await spotify_service.ensure_vinyl_ready():
        reason = spotify_service.last_vinyl_error
        detail = f"Spotify vinyl art not ready ({reason})" if reason else "Spotify vinyl art not ready"
        raise HTTPException(status_code=404, detail=detail)
    return FileResponse(
        spotify_service.vinyl_path(),
        media_type="application/octet-stream",
        filename="vinyl.rgb565",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@router.get("/api/v5/spotify/cover.rgb565")
async def download_spotify_cover(t: str = Query("", description="Трек, обкладинку якого чекає лампа"), _: str = Depends(verify_box_download)):
    """Обкладинка поточного треку на весь екран: 240x240 RGB565, 115200 байтів."""
    cover = await spotify_service.ensure_cover_ready(t)
    if not cover:
        raise HTTPException(status_code=404, detail="Cover not ready")
    return Response(cover, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


@router.get("/api/v5/spotify/art.bin")
async def download_spotify_art(t: str = Query("", max_length=36, description="Трек"), _: str = Depends(verify_box_download)):
    """Той самий пакет, що й за командою get_art: для лампи, у якої WebSocket зараз не працює."""
    art = await spotify_service.art_for_lamp(t)
    if not art:
        raise HTTPException(status_code=404, detail="Art not ready")
    return Response(art, media_type="application/octet-stream", headers={"Cache-Control": "no-store"})


async def _mbx_response(request: Request, path: str) -> Response:
    """Нова прошивка сама каже, що вміє JPEG. Решті віддаємо ту саму гіфку так, як вони звикли."""
    def load() -> bytes:
        with open(path, "rb") as f:
            return mbx.for_lamp(f.read(), request.headers.get("X-Gif-Format") == "jpeg")
    return Response(await asyncio.to_thread(load), media_type="application/octet-stream")


@router.get("/api/v5/media/live.mbx")
async def download_live_mbx(request: Request, _: str = Depends(verify_box_download)):
    """Віддає активну мультикадрову анімацію .mbx із RAM-диска (/dev/shm)."""
    path = lamp_file(media_service.RAM_ANIM_PATH)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Active animation not found")
    return await _mbx_response(request, path)


@router.post("/api/v5/box/batch-telemetry")
async def receive_batch_telemetry(payload: Dict[str, Any], _=Depends(verify_access)):
    """Приймає пакет офлайн-телеметрії («чорна скринька» шкатулки під час блекауту/відсутності Wi-Fi)."""
    count = _store_batch_telemetry(payload.get("points", []), default_light=50)
    return {"ok": True, "count": count}


CRASH_MAX_BYTES, CRASH_KEEP = 64 * 1024, 5


@router.post("/api/v5/box/crash")
async def receive_crash_dump(request: Request, fw: str = Query("", max_length=40), _: str = Depends(verify_access)):
    """Знімок задач лампи після збою (ESP core dump). У ньому пам'ять лампи, тож читати його може лише власник сервера."""
    body = bytearray()
    async for part in request.stream():
        body += part
        if len(body) > CRASH_MAX_BYTES:
            raise HTTPException(status_code=413, detail="Запис про збій завеликий")
    if len(body) < 64:
        raise HTTPException(status_code=400, detail="Запис про збій порожній")
    folder = os.path.join(settings.STORAGE_DIR, "crash")

    def save() -> str:
        os.makedirs(folder, mode=0o700, exist_ok=True)
        clean = [re.sub(r"[^A-Za-z0-9._-]", "", s) for s in (current_lamp(), fw)]
        name = f"{time.time_ns()}_{clean[0]}_{clean[1]}.bin"
        with os.fdopen(os.open(os.path.join(folder, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(body)
        for old in sorted(n for n in os.listdir(folder) if n.endswith(".bin"))[:-CRASH_KEEP]:
            os.remove(os.path.join(folder, old))
        return name

    name = await asyncio.to_thread(save)
    logger.warning("Лампа надіслала запис про збій: %s, %d байтів", name, len(body))
    spawn(bot_service.tell_crash(fw))
    return {"ok": True}


def _may_download(access: str, name: str) -> bool:
    """Підписане посилання вже веде на дозволений файл. Решті віддаємо лише те, що в галереї їхньої лампи."""
    return access in ("signed_box", "admin") or db_service.get_media_by_name(name) is not None


@router.get("/api/v5/media/{name}.mbx")
async def download_named_mbx(request: Request, name: str, access: str = Depends(verify_box_download)):
    """Віддає збережену кастомну гіфку/наліпку з каталогу."""
    safe_name = re.sub(r"[^a-zA-Z0-9_-]", "", name)[:28].lower()
    logger.info("Box requested MBX download: %s", safe_name)
    info = db_service.get_media_by_name(safe_name, any_lamp=True) if _may_download(access, safe_name) else None
    if info and os.path.isfile(info["file_path"]):
        return await _mbx_response(request, info["file_path"])
    raise HTTPException(status_code=404, detail="MBX media not found")


@router.get("/api/v1/media/frame.rgb565")
async def download_rgb565_frame(_: str = Depends(verify_box_download)):
    """Віддає 115200 байт кадру RGB565 із RAM-диска (/dev/shm)."""
    path = lamp_file(media_service.RAM_FRAME_PATH)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Frame not found")
    return FileResponse(path, media_type="application/octet-stream")


@router.get("/api/v5/ram/{filename}")
async def download_ram_audio(filename: str, access: str = Depends(verify_box_download)):
    """Миттєва роздача TTS та голосових повідомлень із RAM-диска (/dev/shm)."""
    safe_fname = re.sub(r"[^a-zA-Z0-9_.-]", "", filename)[:32]
    path = os.path.join(settings.RAM_MEDIA_DIR, safe_fname)
    mine = access == "signed_box" or f"_{current_lamp()}_" in safe_fname
    if not mine or safe_fname in (".", "..") or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="RAM audio stream not found")
    m_type = "audio/ogg" if safe_fname.endswith(".ogg") else "audio/mpeg"
    return FileResponse(path, media_type=m_type, filename=safe_fname)


@router.get("/api/v1/media/sound/{name}")
async def download_custom_sound(name: str, access: str = Depends(verify_box_download)):
    """Роздача MP3, OGG та WAV звуків та збережених голосових пресетів."""
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "", name)[:36].lower()
    if safe_name in ("", ".", "..") or not _may_download(access, os.path.splitext(safe_name)[0]):
        raise HTTPException(status_code=404, detail="Sound not found")
    path = os.path.join(settings.SOUNDS_DIR, safe_name)
    if not os.path.isfile(path):
        for ext in (".mp3", ".ogg", ".wav"):
            cand = os.path.join(settings.SOUNDS_DIR, f"{safe_name}{ext}")
            if os.path.isfile(cand):
                path = cand
                safe_name = f"{safe_name}{ext}"
                break
    if not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="Sound not found")
    m_type = "audio/ogg" if safe_name.endswith(".ogg") else ("audio/wav" if safe_name.endswith(".wav") else "audio/mpeg")
    return FileResponse(path, media_type=m_type, filename=safe_name)


@router.get("/api/v1/ota/latest")
async def get_latest_ota_metadata(request: Request, _: str = Depends(verify_access)):
    return ota_service.get_metadata(str(request.base_url))


@router.get("/ota/firmware.bin")
@router.get("/api/v1/ota/firmware.bin")
async def download_firmware(_: str = Depends(verify_box_download)):
    if not os.path.exists(settings.FIRMWARE_PATH):
        raise HTTPException(status_code=404, detail="Firmware binary not found")
    return FileResponse(settings.FIRMWARE_PATH, media_type="application/octet-stream", filename="firmware.bin")
