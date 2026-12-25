# Файл: oracle_server/app/core/events.py
import asyncio
from typing import Any, Dict, Optional
from fastapi import WebSocket
import orjson
from app.core.lamp import current_lamp
from app.core.logger import logger
from app.core.tasks import spawn


class LampLink:
    """З'єднання з однією лампою."""

    __slots__ = ("ws", "secure", "send_lock", "drain_lock", "wakeup")

    def __init__(self) -> None:
        self.ws: Optional[WebSocket] = None
        self.secure: Optional[bool] = None      # чи зашифроване останнє з'єднання
        self.send_lock = asyncio.Lock()
        self.drain_lock = asyncio.Lock()
        self.wakeup = asyncio.Event()


class RealtimeHub:
    """
    Подієвий хаб реального часу з 0.00% споживанням CPU у простої:
    - WebSocket-канал для ESP32-S3 (/ws/box) та Long-Poll очікування через asyncio.Event.
    - Двостороння WebSocket-трансляція для відкритих вкладок Web-Студії (/ws/dashboard).
    """

    __slots__ = ("_links", "_dashboard_clients", "_spotify_workers")

    def __init__(self) -> None:
        self._links: Dict[str, LampLink] = {}
        self._dashboard_clients: Dict[WebSocket, str] = {}      # вкладка Студії -> лампа, яку вона показує
        self._spotify_workers: Dict[str, asyncio.Task] = {}     # лампа -> хто стежить за її музикою

    @property
    def link(self) -> LampLink:
        lamp_id = current_lamp()
        link = self._links.get(lamp_id)
        if link is None:
            link = self._links[lamp_id] = LampLink()
        return link

    @property
    def is_box_ws_connected(self) -> bool:
        return self.link.ws is not None

    @property
    def is_watched(self) -> bool:
        """Чи відкрито Студію саме з цією лампою."""
        return current_lamp() in self._dashboard_clients.values()

    def notify_new_command(self) -> None:
        """Миттєво пробуджує очікуючий Long-Poll запит лампи (латентність < 5 мс)."""
        self.link.wakeup.set()

    async def wait_for_command(self, timeout: float = 0.0) -> bool:
        if timeout <= 0:
            return False
        wakeup = self.link.wakeup
        wakeup.clear()
        try:
            await asyncio.wait_for(wakeup.wait(), timeout=timeout)
            wakeup.clear()
            return True
        except asyncio.TimeoutError:
            return False

    async def register_box_ws(self, ws: WebSocket) -> None:
        await ws.accept()
        link = self.link
        async with link.send_lock:
            old_ws, link.ws = link.ws, ws
        if old_ws is not None and old_ws is not ws:
            try:
                await old_ws.close(code=1001)
            except Exception:
                pass
        self._ensure_spotify_worker()

    def unregister_box_ws(self, ws: WebSocket) -> None:
        if self.link.ws is ws:
            self.link.ws = None

    async def disconnect_lamp(self, lamp_id: str) -> None:
        link = self._links.pop(lamp_id, None)
        if link is not None and link.ws is not None:
            try:
                await link.ws.close(code=1008)
            except Exception:
                pass

    async def _send_to_box(self, method: str, data: Any) -> bool:
        link = self.link
        if link.ws is None:
            return False
        async with link.send_lock:
            target = link.ws
            if target is None:
                return False
            try:
                await getattr(target, method)(data)
                return True
            except Exception as e:
                logger.debug("Failed sending to lamp %s: %s", current_lamp(), e)
                if link.ws is target:
                    link.ws = None
                return False

    async def push_to_box(self, payload: Dict[str, Any]) -> bool:
        self.notify_new_command()
        return await self._send_to_box("send_text", orjson.dumps(payload).decode("utf-8"))

    async def send_bytes_to_box(self, data: bytes) -> bool:
        return bool(data) and await self._send_to_box("send_bytes", data)

    def _ensure_spotify_worker(self) -> None:
        """У кожної лампи свій акаунт Spotify, тож за музикою кожної стежить окрема задача."""
        worker = self._spotify_workers.get(current_lamp())
        if worker is None or worker.done():
            self._spotify_workers[current_lamp()] = asyncio.create_task(self._demand_spotify_worker())

    async def register_dashboard_ws(self, ws: WebSocket) -> None:
        await ws.accept()
        self._dashboard_clients[ws] = current_lamp()
        self._ensure_spotify_worker()

    def unregister_dashboard_ws(self, ws: WebSocket) -> None:
        self._dashboard_clients.pop(ws, None)

    async def close_dashboards(self) -> None:
        """Лампа дісталась іншій людині: вкладки з нею під'єднаються наново, вже з новими правами."""
        for ws, shown in list(self._dashboard_clients.items()):
            if shown == current_lamp():
                self._dashboard_clients.pop(ws, None)
                try:
                    await ws.close(code=1012)
                except Exception:
                    pass

    async def _demand_spotify_worker(self) -> None:
        """
        Опитує Spotify поточної лампи, поки вона на зв'язку або на неї дивляться у Студії.
        Свіжий трек іде на лампу й у вкладки при зміні або кожні 15 с. Дивитися нікому: задача завершується (0% CPU).
        """
        import time
        from app.services.spotify_service import spotify_service

        last_track_id = ""
        last_playing = None
        last_push_time = 0.0

        try:
            while self.is_box_ws_connected or self.is_watched:
                if spotify_service.is_linked():
                    try:
                        cur_st = await spotify_service.fetch_current_playback(force=spotify_service.is_near_end())
                        now = time.time()
                        cur_track = cur_st.get("track_id", "")
                        cur_playing = cur_st.get("playing", False)
                        if cur_track != last_track_id or cur_playing != last_playing or now - last_push_time > 15.0:
                            last_track_id = cur_track
                            last_playing = cur_playing
                            last_push_time = now
                            await self.broadcast_to_dashboards({"type": "spotify", "spotify": cur_st})
                            self.emit_spotify_to_box(spotify_service.lamp_state())
                    except Exception as poll_err:
                        logger.debug("Spotify poll error in realtime worker: %s", poll_err)
                await asyncio.sleep(spotify_service.next_poll_delay())
        except asyncio.CancelledError:
            pass
        finally:
            if self._spotify_workers.get(current_lamp()) is asyncio.current_task():
                self._spotify_workers.pop(current_lamp(), None)

    def emit_to_box_immediate(self) -> None:
        """Миттєвий пуш команд у WebSocket лампи при будь-якій дії (з Telegram-бота, розкладу чи API)."""
        if self.link.ws is None:
            return
        try:
            asyncio.get_running_loop()
            spawn(self._async_push_pending_to_box())
        except RuntimeError:
            pass

    async def _async_push_pending_to_box(self) -> None:
        """
        Транзакційна доставка команд у WebSocket лампи (Peek -> Send -> Confirm Pop):
        якщо сокет обірвався під час send_text(), команда НЕ втрачається й лишається в черзі!
        """
        link = self.link
        if link.ws is None:
            return
        async with link.drain_lock:
            from app.services.state_service import state_service
            box_ota_sha = str(state_service.latest_telemetry.get("ota_sha") or "")
            while link.ws is not None:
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

    def _push_soon(self, payload: Dict[str, Any]) -> None:
        """Надсилає лампі у фоні. Музика й календар у кожної свої, тож отримує лише та, про яку йдеться."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        if self.is_box_ws_connected:
            spawn(self.push_to_box({"bot_managed": True, "has_cmd": False, "has_more": False, **payload}))

    def emit_spotify_to_box(self, spotify_state: Dict[str, Any]) -> None:
        self._push_soon({"sp_linked": True, "spotify": dict(spotify_state)})

    def emit_calendar_to_box(self, cal_event: Optional[Dict[str, Any]]) -> None:
        self._push_soon({"cal_event": cal_event})

    def emit_to_dashboards(self, data: Dict[str, Any]) -> None:
        try:
            asyncio.get_running_loop()
            spawn(self.broadcast_to_dashboards(data))
        except RuntimeError:
            pass

    async def broadcast_to_dashboards(self, data: Dict[str, Any]) -> None:
        """Подію бачать лише вкладки, де відкрито цю лампу."""
        msg = orjson.dumps(data).decode("utf-8")
        # Ідемо по копії: під час await вкладка може закритися
        for ws, shown in list(self._dashboard_clients.items()):
            if shown != current_lamp():
                continue
            try:
                await ws.send_text(msg)
            except Exception as ws_err:
                logger.debug("Pruning dead dashboard WS: %s", ws_err)
                self._dashboard_clients.pop(ws, None)


realtime_hub = RealtimeHub()
