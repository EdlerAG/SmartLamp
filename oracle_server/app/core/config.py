import os
import tempfile
from dataclasses import dataclass


def _load_dotenv_if_exists(env_path: str = ".env") -> None:
    candidates = [
        env_path,
        os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), ".env"),
    ]
    target = next((p for p in candidates if os.path.isfile(p)), None)
    if not target:
        return
    try:
        with open(target, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip().strip("'").strip('"')
                if k and k not in os.environ:
                    os.environ[k] = v
    except Exception:
        pass


_load_dotenv_if_exists()


def _resolve_ram_cache_dir(fallback_storage: str) -> str:
    """Використовує /dev/shm (RAM-диск Linux) для миттєвої роздачі кадрів та TTS з 0% I/O диска."""
    if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK):
        return "/dev/shm/magicbox_ram"
    return os.path.join(tempfile.gettempdir(), "magicbox_ram")


@dataclass(frozen=True, slots=True)
class Settings:
    PROJECT_NAME: str = "SmartLamp Sovereign Cloud"
    VERSION: str = "8.5.1"

    # Безпека та мережа
    APP_ENV: str = os.getenv("APP_ENV", "development").lower()
    API_KEY: str = os.getenv("MAGICBOX_KEY", "smartlamp-secret-key")
    DB_ENCRYPTION_KEY: str = os.getenv("DB_ENCRYPTION_KEY", "")
    DASHBOARD_PASSWORD: str = os.getenv("DASHBOARD_PASSWORD", os.getenv("MAGICBOX_KEY", "0511"))
    OWNER_PASSWORD: str = os.getenv("OWNER_PASSWORD", "")
    DEMO_PASSWORD: str = os.getenv("DEMO_PASSWORD", "")
    VAPID_SUBJECT: str = os.getenv("VAPID_SUBJECT", "mailto:support@smartlamp.app")
    PUBLIC_SERVER_URL: str = os.getenv("PUBLIC_SERVER_URL", "http://127.0.0.1:8000").rstrip("/")
    OTA_BASE_URL: str = os.getenv("OTA_BASE_URL", "").rstrip("/")

    # Telegram
    TG_BOT_TOKEN: str = os.getenv("TG_BOT_TOKEN", "")
    TG_ADMIN_ID: str = os.getenv("TG_ADMIN_ID", "")
    TG_GIRL_ID: str = os.getenv("TG_GIRL_ID", "")
    ALLOWED_ADMIN_IDS: tuple[str, ...] = tuple(
        sorted({x.strip() for x in os.getenv("ALLOWED_ADMIN_IDS", os.getenv("TG_ADMIN_ID", "")).split(",") if x.strip()})
    )
    ALLOWED_USER_IDS: tuple[str, ...] = tuple(
        sorted({x.strip() for x in os.getenv("ALLOWED_USER_IDS", os.getenv("TG_GIRL_ID", "")).split(",") if x.strip()})
    )
    SERVER_MANAGES_BOT: bool = os.getenv("SERVER_MANAGES_BOT", "true").lower() == "true"

    # Spotify OAuth2 та Vinyl Hub (v4.5)
    SPOTIFY_CLIENT_ID: str = os.getenv("SPOTIFY_CLIENT_ID", "")
    SPOTIFY_CLIENT_SECRET: str = os.getenv("SPOTIFY_CLIENT_SECRET", "")
    SPOTIFY_REDIRECT_URI: str = os.getenv("SPOTIFY_REDIRECT_URI", "")

    # Google Calendar OAuth2
    GOOGLE_CLIENT_ID: str = os.getenv("GOOGLE_CLIENT_ID", "")
    GOOGLE_CLIENT_SECRET: str = os.getenv("GOOGLE_CLIENT_SECRET", "")
    GOOGLE_REDIRECT_URI: str = os.getenv("GOOGLE_REDIRECT_URI", "")

    # Голосовий синтез та клонування власного голосу (v4.5)
    TTS_PROVIDER: str = "edge" if os.getenv("TTS_PROVIDER", "edge").lower() in ("edge", "edge-tts") else os.getenv("TTS_PROVIDER", "edge").lower()
    VOICE_CLONE_API_KEY: str = os.getenv("VOICE_CLONE_API_KEY", "")
    VOICE_CLONE_ID: str = os.getenv("VOICE_CLONE_ID", "")
    TTS_EDGE_VOICE: str = os.getenv("TTS_EDGE_VOICE", "uk-UA-OstapNeural") # "uk-UA-OstapNeural" (чоловічий), "uk-UA-PolinaNeural" (жіночий)

    # Таймінги блекауту та синхронізації (ігноруємо мікро-перезавантаження павербанка до 65 с)
    BLACKOUT_TIMEOUT_SEC: float = float(os.getenv("BLACKOUT_TIMEOUT_SEC", "65.0"))

    # Погода та Кастомний ШІ
    WEATHER_LAT: float = float(os.getenv("WEATHER_LAT", "49.68"))
    WEATHER_LON: float = float(os.getenv("WEATHER_LON", "32.33"))
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")

    # Постійне дискове сховище (SQLite WAL, бібліотека кастомних гіфок та звуків)
    STORAGE_DIR: str = os.getenv("STORAGE_DIR", "storage")
    DB_PATH: str = os.path.join(STORAGE_DIR, "magicbox_v5.db")
    FIRMWARE_PATH: str = os.path.join(STORAGE_DIR, "ota", "latest_firmware.bin")
    STICKERS_DIR: str = os.path.join(STORAGE_DIR, "stickers")   # Кастомні наліпки та .mbx гіфки
    SOUNDS_DIR: str = os.path.join(STORAGE_DIR, "sounds")       # Свої MP3-звуки та голосові замітки

    # Надшвидкий буфер у RAM (/dev/shm) для активних стрімів та інфографіки
    RAM_MEDIA_DIR: str = _resolve_ram_cache_dir(STORAGE_DIR)
    MEDIA_DIR: str = _resolve_ram_cache_dir(STORAGE_DIR)
    SPOTIFY_VINYL_PATH: str = os.path.join(RAM_MEDIA_DIR, "spotify_vinyl.rgb565")
    INFOGRAPHIC_PATH: str = os.path.join(RAM_MEDIA_DIR, "infographic.png")

    MAX_FW_SIZE: int = 0x640000   # місце під прошивку на лампі: розділ app0 у partitions.csv
    MAX_STORAGE_BYTES: int = int(os.getenv("MAX_STORAGE_MB", "150")) * 1024 * 1024
    GIF_STEP_MS: int = int(os.getenv("GIF_STEP_MS", "40"))   # найменший крок між кадрами гіфки, який устигає лампа


settings = Settings()

for _folder in (
    settings.STORAGE_DIR,
    os.path.dirname(settings.FIRMWARE_PATH),
    settings.STICKERS_DIR,
    settings.SOUNDS_DIR,
    settings.RAM_MEDIA_DIR,
):
    os.makedirs(_folder, exist_ok=True)


def weak_secrets() -> tuple[bool, bool]:
    """(слабкий ключ лампи, слабкий пароль студії): стандартні з прикладів або надто короткі."""
    examples = {"smartlamp-secret-key", "change-me-secret-key", "change-me-password", "0511"}
    return (settings.API_KEY in examples or len(settings.API_KEY) < 16,
            settings.DASHBOARD_PASSWORD in examples or len(settings.DASHBOARD_PASSWORD) < 10)


def validate_security_keys() -> None:
    """Zero-Default Invariant: перевірка безпеки ключів доступу."""
    weak_keys = {"smartlamp-secret-key", "change-me-secret-key", ""}
    weak_passes = {"0511", "change-me-password", "smartlamp-secret-key", ""}
    is_default_key = settings.API_KEY in weak_keys
    is_default_pass = settings.DASHBOARD_PASSWORD in weak_passes

    if settings.APP_ENV == "production" and (is_default_key or is_default_pass):
        raise RuntimeError(
            "CRITICAL SECURITY: Запуск у PRODUCTION режимі з дефолтним MAGICBOX_KEY або паролем заборонено! "
            "Вкажіть власний надійний ключ пристрою та пароль у файлі .env або змінних середовища."
        )

    if is_default_key or is_default_pass:
        import sys
        sys.stderr.write(
            "\n⚠️  [УВАГА БЕЗПЕКИ] SmartLamp працює з тестовим MAGICBOX_KEY або дефолтним паролем! "
            "Перед розміщенням у віддаленій мережі обов'язково встановіть власні секрети у .env\n\n"
        )
