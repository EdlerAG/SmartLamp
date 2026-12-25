"""
Файл: oracle_server/app/services/reminder_service.py
Сервіс делікатних фонових нагадувань про незавершені опціональні можливості (Spotify, Google Calendar).
Виконується згідно з узгодженим планом:
- Щоденна перевірка о 11:00 за київським часом.
- Тільки якщо лампа онлайн і не діють тихі години.
- Лише для власниці (owner).
- Не більше 3 нагадувань про кожну можливість, не частіше разу на добу.
- Кнопки: [Підключити], [Пізніше], [Не нагадувати].
"""

import asyncio
from datetime import datetime
import zoneinfo
from typing import Optional

from app.core.config import settings
from app.core.lamp import current_lamp, for_lamp
from app.core.logger import logger
from app.core.security import sign_box_url
from app.services.database_service import db_service
from app.services.lamp_service import lamp_service
from app.services.state_service import state_service
from app.services.routine_service import routine_service
from app.services.setup_service import setup_service
from app.services.spotify_service import spotify_service
from app.services.google_calendar_service import google_calendar_service, KYIV_TZ


_TEXTS = {
    "spotify": (
        "<b>Музика на лампі</b>\n\n"
        "Підключи Spotify, і лампа покаже обкладинку пісні, що грає, а світло підлаштується під її кольори.",
        "🎵 Підключити Spotify",
    ),
    "calendar": (
        "<b>Розклад на лампі</b>\n\n"
        "Підключи Google Календар, і найближча справа буде на екрані, а за 15 хвилин до початку лампа нагадає.",
        "📅 Підключити Google Календар",
    ),
}


class ReminderService:
    __slots__ = ("_task", "_running")

    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._running: bool = False

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._worker_loop(), name="reminder_service_loop")
        logger.info("⏰ ReminderService background worker started")

    def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
        logger.info("⏰ ReminderService stopped")

    async def _worker_loop(self) -> None:
        # Затримка при старті сервера перед першою перевіркою
        await asyncio.sleep(30.0)
        while self._running:
            try:
                for lamp_id in lamp_service.ids():
                    with for_lamp(lamp_id):
                        await self.check_and_send_reminders()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error in ReminderService loop: %s", e)

            # Перевірка кожні 15 хвилин
            await asyncio.sleep(900.0)

    async def check_and_send_reminders(self, force_check: bool = False) -> bool:
        """
        Перевіряє передумови та надсилає одне делікатне нагадування власниці, якщо настав час.
        """
        owner_id = lamp_service.person_chat()
        if not owner_id:
            return False

        # Перевірка онлайн-статусу лампи
        if not state_service.is_online() and not force_check:
            return False

        # Перевірка тихих годин
        if routine_service.is_quiet_hours_now() and not force_check:
            return False

        # Перевірка часу: 11:00-12:00 за локальним часом
        today_str = ""
        if not force_check:
            try:
                tz = zoneinfo.ZoneInfo(db_service.get_setting("timezone", "Europe/Kyiv"))
            except Exception:
                tz = KYIV_TZ

            now_local = datetime.now(tz)
            if now_local.hour != 11:
                return False

            today_str = now_local.strftime("%Y-%m-%d")
            last_run_day = str(db_service.get_setting("reminder_last_check_day", ""))
            if last_run_day == today_str:
                return False

        # Не більше одного нагадування на день і лише про те, що справді можна підключити
        for service, provider in (("spotify", spotify_service), ("calendar", google_calendar_service)):
            if not provider.client_id or provider.is_linked() or not setup_service.is_reminder_due(service):
                continue
            if await self._send(service, owner_id):
                setup_service.mark_reminder_sent(service)
                if today_str:
                    db_service.set_setting("reminder_last_check_day", today_str)
                return True

        return False

    async def _send(self, service: str, chat_id: str) -> bool:
        from app.services.bot_service import bot_service
        text, button = _TEXTS[service]
        base = state_service.resolve_public_url(settings.PUBLIC_SERVER_URL).rstrip("/")
        res = await bot_service._api("sendMessage", {
            "chat_id": chat_id,
            "text": text,
            "parse_mode": "HTML",
            "reply_markup": {"inline_keyboard": [
                # Повідомлення можуть відкрити й увечері, тому посилання живе тиждень
                [{"text": button, "url": sign_box_url(f"{base}/connect/{service}/{current_lamp()}", ttl_sec=7 * 86400)}],
                [
                    {"text": "Пізніше", "callback_data": f"reminder_later:{service}"},
                    {"text": "Не нагадувати", "callback_data": f"reminder_dismiss:{service}"},
                ],
            ]},
        })
        return bool(res and res.get("ok"))


reminder_service = ReminderService()
