import time
from collections import deque
from typing import Dict, Any, Optional, Deque, Tuple

from app.core.config import settings
from app.core.events import realtime_hub
from app.core.lamp import DEMO_LAMP, current_lamp
from app.core.logger import logger
from app.core.security import lamp_link
from app.domain.schemas import BoxTelemetryPayload, CommandPayload
from app.services.database_service import db_service

MODES_UA = (
    "☀️ Теплий затишок",
    "🕯 Жива свічка",
    "🍯 Бурштинова свічка",
    "🔥 Камін з іскрами",
    "🌅 Захід сонця",
    "🌸 Сакура Неон",
    "🌌 Північне сяйво",
    "🌊 Океанський бриз",
    "⚡ Кібер-комета",
    "🌈 Веселка",
    "🌑 Вимкнено",
    "🎵 Світло зі Spotify",
    "🎨 Свій колір",
)

_RESET_REASON_CODES: Dict[str, int] = {
    "POWERON": 1,
    "SOFTWARE": 3,
    "PANIC": 4,
    "INT_WDT": 5,
    "TASK_WDT": 6,
    "DEEPSLEEP": 8,
    "BROWNOUT": 9,
}

# Групи команд, де нова команда ЗАМІНЮЄ всі попередні невідправлені команди цієї ж групи (Latest-Wins)
_SINGLETON_REPLACE_GROUPS: Tuple[Tuple[str, ...], ...] = (
    ("ota_url",),
    ("media_url", "img_url"),
    ("play_url",),
    ("timer_min",),
    ("sys_cmd",),
    ("led_cal_px",),
)

_EPHEMERAL_LIVE_KEYS = frozenset({"sys_cmd", "led_cal_px"})

_COALESCE_STATE_KEYS = frozenset({
    "set_brt", "brt_pct", "brt_preset", "speed", "set_speed",
    "custom_r", "custom_g", "custom_b", "custom_w",
    "set_mode", "set_screen", "screen_angle", "scr_angle", "music_fps",
    "volume", "muted", "touch_beep", "touch_profile", "dnd", "sleep",
    "clear_saver", "cl_bg", "sp_view", "night_dim",
    "set_led_topology", "bottom_count", "back_count", "front_offset", "reversed", "max_ma",
    "led_count", "led_offset", "led_reverse", "led_max_ma",
    "t_off", "h_off", "p_off", "temp_offset", "hum_offset", "pres_offset",
})

_CUSTOM_COLOR_KEYS = ("custom_r", "custom_g", "custom_b", "custom_w")

_NON_COALESCIBLE_KEYS = frozenset({
    "msg", "media_url", "img_url", "play_url", "ota_url",
    "stop_media", "birthday_celebrate", "timer_min",
    "sys_cmd", "led_cal_px",
})


# Демонстраційна лампа не має пристрою: показники вигадані, а з команд видно лише ці
_DEMO_TELEMETRY = {"m": 0, "scr": 0, "b_pct": 65, "t": 22.4, "h": 46, "p": 748.0, "p_diff": 0.0, "fw": "demo"}
_DEMO_COMMANDS = {"set_mode": "m", "set_screen": "scr", "brt_pct": "b_pct"}


class LampState:
    """Живий стан однієї лампи: останні показники й черга команд, які ще не дійшли."""

    __slots__ = (
        "last_seen", "latest_telemetry", "last_history_sample", "last_health_sample", "last_known_rst",
        "_last_saved_pres", "command_queue", "_next_qid",
    )

    def __init__(self) -> None:
        self.last_seen: float = 0.0
        self.latest_telemetry: Dict[str, Any] = {}
        self.last_history_sample: float = 0.0
        self.last_health_sample: float = 0.0
        self.last_known_rst: str = ""
        self._last_saved_pres: Optional[float] = None
        self._next_qid: int = 1
        # Невідправлені команди переживають перезапуск сервера, але без дублів
        self.command_queue: Deque[Dict[str, Any]] = deque(maxlen=32)
        for cmd in StateService._deduplicate_loaded_queue(db_service.load_pending_commands()):
            cmd["_qid"] = self._next_qid
            self._next_qid += 1
            self.command_queue.append(cmd)


def _of_lamp(name: str) -> property:
    """Поле поточної лампи: state_service.latest_telemetry завжди про ту, з якою працює запит."""
    return property(lambda self: getattr(self.lamp, name), lambda self, value: setattr(self.lamp, name, value))


class StateService:
    __slots__ = (
        "_lamps",
        "admin_id",
        "detected_base_url",
        "boot_time",
    )

    last_seen = _of_lamp("last_seen")
    latest_telemetry = _of_lamp("latest_telemetry")
    last_history_sample = _of_lamp("last_history_sample")
    last_health_sample = _of_lamp("last_health_sample")
    last_known_rst = _of_lamp("last_known_rst")
    _last_saved_pres = _of_lamp("_last_saved_pres")
    command_queue = _of_lamp("command_queue")
    _next_qid = _of_lamp("_next_qid")

    DEFAULT_AI_PROMPT = (
        "Ти — теплий, дотепний і турботливий дух розумної шкатулки MagicBox. "
        "Пиши українською мовою, лаконічно (2-3 речення), живо і з гумором. "
        "Аналізуй погоду за вікном та мікроклімат у кімнаті, давай приємні поради."
    )

    def __init__(self) -> None:
        self.boot_time: float = time.time()
        self._lamps: Dict[str, LampState] = {}

        self.admin_id: str = db_service.get_setting("admin_id", settings.TG_ADMIN_ID) or settings.TG_ADMIN_ID
        self.detected_base_url: str = db_service.get_setting("detected_base_url", "") or ""

    @property
    def ai_persona_name(self) -> str:
        return db_service.get_setting("ai_persona_name", "Дух MagicBox")

    @property
    def ai_system_prompt(self) -> str:
        return db_service.get_setting("ai_system_prompt", self.DEFAULT_AI_PROMPT)

    @property
    def ai_temperature(self) -> float:
        return float(db_service.get_setting("ai_temperature", 0.75))

    def admins(self) -> set[str]:
        """Telegram id адмінів: вони бачать усі лампи."""
        return {str(x) for x in (*settings.ALLOWED_ADMIN_IDS, self.admin_id) if x}

    @property
    def lamp(self) -> LampState:
        lamp_id = current_lamp()
        state = self._lamps.get(lamp_id)
        if state is None:
            state = self._lamps[lamp_id] = LampState()
            if lamp_id == DEMO_LAMP:
                state.latest_telemetry = dict(_DEMO_TELEMETRY)
        return state

    def forget_lamp(self, lamp_id: str) -> None:
        self._lamps.pop(lamp_id, None)

    def _alloc_qid(self) -> int:
        qid = self._next_qid
        self._next_qid += 1
        return qid

    @staticmethod
    def _deduplicate_loaded_queue(cmds: list[Dict[str, Any]]) -> list[Dict[str, Any]]:
        """При старті сервера залишає лише найновішу команду для кожної singleton-групи (наприклад, 1 останній OTA)."""
        if not cmds:
            return []
        result: list[Dict[str, Any]] = []
        for cmd in cmds:
            if not isinstance(cmd, dict):
                continue
            for group in _SINGLETON_REPLACE_GROUPS:
                if any(k in cmd for k in group):
                    result = [q for q in result if not any(k in q for k in group)]
            result.append(cmd)
        return result[-32:]

    def save_admin_id(self, admin_id: str) -> None:
        self.admin_id = admin_id
        db_service.set_setting("admin_id", admin_id)

    def save_ai_persona(self, name: str, prompt: str, temp: float = 0.75) -> None:
        db_service.set_setting("ai_persona_name", name.strip() or "Дух MagicBox")
        db_service.set_setting("ai_system_prompt", prompt.strip() or self.DEFAULT_AI_PROMPT)
        db_service.set_setting("ai_temperature", round(float(temp), 2))

    def remember_request_base_url(self, base_url: str) -> None:
        clean = base_url.rstrip("/")
        if clean and "127.0.0.1" not in clean and "localhost" not in clean and clean != self.detected_base_url:
            self.detected_base_url = clean
            db_service.set_setting("detected_base_url", clean)

    def resolve_public_url(self, preferred: str = "") -> str:
        # Пріоритет публічного HTTPS-домену (ngrok/tunnel), щоб виключити закриті порти 8000 при OTA/медіа
        if settings.PUBLIC_SERVER_URL and (not preferred or "8000" in preferred or "127.0.0.1" in preferred or "localhost" in preferred or "YOUR_ORACLE_IP" in preferred):
            return settings.PUBLIC_SERVER_URL.rstrip("/")
        cand = (preferred or settings.PUBLIC_SERVER_URL).rstrip("/")
        if cand and "127.0.0.1" not in cand and "localhost" not in cand and "YOUR_ORACLE_IP" not in cand:
            return cand
        return self.detected_base_url or cand

    def update_telemetry(self, payload: BoxTelemetryPayload) -> float:
        now = time.time()
        prev_seen = self.last_seen
        self.last_seen = now

        dump = payload.model_dump(exclude={"ack"})
        dump["m_name"] = MODES_UA[payload.m % len(MODES_UA)]
        self.latest_telemetry = dump

        # Записуємо зріз клімату в SQLite WAL кожні 5 хвилин (з багаторівневим санітарним фільтром)
        dt_since_sample = now - self.last_history_sample
        if dt_since_sample >= 300.0:
            is_stub_triplet = (
                abs(payload.t - 22.0) < 0.05
                and abs(payload.h - 50.0) < 0.1
                and abs(payload.p - 750.0) < 0.05
            )
            is_valid = (
                not is_stub_triplet
                and 650.0 <= payload.p <= 850.0
                and -30.0 < payload.t < 60.0
            )

            # Outlier Rejection: ігноруємо лише різкий одноразовий сплеск >5 мм за <10 хв
            # Після блекауту або довгої паузи (>=600с) новий рівень тиску приймається без блокування
            if is_valid and self._last_saved_pres is not None and dt_since_sample < 600.0:
                if abs(payload.p - self._last_saved_pres) > 5.0:
                    is_valid = False

            if is_valid:
                self.last_history_sample = now
                self._last_saved_pres = payload.p
                db_service.add_climate_sample(payload.t, payload.h, payload.p, payload.l)

        # Фіксація апаратного здоров'я плати кожні 15 хвилин з реальними uptime та reset_reason
        rst = (payload.rst or "").strip().upper()
        if now - self.last_health_sample >= 900.0:
            self.last_health_sample = now
            db_service.record_box_health(
                rssi=payload.rssi,
                heap=payload.heap,
                psram=payload.psram_free,
                uptime=max(0, int(payload.up or 0)),
                reset_reason=_RESET_REASON_CODES.get(rst, 0),
                ws_rec=payload.ws_rec,
                ota=payload.ota,
            )

        # Аудит перезавантажень плати (ESP32 Reset Reason)
        if rst and rst != "UNKNOWN" and rst != self.last_known_rst:
            self.last_known_rst = rst
            db_service.log_event("esp32", "boot", "reset", {
                "reason": rst,
                "fw": payload.fw,
                "heap": payload.heap,
                "psram": payload.psram_free,
                "rssi": payload.rssi,
            })

        # Миттєва трансляція телеметрії у реальному часі для дашбордів
        realtime_hub.emit_to_dashboards({"type": "telemetry", "telemetry": dump})

        return prev_seen

    def _persist_queue(self) -> None:
        snapshot = [{k: v for k, v in item.items() if k != "_qid"} for item in self.command_queue]
        db_service.sync_pending_commands(snapshot)

    def clear_queue(self) -> int:
        """Очищує всі відкладені команди з RAM та SQLite."""
        cleared = len(self.command_queue)
        self.command_queue.clear()
        db_service.clear_pending_commands()
        realtime_hub.emit_to_dashboards({"type": "command_queued", "pending_commands": 0})
        return cleared

    def enqueue_command(self, cmd: CommandPayload) -> int:
        data = cmd.model_dump(exclude_none=True)
        if data:
            self.enqueue_raw(data)
        return len(self.command_queue)

    def enqueue_raw(self, data: Dict[str, Any]) -> int:
        """
        Розумна черга команд із 3-рівневим контролем (Latest-Wins + TTL + Coalescing):
        1. Singleton-групи (ota_url, media_url, play_url, timer_min, sys_cmd, led_cal_px):
           нова команда ЗАМІНЮЄ всі попередні невідправлені команди тієї ж групи (10 OTA офлайн -> 1 остання!).
        2. Короткий TTL для живих/аудіо подій (sys_cmd/led_cal_px: 30с, play_url: 60с, msg: 180с).
        3. Коалесинг налаштувань строго в останній не-дискретний пакет хвоста черги (збереження хронології).
        """
        if current_lamp() == DEMO_LAMP:
            self.latest_telemetry.update({shown: data[cmd] for cmd, shown in _DEMO_COMMANDS.items() if type(data.get(cmd)) is int})
            return 0
        item = dict(data)
        now = time.time()
        if "created_at" not in item:
            item["created_at"] = now
        if "ttl_sec" not in item:
            if any(k in item for k in _EPHEMERAL_LIVE_KEYS):
                item["ttl_sec"] = 30.0
            elif "play_url" in item:
                item["ttl_sec"] = 60.0
            elif "msg" in item:
                item["ttl_sec"] = 180.0
            else:
                item["ttl_sec"] = 86400.0

        # Лампа звіряє ці налаштування з сервером під час кожної синхронізації
        for command, setting in (("sp_view", "spotify_view"), ("cl_bg", "climate_bg_style")):
            if command in item:
                db_service.set_setting(setting, int(item[command]))
        if item.get("clear_saver"):
            # Інакше сервер на наступній синхронізації знову надіслав би стару заставку
            db_service.set_active_saver("")

        # 1. Singleton Latest-Wins Replacement (наприклад, нова прошивка OTA або нова гіфка витісняє старі в черзі)
        replaced_any = False
        for group in _SINGLETON_REPLACE_GROUPS:
            if any(k in item for k in group):
                before = len(self.command_queue)
                filtered = [q for q in self.command_queue if not any(k in q for k in group)]
                if len(filtered) != before:
                    self.command_queue = deque(filtered, maxlen=32)
                    replaced_any = True
                    logger.info(
                        "Queue Latest-Wins: замінено %d попередніх команд групи %s на найновішу",
                        before - len(filtered),
                        group[0],
                    )

        # 2. Коалесинг станів виключно в хвіст черги (не перестрибуючи через msg / ota / media)
        is_non_coalescible = any(k in item for k in _NON_COALESCIBLE_KEYS)
        if not is_non_coalescible and self.command_queue and any(k in item for k in _COALESCE_STATE_KEYS):
            tail = self.command_queue[-1]
            if not any(k in tail for k in _NON_COALESCIBLE_KEYS):
                # Режим і свій колір виключають одне одного: лишається те, що вибрали останнім
                if "set_mode" in item and not any(k in item for k in _CUSTOM_COLOR_KEYS):
                    for k in _CUSTOM_COLOR_KEYS:
                        tail.pop(k, None)
                elif "set_mode" not in item and any(k in item for k in _CUSTOM_COLOR_KEYS):
                    tail.pop("set_mode", None)
                tail.update(item)
                tail["created_at"] = now
                self._persist_queue()
                realtime_hub.notify_new_command()
                realtime_hub.emit_to_box_immediate()
                return len(self.command_queue)

        item["_qid"] = self._alloc_qid()
        self.command_queue.append(item)
        if replaced_any:
            self._persist_queue()
        else:
            db_service.save_pending_command({k: v for k, v in item.items() if k != "_qid"})

        realtime_hub.notify_new_command()
        realtime_hub.emit_to_dashboards({"type": "command_queued", "pending_commands": len(self.command_queue)})
        realtime_hub.emit_to_box_immediate()
        return len(self.command_queue)

    def peek_next_sync_response(self, box_ota_sha: str = "") -> Tuple[Optional[int], Dict[str, Any]]:
        """
        Транзакційне читання наступної активної команди без видалення (Peek-Send-Pop):
        - Автоматично відкидає прострочені команди (Anti-Zombie Guard).
        - Пропускає OTA, якщо плата вже працює на цьому ж ota_sha256.
        """
        bot_active = settings.SERVER_MANAGES_BOT and len(settings.TG_BOT_TOKEN) > 15
        now = time.time()
        dropped_any = False

        while self.command_queue:
            front = self.command_queue[0]
            created = front.get("created_at", now)
            ttl = front.get("ttl_sec", 86400.0)

            if (now - created) > ttl:
                self.command_queue.popleft()
                dropped_any = True
                logger.info(
                    "Anti-Zombie: пропущено застарілу команду (вік: %.1fс > TTL: %.1fс). Key: '%s'",
                    now - created,
                    ttl,
                    front.get("ota_url") or front.get("msg") or front.get("play_url") or front.get("sys_cmd") or "settings",
                )
                continue

            # Idempotent OTA Guard: пропускаємо повторну прошивку тієї ж SHA256-збірки
            cmd_sha = str(front.get("ota_sha256") or "").strip().lower()
            cur_sha = (box_ota_sha or "").strip().lower()
            if front.get("ota_url") and cmd_sha and cur_sha and cmd_sha == cur_sha:
                self.command_queue.popleft()
                dropped_any = True
                logger.info("Idempotent OTA Guard: плата вже має прошивку %s — оновлення пропущено", cmd_sha[:10])
                continue

            if dropped_any:
                self._persist_queue()
                realtime_hub.emit_to_dashboards({"type": "command_queued", "pending_commands": len(self.command_queue)})

            qid = front.get("_qid")
            cmd = {k: v for k, v in front.items() if k not in ("created_at", "ttl_sec", "_qid")}
            for key in ("ota_url", "media_url", "img_url", "play_url"):
                if cmd.get(key):
                    cmd[key] = lamp_link(cmd[key])
            cmd["bot_managed"] = bot_active
            cmd["has_cmd"] = True
            cmd["has_more"] = len(self.command_queue) > 1
            return qid, cmd

        if dropped_any:
            self._persist_queue()
            realtime_hub.emit_to_dashboards({"type": "command_queued", "pending_commands": 0})

        return None, {"bot_managed": bot_active, "has_cmd": False, "has_more": False}

    def confirm_pop_front(self, expected_qid: Optional[int]) -> bool:
        """Підтверджує успішну доставку та видаляє команду з голови черги й SQLite."""
        if expected_qid is None or not self.command_queue:
            return False
        if self.command_queue[0].get("_qid") != expected_qid:
            return False
        self.command_queue.popleft()
        self._persist_queue()
        realtime_hub.emit_to_dashboards({"type": "command_queued", "pending_commands": len(self.command_queue)})
        return True

    def pop_next_sync_response(self, box_ota_sha: str = "") -> Dict[str, Any]:
        """Витягує наступну активну команду (для синхронного HTTP /box/sync)."""
        qid, resp = self.peek_next_sync_response(box_ota_sha=box_ota_sha)
        if qid is not None:
            self.confirm_pop_front(qid)
        return resp

    def toggle_dnd(self, enabled: Optional[bool] = None) -> Dict[str, Any]:
        """Перемикає DND зі збереженням та відновленням попередньої яскравості користувача (15..100%)."""
        cur_dnd = bool(self.latest_telemetry.get("dnd", False))
        new_dnd = (not cur_dnd) if enabled is None else bool(enabled)

        if new_dnd:
            if not cur_dnd:
                cur_brt = self.latest_telemetry.get("b_pct")
                if isinstance(cur_brt, (int, float)) and 10 <= int(cur_brt) <= 100:
                    db_service.set_setting("pre_dnd_brt_pct", int(cur_brt))
            target_brt = 10
        else:
            saved = db_service.get_setting("pre_dnd_brt_pct", 50)
            try:
                target_brt = max(15, min(100, int(saved)))
            except Exception:
                target_brt = 50

        self.latest_telemetry["dnd"] = new_dnd
        self.enqueue_raw({
            "dnd": new_dnd,
            "muted": new_dnd,
            "brt_pct": target_brt,
        })
        return {"ok": True, "dnd": new_dnd, "brt_pct": target_brt}

    def is_online(self) -> bool:
        return current_lamp() == DEMO_LAMP or self.last_seen > 0 and (time.time() - self.last_seen) < settings.BLACKOUT_TIMEOUT_SEC

    def seconds_since_seen(self) -> Optional[float]:
        if self.last_seen <= 0:
            return None
        return round(time.time() - self.last_seen, 1)


state_service = StateService()
