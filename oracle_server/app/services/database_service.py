# Файл: oracle_server/app/services/database_service.py
import base64
import copy
import functools
import hashlib
import os
import sqlite3
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import orjson

from app.core.config import settings
from app.core.lamp import MAIN_LAMP, current_lamp
from app.core.logger import logger

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:  # pragma: no cover
    Fernet = None  # type: ignore[assignment]
    InvalidToken = Exception  # type: ignore[assignment,misc]

_ENC_PREFIX = "enc:v1:"
_SENSITIVE_KV_KEYS = frozenset({
    "spotify_refresh_token",
    "spotify_client_secret",
    "google_calendar_tokens",
    "google_client_secret",
    "google_calendar_ical_url",
    "voice_clone_api_key",
    "vapid_private_key",
    "vapid_private_pem",
})


# Налаштування, які в кожної лампи свої: лампи можуть жити в різних домівках у різних людей.
# Спільні лише ключі додатків, адреса сервера й усе, що стосується самого сервера
_PER_LAMP_SETTINGS = frozenset({
    "active_saver_name", "climate_bg_style", "spotify_view", "pre_dnd_brt_pct", "theme_mood",
    "climate_t_off", "climate_h_off", "climate_p_off",
    "google_calendar_tokens", "google_calendar_ical_url",
    "spotify_refresh_token", "spotify_last_state", "spotify_vinyl_track",
    "alarm_enabled", "alarm_time", "alarm_days", "alarm_last_fired", "alarm_last_dismissed",
    "quiet_hours_enabled", "quiet_hours_start", "quiet_hours_end",
    "ai_persona_name", "ai_system_prompt", "ai_temperature",
    "tts_provider", "tts_edge_voice", "voice_clone_id", "voice_clone_api_key",
    "setup_message", "birthday_greeted", "reminder_last_check_day",
    "reminder_count_spotify", "reminder_ts_spotify", "reminder_count_calendar", "reminder_ts_calendar",
})

# Таблиці, де лампа входить у первинний ключ
_PER_LAMP_TABLES = {
    "climate_history": f"""(
        lamp VARCHAR(16) NOT NULL DEFAULT '{MAIN_LAMP}',
        ts INTEGER NOT NULL,
        temp FLOAT NOT NULL,
        hum FLOAT NOT NULL,
        pres FLOAT NOT NULL,
        light INTEGER DEFAULT 0,
        PRIMARY KEY (lamp, ts)
    ) WITHOUT ROWID""",
    "box_health_history": f"""(
        lamp VARCHAR(16) NOT NULL DEFAULT '{MAIN_LAMP}',
        ts INTEGER NOT NULL,
        rssi INTEGER NOT NULL,
        heap INTEGER NOT NULL,
        psram INTEGER NOT NULL,
        uptime INTEGER NOT NULL,
        reset_reason INTEGER DEFAULT 0,
        ws_rec INTEGER DEFAULT 0,
        ota INTEGER DEFAULT 0,
        PRIMARY KEY (lamp, ts)
    ) WITHOUT ROWID""",
    "telemetry_rollups": f"""(
        lamp VARCHAR(16) NOT NULL DEFAULT '{MAIN_LAMP}',
        date_str VARCHAR(10) NOT NULL,
        temp_min FLOAT,
        temp_max FLOAT,
        temp_avg FLOAT,
        hum_avg FLOAT,
        pres_avg FLOAT,
        outage_count INTEGER DEFAULT 0,
        outage_sec FLOAT DEFAULT 0,
        pomo_sessions INTEGER DEFAULT 0,
        reboots_count INTEGER DEFAULT 0,
        created_at FLOAT NOT NULL,
        PRIMARY KEY (lamp, date_str)
    )""",
    "setup_steps": f"""(
        lamp VARCHAR(16) NOT NULL DEFAULT '{MAIN_LAMP}',
        step_id VARCHAR(32) NOT NULL,
        status VARCHAR(16) NOT NULL,
        completed_at FLOAT,
        updated_at FLOAT NOT NULL,
        PRIMARY KEY (lamp, step_id)
    )""",
}

# Решта таблиць, де в кожного запису є своя лампа
_LAMP_COLUMN_TABLES = ("power_outages", "pending_commands", "event_log", "calendar_events", "custom_media", "device_claim", "lamp_notes")


def _make_kv_fernet(secret_seed: str) -> Optional["Fernet"]:
    if Fernet is None or not secret_seed:
        return None
    digest = hashlib.sha256(f"mb-kv-enc:{secret_seed}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _get_kv_fernet() -> Optional["Fernet"]:
    return _make_kv_fernet(settings.DB_ENCRYPTION_KEY or settings.API_KEY)


def _encrypt_kv_json(raw_json: str) -> str:
    fernet = _get_kv_fernet()
    if fernet is None or not raw_json or raw_json.startswith(_ENC_PREFIX):
        return raw_json
    return _ENC_PREFIX + fernet.encrypt(raw_json.encode("utf-8")).decode("ascii")


def _decrypt_kv_json(stored: str) -> str:
    if not isinstance(stored, str) or not stored.startswith(_ENC_PREFIX):
        return stored
    fernet = _get_kv_fernet()
    if fernet is None:
        return ""
    raw = stored[len(_ENC_PREFIX):].encode("ascii")
    try:
        return fernet.decrypt(raw).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as err:
        if settings.DB_ENCRYPTION_KEY and settings.DB_ENCRYPTION_KEY != settings.API_KEY:
            legacy = _make_kv_fernet(settings.API_KEY)
            if legacy is not None:
                try:
                    return legacy.decrypt(raw).decode("utf-8")
                except (InvalidToken, ValueError, TypeError):
                    pass
        logger.warning("Failed to decrypt KV setting: %s", err)
        return ""


def _threadsafe_db(cls):
    """Автоматично захищає всі методи DatabaseService реентрантним threading.RLock."""
    for attr_name, attr_val in list(cls.__dict__.items()):
        if attr_name.startswith("__") or not callable(attr_val) or isinstance(attr_val, (staticmethod, classmethod)):
            continue

        def _make_synced(fn):
            @functools.wraps(fn)
            def _synced(self, *args, **kwargs):
                with self._lock:
                    return fn(self, *args, **kwargs)
            return _synced

        setattr(cls, attr_name, _make_synced(attr_val))
    return cls


@_threadsafe_db
class DatabaseService:
    """
    Потокобезпечний Zero-I/O SQLite WAL сервіс:
    - Тримає єдине відкрите з'єднання під реентрантним RLock.
    - Прозоро шифрує чутливі OAuth/VAPID токени в kv_settings (Fernet).
    - Кешує каталог кастомних гіфок/наліпок та налаштування в RAM.
    """

    __slots__ = ("_db_path", "_conn", "_lock", "_media_cache", "_kv_cache")

    def __init__(self, db_path: str = settings.DB_PATH) -> None:
        self._db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None
        self._lock = threading.RLock()
        self._media_cache: Optional[List[Dict[str, Any]]] = None
        self._kv_cache: Dict[str, Any] = {}
        self._init_schema()
        self._encrypt_old_secrets()

    def _get_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            os.makedirs(os.path.dirname(self._db_path), exist_ok=True)
            conn = sqlite3.connect(self._db_path, timeout=20.0, check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA temp_store=MEMORY;")
            conn.execute("PRAGMA cache_size=-1000;")  # 1.0 МБ кешу
            conn.execute("PRAGMA mmap_size=4194304;")  # 4.0 МБ пам'яті під відображення для швидкого читання
            conn.execute("PRAGMA busy_timeout=5000;")
            try:
                os.chmod(self._db_path, 0o600)          # у базі ключі від чужих акаунтів: читає лише сам сервер
            except OSError as e:
                logger.warning("Cannot restrict access to the database file: %s", e)
            self._conn = conn
        return self._conn

    def close(self) -> None:
        if self._conn is not None:
            try:
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                self._conn.close()
            except Exception as e:
                logger.warning("DB close warning: %s", e)
            self._conn = None

    def _init_schema(self) -> None:
        conn = self._get_conn()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS kv_settings (
                key VARCHAR(64) PRIMARY KEY,
                value TEXT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS lamps (
                id VARCHAR(16) PRIMARY KEY,
                name VARCHAR(32) NOT NULL,
                chip VARCHAR(12) DEFAULT '',
                key_hash VARCHAR(64) DEFAULT '',
                created_at FLOAT NOT NULL,
                person VARCHAR(64) NOT NULL DEFAULT ''
            );
        """)
        for table, ddl in _PER_LAMP_TABLES.items():
            conn.execute(f"CREATE TABLE IF NOT EXISTS {table} {ddl}")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS power_outages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                disconnected_at FLOAT NOT NULL,
                restored_at FLOAT NOT NULL,
                duration_sec FLOAT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS custom_media (
                name VARCHAR(32) PRIMARY KEY,
                media_type VARCHAR(12) NOT NULL,
                file_path TEXT NOT NULL,
                crc32_hex VARCHAR(16) DEFAULT '',
                frames INTEGER DEFAULT 1,
                fps INTEGER DEFAULT 15,
                byte_size INTEGER DEFAULT 0,
                ambi_r INTEGER DEFAULT 56,
                ambi_g INTEGER DEFAULT 189,
                ambi_b INTEGER DEFAULT 248,
                reaction_slot INTEGER DEFAULT 0,
                created_at INTEGER DEFAULT 0
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS web_sessions (
                token_hash VARCHAR(64) PRIMARY KEY,
                role VARCHAR(16) NOT NULL,
                created_at FLOAT NOT NULL,
                expires_at FLOAT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS calendar_events (
                id VARCHAR(64) PRIMARY KEY,
                summary TEXT NOT NULL,
                start_ts FLOAT NOT NULL,
                end_ts FLOAT DEFAULT 0,
                time_str VARCHAR(16) NOT NULL,
                date_str VARCHAR(16) NOT NULL,
                source VARCHAR(16) DEFAULT 'manual',
                created_at FLOAT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS event_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts FLOAT NOT NULL,
                actor VARCHAR(24) NOT NULL,
                category VARCHAR(24) NOT NULL,
                action VARCHAR(64) NOT NULL,
                details TEXT DEFAULT '{}'
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS pending_commands (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cmd_json TEXT NOT NULL,
                created_at FLOAT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                endpoint TEXT UNIQUE NOT NULL,
                sub_json TEXT NOT NULL,
                created_at FLOAT NOT NULL
            );
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS device_claim (
                claim_hash VARCHAR(64) PRIMARY KEY,
                claimed_by_chat_id VARCHAR(64),
                claimed_at FLOAT,
                created_at FLOAT NOT NULL
            );
        """)
        conn.execute(f"""
            CREATE TABLE IF NOT EXISTS lamp_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lamp VARCHAR(16) NOT NULL DEFAULT '{MAIN_LAMP}',
                at FLOAT NOT NULL,
                sender VARCHAR(28) NOT NULL,
                text TEXT NOT NULL
            );
        """)
        # Кому адмін дозволив керувати лампами через Claude. Самих ключів тут немає, лише їхні хеші
        conn.execute("""
            CREATE TABLE IF NOT EXISTS claude_access (
                id VARCHAR(16) PRIMARY KEY,
                client VARCHAR(160) NOT NULL,
                host VARCHAR(64) NOT NULL,
                created_at FLOAT NOT NULL,
                password_mark VARCHAR(32) NOT NULL,
                access_hash VARCHAR(64) NOT NULL,
                access_until FLOAT NOT NULL,
                refresh_hash VARCHAR(64) NOT NULL,
                refresh_until FLOAT NOT NULL,
                old_hash VARCHAR(64) NOT NULL,
                old_until FLOAT NOT NULL
            );
        """)
        # Створення високопродуктивних B-Tree індексів
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cal_start_ts ON calendar_events(start_ts);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_outages_disc ON power_outages(disconnected_at);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_media_slot ON custom_media(reaction_slot);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_event_log_ts ON event_log(ts);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_event_log_cat ON event_log(category, ts);")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_claim_chat ON device_claim(claimed_by_chat_id);")

        for col_name in ("ws_rec", "ota"):
            if not self._has_column("box_health_history", col_name):
                conn.execute(f"ALTER TABLE box_health_history ADD COLUMN {col_name} INTEGER DEFAULT 0;")
        # Чия лампа, хто увійшов і чий браузер чекає на сповіщення. Старі підписки оформлював адмін
        for table, default in (("lamps", ""), ("web_sessions", ""), ("push_subscriptions", "admin")):
            if not self._has_column(table, "person"):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN person VARCHAR(64) NOT NULL DEFAULT '{default}';")
        self._split_history_by_lamp()

        # Міграція: додаємо title до custom_media для імен з пробілами, кирилицею та емодзі
        try:
            conn.execute("ALTER TABLE custom_media ADD COLUMN title TEXT DEFAULT '';")
        except Exception:
            pass

        conn.commit()

    def _has_column(self, table: str, column: str) -> bool:
        return any(row["name"] == column for row in self._get_conn().execute(f"PRAGMA table_info({table})"))

    def _split_history_by_lamp(self) -> None:
        """Міграція бази з часів однієї лампи: уся наявна історія належить лампі main."""
        conn = self._get_conn()
        for table in _LAMP_COLUMN_TABLES:
            if not self._has_column(table, "lamp"):
                conn.execute(f"ALTER TABLE {table} ADD COLUMN lamp VARCHAR(16) NOT NULL DEFAULT '{MAIN_LAMP}';")
        conn.commit()
        for table, ddl in _PER_LAMP_TABLES.items():
            if self._has_column(table, "lamp"):
                continue
            columns = ", ".join(row["name"] for row in conn.execute(f"PRAGMA table_info({table})"))
            # Первинний ключ у SQLite не змінити на місці, тому переливаємо в нову таблицю однією транзакцією
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(f"ALTER TABLE {table} RENAME TO {table}_old")
                conn.execute(f"CREATE TABLE {table} {ddl}")
                conn.execute(f"INSERT INTO {table} ({columns}) SELECT {columns} FROM {table}_old")
                conn.execute(f"DROP TABLE {table}_old")
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    # --- ЛАМПИ ---
    def list_lamps(self) -> List[Dict[str, Any]]:
        rows = self._get_conn().execute("SELECT id, name, chip, key_hash, created_at, person FROM lamps ORDER BY created_at, id")
        return [dict(row) for row in rows]

    def save_lamp(self, lamp: Dict[str, Any]) -> None:
        conn = self._get_conn()
        conn.execute(
            "INSERT INTO lamps (id, name, chip, key_hash, created_at, person) VALUES (:id, :name, :chip, :key_hash, :created_at, :person) "
            "ON CONFLICT(id) DO UPDATE SET name=excluded.name, chip=excluded.chip, key_hash=excluded.key_hash, person=excluded.person",
            {"person": "", **lamp},
        )
        conn.commit()

    def delete_lamp(self, lamp_id: str) -> None:
        conn = self._get_conn()
        for table in (*_PER_LAMP_TABLES, *_LAMP_COLUMN_TABLES):
            conn.execute(f"DELETE FROM {table} WHERE lamp = ?", (lamp_id,))
        conn.execute("DELETE FROM kv_settings WHERE key LIKE ?", (f"{lamp_id}/%",))
        conn.execute("DELETE FROM lamps WHERE id = ?", (lamp_id,))
        conn.commit()
        self._kv_cache.clear()
        self._media_cache = None

    # --- СЕСІЇ ТА АВТОРИЗАЦІЯ ---
    def create_session(self, token: str, role: str = "admin", duration_sec: float = 86400 * 14, person: str = "") -> str:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = time.time()
        expires = now + duration_sec
        try:
            conn = self._get_conn()
            conn.execute(
                "INSERT INTO web_sessions (token_hash, role, created_at, expires_at, person) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(token_hash) DO UPDATE SET role=excluded.role, expires_at=excluded.expires_at, person=excluded.person",
                (token_hash, role, now, expires, person),
            )
            conn.commit()
            return token
        except Exception as e:
            logger.error("Failed to create session: %s", e)
            return token

    def validate_session(self, token: str) -> Optional[str]:
        """Роль чинної сесії або None."""
        who = self.session_of(token)
        return who[0] if who else None

    def session_of(self, token: str) -> Optional[Tuple[str, str]]:
        """Роль і людина (Telegram id, якщо вхід був через Telegram) чинної сесії."""
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        now = time.time()
        try:
            row = self._get_conn().execute(
                "SELECT role, expires_at, person FROM web_sessions WHERE token_hash = ?",
                (token_hash,),
            ).fetchone()
            if row and row["expires_at"] > now:
                return str(row["role"]), str(row["person"])
            if row:
                self.delete_session(token)
            return None
        except Exception as e:
            logger.warning("Session validation error: %s", e)
            return None

    def delete_session(self, token: str) -> None:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        try:
            conn = self._get_conn()
            conn.execute("DELETE FROM web_sessions WHERE token_hash = ?", (token_hash,))
            conn.commit()
        except Exception as e:
            logger.warning("Session delete error: %s", e)

    def cleanup_expired_sessions(self) -> None:
        now = time.time()
        try:
            conn = self._get_conn()
            conn.execute("DELETE FROM web_sessions WHERE expires_at < ?", (now,))
            conn.commit()
        except Exception:
            pass

    # --- ДОСТУП ДЛЯ CLAUDE ---
    def save_claude_access(self, row: Dict[str, Any]) -> None:
        """Записує підключення або нові ключі для нього. Помилку не ховає: ключ, якого немає в базі, не можна видавати."""
        conn = self._get_conn()
        conn.execute("DELETE FROM claude_access WHERE refresh_until < ?", (time.time(),))
        conn.execute(f"INSERT OR REPLACE INTO claude_access ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        conn.commit()

    def find_claude_access(self, column: str, digest: str) -> Optional[Dict[str, Any]]:
        if column not in ("access_hash", "refresh_hash", "old_hash"):
            raise ValueError(column)
        row = self._get_conn().execute(f"SELECT * FROM claude_access WHERE {column} = ?", (digest,)).fetchone()
        return dict(row) if row else None

    def delete_claude_access(self, access_id: str) -> bool:
        conn = self._get_conn()
        gone = conn.execute("DELETE FROM claude_access WHERE id = ?", (access_id,)).rowcount
        conn.commit()
        return gone > 0

    # --- НАГАДУВАННЯ НА ЛАМПІ ---
    def add_note(self, at: float, text: str, sender: str) -> int:
        conn = self._get_conn()
        note_id = conn.execute("INSERT INTO lamp_notes (lamp, at, sender, text) VALUES (?, ?, ?, ?)", (current_lamp(), at, sender, text)).lastrowid
        conn.commit()
        return int(note_id)

    def list_notes(self) -> List[Dict[str, Any]]:
        rows = self._get_conn().execute("SELECT id, at, sender, text FROM lamp_notes WHERE lamp = ? ORDER BY at", (current_lamp(),)).fetchall()
        return [dict(r) for r in rows]

    def due_notes(self, now: float) -> List[Dict[str, Any]]:
        """Нагадування всіх ламп, час яких настав."""
        return [dict(r) for r in self._get_conn().execute("SELECT * FROM lamp_notes WHERE at <= ? ORDER BY at", (now,)).fetchall()]

    def next_note_at(self) -> Optional[float]:
        return self._get_conn().execute("SELECT MIN(at) FROM lamp_notes").fetchone()[0]

    def delete_note(self, note_id: int) -> bool:
        conn = self._get_conn()
        gone = conn.execute("DELETE FROM lamp_notes WHERE id = ? AND lamp = ?", (note_id, current_lamp())).rowcount
        conn.commit()
        return gone > 0

    # --- KV НАЛАШТУВАННЯ ---
    @staticmethod
    def _own_key(key: str) -> str:
        lamp = current_lamp()
        return f"{lamp}/{key}" if key in _PER_LAMP_SETTINGS and lamp != MAIN_LAMP else key

    @staticmethod
    def _is_secret(key: str) -> bool:
        return key.rsplit("/", 1)[-1] in _SENSITIVE_KV_KEYS         # «лампа/ключ» шифруємо так само, як «ключ»

    def _encrypt_old_secrets(self) -> None:
        """Шифрує ключі, записані ще до появи шифрування: без цього вони лежали б відкрито, доки їх не перезапишуть."""
        conn = self._get_conn()
        opened = [
            (_encrypt_kv_json(row["value"]), row["key"])
            for row in conn.execute("SELECT key, value FROM kv_settings").fetchall()
            if self._is_secret(row["key"]) and row["value"] not in ('""', "{}", "null") and not row["value"].startswith(_ENC_PREFIX)
        ]
        opened = [(value, key) for value, key in opened if value.startswith(_ENC_PREFIX) and _decrypt_kv_json(value)]
        if not opened:
            return
        conn.execute("PRAGMA secure_delete=ON;")        # щоб старий запис не лишився у вільному місці файла
        conn.executemany("UPDATE kv_settings SET value = ? WHERE key = ?", opened)
        conn.commit()
        conn.execute("VACUUM;")
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        logger.info("Encrypted %d secrets saved by an older version", len(opened))

    def get_setting(self, key: str, default: Any = None) -> Any:
        key = self._own_key(key)
        if key in self._kv_cache:
            cached = self._kv_cache[key]
            return copy.deepcopy(cached) if isinstance(cached, (dict, list)) else cached
        try:
            row = self._get_conn().execute("SELECT value FROM kv_settings WHERE key = ?", (key,)).fetchone()
            if not row:
                return default
            raw_val = row["value"]
            if self._is_secret(key) and isinstance(raw_val, str) and raw_val.startswith(_ENC_PREFIX):
                raw_val = _decrypt_kv_json(raw_val)
                if not raw_val:
                    return default
            val = orjson.loads(raw_val)
            self._kv_cache[key] = copy.deepcopy(val) if isinstance(val, (dict, list)) else val
            return val
        except Exception as e:
            logger.warning("get_setting error for '%s': %s", key, e)
            return default

    def set_setting(self, key: str, value: Any) -> None:
        key = self._own_key(key)
        self._kv_cache[key] = copy.deepcopy(value) if isinstance(value, (dict, list)) else value
        try:
            raw = orjson.dumps(value).decode("utf-8")
            stored = _encrypt_kv_json(raw) if self._is_secret(key) else raw
            conn = self._get_conn()
            conn.execute(
                "INSERT INTO kv_settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, stored),
            )
            conn.commit()
        except Exception as e:
            logger.error("set_setting error for '%s': %s", key, e)

    # --- КЛІМАТ ТА БЛЕКАУТИ ---
    def add_climate_sample(self, temp: float, hum: float, pres: float, light: int) -> None:
        now_ts = int(time.time())
        cutoff = now_ts - (30 * 86400)
        # Санітарний анти-глюк фільтр: ігноруємо лише точний дефолтний stub-триплет та нереальні межі
        is_stub = (abs(temp - 22.0) < 0.05 and abs(hum - 50.0) < 0.1 and abs(pres - 750.0) < 0.05)
        if pres < 650.0 or pres > 850.0 or is_stub:
            return
        try:
            conn = self._get_conn()
            conn.execute(
                "INSERT OR REPLACE INTO climate_history (lamp, ts, temp, hum, pres, light) VALUES (?, ?, ?, ?, ?, ?)",
                (current_lamp(), now_ts, round(temp, 1), round(hum, 0), round(pres, 1), int(light)),
            )
            if now_ts % 3600 < 300:
                conn.execute("DELETE FROM climate_history WHERE ts < ?", (cutoff,))
            conn.commit()
        except Exception as e:
            logger.warning("add_climate_sample error: %s", e)

    def add_climate_batch(self, samples: List[Dict[str, Any]]) -> int:
        """Пакетне збереження офлайн-телеметрії («чорної скриньки» шкатулки під час блекауту)."""
        if not samples:
            return 0
        try:
            conn = self._get_conn()
            inserted = 0
            for s in samples:
                ts = int(s.get("ts", time.time()))
                temp = round(float(s.get("temp", 22.0)), 1)
                hum = round(float(s.get("hum", 50.0)), 0)
                pres = round(float(s.get("pres", 750.0)), 1)
                light = int(s.get("light", 50))
                conn.execute(
                    "INSERT OR REPLACE INTO climate_history (lamp, ts, temp, hum, pres, light) VALUES (?, ?, ?, ?, ?, ?)",
                    (current_lamp(), ts, temp, hum, pres, light),
                )
                inserted += 1
            conn.commit()
            return inserted
        except Exception as e:
            logger.warning("add_climate_batch error: %s", e)
            return 0

    def purge_climate_stubs(self) -> int:
        """Очищає артефактні дефолтні stub-триплети (22.0°C / 50% / 750.0 мм) та нереальний тиск."""
        try:
            conn = self._get_conn()
            cur = conn.execute(
                "DELETE FROM climate_history WHERE pres < 650.0 OR pres > 850.0 "
                "OR (abs(temp - 22.0) < 0.05 AND abs(hum - 50.0) < 0.1 AND abs(pres - 750.0) < 0.05)"
            )
            conn.commit()
            return cur.rowcount
        except Exception as e:
            logger.warning("purge_climate_stubs error: %s", e)
            return 0

    def get_climate_series(self, hours: int = 24) -> List[Dict[str, Any]]:
        cutoff = int(time.time()) - (hours * 3600)
        try:
            rows = self._get_conn().execute(
                "SELECT ts, temp AS t, hum AS h, pres AS p, light AS l "
                "FROM climate_history WHERE lamp = ? AND ts >= ? "
                "AND pres >= 650.0 AND pres <= 850.0 "
                "AND NOT (abs(temp - 22.0) < 0.05 AND abs(hum - 50.0) < 0.1 AND abs(pres - 750.0) < 0.05) "
                "ORDER BY ts ASC",
                (current_lamp(), cutoff),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning("get_climate_series error: %s", e)
            return []

    def record_outage(self, disconnected_at: float, restored_at: float, duration_sec: float) -> None:
        try:
            conn = self._get_conn()
            conn.execute(
                "INSERT INTO power_outages (lamp, disconnected_at, restored_at, duration_sec) VALUES (?, ?, ?, ?)",
                (current_lamp(), round(disconnected_at, 1), round(restored_at, 1), round(duration_sec, 1)),
            )
            conn.commit()
        except Exception as e:
            logger.error("record_outage error: %s", e)

    def get_recent_outages(self, limit: int = 30) -> List[Dict[str, Any]]:
        try:
            rows = self._get_conn().execute(
                "SELECT disconnected_at, restored_at, duration_sec "
                "FROM power_outages WHERE lamp = ? ORDER BY id DESC LIMIT ?",
                (current_lamp(), limit),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning("get_recent_outages error: %s", e)
            return []

    # --- МЕДІА ТА АНІМАЦІЇ ---
    def free_media_name(self, name: str, max_len: int = 28) -> str:
        """Файли всіх ламп лежать поруч. Якщо назву вже має інша лампа, додаємо мітку своєї, щоб не переписати чуже."""
        row = self._get_conn().execute("SELECT lamp FROM custom_media WHERE name = ?", (name,)).fetchone()
        if not row or row["lamp"] == current_lamp():
            return name
        return f"{name[:max_len - 5]}_{current_lamp()[-4:]}"

    def upsert_custom_media(
        self,
        name: str,
        media_type: str,
        file_path: str,
        crc32_hex: str,
        frames: int,
        fps: int,
        byte_size: int,
        ambi_rgb: tuple[int, int, int] = (56, 189, 248),
        title: str = "",
    ) -> None:
        try:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO custom_media
                (lamp, name, title, media_type, file_path, crc32_hex, frames, fps, byte_size, ambi_r, ambi_g, ambi_b, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                    title=CASE WHEN excluded.title != '' THEN excluded.title ELSE custom_media.title END,
                    media_type=excluded.media_type,
                    file_path=excluded.file_path,
                    crc32_hex=excluded.crc32_hex,
                    frames=excluded.frames,
                    fps=excluded.fps,
                    byte_size=excluded.byte_size,
                    ambi_r=excluded.ambi_r,
                    ambi_g=excluded.ambi_g,
                    ambi_b=excluded.ambi_b,
                    created_at=excluded.created_at
                """,
                (
                    current_lamp(), name, title, media_type, file_path, crc32_hex, int(frames), int(fps),
                    int(byte_size), int(ambi_rgb[0]), int(ambi_rgb[1]), int(ambi_rgb[2]),
                    int(time.time()),
                ),
            )
            conn.commit()
            self._media_cache = None
        except Exception as e:
            logger.error("upsert_custom_media error: %s", e)

    def update_media_title(self, name: str, new_title: str) -> bool:
        try:
            conn = self._get_conn()
            cur = conn.execute("UPDATE custom_media SET title = ? WHERE name = ? AND lamp = ?", (new_title.strip(), name, current_lamp()))
            conn.commit()
            self._media_cache = None
            return cur.rowcount > 0
        except Exception as e:
            logger.error("update_media_title error: %s", e)
            return False

    def get_active_saver(self) -> Optional[Dict[str, Any]]:
        name = self.get_setting("active_saver_name", "")
        if not name:
            return None
        return self.get_media_by_name(name)

    def set_active_saver(self, name: str) -> None:
        self.set_setting("active_saver_name", name.strip())

    def get_media_by_name(self, name: str, any_lamp: bool = False) -> Optional[Dict[str, Any]]:
        try:
            row = self._get_conn().execute("SELECT * FROM custom_media WHERE name = ?", (name,)).fetchone()
            return dict(row) if row and (any_lamp or row["lamp"] == current_lamp()) else None
        except Exception as e:
            logger.warning("get_media_by_name error: %s", e)
            return None

    def list_custom_media(self, any_lamp: bool = False) -> List[Dict[str, Any]]:
        """Галерея поточної лампи. any_lamp=True: усі файли сервера."""
        if self._media_cache is None:
            try:
                rows = self._get_conn().execute(
                    "SELECT lamp, name, title, media_type, crc32_hex, frames, fps, byte_size, "
                    "ambi_r, ambi_g, ambi_b, created_at "
                    "FROM custom_media ORDER BY created_at DESC"
                ).fetchall()
                self._media_cache = [dict(r) for r in rows]
            except Exception as e:
                logger.warning("list_custom_media error: %s", e)
                return []
        return [m for m in self._media_cache if any_lamp or m["lamp"] == current_lamp()]

    def delete_custom_media(self, name: str, any_lamp: bool = False) -> Optional[str]:
        try:
            conn = self._get_conn()
            row = conn.execute("SELECT file_path, lamp FROM custom_media WHERE name = ?", (name,)).fetchone()
            if not row or not (any_lamp or row["lamp"] == current_lamp()):
                return None
            conn.execute("DELETE FROM custom_media WHERE name = ?", (name,))
            conn.commit()
            self._media_cache = None
            return str(row["file_path"])
        except Exception as e:
            logger.error("delete_custom_media error: %s", e)
            return None

    # --- КАЛЕНДАР ТА РОЗКЛАД НАСТІ (УНІФІКОВАНА СИНХРОНІЗАЦІЯ) ---
    def save_calendar_event(
        self,
        event_id: str,
        summary: str,
        start_ts: float,
        end_ts: float = 0.0,
        time_str: str = "--:--",
        date_str: str = "",
        source: str = "manual",
    ) -> Dict[str, Any]:
        now = time.time()
        try:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO calendar_events (lamp, id, summary, start_ts, end_ts, time_str, date_str, source, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    summary = excluded.summary,
                    start_ts = excluded.start_ts,
                    end_ts = excluded.end_ts,
                    time_str = excluded.time_str,
                    date_str = excluded.date_str,
                    source = excluded.source
                """,
                (current_lamp(), event_id, summary, start_ts, end_ts, time_str, date_str, source, now),
            )
            conn.commit()
            return {
                "id": event_id,
                "summary": summary,
                "start_ts": start_ts,
                "end_ts": end_ts,
                "time_str": time_str,
                "date_str": date_str,
                "source": source,
            }
        except Exception as e:
            logger.error("save_calendar_event error: %s", e)
            return {"id": event_id, "summary": summary}

    def delete_calendar_event(self, event_id: str) -> bool:
        try:
            conn = self._get_conn()
            cur = conn.execute("DELETE FROM calendar_events WHERE id = ? AND lamp = ?", (event_id, current_lamp()))
            conn.commit()
            return cur.rowcount > 0
        except Exception as e:
            logger.error("delete_calendar_event error: %s", e)
            return False

    def list_upcoming_calendar_events(self, limit: int = 20) -> List[Dict[str, Any]]:
        now = time.time()
        # Показуємо події, які ще не завершились (з запасом 30 хвилин після початку)
        cutoff = now - 1800.0
        try:
            conn = self._get_conn()
            rows = conn.execute(
                """
                SELECT id, summary, start_ts, end_ts, time_str, date_str, source
                FROM calendar_events
                WHERE lamp = ? AND start_ts >= ?
                ORDER BY start_ts ASC
                LIMIT ?
                """,
                (current_lamp(), cutoff, limit),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning("list_upcoming_calendar_events error: %s", e)
            return []

    def get_next_calendar_event(self) -> Optional[Dict[str, Any]]:
        now = time.time()
        cutoff = now - 600.0  # подія ще активна протягом 10 хв після старту
        try:
            conn = self._get_conn()
            row = conn.execute(
                """
                SELECT id, summary, start_ts, end_ts, time_str, date_str, source
                FROM calendar_events
                WHERE lamp = ? AND start_ts >= ?
                ORDER BY start_ts ASC
                LIMIT 1
                """,
                (current_lamp(), cutoff),
            ).fetchone()
            if not row:
                return None
            d = dict(row)
            diff_sec = d["start_ts"] - now
            min_until = int(diff_sec // 60)
            return {
                "id": d["id"],
                "summary": d["summary"][:90],
                "time": d["time_str"],
                "date": d["date_str"],
                "start_ts": d["start_ts"],
                "is_today": True,
                "is_soon": (0 <= diff_sec <= 900),  # <= 15 хвилин
                "min_until": max(0, min_until),
                "source": d["source"],
            }
        except Exception as e:
            logger.warning("get_next_calendar_event error: %s", e)
            return None

    def purge_google_calendar_events(self) -> int:
        """Видаляє всі події, синхронізовані з Google Calendar."""
        try:
            conn = self._get_conn()
            cur = conn.execute("DELETE FROM calendar_events WHERE source = 'google' AND lamp = ?", (current_lamp(),))
            conn.commit()
            return cur.rowcount
        except Exception as e:
            logger.error("purge_google_calendar_events error: %s", e)
            return 0

    # --- ЖУРНАЛ ПОДІЙ ТА АУДИТ (EVENT LOG) ---
    def log_event(self, actor: str, category: str, action: str, details: Optional[Dict[str, Any]] = None) -> None:
        """Записує подію до аудиторського журналу."""
        now = time.time()
        d_str = orjson.dumps(details or {}).decode("utf-8")
        try:
            conn = self._get_conn()
            conn.execute(
                "INSERT INTO event_log (lamp, ts, actor, category, action, details) VALUES (?, ?, ?, ?, ?, ?)",
                (current_lamp(), now, actor[:24], category[:24], action[:64], d_str),
            )
            # Авто-ротація логу: видаляємо старіші ніж 14 днів або зберігаємо топ 1000
            if int(now) % 3600 < 60:
                conn.execute(
                    "DELETE FROM event_log WHERE id NOT IN (SELECT id FROM event_log ORDER BY id DESC LIMIT 1000)"
                )
            conn.commit()
        except Exception as e:
            logger.warning("log_event error: %s", e)

    def get_recent_events(self, limit: int = 50, category: Optional[str] = None) -> List[Dict[str, Any]]:
        try:
            conn = self._get_conn()
            if category:
                rows = conn.execute(
                    "SELECT id, ts, actor, category, action, details FROM event_log "
                    "WHERE lamp = ? AND category = ? ORDER BY id DESC LIMIT ?",
                    (current_lamp(), category, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, ts, actor, category, action, details FROM event_log WHERE lamp = ? ORDER BY id DESC LIMIT ?",
                    (current_lamp(), limit),
                ).fetchall()
            res = []
            for r in rows:
                item = dict(r)
                try:
                    item["details"] = orjson.loads(item.get("details", "{}"))
                except Exception:
                    item["details"] = {}
                res.append(item)
            return res
        except Exception as e:
            logger.warning("get_recent_events error: %s", e)
            return []

    # --- ЗДОРОВ'Я ПЛАТИ ТА АПАРАТНА ТЕЛЕМЕТРІЯ ---
    def record_box_health(
        self,
        rssi: int,
        heap: int,
        psram: int,
        uptime: int,
        reset_reason: int = 0,
        ws_rec: int = 0,
        ota: int = 0,
    ) -> None:
        now_ts = int(time.time())
        cutoff = now_ts - (7 * 86400)
        try:
            conn = self._get_conn()
            conn.execute(
                "INSERT OR REPLACE INTO box_health_history (lamp, ts, rssi, heap, psram, uptime, reset_reason, ws_rec, ota) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (current_lamp(), now_ts, int(rssi), int(heap), int(psram), int(uptime), int(reset_reason), int(ws_rec), int(ota)),
            )
            if now_ts % 7200 < 300:
                conn.execute("DELETE FROM box_health_history WHERE ts < ?", (cutoff,))
            conn.commit()
        except Exception as e:
            logger.warning("record_box_health error: %s", e)

    def get_box_health_series(self, hours: int = 24) -> List[Dict[str, Any]]:
        cutoff = int(time.time()) - (hours * 3600)
        try:
            rows = self._get_conn().execute(
                "SELECT ts, rssi, heap, psram, uptime, reset_reason, COALESCE(ws_rec, 0) as ws_rec, COALESCE(ota, 0) as ota "
                "FROM box_health_history WHERE lamp = ? AND ts >= ? ORDER BY ts ASC",
                (current_lamp(), cutoff),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning("get_box_health_series error: %s", e)
            return []

    # --- ПЕРСИСТЕНТНА ЧЕРГА КОМАНД (PERSISTENT COMMAND QUEUE) ---
    def save_pending_command(self, cmd: Dict[str, Any]) -> int:
        try:
            conn = self._get_conn()
            cur = conn.execute(
                "INSERT INTO pending_commands (lamp, cmd_json, created_at) VALUES (?, ?, ?)",
                (current_lamp(), orjson.dumps(cmd).decode("utf-8"), time.time()),
            )
            conn.commit()
            return cur.lastrowid or 0
        except Exception as e:
            logger.warning("save_pending_command error: %s", e)
            return 0

    def load_pending_commands(self) -> List[Dict[str, Any]]:
        try:
            rows = self._get_conn().execute(
                "SELECT cmd_json FROM pending_commands WHERE lamp = ? ORDER BY id ASC LIMIT 50",
                (current_lamp(),),
            ).fetchall()
            cmds = []
            for r in rows:
                try:
                    cmds.append(orjson.loads(r["cmd_json"]))
                except Exception:
                    pass
            return cmds
        except Exception as e:
            logger.warning("load_pending_commands error: %s", e)
            return []

    def sync_pending_commands(self, cmds: List[Dict[str, Any]]) -> None:
        try:
            conn = self._get_conn()
            with conn:
                conn.execute("DELETE FROM pending_commands WHERE lamp = ?", (current_lamp(),))
                if cmds:
                    now = time.time()
                    conn.executemany(
                        "INSERT INTO pending_commands (lamp, cmd_json, created_at) VALUES (?, ?, ?)",
                        [(current_lamp(), orjson.dumps(cmd).decode("utf-8"), cmd.get("created_at", now)) for cmd in cmds],
                    )
        except Exception as e:
            logger.warning("sync_pending_commands error: %s", e)

    def clear_pending_commands(self) -> None:
        try:
            conn = self._get_conn()
            conn.execute("DELETE FROM pending_commands WHERE lamp = ?", (current_lamp(),))
            conn.commit()
        except Exception as e:
            logger.warning("clear_pending_commands error: %s", e)

    # --- WEB PUSH ПІДПИСКИ (VAPID) ---
    def save_push_subscription(self, sub: Dict[str, Any], person: str = "admin") -> bool:
        endpoint = sub.get("endpoint")
        if not endpoint:
            return False
        try:
            conn = self._get_conn()
            conn.execute(
                "INSERT OR REPLACE INTO push_subscriptions (endpoint, sub_json, created_at, person) VALUES (?, ?, ?, ?)",
                (endpoint, orjson.dumps(sub).decode("utf-8"), time.time(), person),
            )
            conn.commit()
            return True
        except Exception as e:
            logger.warning("save_push_subscription error: %s", e)
            return False

    def get_push_subscriptions(self, wants: Callable[[str], bool] = lambda person: True) -> List[Dict[str, Any]]:
        """Підписки людей, для яких wants(людина) істинне."""
        try:
            rows = self._get_conn().execute(
                "SELECT sub_json, person FROM push_subscriptions ORDER BY id DESC"
            ).fetchall()
            subs = []
            for r in rows:
                if not wants(r["person"]):
                    continue
                try:
                    subs.append(orjson.loads(r["sub_json"]))
                except Exception:
                    pass
            return subs
        except Exception as e:
            logger.warning("get_push_subscriptions error: %s", e)
            return []

    def delete_push_subscription(self, endpoint: str) -> None:
        try:
            conn = self._get_conn()
            conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
            conn.commit()
        except Exception as e:
            logger.warning("delete_push_subscription error: %s", e)

    # --- ДОБОВА АГРЕГАЦІЯ ТА РОЛАПИ (ROLLUPS) ---
    def save_daily_rollup(self, date_str: str, data: Dict[str, Any]) -> None:
        now = time.time()
        try:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO telemetry_rollups
                (lamp, date_str, temp_min, temp_max, temp_avg, hum_avg, pres_avg, outage_count, outage_sec, pomo_sessions, reboots_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(lamp, date_str) DO UPDATE SET
                    temp_min=excluded.temp_min,
                    temp_max=excluded.temp_max,
                    temp_avg=excluded.temp_avg,
                    hum_avg=excluded.hum_avg,
                    pres_avg=excluded.pres_avg,
                    outage_count=excluded.outage_count,
                    outage_sec=excluded.outage_sec,
                    pomo_sessions=excluded.pomo_sessions,
                    reboots_count=excluded.reboots_count,
                    created_at=excluded.created_at
                """,
                (
                    current_lamp(),
                    date_str,
                    data.get("temp_min"),
                    data.get("temp_max"),
                    data.get("temp_avg"),
                    data.get("hum_avg"),
                    data.get("pres_avg"),
                    data.get("outage_count", 0),
                    data.get("outage_sec", 0.0),
                    data.get("pomo_sessions", 0),
                    data.get("reboots_count", 0),
                    now,
                ),
            )
            conn.commit()
        except Exception as e:
            logger.error("save_daily_rollup error: %s", e)

    def get_daily_rollups(self, days: int = 14) -> List[Dict[str, Any]]:
        try:
            rows = self._get_conn().execute(
                "SELECT * FROM telemetry_rollups WHERE lamp = ? ORDER BY date_str DESC LIMIT ?",
                (current_lamp(), days),
            ).fetchall()
            return [dict(r) for r in rows]
        except Exception as e:
            logger.warning("get_daily_rollups error: %s", e)
            return []

    # --- ЧИСТЕ ПЕРЕДПОДАРУНКОВЕ СКИДАННЯ (SANDBOX PURGE) ---
    def purge_sandbox_test_data(self) -> Dict[str, int]:
        """
        Повне очищення тестових даних лампи перед подарунком:
        - Видаляє події календаря, історію клімату, блекаути, здоров'я плати та лог подій.
        - Скидає прив'язку пристрою (device_claim) та кроки налаштування (setup_steps).
        - ЗБЕРІГАЄ завантажені кастомні медіа (.mbx, MP3 звуки), пресети голосу та сесії. Інших ламп не чіпає.
        """
        stats = {}
        try:
            conn = self._get_conn()
            for name, table in (
                ("calendar_events", "calendar_events"), ("climate_history", "climate_history"), ("power_outages", "power_outages"),
                ("box_health", "box_health_history"), ("event_log", "event_log"), ("telemetry_rollups", "telemetry_rollups"),
                ("device_claim", "device_claim"), ("setup_steps", "setup_steps"),
            ):
                stats[name] = conn.execute(f"DELETE FROM {table} WHERE lamp = ?", (current_lamp(),)).rowcount
            conn.commit()
            self.init_setup_steps()
            logger.info("Sandbox test data purged successfully: %s", stats)
            return stats
        except Exception as e:
            logger.error("purge_sandbox_test_data error: %s", e)
            return stats

    # --- ОНБОРДИНГ, ПРИВ'ЯЗКА ТА ЕТАПИ НАЛАШТУВАННЯ ---
    def init_setup_steps(self) -> None:
        """Ініціалізація етапів першого підключення за замовчуванням."""
        now = time.time()
        default_steps = [
            ("wifi", "done", now),          # Плата вже на зв'язку з сервером
            ("pairing", "pending", None),   # Сканування QR та /start в боті
            ("mood", "pending", None),      # Вибір колірної теми / настрою
            ("spotify", "pending", None),   # Підключення Spotify
            ("calendar", "pending", None),  # Підключення Google Calendar
            ("quiet_hours", "pending", None),# Налаштування нічного режиму
            ("portal_tour", "pending", None),# Ознайомлення з веб-панеллю
        ]
        try:
            conn = self._get_conn()
            for step_id, status, comp_at in default_steps:
                conn.execute(
                    "INSERT OR IGNORE INTO setup_steps (lamp, step_id, status, completed_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (current_lamp(), step_id, status, comp_at, now),
                )
            conn.commit()
        except Exception as e:
            logger.warning("init_setup_steps error: %s", e)

    def register_device_claim(self, secret: str) -> None:
        """Реєструє або оновлює секрет прив'язки від ESP32 (зберігається лише SHA-256 хеш)."""
        if not secret or len(secret) < 6:
            return
        claim_hash = hashlib.sha256(secret.strip().encode("utf-8")).hexdigest()
        now = time.time()
        try:
            conn = self._get_conn()
            conn.execute(
                "INSERT INTO device_claim (claim_hash, created_at, lamp) VALUES (?, ?, ?) "
                "ON CONFLICT(claim_hash) DO UPDATE SET lamp = excluded.lamp WHERE lamp != excluded.lamp",
                (claim_hash, now, current_lamp()),
            )
            conn.commit()
        except Exception as e:
            logger.error("register_device_claim error: %s", e)

    def claim_device(self, secret: str, chat_id: str, may_take: Callable[[str], bool]) -> Optional[str]:
        """
        Код з екрана лампи відкрила людина з цим chat_id. Повертає id тієї лампи
        або None, якщо код невідомий чи лампа належить іншому (may_take(лампа) хибне).
        """
        if not secret or not chat_id:
            return None
        claim_hash = hashlib.sha256(secret.strip().encode("utf-8")).hexdigest()
        chat_id_str = str(chat_id).strip()
        try:
            conn = self._get_conn()
            row = conn.execute("SELECT lamp FROM device_claim WHERE claim_hash = ?", (claim_hash,)).fetchone()
            if not row:
                logger.warning("Claim rejected: unknown/unregistered claim secret from chat_id %s", chat_id_str)
                return None
            if not may_take(str(row["lamp"])):
                logger.warning("Claim rejected: lamp %s belongs to someone else", row["lamp"])
                return None
            conn.execute(
                "UPDATE device_claim SET claimed_by_chat_id = ?, claimed_at = ? WHERE claim_hash = ?",
                (chat_id_str, time.time(), claim_hash),
            )
            conn.commit()
            return str(row["lamp"])
        except Exception as e:
            logger.error("claim_device error: %s", e)
            return None

    def claimed_by(self) -> set[str]:
        """Хто відкривав код з екрана поточної лампи."""
        rows = self._get_conn().execute("SELECT claimed_by_chat_id FROM device_claim WHERE lamp = ?", (current_lamp(),))
        return {row["claimed_by_chat_id"] for row in rows if row["claimed_by_chat_id"]}

    def get_setup_state(self) -> Dict[str, Any]:
        """Повертає поточний статус усіх етапів першого налаштування."""
        self.init_setup_steps()
        try:
            rows = self._get_conn().execute("SELECT * FROM setup_steps WHERE lamp = ?", (current_lamp(),)).fetchall()
            return {
                r["step_id"]: {
                    "status": r["status"],
                    "completed_at": r["completed_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            }
        except Exception as e:
            logger.error("get_setup_state error: %s", e)
            return {}

    def update_setup_step(self, step_id: str, status: str) -> None:
        """Оновлює статус етапу: 'pending', 'done', 'skipped', 'dismissed'."""
        now = time.time()
        completed_at = now if status == "done" else None
        try:
            conn = self._get_conn()
            conn.execute(
                """
                INSERT INTO setup_steps (lamp, step_id, status, completed_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(lamp, step_id) DO UPDATE SET
                    status=excluded.status,
                    completed_at=COALESCE(excluded.completed_at, setup_steps.completed_at),
                    updated_at=excluded.updated_at
                """,
                (current_lamp(), step_id, status, completed_at, now),
            )
            conn.commit()
        except Exception as e:
            logger.error("update_setup_step error for '%s': %s", step_id, e)

    def get_theme_mood(self) -> str:
        """Повертає поточну тему настрою: 'cozy' (Затишок), 'sakura' (Сакура), 'ocean' (Океан), 'nordic' (Північ), 'chornobyl' (Чорнобиль)."""
        return str(self.get_setting("theme_mood", "cozy"))

    def set_theme_mood(self, mood: str) -> str:
        """Встановлює тему настрою та автоматично позначає крок 'mood' як завершений."""
        valid_moods = {"cozy", "sakura", "ocean", "nordic", "chornobyl", "chernobyl"}
        clean_mood = mood.lower().strip()
        if clean_mood == "chernobyl":
            clean_mood = "chornobyl"
        elif clean_mood not in valid_moods:
            clean_mood = "cozy"
        self.set_setting("theme_mood", clean_mood)
        self.update_setup_step("mood", "done")
        return clean_mood

    def get_viewer_alerts_enabled(self) -> bool:
        """Повертає статус технічних сповіщень для глядача (admin/viewer)."""
        return bool(self.get_setting("viewer_alerts_enabled", True))

    def set_viewer_alerts_enabled(self, enabled: bool) -> None:
        """Вмикає або вимикає надсилання технічних сповіщень глядачу."""
        self.set_setting("viewer_alerts_enabled", bool(enabled))


db_service = DatabaseService()
