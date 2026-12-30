# Файл: oracle_server/app/services/note_service.py
"""
Нагадування на екрані лампи у вказаний час. Лежать у базі, тож перезапуск сервера їх не губить.
Якщо в ту мить лампи немає на зв'язку, нагадування приходить адміну в Telegram: інакше про нього ніхто б не дізнався.
"""
import asyncio
import datetime
import time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from app.core.lamp import for_lamp
from app.core.logger import logger
from app.services.database_service import db_service
from app.services.lamp_service import lamp_service
from app.services.routine_service import routine_service
from app.services.state_service import state_service

KYIV = ZoneInfo("Europe/Kyiv")
MAX_NOTES = 50
MAX_AHEAD_DAYS = 366
_WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "нд")


def when_text(at: float) -> str:
    moment, today = datetime.datetime.fromtimestamp(at, KYIV), datetime.datetime.fromtimestamp(time.time(), KYIV).date()
    days = (moment.date() - today).days
    day = {0: "сьогодні", 1: "завтра"}.get(days, f"{_WEEKDAYS[moment.weekday()]}, {moment:%d.%m.%Y}")
    return f"{day} о {moment:%H:%M}"


def moment_of(clock: str, date: str = "") -> float:
    """Час за Києвом у секундах. Без дати береться найближчий такий час."""
    now = datetime.datetime.fromtimestamp(time.time(), KYIV)
    hour, minute = map(int, clock.split(":"))
    try:
        day = datetime.date.fromisoformat(date) if date else now.date()
    except ValueError:
        raise ValueError("Такої дати немає") from None
    at = datetime.datetime.combine(day, datetime.time(hour, minute), KYIV)
    if not date and at <= now:
        at = datetime.datetime.combine(day + datetime.timedelta(days=1), datetime.time(hour, minute), KYIV)
    return at.timestamp()


class NoteService:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._changed: Optional[asyncio.Event] = None

    def start(self) -> None:
        self._changed = asyncio.Event()
        self._task = asyncio.create_task(self._loop(), name="lamp_notes")

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
        self._task = self._changed = None

    def add(self, at: float, text: str, sender: str) -> int:
        """Для поточної лампи. ValueError пояснює, чому не можна."""
        if at <= time.time():
            raise ValueError("Цей час уже минув")
        if at > time.time() + MAX_AHEAD_DAYS * 86400:
            raise ValueError("Можна не далі ніж на рік уперед")
        if len(self.list()) >= MAX_NOTES:
            raise ValueError(f"Уже є {MAX_NOTES} нагадувань, спершу прибери зайві")
        note_id = db_service.add_note(at, text, sender)
        if self._changed:
            self._changed.set()
        return note_id

    @staticmethod
    def list() -> List[Dict[str, Any]]:
        return db_service.list_notes()

    @staticmethod
    def remove(note_id: int) -> bool:
        return db_service.delete_note(note_id)

    async def show_due(self) -> None:
        for note in db_service.due_notes(time.time()):
            with for_lamp(note["lamp"]):
                online = state_service.is_online()
                quiet = {"silent": True} if routine_service.is_quiet_hours_now() else {}
                # Прибираємо до показу: краще загубити одне через збій, ніж показувати його без кінця
                db_service.delete_note(note["id"])
                state_service.enqueue_raw({"sender": note["sender"], "msg": note["text"], "ttl_sec": 3600.0, **quiet})
                if not online:
                    from app.services.bot_service import bot_service
                    await bot_service.tell_missed_note(note["text"])

    async def _loop(self) -> None:
        while True:
            try:
                await self.show_due()
                first = db_service.next_note_at()
                wait = min(3600.0, max(0.0, first - time.time())) if first else 3600.0
                self._changed.clear()
                await asyncio.wait_for(self._changed.wait(), wait)
            except asyncio.TimeoutError:
                continue
            except asyncio.CancelledError:
                break
            except Exception as err:
                logger.error("Lamp notes loop error: %s", err)
                await asyncio.sleep(30.0)


note_service = NoteService()
