# Файл: oracle_server/app/api/endpoints_box.py
import asyncio
import os
import re
import secrets
import time
from typing import Any, Dict, Optional, Tuple

import orjson
from fastapi import APIRouter, Depends, HTTPException, Query, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse

from app.core.config import settings
from app.core.events import realtime_hub
from app.core.logger import logger
from app.core.security import sign_box_url, verify_access, verify_box_download
from app.domain.schemas import BoxTelemetryPayload
from app.services.blackout_service import blackout_service
from app.services.database_service import db_service
from app.services.google_calendar_service import google_calendar_service
from app.services.media_service import media_service
from app.services.ota_service import ota_service
from app.services.routine_service import routine_service
from app.services.setup_service import setup_service
from app.services.spotify_service import spotify_service
from app.services.state_service import state_service
from app.services.weather_ai_service import weather_ai_service

router = APIRouter(tags=["ESP32-S3 Box Gateway v5.0"])


_cal_cache: Dict[str, Any] = {"event": None, "ts": 0.0}
_saver_retrigger_state: Dict[str, Any] = {"name": "", "ts": 0.0}
_SAVER_RETRIGGER_COOLDOWN_SEC = 120.0


async def _get_cached_calendar_event() -> Optional[Dict[str, Any]]:
    now = time.time()
    if now - _cal_cache["ts"] > 30.0:
        _cal_cache["event"] = await google_calendar_service.get_next_event()
        _cal_cache["ts"] = now
    return _cal_cache["event"]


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


def invalidate_calendar_cache() -> None:
    _cal_cache["ts"] = 0.0


def _read_file_bytes_sync(path: str) -> bytes:
    with open(path, "rb") as f:
        return f.read()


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
            asyncio.create_task(spotify_service.player_action("next"))
        elif payload.sp_act == 2:
            asyncio.create_task(spotify_service.player_action("previous"))
        elif payload.sp_act == 3:
            asyncio.create_task(spotify_service.player_action("play"))
        elif payload.sp_act == 4:
            asyncio.create_task(spotify_service.player_action("pause"))

    # 2. Якщо лампа повідомила про скидання будильника фізичною кнопкою
    if payload.alarm_off:
        routine_service.dismiss_alarm()

    # 3. Двостороння синхронізація режиму Pomodoro
    has_pomo_cmd = any("pomo_action" in cmd for cmd in state_service.command_queue)
    if not has_pomo_cmd:
        cur_pomo = routine_service.get_pomodoro_status()
        if payload.pomo:
            routine_service.sync_pomodoro_from_box(
                active=True,
                remaining_sec=payload.pomo_rem,
                is_break=payload.pomo_brk,
                duration_min=payload.pomo_dur,
            )
        elif cur_pomo.get("active", False):
            routine_service.sync_pomodoro_from_box(
                active=False,
                remaining_sec=0,
                is_break=False,
                duration_min=payload.pomo_dur,
            )

    # 4. Demand-driven опитування Spotify
    sp_data = await spotify_service.get_sync_state(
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
    if sp_data:
        box_sp = dict(sp_data)
        box_sp.pop("lyrics", None)
        resp["spotify"] = box_sp
    elif spotify_service.is_linked():
        resp["spotify"] = spotify_service.get_cached_state(include_lyrics=False)

    # 5. Перевірка світанкового будильника
    alarm_st = routine_service.check_alarm_state()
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
            resp["msg"] = "ДОБРОГО РАНКУ!"
            resp["play_url"] = sign_box_url(f"{settings.PUBLIC_SERVER_URL}/api/v1/media/sound/alarm.mp3", ttl_sec=3600)

    # 6. Перевірка тихих годин
    resp["quiet_hours"] = routine_service.is_quiet_hours_now()

    # 7. Перевірка найближчої події календаря для Smart Hub (з швидким RAM TTL-кешем 30с)
    cal_ev = await _get_cached_calendar_event()
    resp["cal_event"] = cal_ev

    # 8. Компактна бітова маска кроків налаштування ('su') та активна тема ('mood')
    resp["su"] = setup_service.get_setup_bitmask()
    resp["mood"] = db_service.get_theme_mood()
    resp["ts"] = int(time.time())

    # 9. Погода за вікном для головного циферблата (Screen 1 Climate)
    w_cache = getattr(weather_ai_service, "_weather_cache", {})
    if not w_cache:
        try:
            w_cache = await weather_ai_service.get_combined_weather()
        except Exception:
            pass
    if w_cache and "outdoor_temp" in w_cache:
        resp["out_t"] = round(float(w_cache["outdoor_temp"]), 1)
        raw_desc = str(w_cache.get("weather_desc", ""))
        clean_desc = (
            raw_desc.replace("☀️", "").replace("🌤", "").replace("⛅", "").replace("☁️", "")
            .replace("🌫", "").replace("🌦", "").replace("🌧", "").replace("🌨", "")
            .replace("⛈", "").strip()
        )
        low = clean_desc.lower()
        if "хмарн" in low or "похмур" in low:
            clean_desc = "Хмарно"
        elif "ясн" in low:
            clean_desc = "Ясно"
        elif "злив" in low:
            clean_desc = "Злива"
        elif "дощ" in low or "мряк" in low:
            clean_desc = "Дощ"
        elif "сніг" in low:
            clean_desc = "Сніг"
        elif "туман" in low or "памороз" in low:
            clean_desc = "Туман"
        elif "гроз" in low:
            clean_desc = "Гроза"
        resp["out_w"] = clean_desc if clean_desc else "Хмарно"
    resp["cl_bg"] = int(db_service.get_setting("climate_bg_style", "0") or 0)

    # 10. Синхронізація постійної заставки Вікна 2 з анти-циклічним cooldown (120 с)
    active_saver_name = db_service.get_setting("active_saver_name", "")
    if (
        active_saver_name
        and payload.sav_f == 0
        and not any(cmd.get("media_name") == active_saver_name for cmd in state_service.command_queue)
    ):
        now_ts = time.time()
        same_saver = _saver_retrigger_state["name"] == active_saver_name
        if not same_saver or (now_ts - _saver_retrigger_state["ts"] >= _SAVER_RETRIGGER_COOLDOWN_SEC):
            saver_info = db_service.get_media_by_name(active_saver_name)
            if saver_info and os.path.exists(saver_info.get("file_path", "")):
                _saver_retrigger_state["name"] = active_saver_name
                _saver_retrigger_state["ts"] = now_ts
                media_service.trigger_saved_media(active_saver_name, set_as_saver=True)
    elif payload.sav_f and payload.sav_f > 0:
        _saver_retrigger_state["name"] = ""
        _saver_retrigger_state["ts"] = 0.0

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
    await blackout_service.on_box_ping(prev_seen, ack=bool(payload.ack), ping_type=payload.ping or 0)

    if not state_service.command_queue and wait > 0:
        await realtime_hub.wait_for_command(timeout=wait)

    _, resp = await build_box_sync_response(payload, defer_pop=False)
    return resp


@router.websocket("/ws/box")
async def box_websocket_endpoint(ws: WebSocket):
    """Постійний двосторонній WebSocket-канал для ESP32-S3 (латентність 15 мс, чистий orjson JSON + сирі бінарні вініли)."""
    key = ws.headers.get("x-device-key") or ws.query_params.get("key") or ""
    if not key or not secrets.compare_digest(key, settings.API_KEY):
        await ws.close(code=1008)
        return

    await realtime_hub.register_box_ws(ws)
    await ws.send_text(orjson.dumps({
        "type": "hello",
        "bot_managed": settings.SERVER_MANAGES_BOT,
        "has_cmd": False,
        "has_more": False,
        "v": 1,
        "ts": time.time(),
    }).decode("utf-8"))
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

            if msg_type == "get_vinyl":
                vinyl_data = await spotify_service.ensure_vinyl_ready()
                if vinyl_data:
                    await realtime_hub.send_bytes_to_box(vinyl_data)
                continue

            if msg_type == "batch_telemetry":
                _store_batch_telemetry(data.get("points", []))
                await realtime_hub.push_to_box({"type": "batch_ack", "ok": True})
                continue

            logger.info(
                "Box WS telemetry received from %s (time=%s, t=%s)",
                ws.client.host if ws.client else "unknown",
                data.get("time"),
                data.get("t"),
            )
            payload = BoxTelemetryPayload(**data)
            prev_seen = state_service.update_telemetry(payload)
            await blackout_service.on_box_ping(prev_seen, ack=bool(payload.ack), ping_type=payload.ping or 0)

            # Зовнішні HTTP-запити (Spotify/Open-Meteo/Calendar) виконуються ПОЗА _drain_lock,
            # щоб не блокувати миттєві команди з Telegram/Studio!
            _, resp = await build_box_sync_response(payload, defer_pop=True, skip_queue_peek=True)
            async with realtime_hub._drain_lock:
                qid, cmd_resp = state_service.peek_next_sync_response(box_ota_sha=str(payload.ota_sha or ""))
                if qid is not None:
                    resp.update(cmd_resp)
                sent_ok = await realtime_hub.push_to_box(resp)
                if sent_ok and qid is not None:
                    state_service.confirm_pop_front(qid)
    except WebSocketDisconnect:
        logger.debug("Box WebSocket disconnected cleanly")
    except Exception as ws_err:
        logger.warning("Box WebSocket runtime error: %s", ws_err)
    finally:
        realtime_hub.unregister_box_ws(ws)


@router.get("/api/v5/spotify/login_redirect")
async def spotify_login_redirect(request: Request):
    """Компактний 307 Redirect для простого та легкого QR-коду на екрані плати."""
    auth_url = spotify_service.get_authorize_url(str(request.base_url))
    if not auth_url:
        raise HTTPException(status_code=400, detail="Spotify client credentials not configured")
    return RedirectResponse(auth_url, status_code=307)


@router.get("/api/v5/spotify/vinyl.rgb565")
async def download_spotify_vinyl(
    t: Optional[str] = Query(None, description="Cache buster track id"),
    track_id: Optional[str] = Query(None, description="Track ID"),
    _: str = Depends(verify_box_download),
):
    """Віддає 36992/39040 байтів обкладинки вінілу 136x136 RGB565 з RAM-диска (з авто-відновленням!)."""
    if not os.path.exists(settings.SPOTIFY_VINYL_PATH):
        await spotify_service.ensure_vinyl_ready()
    if not os.path.exists(settings.SPOTIFY_VINYL_PATH):
        reason = spotify_service.last_vinyl_error
        detail = f"Spotify vinyl art not ready ({reason})" if reason else "Spotify vinyl art not ready"
        raise HTTPException(status_code=404, detail=detail)
    return FileResponse(
        settings.SPOTIFY_VINYL_PATH,
        media_type="application/octet-stream",
        filename="vinyl.rgb565",
        headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
    )


@router.get("/api/v5/spotify/offset")
async def get_spotify_lyric_offset(_: str = Depends(verify_access)):
    """Повертає поточний час випередження слів пісні в мілісекундах."""
    return {"ok": True, "offset_ms": spotify_service.get_lyric_offset_ms()}


@router.post("/api/v5/spotify/offset")
async def set_spotify_lyric_offset(
    ms: int = Query(..., description="Зсув випередження в мс (наприклад 2500 або 3000)"),
    _: str = Depends(verify_access),
):
    """Встановлює зсув випередження слів пісні для ідеальної синхронізації з аудіо."""
    spotify_service.set_lyric_offset_ms(ms)
    return {"ok": True, "offset_ms": ms, "message": f"Зсув слів пісні встановлено на {ms} мс"}


@router.get("/api/v5/media/live.mbx")
async def download_live_mbx(_: str = Depends(verify_box_download)):
    """Віддає активну мультикадрову анімацію .mbx із RAM-диска (/dev/shm)."""
    if not os.path.exists(media_service.RAM_ANIM_PATH):
        raise HTTPException(status_code=404, detail="Active animation not found")
    return FileResponse(media_service.RAM_ANIM_PATH, media_type="application/octet-stream", filename="live.mbx")


@router.post("/api/v5/box/batch-telemetry")
async def receive_batch_telemetry(payload: Dict[str, Any], _=Depends(verify_access)):
    """Приймає пакет офлайн-телеметрії («чорна скринька» шкатулки під час блекауту/відсутності Wi-Fi)."""
    count = _store_batch_telemetry(payload.get("points", []), default_light=50)
    return {"ok": True, "count": count}


@router.get("/api/v5/media/{name}.mbx")
async def download_named_mbx(name: str, _: str = Depends(verify_box_download)):
    """Віддає збережену кастомну гіфку/наліпку з каталогу."""
    safe_name = re.sub(r"[^a-zA-Z0-9_-]", "", name)[:28].lower()
    logger.info("Box requested MBX download: %s", safe_name)
    info = db_service.get_media_by_name(safe_name)
    if info and os.path.isfile(info["file_path"]):
        return FileResponse(info["file_path"], media_type="application/octet-stream", filename=f"{safe_name}.mbx")
    raise HTTPException(status_code=404, detail="MBX media not found")


@router.get("/api/v1/media/frame.rgb565")
async def download_rgb565_frame(_: str = Depends(verify_box_download)):
    """Віддає 115200 байт кадру RGB565 із RAM-диска (/dev/shm)."""
    if not os.path.exists(media_service.RAM_FRAME_PATH):
        raise HTTPException(status_code=404, detail="Frame not found")
    return FileResponse(media_service.RAM_FRAME_PATH, media_type="application/octet-stream")


@router.get("/api/v5/ram/{filename}")
async def download_ram_audio(filename: str, _: str = Depends(verify_box_download)):
    """Миттєва роздача TTS та голосових повідомлень із RAM-диска (/dev/shm)."""
    safe_fname = re.sub(r"[^a-zA-Z0-9_.-]", "", filename)[:32]
    path = os.path.join(settings.RAM_MEDIA_DIR, safe_fname)
    if not safe_fname or safe_fname in (".", "..") or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="RAM audio stream not found")
    m_type = "audio/ogg" if safe_fname.endswith(".ogg") else "audio/mpeg"
    return FileResponse(path, media_type=m_type, filename=safe_fname)


@router.get("/api/v1/media/sound/{name}")
async def download_custom_sound(name: str, _: str = Depends(verify_box_download)):
    """Роздача MP3, OGG та WAV звуків реакцій та збережених голосових пресетів."""
    safe_name = re.sub(r"[^a-zA-Z0-9_.-]", "", name)[:36].lower()
    if not safe_name or safe_name in (".", ".."):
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
