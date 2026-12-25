# Файл: oracle_server/app/services/blackout_service.py
import asyncio
import time
from typing import Any, Dict
from app.core.config import settings
from app.core.http_client import http_pool
from app.core.events import realtime_hub
from app.core.lamp import current_lamp
from app.core.tasks import spawn
from app.services.database_service import db_service
from app.services.lamp_service import lamp_service
from app.services.state_service import state_service


class BlackoutService:
    """
    Подієвий монітор живлення з 0.00% CPU у простої:
    Використовує одноразовий таймер дедлайну замість нескінченного циклу опитування.
    """

    __slots__ = ("_started", "_deadlines")

    def __init__(self) -> None:
        self._started: Dict[str, float] = {}                       # лампа -> коли зник зв'язок
        self._deadlines: Dict[str, asyncio.TimerHandle] = {}

    @property
    def in_blackout(self) -> bool:
        return current_lamp() in self._started

    async def send_tg_alert(self, text: str, chat_id: str = "", technical: bool = True) -> None:
        target = chat_id or state_service.admin_id
        if not settings.TG_BOT_TOKEN or not target:
            return
        # Вимикач стосується технічних тривог (світло, зв'язок), а не особистого «прочитано»
        if technical and str(target) == str(state_service.admin_id) and not db_service.get_viewer_alerts_enabled():
            return
        url = f"https://api.telegram.org/bot{settings.TG_BOT_TOKEN}/sendMessage"
        try:
            await http_pool.get().post(url, json={"chat_id": target, "text": text}, timeout=6.0)
        except Exception:
            pass

    def _arm_deadline_timer(self) -> None:
        """Переставляє одноразовий таймер відключення на BLACKOUT_TIMEOUT_SEC вперед (0% CPU)."""
        try:
            loop = asyncio.get_running_loop()
            self._cancel_deadline(current_lamp())
            self._deadlines[current_lamp()] = loop.call_later(
                settings.BLACKOUT_TIMEOUT_SEC,
                lambda: spawn(self._on_deadline_expired()),
            )
        except RuntimeError:
            pass

    def _cancel_deadline(self, lamp_id: str) -> None:
        handle = self._deadlines.pop(lamp_id, None)
        if handle is not None:
            handle.cancel()

    def forget_lamp(self, lamp_id: str) -> None:
        self._cancel_deadline(lamp_id)
        self._started.pop(lamp_id, None)

    async def _on_deadline_expired(self) -> None:
        """Викликається рівно 1 раз, коли від шкатулки немає сигналу понад BLACKOUT_TIMEOUT_SEC."""
        if self.in_blackout or state_service.last_seen <= 0:
            return
        age = time.time() - state_service.last_seen
        if age < settings.BLACKOUT_TIMEOUT_SEC - 0.5:
            self._arm_deadline_timer()
            return

        self._started[current_lamp()] = state_service.last_seen
        last_t = state_service.latest_telemetry.get("t", "--")
        last_h = state_service.latest_telemetry.get("h", "--")
        await self.send_tg_alert(lamp_service.label(
            f"🔌 Зник зв'язок із лампою ({int(age)} с).\n"
            f"Ймовірно, вимкнули світло. Усі нові повідомлення, гіфки та команди збережено в чергу!\n"
            f"🌡 Останні показники в кімнаті: {last_t}°C, {last_h}%."
        ))
        await realtime_hub.broadcast_to_dashboards({"type": "blackout", "in_blackout": True})
        try:
            from app.services.push_service import push_service
            spawn(push_service.broadcast_push(
                "🔌 MagicBox Офлайн",
                lamp_service.label(f"Зник зв'язок із лампою ({int(age)} с). Можливе відключення світла."),
                tag="blackout",
            ))
        except Exception:
            pass

    async def on_box_ping(self, prev_seen: float, ack: bool = False) -> None:
        now = time.time()
        self._arm_deadline_timer()

        started = self._started.pop(current_lamp(), 0.0)
        if started > 0:
            duration = round(now - started, 1)
            if duration >= 60.0:
                db_service.record_outage(started, now, duration)
                mins = max(1, int(duration // 60))
                await self.send_tg_alert(lamp_service.label(
                    f"⚡ Світло та домашній Wi-Fi увімкнули! Лампа онлайн.\n"
                    f"⏱ Тривалість відключення: ~{mins} хв ({int(duration)} с)."
                ))
                try:
                    from app.services.push_service import push_service
                    spawn(push_service.broadcast_push(
                        "⚡ MagicBox знову онлайн!",
                        f"Світло відновлено після ~{mins} хв відключення.",
                        tag="blackout",
                    ))
                except Exception:
                    pass

        if ack:
            await self.send_tg_alert(lamp_service.label("✅ Твоє повідомлення прочитали на лампі."), technical=False)

    def shutdown(self) -> None:
        for lamp_id in list(self._deadlines):
            self._cancel_deadline(lamp_id)

    def get_status(self) -> Dict[str, Any]:
        age = state_service.seconds_since_seen()
        return {
            "in_blackout": self.in_blackout,
            "offline_seconds": age if self.in_blackout else 0.0,
            "recent_outages": db_service.get_recent_outages(limit=30),
        }


blackout_service = BlackoutService()