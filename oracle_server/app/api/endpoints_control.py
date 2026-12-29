# Файл: oracle_server/app/api/endpoints_control.py
import os
import time
import secrets
import asyncio
from typing import Optional, Dict, Any
from fastapi import APIRouter, Body, Depends, UploadFile, File, Request, Response, HTTPException, Query, Cookie, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, StreamingResponse
import orjson

from app.core.config import settings, weak_secrets
from app.core.lamp import MAIN_LAMP, can_see, current_lamp, for_lamp, use_lamp
from app.core.logger import logger
from app.core.events import realtime_hub
from app.core.security import (
    NO_LAMP_YET,
    enter_lamp,
    same_secret,
    verify_access,
    verify_admin_access,
    verify_system_admin_access,
    oauth_state_lamp,
    verify_oauth_state,
    verify_signed_box_request,
    validate_telegram_init_data,
    get_client_ip,
    is_https_request,
    check_login_rate_limit,
    record_login_failure,
    clear_login_failures,
)
from app.core.memory_guard import memory_guard
from app.domain.schemas import (
    CommandPayload,
    LedLayoutRequest,
    AiPersonaConfigRequest,
    AiAskRequest,
    LampNameRequest,
    LampPersonRequest,
    TimerRequest,
    BirthdayRequest,
    LoginRequest,
    SpotifyActionRequest,
    VolumeControlRequest,
    VoiceConfigRequest,
    CreateCalendarEventRequest,
)
from app.core.tasks import spawn
from app.services.database_service import db_service
from app.services.state_service import state_service
from app.services.blackout_service import blackout_service
from app.services.ota_service import ota_service
from app.services.lamp_service import ADMIN, lamp_service
from app.services.media_service import media_service
from app.services.weather_ai_service import weather_ai_service
from app.services.audio_service import audio_service
from app.services.spotify_service import spotify_service
from app.services.infographic_service import infographic_service
from app.services.push_service import push_service
from app.services.routine_service import routine_service
from app.services.google_calendar_service import google_calendar_service
from app.services.maintenance_service import maintenance_service
from app.services.server_updater import server_updater
from app.services.setup_service import setup_service
from app.web.notice_html import notice_page
from app.web.portal_html import PORTAL_HTML
from app.web.legal_html import ABOUT_HTML, PRIVACY_POLICY_HTML, TERMS_OF_SERVICE_HTML

router = APIRouter(tags=["Web Studio & Remote Control v5.0"])


import hashlib
_PORTAL_ETAG = hashlib.md5(PORTAL_HTML.encode("utf-8")).hexdigest()

@router.api_route("/", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
async def serve_web_studio(request: Request):
    """Вбудований Glassmorphism Web-Термінал MagicBox Studio v5.0 з ETag та 304 валідацією."""
    if request.headers.get("if-none-match") == _PORTAL_ETAG:
        return Response(status_code=304)

    return HTMLResponse(
        content=PORTAL_HTML,
        headers={
            "ETag": _PORTAL_ETAG,
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@router.api_route("/about", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
async def serve_about():
    """Відкрита сторінка про лампу: Google вимагає опис додатка, доступний без входу."""
    return HTMLResponse(
        content=ABOUT_HTML,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.api_route("/privacy", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
async def serve_privacy_policy():
    """Публічна сторінка політики конфіденційності для Google Cloud OAuth Branding."""
    return HTMLResponse(
        content=PRIVACY_POLICY_HTML,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.api_route("/terms", methods=["GET", "HEAD"], response_class=HTMLResponse, include_in_schema=False)
async def serve_terms_of_service():
    """Публічна сторінка умов використання для Google Cloud OAuth Branding."""
    return HTMLResponse(
        content=TERMS_OF_SERVICE_HTML,
        headers={"Cache-Control": "public, max-age=3600"},
    )


@router.post("/api/v5/auth/login")
async def login_dashboard(req: LoginRequest, request: Request, response: Response):
    client_ip = get_client_ip(request)
    if not check_login_rate_limit(client_ip):
        raise HTTPException(
            status_code=429,
            detail="Забагато невдалих спроб входу. Зачекайте 15 хвилин.",
        )

    # Ролі доступу: admin за API_KEY або DASHBOARD_PASSWORD; owner лише за окремим OWNER_PASSWORD із .env
    role = None
    if same_secret(req.password, settings.API_KEY):
        role = "admin"
    elif same_secret(req.password, settings.DASHBOARD_PASSWORD):
        role = "admin"
    elif settings.OWNER_PASSWORD and same_secret(req.password, settings.OWNER_PASSWORD):
        role = "owner"

    if role:
        clear_login_failures(client_ip)
        session_token = secrets.token_urlsafe(36)
        db_service.create_session(session_token, role=role, duration_sec=86400 * 14)

        is_https = is_https_request(request)
        response.set_cookie(
            key="mb_session",
            value=session_token,
            httponly=True,
            secure=is_https,
            max_age=86400 * 14,
            samesite="lax",
        )
        return {"ok": True, "token": session_token, "role": role}

    record_login_failure(client_ip)
    raise HTTPException(status_code=401, detail="Невірний пароль")


@router.post("/api/v5/auth/logout")
async def logout_dashboard(response: Response, mb_session: Optional[str] = Cookie(None)):
    if mb_session:
        db_service.delete_session(mb_session)
    response.delete_cookie(key="mb_session")
    return {"ok": True}


@router.post("/api/v5/auth/tg-webapp")
async def login_telegram_webapp(request: Request, response: Response):
    """
    Автоматичний 1-клік вхід для Telegram Mini App за валідним криптографічним підписом initData
    з перевіркою свіжості auth_date (захист від replay-атак).
    """
    try:
        body = await request.json()
        init_data = body.get("init_data", "")
        user = validate_telegram_init_data(init_data, max_age_sec=86400)
        user_id = str(user.get("id", ""))

        if user_id in state_service.admins():
            role = "admin"
        elif user_id in lamp_service.guests():
            role = "owner"
        elif user_id in lamp_service.known_people():
            raise HTTPException(status_code=403, detail=NO_LAMP_YET)
        else:
            raise HTTPException(status_code=403, detail="Доступ заборонено для цього Telegram акаунту")
        enter_lamp(role, user_id, request.headers.get("x-lamp") or "")
        lamp_service.remember_name(user_id, str(user.get("first_name") or ""))

        session_token = secrets.token_urlsafe(36)
        db_service.create_session(session_token, role=role, duration_sec=86400 * 14, person=user_id)

        is_https = is_https_request(request)
        response.set_cookie(
            key="mb_session",
            value=session_token,
            httponly=True,
            secure=is_https,
            max_age=86400 * 14,
            samesite="lax",
        )

        fast_state = {"ok": True, **_dashboard_state(role, google_calendar_service.cached_event), **_dashboard_library()}
        return {"ok": True, "token": session_token, "role": role, "user": user, "state": fast_state}
    except HTTPException:
        raise
    except Exception as e:
        logger.error("TG WebApp auth error: %s", e)
        raise HTTPException(status_code=400, detail="Помилка авторизації Telegram")


@router.post("/api/v5/calendar/ical")
async def save_calendar_ical(request: Request, role: str = Depends(verify_access)):
    """Зберігає приватне iCal-посилання Google/Apple Календаря (із захистом від SSRF)."""
    body = await request.json()
    url = body.get("url", "").strip()
    if not url:
        raise HTTPException(status_code=400, detail="URL не може бути порожнім")
    try:
        google_calendar_service.save_ical_url(url)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))
    evs = await google_calendar_service.get_upcoming_events(max_results=5)
    return {"ok": True, "events_count": len(evs), "sample": evs[:2]}


def _dashboard_state(role: str, cal_event: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Легкий стан для Студії: усе, що показує головний екран."""
    return {
        "server_version": settings.VERSION,
        "user_role": role,
        "is_online": state_service.is_online(),
        "seconds_since_last_ping": state_service.seconds_since_seen(),
        "lamp": current_lamp(),
        "lamps": [{"id": lamp_id, "name": lamp_service.name(lamp_id)} for lamp_id in lamp_service.visible()],
        "mood": db_service.get_theme_mood(),
        "pending_commands": len(state_service.command_queue),
        "telemetry": state_service.latest_telemetry,
        "spotify": spotify_service.get_cached_state(),
        "quiet_hours": routine_service.get_quiet_hours(),
        "alarm": routine_service.get_alarm_config(),
        "timer": routine_service.get_timer(),
        "google_calendar_linked": google_calendar_service.is_linked(),
        "next_calendar_event": cal_event,
        "setup": setup_service.summary(),
        "spotify_view": int(db_service.get_setting("spotify_view", 0) or 0),
        "active_saver": db_service.get_setting("active_saver_name", "") or "",
        "resources": memory_guard.get_telemetry(),
    }


def _dashboard_library() -> Dict[str, Any]:
    """Рідко змінювана частина стану: гіфки, голоси, характер помічника."""
    return {
        "custom_media": db_service.list_custom_media(),
        "voice_presets": audio_service.list_voice_presets(),
        "ai_persona": {
            "name": state_service.ai_persona_name,
            "prompt": state_service.ai_system_prompt,
            "temperature": state_service.ai_temperature,
        },
        "tts_config": {
            "provider": db_service.get_setting("tts_provider", settings.TTS_PROVIDER),
            "edge_voice": db_service.get_setting("tts_edge_voice", settings.TTS_EDGE_VOICE),
            "clone_voice_id": db_service.get_setting("voice_clone_id", settings.VOICE_CLONE_ID),
        },
    }


@router.get("/api/v1/box/state")
@router.get("/api/v5/state")
async def get_full_cloud_state(hours: int = 24, fast: bool = False, role: str = Depends(verify_access)):
    if not fast:
        cal_event = await google_calendar_service.get_next_event()
        if spotify_service.is_linked():
            await spotify_service.fetch_current_playback()
    else:
        cal_event = google_calendar_service.cached_event

    resp = {"ok": True, "blackout": blackout_service.get_status(), **_dashboard_state(role, cal_event)}
    if not fast:
        resp["climate_history"] = db_service.get_climate_series(hours=hours)
        resp.update(_dashboard_library())
    return resp



@router.get("/api/v5/lamps")
async def list_lamps(role: str = Depends(verify_access)):
    lamps = []
    for lamp_id in lamp_service.visible():
        with for_lamp(lamp_id):
            t = state_service.latest_telemetry
            lamps.append({
                "id": lamp_id,
                "name": lamp_service.name(lamp_id),
                "online": state_service.is_online(),
                "seen_ago": state_service.seconds_since_seen(),
                "fw": t.get("fw", ""),
                **({"person": lamp_service.person()} if role == "admin" else {}),
            })
    if role != "admin":
        return {"ok": True, "lamps": lamps}
    people = sorted(lamp_service.known_people() - state_service.admins())
    return {"ok": True, "lamps": lamps, "people": [{"id": p, "name": lamp_service.person_name(p)} for p in people]}


@router.get("/api/v5/admin/security")
async def security_check(request: Request, _: str = Depends(verify_system_admin_access)):
    """Що захищено, а що варто виправити. Нічого не блокує, лише підказує."""
    weak_key, weak_password = weak_secrets()
    signed = state_service.latest_telemetry.get("sig")
    checks = [
        (is_https_request(request), "Студія відкрита через HTTPS", "Студія відкрита без HTTPS",
         "Пароль можна підгледіти в тій самій мережі. Потрібен домен із сертифікатом."),
        (realtime_hub.link.secure, "Зв'язок лампи із сервером зашифровано", "Лампа говорить із сервером без шифрування",
         "Адреса сервера в лампі має починатися з https."),
        (None if signed is None and not state_service.latest_telemetry else signed == 1,
         "Лампа приймає лише підписану прошивку", "Лампа прийме будь-яку прошивку", "Онови її: підпис перевіряється з версії 8.2."),
        (lamp_service.has_own_key(current_lamp()), "У лампи власний ключ", "Лампа користується спільним ключем",
         "Власний видається сам, щойно лампа оновиться до версії 8.2."),
        (not weak_password, "Пароль студії надійний", "Пароль студії простий", "Зміни DASHBOARD_PASSWORD у файлі .env на сервері: від 10 символів."),
        (not weak_key, "Спільний ключ надійний", "Спільний ключ простий", "Зміни MAGICBOX_KEY у файлі .env на сервері й у лампі: від 16 символів."),
    ]
    return {"ok": True, "checks": [{"ok": ok, "text": good if ok else bad, "hint": "" if ok else hint}
                                   for ok, good, bad, hint in checks if ok is not None]}


@router.post("/api/v5/lamps/{lamp_id}/name")
async def rename_lamp(lamp_id: str, req: LampNameRequest, _: str = Depends(verify_admin_access)):
    if not can_see(lamp_id) or not lamp_service.rename(lamp_id, req.name):
        raise HTTPException(status_code=400, detail="Така назва не підходить")
    return {"ok": True, "name": lamp_service.name(lamp_id)}


@router.post("/api/v5/lamps/{lamp_id}/person")
async def give_lamp(lamp_id: str, req: LampPersonRequest, _: str = Depends(verify_system_admin_access)):
    """Чия лампа: «admin», Telegram id людини або порожньо. Решта людей її більше не бачать."""
    if not lamp_service.give(lamp_id, ADMIN if req.person in state_service.admins() else req.person):
        raise HTTPException(status_code=400, detail="Не вдалося вибрати власника лампи")
    db_service.log_event("admin", "lamp", "give", {"lamp": lamp_id})
    with for_lamp(lamp_id):
        await realtime_hub.close_dashboards()
        linked = [name for name, on in (("Spotify", spotify_service.is_linked()), ("Google Календар", google_calendar_service.is_linked())) if on]
    return {"ok": True, "linked": linked}


@router.post("/api/v5/lamps/{lamp_id}/unlink")
async def unlink_lamp(lamp_id: str, _: str = Depends(verify_system_admin_access)):
    """Відключає від лампи Spotify і календар, щоб вони не дісталися наступній людині."""
    if not lamp_service.exists(lamp_id):
        raise HTTPException(status_code=404, detail="Такої лампи немає")
    with for_lamp(lamp_id):
        spotify_service.disconnect()
        google_calendar_service.disconnect()
        realtime_hub.emit_spotify_to_box(spotify_service.lamp_state())
        realtime_hub.emit_calendar_to_box(None)
    return {"ok": True}


@router.delete("/api/v5/lamps/{lamp_id}")
async def forget_lamp(lamp_id: str, _: str = Depends(verify_system_admin_access)):
    if lamp_id == MAIN_LAMP or not lamp_service.exists(lamp_id):
        raise HTTPException(status_code=400, detail="Першу лампу прибрати не можна")
    with for_lamp(lamp_id):
        spotify_service.disconnect()                    # разом із файлами обкладинок
        for media in db_service.list_custom_media():
            _remove_media(media["name"])
        await realtime_hub.close_dashboards()
    await realtime_hub.disconnect_lamp(lamp_id)
    lamp_service.forget(lamp_id)
    for service in (state_service, blackout_service, google_calendar_service, spotify_service):
        service.forget_lamp(lamp_id)
    return {"ok": True}


@router.post("/api/v5/auth/ws-ticket")
async def create_ws_ticket(request: Request, role: str = Depends(verify_access)):
    """
    Створює одноразовий квиток для безпечного WebSocket підключення (TTL 60 с).
    Дозволяє уникнути передачі постійних API-ключів або паролів у URL query-параметрах.
    """
    ticket = secrets.token_urlsafe(32)
    db_service.create_session(ticket, role=role, duration_sec=60, person=request.state.person)
    return {"ok": True, "ticket": ticket}


# Єдиний список для WebSocket і HTTP: що може кожен користувач Студії, а що лише адміністратор
_USER_CMD_KEYS = frozenset({
    "set_mode", "set_brt", "brt_pct", "brt_preset", "speed", "set_speed",
    "custom_r", "custom_g", "custom_b", "custom_w", "set_screen", "sleep",
    "volume", "muted", "touch_beep", "touch_profile", "dnd", "silent",
    "stop_media", "media_timer", "sender", "msg", "clear_saver", "screen_angle",
    "cl_bg", "sp_view", "timer_min", "music_fps", "night_dim",
})
_ADMIN_CMD_KEYS = frozenset({
    "sys_cmd", "ota_url", "ota_sha256", "set_oracle_url", "set_oracle_key",
    "led_cal_px", "set_led_topology", "bottom_count", "back_count", "front_offset",
    "reversed", "max_ma", "led_count", "led_offset", "led_reverse", "led_max_ma",
    "t_off", "h_off", "p_off", "temp_offset", "hum_offset", "pres_offset", "birthday_celebrate",
})


@router.websocket("/ws/dashboard")
async def dashboard_websocket(ws: WebSocket):
    """
    Постійний двосторонній WebSocket канал для MagicBox Studio & Telegram WebApp.
    Миттєва передача команд та стан без HTTP-опитування (0.00% CPU, 15ms latency).
    """
    # Захист від CSWSH: перевіряємо Origin, якщо він переданий браузером
    origin = ws.headers.get("origin", "").strip()
    if origin:
        import urllib.parse as _up
        orig_host = (_up.urlparse(origin).hostname or "").lower()
        req_host = (ws.headers.get("host", "").split(":")[0] or "").lower()
        pub_host = (_up.urlparse(settings.PUBLIC_SERVER_URL).hostname or "").lower()
        allowed_hosts = {h for h in (req_host, pub_host, "localhost", "127.0.0.1") if h}
        if orig_host and orig_host not in allowed_hosts:
            logger.warning("Rejecting cross-origin dashboard WS from %s", origin)
            await ws.close(code=1008)
            return

    ticket_param = ws.query_params.get("ticket") or ""
    token = ws.cookies.get("mb_session") or ticket_param or ws.query_params.get("token") or ws.query_params.get("key") or ""
    role, person = "", ""
    if token:
        if same_secret(token, settings.API_KEY) or same_secret(token, settings.DASHBOARD_PASSWORD):
            role = "admin"
        else:
            role, person = db_service.session_of(token) or ("", "")
            # Одноразовий квиток споживається миттєво при встановленні WS-з'єднання
            if role and ticket_param and token == ticket_param:
                db_service.delete_session(ticket_param)

    if not role or not enter_lamp(role, person, ws.query_params.get("lamp") or ""):
        logger.debug("Rejecting unauthenticated dashboard WS connection (1008)")
        await ws.close(code=1008)
        return

    if ws.query_params.get("token") or ws.query_params.get("key"):
        logger.debug("Dashboard WS connected via query param; recommend cookies or /api/v5/auth/ws-ticket")

    await realtime_hub.register_dashboard_ws(ws)
    if spotify_service.is_linked():
        spawn(spotify_service.fetch_current_playback())
    try:
        # 1. Відправляємо швидкий початковий стан при підключенні
        cal_ev = await google_calendar_service.get_next_event()
        fast_init = {"type": "init", "state": {**_dashboard_state(role, cal_ev), **_dashboard_library()}}
        await ws.send_text(orjson.dumps(fast_init).decode("utf-8"))

        while True:
            raw_text = await ws.receive_text()
            try:
                data = orjson.loads(raw_text)
            except Exception:
                await ws.send_text(orjson.dumps({"type": "error", "error": "Invalid JSON"}).decode("utf-8"))
                continue

            act = data.get("action")
            try:
                if act == "cmd":
                    payload = data.get("payload", {})
                    if payload and isinstance(payload, dict):
                        allowed_keys = (_USER_CMD_KEYS | _ADMIN_CMD_KEYS) if role == "admin" else _USER_CMD_KEYS
                        filtered = {k: v for k, v in payload.items() if k in allowed_keys}
                        if not filtered:
                            await ws.send_text(orjson.dumps({"type": "error", "action": "cmd", "error": "Forbidden or unsupported command keys"}).decode("utf-8"))
                            continue
                        state_service.enqueue_raw(filtered)
                    await ws.send_text(orjson.dumps({"type": "cmd_ack", "ok": True}).decode("utf-8"))

                elif act == "spotify":
                    sp_act = str(data.get("action_name", ""))
                    if sp_act:
                        ok = await spotify_service.player_action(sp_act)
                        await ws.send_text(orjson.dumps({
                            "type": "spotify_ack", "ok": ok, "error": spotify_service.last_action_error,
                        }).decode("utf-8"))

                elif act == "volume":
                    vol = data.get("volume")
                    muted = data.get("muted")
                    touch_beep = data.get("touch_beep")
                    cmd = {}
                    if vol is not None:
                        cmd["volume"] = max(0, min(21, int(vol)))
                    if muted is not None:
                        cmd["muted"] = bool(muted)
                    if touch_beep is not None:
                        cmd["touch_beep"] = bool(touch_beep)
                    if cmd:
                        state_service.enqueue_raw(cmd)
                    await ws.send_text(orjson.dumps({"type": "volume_ack", "ok": True}).decode("utf-8"))

                elif act == "dnd":
                    enabled_arg = None if "enabled" not in data else bool(data["enabled"])
                    res = state_service.toggle_dnd(enabled=enabled_arg)
                    await ws.send_text(orjson.dumps({"type": "dnd_ack", **res}).decode("utf-8"))

                elif act == "silent_push":
                    msg = str(data.get("message", "")).strip()
                    if msg:
                        state_service.enqueue_raw({"msg": msg, "sender": "Studio", "silent": True})
                    await ws.send_text(orjson.dumps({"type": "silent_push_ack", "ok": True}).decode("utf-8"))

                elif act == "ping":
                    await ws.send_text(orjson.dumps({"type": "pong"}).decode("utf-8"))

                elif act == "get_state":
                    cal_ev = await google_calendar_service.get_next_event()
                    st = {"type": "state", "state": _dashboard_state(role, cal_ev)}
                    await ws.send_text(orjson.dumps(st).decode("utf-8"))
            except Exception as act_err:
                logger.warning("Error processing dashboard WS action %s: %s", act, act_err)
                await ws.send_text(orjson.dumps({"type": "error", "action": act, "error": str(act_err)}).decode("utf-8"))

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.debug("Dashboard WS handler closed: %s", e)
    finally:
        realtime_hub.unregister_dashboard_ws(ws)



@router.post("/api/v1/box/command")
@router.post("/api/v5/command")
async def enqueue_command(cmd: CommandPayload, role: str = Depends(verify_access)):
    if role != "admin":
        payload_dict = cmd.model_dump(exclude_none=True)
        forbidden = sorted(k for k in payload_dict if k in _ADMIN_CMD_KEYS)
        if forbidden:
            raise HTTPException(
                status_code=403,
                detail=f"Forbidden: Команди {', '.join(forbidden)} дозволені лише адміністратору",
            )
    queued = state_service.enqueue_command(cmd)
    return {"ok": True, "queued": queued}


@router.post("/api/v5/led/topology")
async def set_led_topology(req: LedLayoutRequest, _: str = Depends(verify_system_admin_access)):
    """Встановлює топологію та ліміти живлення стрічки SK6812."""
    cmd = {
        "led_count": req.led_count,
        "led_offset": req.led_offset,
        "led_reverse": req.led_reverse,
        "led_max_ma": req.led_max_ma,
        "zt_s": req.zone_top_s,
        "zt_l": req.zone_top_l,
        "zr_s": req.zone_rgt_s,
        "zr_l": req.zone_rgt_l,
        "zb_s": req.zone_bot_s,
        "zb_l": req.zone_bot_l,
        "zl_s": req.zone_lft_s,
        "zl_l": req.zone_lft_l,
    }
    queued = state_service.enqueue_raw(cmd)
    return {"ok": True, "queued": queued, "topology": cmd}


@router.get("/api/v1/weather")
async def get_weather_and_barometer(_: str = Depends(verify_access)):
    return await weather_ai_service.get_combined_weather()


@router.post("/api/v1/ai/briefing")
async def trigger_ai_briefing(req: AiAskRequest, _: str = Depends(verify_access)):
    return await weather_ai_service.generate_smart_briefing(req.custom_note or "", speak=req.speak)


@router.post("/api/v5/ai/persona")
async def update_ai_persona(req: AiPersonaConfigRequest, _: str = Depends(verify_access)):
    state_service.save_ai_persona(req.persona_name, req.system_prompt, req.temperature)
    return {"ok": True, "persona_name": state_service.ai_persona_name}


@router.post("/api/v1/media/upload-image")
@router.post("/api/v5/media/upload")
async def upload_custom_media(
    request: Request,
    save_name: str = "",
    set_as_saver: bool = False,
    timer_min: int = Query(0, description="Таймер показу в хвилинах (0 = безкінечно)"),
    file: UploadFile = File(...),
    _: str = Depends(verify_access),
):
    meta = await media_service.handle_upload(
        file,
        str(request.base_url),
        save_name=save_name,
        set_as_saver=set_as_saver,
        media_timer_min=timer_min if timer_min > 0 else None,
    )
    return {"ok": True, **meta}


@router.post("/api/v1/media/sticker/{name}")
@router.post("/api/v5/media/trigger/{name}")
async def trigger_saved_media(
    name: str,
    request: Request,
    saver: bool = Query(False, description="Встановити як постійну заставку (Вікно 2)"),
    timer_min: int = Query(0, description="Таймер показу в хвилинах (0 = безкінечно)"),
    _: str = Depends(verify_access),
):
    return media_service.trigger_saved_media(
        name,
        str(request.base_url),
        set_as_saver=saver,
        media_timer_min=timer_min if timer_min > 0 else None,
    )


def _remove_media(name: str) -> bool:
    """Прибирає файл із галереї поточної лампи разом із мініатюрою й прев'ю."""
    import re
    safe_name = re.sub(r"[^a-zA-Z0-9_-]", "", name)
    fpath = db_service.delete_custom_media(name)
    if fpath is None:
        return False
    if os.path.exists(fpath):
        try:
            os.remove(fpath)
        except OSError:
            pass
    for derived in (f"{safe_name}_thumb.png", f"{safe_name}_preview.webp"):
        derived_path = os.path.join(settings.STICKERS_DIR, derived)
        if os.path.exists(derived_path):
            try:
                os.remove(derived_path)
            except OSError:
                pass
    return True


@router.delete("/api/v5/media/{name}")
async def delete_custom_media(name: str, _: str = Depends(verify_access)):
    _remove_media(name)
    if db_service.get_setting("active_saver_name", "") == name:
        db_service.set_active_saver("")
        state_service.enqueue_raw({"clear_saver": True})
    memory_guard.recalculate_disk_usage()
    return {"ok": True, "deleted": name}


def _make_thumbnail(file_path: str, thumb_path: str) -> None:
    from PIL import Image
    import numpy as np
    with open(file_path, "rb") as f:
        f.seek(16)
        raw_rgb565 = f.read(115200)
    if len(raw_rgb565) < 115200:
        return
    u16 = np.frombuffer(raw_rgb565, dtype=">u2").reshape((240, 240))
    r = (((u16 >> 11) & 0x1F) * 255 // 31).astype(np.uint8)
    g = (((u16 >> 5) & 0x3F) * 255 // 63).astype(np.uint8)
    b = ((u16 & 0x1F) * 255 // 31).astype(np.uint8)
    rgb = np.stack([r, g, b], axis=-1)
    img = Image.fromarray(rgb, "RGB").resize((80, 80), Image.Resampling.LANCZOS)
    img.save(thumb_path, "PNG")


@router.get("/api/v5/media/thumb/{name}")
async def get_media_thumbnail(name: str, _: str = Depends(verify_access)):
    """Генерує та кешує швидку мініатюру 80x80 PNG для галереї стікерів (лише для авторизованих)."""
    import re
    safe_name = re.sub(r"[^a-zA-Z0-9_-]", "", name)
    file_path = os.path.join(settings.STICKERS_DIR, f"{safe_name}.mbx")
    if not db_service.get_media_by_name(safe_name) or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Media not found")

    thumb_path = os.path.join(settings.STICKERS_DIR, f"{safe_name}_thumb.png")
    headers = {"Cache-Control": "private, max-age=86400"}
    if os.path.exists(thumb_path):
        return FileResponse(thumb_path, media_type="image/png", headers=headers)

    await asyncio.to_thread(_make_thumbnail, file_path, thumb_path)
    if not os.path.exists(thumb_path):
        raise HTTPException(status_code=400, detail="Corrupted mbx")
    return FileResponse(thumb_path, media_type="image/png", headers=headers)


def _make_preview(file_path: str, out_path: str, fps: int) -> None:
    """Збирає анімований WebP рівно з тих кадрів, які показує лампа."""
    import numpy as np
    from PIL import Image

    frame_bytes = 240 * 240 * 2
    count = min((os.path.getsize(file_path) - 16) // frame_bytes, 60)
    if count < 1:
        return
    frames = []
    with open(file_path, "rb") as f:
        f.seek(16)
        for _ in range(count):
            u16 = np.frombuffer(f.read(frame_bytes), dtype=">u2").reshape((240, 240))
            rgb = np.stack([
                ((u16 >> 11) & 0x1F) * 255 // 31,
                ((u16 >> 5) & 0x3F) * 255 // 63,
                (u16 & 0x1F) * 255 // 31,
            ], axis=-1).astype(np.uint8)
            frames.append(Image.fromarray(rgb, "RGB"))
    tmp_path = out_path + ".tmp"
    frames[0].save(
        tmp_path, "WEBP", save_all=True, append_images=frames[1:],
        duration=max(40, 1000 // max(1, fps)), loop=0, quality=72, method=2,
    )
    os.replace(tmp_path, out_path)


@router.get("/api/v5/media/preview/{name}")
async def get_media_preview(name: str, _: str = Depends(verify_access)):
    """Анімоване прев'ю гіфки для Студії (той самий вигляд, що й на екрані лампи)."""
    import re
    safe_name = re.sub(r"[^a-zA-Z0-9_-]", "", name)
    info = db_service.get_media_by_name(safe_name)
    file_path = os.path.join(settings.STICKERS_DIR, f"{safe_name}.mbx")
    if not info or not os.path.exists(file_path):
        raise HTTPException(status_code=404, detail="Гіфку не знайдено")
    out_path = os.path.join(settings.STICKERS_DIR, f"{safe_name}_preview.webp")
    if not os.path.exists(out_path) or os.path.getmtime(out_path) < os.path.getmtime(file_path):
        await asyncio.to_thread(_make_preview, file_path, out_path, int(info["fps"] or 10))
    if not os.path.exists(out_path):
        raise HTTPException(status_code=400, detail="Файл гіфки пошкоджено")
    return FileResponse(out_path, media_type="image/webp", headers={"Cache-Control": "private, max-age=86400"})


@router.post("/api/v5/spotify/seek")
async def spotify_seek(request: Request, _: str = Depends(verify_access)):
    """Перемотування треку Spotify на вказану секунду (Seek)."""
    body = await request.json()
    pos_ms = int(body.get("position_ms", 0))
    ok = await spotify_service.seek_track(pos_ms)
    return {"ok": ok, "position_ms": pos_ms, "error": spotify_service.last_action_error}


@router.get("/api/v5/spotify/login")
async def get_spotify_login(request: Request, _: str = Depends(verify_access)):
    url = spotify_service.get_authorize_url(str(request.base_url))
    return {"ok": True, "auth_url": url}


@router.post("/api/v5/spotify/credentials")
async def save_spotify_credentials(request: Request, _: str = Depends(verify_system_admin_access)):
    body = await request.json()
    cid = body.get("client_id", "").strip()
    csec = body.get("client_secret", "").strip()
    if not cid or not csec:
        raise HTTPException(status_code=400, detail="Client ID та Client Secret обов'язкові")
    spotify_service.save_credentials(cid, csec)
    url = spotify_service.get_authorize_url(str(request.base_url))
    return {"ok": True, "auth_url": url}


@router.get("/connect/{service}", include_in_schema=False)
@router.get("/connect/{service}/{lamp_id}", include_in_schema=False)
async def connect_service(service: str, request: Request, lamp_id: str = ""):
    """Підписане посилання з бота. Вхід у Spotify чи Google живе 15 хвилин, тож адресу створюємо в мить натискання."""
    if not verify_signed_box_request(request) or not lamp_service.exists(lamp_id):
        return notice_page("Посилання застаріло", "Напиши боту /setup, і він надішле свіже.", ok=False)
    use_lamp(lamp_id)
    provider = {"spotify": spotify_service, "calendar": google_calendar_service}.get(service)
    url = provider.get_authorize_url(state_service.resolve_public_url(str(request.base_url))) if provider else None
    if not url:
        return notice_page("Ще не налаштовано", "Адміністратор має додати ключі цього сервісу на сервері.", ok=False)
    return RedirectResponse(url, status_code=307)


def _returned_from(provider: str, state: Optional[str]) -> bool:
    """Spotify і Google повертають браузер, а не лампу: чия вона, каже підпис у state."""
    if not state or not verify_oauth_state(provider, state) or not lamp_service.exists(oauth_state_lamp(state)):
        return False
    use_lamp(oauth_state_lamp(state))
    return True


async def _tell_linked(text: str, admins_only: bool = False) -> None:
    try:
        from app.services.bot_service import bot_service
        await bot_service.tell_lamp_people(text, admins_only)
        await bot_service.refresh_setup()
    except Exception as notify_err:
        logger.warning("Telegram notification error after linking: %s", notify_err)


@router.get("/api/v5/spotify/callback", response_class=HTMLResponse)
async def spotify_oauth_callback(request: Request, code: str = Query(""), state: Optional[str] = Query(None)):
    if not _returned_from("spotify", state):
        return notice_page("Посилання застаріло", "Почни підключення Spotify ще раз зі Студії або з бота.", ok=False)
    if not code:
        return notice_page("Spotify не підключено", "Доступ не надано. Щоб підключити, почни ще раз зі Студії.", ok=False)
    ok = await spotify_service.handle_callback(code, str(request.base_url))
    problem = await spotify_service.link_problem() if ok else ""
    if problem:
        await _tell_linked(
            "<b>Spotify не пускає новий акаунт.</b>\n"
            "Додай його ім'я й пошту в кабінеті developer.spotify.com/dashboard: твій додаток, вкладка User Management. "
            "Після цього Spotify треба підключити ще раз.",
            admins_only=True,
        )
        return notice_page("Spotify ще не пускає цей акаунт", problem, ok=False)
    if ok:
        await _tell_linked("<b>Spotify підключено.</b>\nУвімкни музику, і обкладинка з'явиться на лампі.")
        return notice_page("Spotify підключено", "Обкладинка й назва треку з'являться на лампі, щойно заграє музика.")
    return notice_page("Spotify не підключився", "Перевір Client ID та Client Secret у налаштуваннях сервера і спробуй ще раз.", ok=False)


@router.post("/api/v5/spotify/action")
async def spotify_action(req: SpotifyActionRequest, _: str = Depends(verify_access)):
    ok = await spotify_service.player_action(req.action)
    return {"ok": ok, "state": spotify_service.get_cached_state(), "error": spotify_service.last_action_error}


@router.get("/api/v5/spotify/state")
async def get_spotify_state(_: str = Depends(verify_access)):
    return {"ok": True, "spotify": spotify_service.get_cached_state()}


@router.post("/api/v5/spotify/disconnect")
async def disconnect_spotify(_: str = Depends(verify_access)):
    """Відключити Spotify акаунт та очистити токени/вініл."""
    spotify_service.disconnect()
    return {"ok": True}


@router.post("/api/v1/audio/upload-sound")
async def upload_custom_sound(
    request: Request,
    name: str,
    file: UploadFile = File(...),
    _: str = Depends(verify_access),
):
    return await audio_service.save_custom_sound_upload(name, file, str(request.base_url))


@router.post("/api/v1/audio/tts")
async def trigger_tts_speech(text: str, request: Request, _: str = Depends(verify_access)):
    return await audio_service.speak_text(text, str(request.base_url))


@router.post("/api/v1/ota/upload")
async def upload_ota_binary(request: Request, file: UploadFile = File(...), _: str = Depends(verify_system_admin_access)):
    return await ota_service.save_and_queue_firmware(file, str(request.base_url))


@router.post("/api/v5/queue/clear")
async def clear_command_queue(_: str = Depends(verify_admin_access)):
    """Очищує чергу відкладених офлайн-команд (RAM + SQLite)."""
    cleared = state_service.clear_queue()
    return {"ok": True, "cleared": cleared, "pending_commands": 0}


@router.post("/api/v5/media/stop")
async def stop_active_media(_: str = Depends(verify_access)):
    """Зупинити активний показ медіа на лампі та повернутися на попередній екран."""
    media_service.stop_media()
    return {"ok": True, "message": "Зупинка медіа відправлена"}


@router.post("/api/v5/media/timer")
async def set_media_timer(
    minutes: int = Query(..., ge=0, le=1440, description="Хвилини (0 = безкінечно)"),
    _: str = Depends(verify_access),
):
    """Встановити таймер для поточного показу медіа."""
    media_service.set_timer(minutes)
    return {"ok": True, "timer_min": minutes}


@router.get("/api/v5/infographic/png")
async def get_infographic_png(_: str = Depends(verify_access)):
    """Повертає згенеровану 800x500 інфографіку у стилі Hallmark Obsidian."""
    png_path = await infographic_service.generate_infographic_png()
    if not os.path.exists(png_path):
        raise HTTPException(status_code=500, detail="Infographic generation failed")
    return FileResponse(png_path, media_type="image/png", filename="hallmark_infographic.png")


@router.post("/api/v5/climate/calibrate")
async def calibrate_climate(
    t_off: Optional[float] = Query(None, description="Зміщення температури (°C)"),
    h_off: Optional[float] = Query(None, description="Зміщення вологості (%)"),
    p_off: Optional[float] = Query(None, description="Зміщення барометра (мм рт. ст.)"),
    _: str = Depends(verify_access),
):
    """Калібрування кліматичних датчиків SmartLamp (збереження в NVS та передача на плату)."""
    cmd = {}
    if t_off is not None:
        cmd["t_off"] = float(t_off)
        db_service.set_setting("climate_t_off", str(t_off))
    if h_off is not None:
        cmd["h_off"] = float(h_off)
        db_service.set_setting("climate_h_off", str(h_off))
    if p_off is not None:
        cmd["p_off"] = float(p_off)
        db_service.set_setting("climate_p_off", str(p_off))

    if cmd:
        state_service.enqueue_raw(cmd)
    return {"ok": True, "calibration": cmd}


@router.post("/api/v5/audio/volume")
async def set_audio_volume(req: VolumeControlRequest, _: str = Depends(verify_access)):
    """Керування гучністю (0..21), Mute та звуком сенсорних кнопок."""
    cmd = CommandPayload(
        volume=req.volume,
        muted=req.muted,
        touch_beep=req.touch_beep,
    )
    queued = state_service.enqueue_command(cmd)
    return {"ok": True, "queued": queued, "volume": req.volume, "muted": req.muted, "touch_beep": req.touch_beep}


@router.post("/api/v5/audio/voice-config")
async def configure_voice(req: VoiceConfigRequest, _: str = Depends(verify_access)):
    """Налаштування провайдера TTS (Edge-TTS, ElevenLabs, Fish Audio) та голосу."""
    norm_provider = None
    if req.provider:
        raw_p = req.provider.strip().lower()
        norm_provider = "edge" if raw_p in ("edge", "edge-tts") else raw_p
        db_service.set_setting("tts_provider", norm_provider)
    if req.voice_name:
        db_service.set_setting("tts_edge_voice", req.voice_name)
    if req.voice_id:
        db_service.set_setting("voice_clone_id", req.voice_id)
    if req.api_key:
        db_service.set_setting("voice_clone_api_key", req.api_key.strip())
    return {
        "ok": True,
        "provider": norm_provider or db_service.get_setting("tts_provider", settings.TTS_PROVIDER),
        "voice_name": req.voice_name or db_service.get_setting("tts_edge_voice", settings.TTS_EDGE_VOICE),
        "voice_id": req.voice_id or db_service.get_setting("voice_clone_id", settings.VOICE_CLONE_ID),
    }


@router.get("/api/v5/audio/presets")
async def list_voice_presets(_: str = Depends(verify_access)):
    """Список збережених голосових пресетів."""
    return {"ok": True, "presets": audio_service.list_voice_presets()}


@router.post("/api/v5/audio/preset/{name}/play")
async def play_voice_preset(name: str, request: Request, _: str = Depends(verify_access)):
    """Озвучити збережену фразу на лампі."""
    ok = await audio_service.play_voice_preset(name, str(request.base_url))
    if not ok:
        raise HTTPException(status_code=404, detail="Пресет не знайдено або файл відсутній")
    return {"ok": True, "played": name}


# ====================================================================
# ФАЗА 5: ОСОБИСТИЙ GOOGLE КАЛЕНДАР НАСТІ (ZERO-KNOWLEDGE PRIVACY)
# ====================================================================

@router.get("/api/v5/google/login")
@router.get("/api/v5/calendar/login")
async def get_google_login(request: Request, _: str = Depends(verify_access)):
    url = google_calendar_service.get_authorize_url(str(request.base_url))
    return {"ok": True, "auth_url": url, "url": url}


@router.post("/api/v5/google/credentials")
async def save_google_credentials(request: Request, _: str = Depends(verify_system_admin_access)):
    body = await request.json()
    cid = body.get("client_id", "").strip()
    csec = body.get("client_secret", "").strip()
    if not cid or not csec:
        raise HTTPException(status_code=400, detail="Client ID та Client Secret обов'язкові")
    google_calendar_service.save_credentials(cid, csec)
    url = google_calendar_service.get_authorize_url(str(request.base_url))
    return {"ok": True, "auth_url": url}


@router.get("/api/v5/google/callback", response_class=HTMLResponse)
async def google_oauth_callback(request: Request, code: str = Query(""), state: Optional[str] = Query(None)):
    if not _returned_from("google", state):
        return notice_page("Посилання застаріло", "Почни підключення Google Календаря ще раз зі Студії або з бота.", ok=False)
    if not code:                                                     # на сторінці Google натиснули «Повернутися» чи «Скасувати»
        return notice_page("Календар не підключено", "Доступ не надано. Щоб підключити, почни ще раз зі Студії.", ok=False)
    ok = await google_calendar_service.handle_callback(code, str(request.base_url))
    problem = await google_calendar_service.link_problem() if ok else ""
    if problem:
        return notice_page("Google не віддає події", problem, ok=False)
    if ok:
        await _tell_linked("<b>Google Календар підключено.</b>\nНайближча справа з'явиться на лампі.")
        return notice_page("Google Календар підключено", "Лампа нагадуватиме про найближчі події.")
    return notice_page("Google Календар не підключився", "Перевір GOOGLE_CLIENT_ID та GOOGLE_CLIENT_SECRET у налаштуваннях сервера і спробуй ще раз.", ok=False)


@router.get("/api/v5/google/status")
async def get_google_status(_: str = Depends(verify_access)):
    return {
        "ok": True,
        "is_linked": google_calendar_service.is_linked(),
        "next_event": await google_calendar_service.get_next_event(),
    }


@router.post("/api/v5/google/disconnect")
@router.post("/api/v5/calendar/disconnect")
async def disconnect_google(_: str = Depends(verify_access)):
    google_calendar_service.disconnect()
    return {"ok": True}


# ====================================================================
# УНІФІКОВАНИЙ КАЛЕНДАР ТА СИНХРОНІЗАЦІЯ ДЛЯ ЗОВНІШНІХ БОТІВ
# ====================================================================

@router.get("/api/v5/calendar/events")
async def list_calendar_events(limit: int = Query(15, ge=1, le=50), _: str = Depends(verify_access)):
    """Отримати об'єднаний список майбутніх подій (Google Calendar + Telegram бот)."""
    events = await google_calendar_service.get_upcoming_events(max_results=limit)
    next_ev = await google_calendar_service.get_next_event()
    return {
        "ok": True,
        "is_linked": google_calendar_service.is_linked(),
        "next_event": next_ev,
        "events": events,
    }


@router.post("/api/v5/calendar/events")
async def create_calendar_event(req: CreateCalendarEventRequest, _: str = Depends(verify_access)):
    """
    Додати нову подію в календар (з Google Calendar або окремого бота):
    - Зберігає в базу.
    - Синхронізує з Google Calendar (якщо підключено).
    - Миттєво виводить на Smart Hub екран лампи, якщо подія найближча.
    """
    import datetime
    now_dt = routine_service.get_kyiv_now()

    # Парсинг дати та часу
    target_date = req.date_str or now_dt.strftime("%Y-%m-%d")
    try:
        if "T" in req.time_str:
            start_dt = datetime.datetime.fromisoformat(req.time_str.replace("Z", "+00:00"))
        else:
            parts = req.time_str.strip().split(":")
            h, m = int(parts[0]), int(parts[1]) if len(parts) > 1 else 0
            d_parts = list(map(int, target_date.split("-")))
            start_dt = datetime.datetime(d_parts[0], d_parts[1], d_parts[2], h, m, tzinfo=now_dt.tzinfo)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Некоректний формат часу: {e}")

    end_dt = start_dt + datetime.timedelta(minutes=req.duration_min or 60)
    saved = await google_calendar_service.create_event(
        summary=req.summary,
        start_dt=start_dt,
        end_dt=end_dt,
        description=req.description or "",
        source=req.source or "api",
    )
    realtime_hub.emit_calendar_to_box(await google_calendar_service.get_next_event())
    return {"ok": True, "event": saved}


@router.delete("/api/v5/calendar/events/{event_id}")
async def delete_calendar_event(event_id: str, _: str = Depends(verify_access)):
    """Видалити подію за її ідентифікатором."""
    ok = await google_calendar_service.delete_event(event_id)
    realtime_hub.emit_calendar_to_box(await google_calendar_service.get_next_event())
    return {"ok": ok}


@router.post("/api/v5/calendar/sync")
async def force_calendar_sync(_: str = Depends(verify_access)):
    """Примусово оновити події з Google Calendar та оновити стан лампи."""
    google_calendar_service.invalidate()
    next_ev = await google_calendar_service.get_next_event()
    realtime_hub.emit_calendar_to_box(next_ev)
    return {"ok": True, "next_event": next_ev}


@router.post("/api/v5/dnd/toggle")
async def toggle_dnd(
    enabled: Optional[bool] = None,
    payload: Optional[Dict[str, Any]] = Body(default=None),
    _: str = Depends(verify_access),
):
    """Перемкнути режим DND (Не турбувати) зі збереженням та відновленням яскравості."""
    eff_enabled = enabled
    if eff_enabled is None and isinstance(payload, dict) and "enabled" in payload:
        eff_enabled = bool(payload["enabled"])
    return state_service.toggle_dnd(enabled=eff_enabled)


# ====================================================================
# ФАЗА 4: ЗАХИСТ ЗАТИШКУ ТА ЩОДЕННОЇ РУТИНИ
# ====================================================================

@router.get("/api/v5/routine/quiet-hours")
@router.get("/api/v5/nastya/quiet-hours", include_in_schema=False)
async def get_quiet_hours(_: str = Depends(verify_access)):
    return {"ok": True, **routine_service.get_quiet_hours()}


@router.post("/api/v5/routine/quiet-hours")
@router.post("/api/v5/nastya/quiet-hours", include_in_schema=False)
async def update_quiet_hours(
    request: Request,
    enabled: Optional[bool] = Query(None),
    start: Optional[str] = Query(None),
    end: Optional[str] = Query(None),
    _: str = Depends(verify_access),
):
    """Оновлення налаштувань тихих годин (підтримує як JSON body, так і query-параметри)."""
    body_data = {}
    try:
        body_data = await request.json()
    except Exception:
        pass

    en = body_data.get("enabled", enabled if enabled is not None else True)
    st = body_data.get("start", start or "23:00")
    ed = body_data.get("end", end or "08:00")
    try:
        routine_service.set_quiet_hours(en, st, ed)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))
    return {"ok": True, **routine_service.get_quiet_hours()}


@router.get("/api/v5/routine/alarm")
@router.get("/api/v5/nastya/alarm", include_in_schema=False)
async def get_alarm(_: str = Depends(verify_access)):
    return {"ok": True, **routine_service.get_alarm_config()}


@router.post("/api/v5/routine/alarm")
@router.post("/api/v5/nastya/alarm", include_in_schema=False)
async def update_alarm(
    request: Request,
    enabled: Optional[bool] = Query(None),
    time_str: Optional[str] = Query(None),
    days: Optional[str] = Query(None),
    _: str = Depends(verify_access),
):
    """Оновлення будильника (підтримує як JSON body, так і query-параметри)."""
    body_data = {}
    try:
        body_data = await request.json()
    except Exception:
        pass

    en = body_data.get("enabled", enabled if enabled is not None else True)
    t_val = body_data.get("time", body_data.get("time_str", time_str or "07:30"))
    d_raw = body_data.get("days", days or "0,1,2,3,4")
    if isinstance(d_raw, list):
        day_list = [int(x) for x in d_raw]
    else:
        day_list = [int(d.strip()) for d in str(d_raw).split(",") if d.strip().isdigit()]

    try:
        routine_service.set_alarm_config(en, t_val, day_list)
    except ValueError as err:
        raise HTTPException(status_code=400, detail=str(err))
    return {"ok": True, **routine_service.get_alarm_config()}


@router.post("/api/v5/routine/alarm/dismiss")
@router.post("/api/v5/nastya/alarm/dismiss", include_in_schema=False)
async def dismiss_alarm(_: str = Depends(verify_access)):
    """Скасувати найближчий дзвінок будильника (наступні за розкладом лишаються)."""
    routine_service.dismiss_alarm(upcoming=True)
    state_service.enqueue_raw({
        "stop_media": True,
        "set_mode": 0,
        "set_brt": "2",
    })
    return {"ok": True, "dismissed": True}


@router.post("/api/v5/timer")
async def set_timer(req: TimerRequest, _: str = Depends(verify_access)):
    """Запустити таймер на лампі; 0 хвилин зупиняє його."""
    timer = routine_service.start_timer(req.minutes) if req.minutes else routine_service.stop_timer()
    return {"ok": True, "timer": timer}


@router.post("/api/v5/admin/routine/birthday-celebration")
@router.post("/api/v5/admin/nastya/birthday-celebration", include_in_schema=False)
@router.post("/api/v5/admin/birthday-trigger", include_in_schema=False)
async def trigger_birthday_celebration(req: Optional[BirthdayRequest] = None, _: str = Depends(verify_admin_access)):
    """Адміністративне святкове привітання з Днем Народження."""
    db_service.set_setting("birthday_greeted", True)
    cmd = CommandPayload(
        birthday_celebrate=True,
        name=(req.name.strip() if req else "") or None,
        set_mode=4,
        set_brt="3",
        msg="З ДНЕМ НАРОДЖЕННЯ!",
    )
    state_service.enqueue_command(cmd)

    target_user_id = lamp_service.person_chat(state_service.admin_id)
    if settings.TG_BOT_TOKEN and target_user_id:
        from app.services.bot_service import bot_service
        await bot_service._api("sendMessage", {
            "chat_id": target_user_id,
            "text": "🎂 <b>З ДНЕМ НАРОДЖЕННЯ!</b> 🎉✨\n\nНехай кожен день буде сповнений тепла, затишку, радості та натхнення! Твоя SmartLamp поруч, щоб світити для тебе! 💖🎁",
            "parse_mode": "HTML",
            "reply_markup": bot_service._girl_kb(),
        })
    return {"ok": True, "message": "Привітання з Днем Народження успішно активовано!"}


@router.post("/api/v5/routine/morning-brief")
@router.post("/api/v5/routine/morning-brief/trigger", include_in_schema=False)
@router.post("/api/v5/nastya/morning-brief/trigger", include_in_schema=False)
async def trigger_morning_brief(_: str = Depends(verify_access)):
    brief = await routine_service.generate_morning_brief()
    target_user_id = lamp_service.person_chat(state_service.admin_id)
    if settings.TG_BOT_TOKEN and target_user_id:
        from app.services.bot_service import bot_service
        await bot_service._api("sendMessage", {
            "chat_id": target_user_id,
            "text": brief,
            "parse_mode": "HTML",
            "reply_markup": bot_service._girl_kb(),
        })
    return {"ok": True, "brief": brief}


# ====================================================================
# ФАЗА 5: ОБСЛУГОВУВАННЯ, СИСТЕМНИЙ АУДИТ ТА ЗДОРОВ'Я СЕРВЕРА
# ====================================================================

@router.get("/api/v5/admin/health-report")
async def get_system_health(_: str = Depends(verify_admin_access)):
    return {"ok": True, "report": maintenance_service.get_health_report()}


@router.get("/api/v5/metrics")
async def get_system_metrics(_: str = Depends(verify_access)):
    """
    Розширені системні метрики спостережуваності (Observability & Diagnostics):
    - Realtime WS: активність підключення лампи, кількість підключених дашбордів
    - Черга команд: кількість у персистентній черзі
    - Апаратні ресурси: RSS, доступна оперативна пам'ять, swap, CPU load
    - Телеметрія лампи: RSSI, реконекти, heap/psram ESP32
    - Spotify: статус лінкування, відтворення
    """
    now = time.time()
    last_seen_sec = round(now - state_service.last_seen, 1) if state_service.last_seen > 0 else None

    return {
        "ok": True,
        "version": settings.VERSION,
        "uptime_sec": round(now - state_service.boot_time, 1),
        "realtime": {
            "box_ws_connected": realtime_hub.is_box_ws_connected,
            "dashboard_clients": len(realtime_hub._dashboard_clients),
            "last_seen_sec_ago": last_seen_sec,
            "is_online": state_service.is_online(),
        },
        "queue": {
            "pending_count": len(state_service.command_queue),
        },
        "box": {
            "rssi": state_service.latest_telemetry.get("rssi"),
            "heap": state_service.latest_telemetry.get("heap"),
            "psram_free": state_service.latest_telemetry.get("psram_free"),
            "ws_reconnects": state_service.latest_telemetry.get("ws_rec", 0),
            "ota_in_progress": state_service.latest_telemetry.get("ota", 0),
        },
        "spotify": {
            "linked": spotify_service.is_linked(),
            "playing": spotify_service.get_cached_state().get("playing", False),
        },
        "system": memory_guard.get_telemetry(),
    }


@router.post("/api/v5/admin/backup")
@router.post("/api/v5/admin/backup-telegram", include_in_schema=False)
async def trigger_backup_now(_: str = Depends(verify_system_admin_access)):
    ok = await maintenance_service.send_weekly_backup_to_admin()
    return {"ok": ok, "message": "Бекап надіслано в Telegram" if ok else "Бекап збережено локально"}


@router.get("/api/v5/admin/routine/calendar-view")
@router.get("/api/v5/admin/routine/schedule", include_in_schema=False)
@router.get("/api/v5/admin/nastya-schedule", include_in_schema=False)
@router.get("/api/v5/admin/nastya/calendar-view", include_in_schema=False)
async def get_routine_schedule(_: str = Depends(verify_admin_access)):
    """Перегляд розкладу Google Календаря."""
    events = await google_calendar_service.get_upcoming_events(max_results=15)
    return {
        "ok": True,
        "events": events,
        "count": len(events),
        "synced_at": time.time(),
    }


@router.post("/api/v5/admin/routine/silent-push")
@router.post("/api/v5/admin/nastya/silent-push", include_in_schema=False)
async def trigger_silent_push(request: Request, _: str = Depends(verify_admin_access)):
    body = await request.json()
    msg = body.get("message", "").strip()
    if not msg:
        raise HTTPException(status_code=400, detail="Повідомлення не може бути порожнім")
    cmd = CommandPayload(sender="Studio", msg=msg)
    state_service.enqueue_command(cmd)
    target_user_id = lamp_service.person_chat()
    if settings.TG_BOT_TOKEN and target_user_id:
        import html as _html
        from app.services.bot_service import bot_service
        await bot_service._api("sendMessage", {
            "chat_id": target_user_id,
            "text": f"💌 <b>Нове повідомлення на лампі:</b>\n<i>«{_html.escape(msg)}»</i>",
            "parse_mode": "HTML",
            "disable_notification": True,
        })
    return {"ok": True, "message": "Тихе повідомлення надіслано"}


@router.post("/api/v5/admin/sandbox-reset")
@router.post("/api/v5/admin/reset-sandbox-for-nastya", include_in_schema=False)
async def reset_sandbox_for_nastya(_: str = Depends(verify_system_admin_access)):
    """
    Передподарункове скидання:
    - Відключає тестові Spotify та Google Calendar.
    - Видаляє тестові події, клімат, блекаути та історію здоров'я плати.
    - Віддає лампу людині з TG_GIRL_ID, а якщо його немає, то першому, хто відкриє код з екрана.
    - Зберігає кастомні наліпки/гіфки, звуки та налаштування AI.
    """
    spotify_service.disconnect()
    google_calendar_service.disconnect()
    purged = db_service.purge_sandbox_test_data()
    target_user = settings.TG_GIRL_ID
    lamp_service.give(current_lamp(), target_user)
    db_service.log_event("admin", "sandbox", "reset_sandbox", {"purged": purged, "target_user": target_user})
    return {
        "ok": True,
        "message": "Тестові сервіси відключено, тестові дані лампи очищено.",
        "purged": purged,
    }


@router.get("/api/v5/admin/events")
async def get_event_audit_log(
    limit: int = Query(50, ge=1, le=200),
    category: Optional[str] = Query(None),
    _: str = Depends(verify_admin_access),
):
    """Журнал системного аудиту та дій користувачів."""
    return {"ok": True, "events": db_service.get_recent_events(limit=limit, category=category)}


@router.get("/api/v5/admin/box-health")
async def get_box_health_history(
    hours: int = Query(24, ge=1, le=168),
    _: str = Depends(verify_admin_access),
):
    """Історія апаратного стану ESP32-S3 (Wi-Fi RSSI, Heap, PSRAM, ребути)."""
    return {"ok": True, "health": db_service.get_box_health_series(hours=hours)}


@router.get("/api/v5/admin/rollups")
async def get_telemetry_rollups(
    days: int = Query(14, ge=1, le=60),
    _: str = Depends(verify_admin_access),
):
    """Добова агрегована статистика мікроклімату та блекаутів."""
    return {"ok": True, "rollups": db_service.get_daily_rollups(days=days)}


# ====================================================================
# САМООНОВЛЕННЯ СЕРВЕРА (OTA ДЛЯ СЕРВЕРА v5.0)
# ====================================================================

@router.get("/api/v5/admin/server-update/status")
async def get_server_update_status(_: str = Depends(verify_system_admin_access)):
    """Перевіряє наявність нових оновлень на GitHub (неблокуюче)."""
    return await server_updater.check_for_updates_async()


@router.post("/api/v5/admin/server-update")
@router.post("/api/v5/admin/server-update/apply", include_in_schema=False)
async def trigger_server_update(_: str = Depends(verify_system_admin_access)):
    """Запускає процес самооновлення сервера з GitHub та перезапуск служби."""
    return await server_updater.perform_server_update()


# ====================================================================
# ФАЗА 6: СИСТЕМНІ КОМАНДИ ТА ДІАГНОСТИКА ШКАТУЛКИ (v5.3)
# ====================================================================

@router.post("/api/v5/system/reboot")
async def reboot_box(_: str = Depends(verify_system_admin_access)):
    """Перезавантажити ESP32-S3 через хмарну чергу."""
    cmd = CommandPayload(sys_cmd="reboot")
    state_service.enqueue_command(cmd)
    logger.info("Enqueued sys_cmd: reboot")
    return {"ok": True, "action": "reboot"}


@router.post("/api/v5/system/rollback")
async def rollback_box(_: str = Depends(verify_system_admin_access)):
    """Відкотити ESP32-S3 на попередній перевірений слот OTA (Zero-Brick Rollback)."""
    cmd = CommandPayload(sys_cmd="rollback")
    state_service.enqueue_command(cmd)
    logger.info("Enqueued sys_cmd: rollback")
    return {"ok": True, "action": "rollback"}


@router.post("/api/v5/system/clear-cache")
async def clear_box_cache(_: str = Depends(verify_system_admin_access)):
    """Очистити кеш заставки LittleFS та скинути налаштування на шкатулці."""
    cmd = CommandPayload(sys_cmd="clear_cache")
    state_service.enqueue_command(cmd)
    logger.info("Enqueued sys_cmd: clear_cache")
    return {"ok": True, "action": "clear_cache"}


@router.post("/api/v5/system/start-ap")
async def start_box_ap(_: str = Depends(verify_system_admin_access)):
    """Примусово запустити точку доступу SoftAP на шкатулці для налаштування Wi-Fi."""
    cmd = CommandPayload(sys_cmd="start_ap")
    state_service.enqueue_command(cmd)
    logger.info("Enqueued sys_cmd: start_ap")
    return {"ok": True, "action": "start_ap"}


@router.post("/api/v5/system/command")
@router.post("/api/v5/system/action")
async def send_system_command(payload: Dict[str, str], _: str = Depends(verify_system_admin_access)):
    """Універсальний виклик системної команди: 'reboot', 'rollback', 'clear_cache', 'start_ap', 'factory_reset'."""
    action = payload.get("action", "")
    if action not in ("reboot", "rollback", "clear_cache", "start_ap", "factory_reset"):
        raise HTTPException(status_code=400, detail="Невідома дія системної команди")
    cmd = CommandPayload(sys_cmd=action)
    state_service.enqueue_command(cmd)
    logger.info("Enqueued sys_cmd: %s", action)
    return {"ok": True, "action": action}


# ====================================================================
# РІВЕНЬ 3: WEB PUSH NOTIFICATIONS (VAPID API) & РІВЕНЬ 5: STREAMING AUDIO
# ====================================================================

@router.get("/api/v5/push/vapid-key")
async def get_vapid_public_key(_: str = Depends(verify_access)):
    """Повертає публічний VAPID-ключ для оформлення Web Push підписки у браузері."""
    key = push_service.get_public_key()
    return {"ok": bool(key), "publicKey": key}


@router.post("/api/v5/push/subscribe")
async def register_push_subscription(payload: Dict[str, Any], request: Request, role: str = Depends(verify_access)):
    """Зберігає підписку клієнта (Endpoint + p256dh + auth keys) для доставки нативних сповіщень."""
    ok = db_service.save_push_subscription(payload, person=ADMIN if role == "admin" else request.state.person)
    if not ok:
        raise HTTPException(status_code=400, detail="Некоректний об'єкт підписки Web Push")
    return {"ok": True, "message": "Підписку збережено"}


@router.post("/api/v5/push/test")
async def trigger_test_push(_: str = Depends(verify_admin_access)):
    """Тестове сповіщення: побачать людина цієї лампи й адмін."""
    count = await push_service.broadcast_push(
        title="✨ SmartLamp Sovereign",
        body="Тестове сповіщення: система Push працює ідеально!",
        url="/",
        tag="smartlamp-test"
    )
    return {"ok": True, "delivered_count": count}


@router.get("/api/v5/audio/stream-tts")
async def stream_tts_audio(text: str = Query(..., min_length=1, max_length=500), _: str = Depends(verify_access)):
    """
    Рівень 5: Low-Latency потокова трансляція аудіо (Chunked Transfer Encoding).
    Клієнт починає чути аудіо за ~150 мс без очікування повного запису MP3 на диск.
    """
    import edge_tts

    voice = audio_service.get_configured_edge_voice() or audio_service.DEFAULT_VOICE
    communicate = edge_tts.Communicate(text, voice)

    async def _audio_generator():
        try:
            async for chunk in communicate.stream():
                if chunk["type"] == "audio":
                    yield chunk["data"]
        except Exception as e:
            logger.warning("TTS streaming error: %s", e)

    return StreamingResponse(_audio_generator(), media_type="audio/mpeg", headers={
        "Cache-Control": "no-cache",
    })


# ====================================================================
# ONBOARDING, CLAIM & MOOD SETUP API
# ====================================================================

@router.get("/api/v5/setup/state")
async def get_onboarding_state(_: str = Depends(verify_access)):
    """Повертає поточний статус онбордингу, бітову маску та стан кроків."""
    return setup_service.get_full_status()


@router.post("/api/v5/setup/step/{step_id}")
async def update_onboarding_step(step_id: str, payload: Dict[str, str], _: str = Depends(verify_access)):
    """Оновлення статусу кроку: 'pending', 'done', 'skipped', 'dismissed'."""
    status = payload.get("status", "done")
    setup_service.advance_step(step_id, status)
    return {"ok": True, "step": step_id, "status": status}


@router.post("/api/v5/setup/mood")
async def set_onboarding_mood(payload: Dict[str, str], _: str = Depends(verify_access)):
    """Встановлення колірної теми / настрою ('cozy', 'sakura', 'ocean', 'nordic', 'chornobyl')."""
    mood = payload.get("mood", "cozy")
    saved_mood = setup_service.choose_light(mood)
    return {"ok": True, "mood": saved_mood}


@router.post("/api/v5/setup/claim")
async def claim_device_endpoint(payload: Dict[str, str], _: str = Depends(verify_access)):
    """Прив'язка пристрою за секретним кодом від плати."""
    secret = payload.get("secret", "").strip()
    chat_id = payload.get("chat_id", "").strip()
    if not secret or not chat_id:
        raise HTTPException(status_code=400, detail="Потрібно вказати secret та chat_id")
    if not lamp_service.claim(secret, chat_id, is_admin=chat_id in state_service.admins()):
        raise HTTPException(status_code=409, detail="Пристрій не знайдено або вже прив'язано до іншого користувача")
    return {"ok": True, "claimed": True, "owner_chat_id": chat_id}


@router.get("/api/v5/admin/viewer-alerts")
async def get_viewer_alerts_status(_: str = Depends(verify_system_admin_access)):
    """Отримання статусу надсилання технічних сповіщень глядачу."""
    return {"ok": True, "enabled": db_service.get_viewer_alerts_enabled()}


@router.post("/api/v5/admin/viewer-alerts")
async def set_viewer_alerts_status(payload: Dict[str, bool], _: str = Depends(verify_system_admin_access)):
    """Увімкнення або вимкнення технічних сповіщень глядачу."""
    enabled = bool(payload.get("enabled", True))
    db_service.set_viewer_alerts_enabled(enabled)
    return {"ok": True, "enabled": enabled}
