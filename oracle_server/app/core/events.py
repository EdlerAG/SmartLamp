# Файл: oracle_server/app/core/events.py
import asyncio
from typing import Dict, Any, Set, Optional
from fastapi import WebSocket
import orjson
from app.core.logger import logger


class RealtimeHub:
    """
    Подієвий хаб реального часу з 0.00% споживанням CPU у простої:
    - WebSocket-канал для ESP32-S3 (/ws/box) та Long-Poll очікування через asyncio.Event.
    - Двостороння WebSocket-трансляція для відкритих вкладок Web-Студії (/ws/dashboard).
    """

    __slots__ = ("_box_ws", "_dashboard_clients", "_cmd_wakeup_event", "_box_lock", "_drain_lock", "_spotify_poll_task")

    def __init__(self) -> None:
        self._box_ws: Optional[WebSocket] = None
        self._dashboard_clients: Set[WebSocket] = set()
        self._cmd_wakeup_event: asyncio.Event = asyncio.Event()
        self._box_lock: asyncio.Lock = asyncio.Lock()
        self._drain_lock: asyncio.Lock = asyncio.Lock()
        self._spotify_poll_task: Optional[asyncio.Task] = None

    @property
    def is_box_ws_connected(self) -> bool:
        return self._box_ws is not None

    def notify_new_command(self) -> None:
        """Миттєво пробуджує очікуючий Long-Poll запит лампи (латентність < 5 мс)."""
        self._cmd_wakeup_event.set()

    async def wait_for_command(self, timeout: float = 0.0) -> bool:
        if timeout <= 0:
            return False
        self._cmd_wakeup_event.clear()
        try:
            await asyncio.wait_for(self._cmd_wakeup_event.wait(), timeout=timeout)
            self._cmd_wakeup_event.clear()
            return True
        except asyncio.TimeoutError:
            return False

    async def register_box_ws(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._box_lock:
            old_ws = self._box_ws
            self._box_ws = ws
        if old_ws is not None and old_ws is not ws:
            try:
                await old_ws.close(code=1001)
            except Exception:
                pass
        if self._spotify_poll_task is None or self._spotify_poll_task.done():
            self._spotify_poll_task = asyncio.create_task(self._demand_spotify_worker())

    def unregister_box_ws(self, ws: WebSocket) -> None:
        if self._box_ws is ws:
            self._box_ws = None

    async def push_to_box(self, payload: Dict[str, Any]) -> bool:
        self.notify_new_command()
        if self._box_ws is None:
            return False
        async with self._box_lock:
            target = self._box_ws
            if target is None:
                return False
            try:
                await target.send_text(orjson.dumps(payload).decode("utf-8"))
                return True
            except Exception as e:
                logger.debug("Failed sending text to box WS: %s", e)
                if self._box_ws is target:
                    self._box_ws = None
                return False

    async def send_bytes_to_box(self, data: bytes) -> bool:
        if self._box_ws is None or not data:
            return False
        async with self._box_lock:
            target = self._box_ws
            if target is None:
                return False
            try:
                await target.send_bytes(data)
                return True
            except Exception as e:
                logger.debug("Failed sending binary to box WS: %s", e)
                if self._box_ws is target:
                    self._box_ws = None
                return False

    async def register_dashboard_ws(self, ws: WebSocket) -> None:
        await ws.accept()
        self._dashboard_clients.add(ws)
        if self._spotify_poll_task is None or self._spotify_poll_task.done():
            self._spotify_poll_task = asyncio.create_task(self._demand_spotify_worker())

    def unregister_dashboard_ws(self, ws: WebSocket) -> None:
        self._dashboard_clients.discard(ws)

    async def _demand_spotify_worker(self) -> None:
        """
        Demand-driven воркер: активний ВИКЛЮЧНО коли є відкриті клієнти Студії / Telegram.
        Опитує Spotify та транслює свіжий трек у відкриті вкладки при зміні або кожні 15с.
        Коли клієнтів 0 — завершується (0.00% CPU).
        """
        import time
        from app.services.spotify_service import spotify_service

        last_track_id = ""
        last_playing = None
        last_push_time = 0.0

        try:
            while self._dashboard_clients or self._box_ws is not None:
                if spotify_service.is_linked():
                    try:
                        cur_st = await spotify_service.fetch_current_playback()
                        now = time.time()
                        cur_track = cur_st.get("track_id", "")
                        cur_playing = cur_st.get("playing", False)

                        needs_push = (
                            cur_track != last_track_id
                            or cur_playing != last_playing
                            or (now - last_push_time > 15.0)
                        )

                        if needs_push:
                            last_track_id = cur_track
                            last_playing = cur_playing
                            last_push_time = now
                            if self._dashboard_clients:
                                await self.broadcast_to_dashboards({"type": "spotify", "spotify": cur_st})
                            if self._box_ws is not None:
                                self.emit_spotify_to_box(cur_st)
                    except Exception as poll_err:
                        logger.debug("Spotify poll error in realtime worker: %s", poll_err)
                poll_delay = 3.5 if last_playing else 7.0
                await asyncio.sleep(poll_delay)
        except asyncio.CancelledError:
            pass
        finally:
            self._spotify_poll_task = None



    def emit_to_box_immediate(self) -> None:
        """Миттєвий пуш команд у WebSocket лампи при будь-якій дії (з Telegram-бота, розкладу чи API)."""
        if self._box_ws is None:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._async_push_pending_to_box())
        except RuntimeError:
            pass

    async def _async_push_pending_to_box(self) -> None:
        """
        Транзакційна доставка команд у WebSocket лампи (Peek -> Send -> Confirm Pop):
        якщо сокет обірвався під час send_text(), команда НЕ втрачається й лишається в черзі!
        """
        if self._box_ws is None:
            return
        async with self._drain_lock:
            from app.services.state_service import state_service
            box_ota_sha = str(state_service.latest_telemetry.get("ota_sha") or "")
            while self._box_ws is not None:
                qid, next_cmd = state_service.peek_next_sync_response(box_ota_sha=box_ota_sha)
                if qid is None:
                    break
                sent = await self.push_to_box(next_cmd)
                if not sent:
                    # Сокет відвалився — команда безпечно залишається в черзі до реконекту
                    break
                state_service.confirm_pop_front(qid)
                # Якщо надіслали OTA, даємо платі зупинити WS та почати оновлення
                if next_cmd.get("ota_url"):
                    break

    def emit_spotify_to_box(self, spotify_state: Dict[str, Any]) -> None:
        if self._box_ws is None:
            return
        try:
            loop = asyncio.get_running_loop()
            box_sp = dict(spotify_state)
            loop.create_task(self.push_to_box({
                "bot_managed": True,
                "has_cmd": False,
                "has_more": False,
                "sp_linked": True,
                "spotify": box_sp,
            }))
        except RuntimeError:
            pass

    def emit_calendar_to_box(self, cal_event: Optional[Dict[str, Any]]) -> None:
        if self._box_ws is None:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.push_to_box({
                "bot_managed": True,
                "has_cmd": False,
                "has_more": False,
                "cal_event": cal_event,
            }))
        except RuntimeError:
            pass

    def emit_vinyl_to_box(self, vinyl_data: bytes) -> None:
        if self._box_ws is None or not vinyl_data:
            return
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.send_bytes_to_box(vinyl_data))
        except Exception as vinyl_err:
            logger.debug("Failed queuing vinyl to box: %s", vinyl_err)

    def emit_to_dashboards(self, data: Dict[str, Any]) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.broadcast_to_dashboards(data))
        except RuntimeError:
            pass

    async def broadcast_to_dashboards(self, data: Dict[str, Any]) -> None:
        # 1. Трансляція для WebSocket (ітеруємо по snapshot, щоб уникнути RuntimeError під час await)
        if self._dashboard_clients:
            msg = orjson.dumps(data).decode("utf-8")
            dead = []
            for ws in list(self._dashboard_clients):
                try:
                    await ws.send_text(msg)
                except Exception as ws_err:
                    logger.debug("Pruning dead dashboard WS: %s", ws_err)
                    dead.append(ws)
            for ws in dead:
                self._dashboard_clients.discard(ws)




realtime_hub = RealtimeHub()
