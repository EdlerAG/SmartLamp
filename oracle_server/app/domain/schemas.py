import time
from pydantic import BaseModel, Field
from typing import Literal, Optional, List, Dict, Any


class BoxTelemetryPayload(BaseModel):
    """Вхідний пакет телеметрії від ESP32-S3."""
    fw: str = "unknown"
    t: float
    h: float
    p: float
    p_diff: float = 0.0
    l: int = 0
    m: int = 0
    m_name: str = ""
    b_pct: int = 0
    b_lvl: int = 0
    vol: int = 12
    muted: bool = False
    t_beep: bool = True
    n_dim: bool = False             # нічний режим: уночі екран тьмяніє
    t_prof: Optional[int] = 0
    dnd: bool = False
    tmr: bool = False    # таймер запущено
    tmr_s: int = 0       # скільки секунд лишилось
    tmr_p: bool = False  # на паузі
    tmr_m: int = 0       # обрана тривалість, хв
    sleep_m: int = 0
    media_m: int = 0
    scr: int = 0
    rssi: int = -60
    time: str = "--:--"
    unread: bool = False
    heap: int = 0
    heap_blk: Optional[int] = None   # найбільший суцільний шматок внутрішньої пам'яті
    art_w: Optional[int] = None      # 1: лампа чекає на обкладинку пісні
    psram_free: int = 0
    ack: bool = False
    sp_act: int = 0 # 1: next, 2: prev, 3: play_pause від кнопок лампи
    rst: Optional[str] = "UNKNOWN" # Причина останнього перезапуску ESP32
    alarm_off: bool = False # Будильник вимкнено фізичною кнопкою на шкатулці
    ota: int = 0 # 1: оновлення в процесі
    ota_pct: Optional[int] = 0 # Прогрес OTA 0..100%
    ws_rec: int = 0 # Лічильник реконектів WebSocket
    claim: Optional[str] = None # Секрет першого підключення (base32) від плати
    scr_ang: Optional[int] = 0 # Поточний кут орієнтації екрана (0..359°)
    cpu_mhz: Optional[int] = 240
    chip_t: Optional[float] = 0.0
    heat: Optional[float] = None  # на скільки градусів корпус гріє датчик; поправку лампа робить сама
    stk_net: Optional[int] = 0
    stk_cld: Optional[int] = 0
    stk_led: Optional[int] = 0
    stk_push: Optional[int] = None
    sav_f: Optional[int] = 0
    anm_f: Optional[int] = 0
    sp_playing: Optional[bool] = False
    led_bot: Optional[int] = 36
    led_bak: Optional[int] = 24
    led_cnt: Optional[int] = 60
    led_off: Optional[int] = 0
    led_rev: Optional[bool] = False
    led_ma: Optional[int] = 2000
    spd: Optional[int] = None         # Швидкість ефектів 1..100
    rgbw: Optional[List[int]] = None  # Свій колір [R, G, B, W]
    t_off: Optional[float] = 0.0
    h_off: Optional[float] = 0.0
    p_off: Optional[float] = 0.0
    up: Optional[int] = 0       # Аптайм ESP32 у секундах
    ota_sha: Optional[str] = "" # SHA256 останньої встановленої OTA-прошивки
    ota_err: Optional[str] = ""  # чому лампа відхилила останнє оновлення
    sig: Optional[int] = None    # 1: приймає лише підписану прошивку
    fps: Optional[int] = None    # кадрів за секунду на екрані
    f_ms: Optional[float] = None  # малювання кадру, мс
    p_ms: Optional[float] = None  # передача кадру на дисплей, мс
    f_gap: Optional[int] = None   # найдовша пауза між кадрами від попереднього звіту, мс
    f_stl: Optional[int] = None   # скільки кадрів пропущено, бо передача застрягла
    mus_fps: Optional[int] = None  # частота, вибрана для екрана музики
    g_ms: Optional[float] = None  # розпаковка кадру гіфки, мс
    g_late: Optional[int] = None  # скільки разів вона не встигла
    boots: Optional[str] = Field(None, max_length=32)  # останні запуски лампи, див. include/core/BootJournal.h


class CommandPayload(BaseModel):
    """Команда для постановки в чергу шкатулки з підтримкою TTL."""
    created_at: float = Field(default_factory=time.time)
    ttl_sec: float = Field(default=86400.0, description="Час життя команди в секундах")
    set_mode: Optional[int] = Field(None, ge=0, le=12)
    speed: Optional[int] = Field(None, ge=1, le=100, description="Animation speed 1..100")
    custom_r: Optional[int] = Field(None, ge=0, le=255)
    custom_g: Optional[int] = Field(None, ge=0, le=255)
    custom_b: Optional[int] = Field(None, ge=0, le=255)
    custom_w: Optional[int] = Field(None, ge=0, le=255)
    set_brt: Optional[str] = Field(None, description="'auto' або '0'..'3'")
    brt_pct: Optional[int] = Field(None, ge=0, le=100, description="Точна яскравість у відсотках 0..100")
    brt_preset: Optional[int] = Field(None, ge=0, le=3, description="Індекс пресету яскравості 0..3")
    screen_angle: Optional[int] = Field(None, ge=0, le=359, description="Кут повороту екрана 0..359°")
    music_fps: Optional[Literal[30, 45, 60]] = Field(None, description="Кадрів за секунду, поки крутиться платівка")
    set_screen: Optional[int] = Field(None, ge=0, le=3, description="Номер активного екрана 0..3")
    sleep: Optional[int] = Field(None, ge=0, le=180)
    volume: Optional[int] = Field(None, ge=0, le=21)
    muted: Optional[bool] = None
    touch_beep: Optional[bool] = None
    night_dim: Optional[bool] = None
    touch_profile: Optional[int] = Field(None, ge=0, le=2)
    stop_media: Optional[bool] = None
    clear_saver: Optional[bool] = None
    media_timer: Optional[int] = None
    cl_bg: Optional[int] = Field(None, ge=0, le=5)
    sp_view: Optional[int] = Field(None, ge=0, le=1, description="Екран Spotify: 0 платівка, 1 обкладинка")
    sender: Optional[str] = Field(None, max_length=32)
    msg: Optional[str] = Field(None, max_length=300)
    ota_url: Optional[str] = None
    ota_sha256: Optional[str] = None
    set_oracle_url: Optional[str] = None
    set_oracle_key: Optional[str] = None
    play_url: Optional[str] = None
    media_name: Optional[str] = None
    media_url: Optional[str] = None
    media_crc: Optional[str] = None
    media_frames: Optional[int] = None
    media_fps: Optional[int] = None
    ambi_rgb: Optional[List[int]] = None
    ambi2_rgb: Optional[List[int]] = None
    ambi3_rgb: Optional[List[int]] = None
    led_cal_px: Optional[int] = Field(None, ge=0, le=119, description="Індекс пікселя для калібрування 0..119")
    led_count: Optional[int] = Field(None, ge=1, le=120, description="Кількість активних LED 1..120")
    led_offset: Optional[int] = Field(None, ge=0, le=119, description="Зміщення стартового LED 0..119")
    led_reverse: Optional[bool] = Field(None, description="Реверс напрямку обходу")
    led_max_ma: Optional[int] = Field(None, ge=500, le=3000, description="Ліміт струму живлення в мА")
    set_led_topology: Optional[bool] = None
    bottom_count: Optional[int] = Field(None, ge=1, le=120)
    back_count: Optional[int] = Field(None, ge=0, le=120)
    front_offset: Optional[int] = Field(None, ge=0, le=119)
    reversed: Optional[bool] = None
    max_ma: Optional[int] = Field(None, ge=500, le=3000)
    t_off: Optional[float] = Field(None, ge=-10.0, le=10.0)
    h_off: Optional[float] = Field(None, ge=-30.0, le=30.0)
    p_off: Optional[float] = Field(None, ge=-50.0, le=50.0)
    set_saver: Optional[bool] = None
    sp_action: Optional[str] = None
    spotify: Optional[Dict[str, Any]] = None
    sys_cmd: Optional[str] = Field(None, description="'reboot', 'rollback', 'clear_cache', 'start_ap', 'factory_reset', 'eco_sleep'")
    birthday_celebrate: Optional[bool] = None
    name: Optional[str] = Field(None, max_length=18, description="Кого вітаємо, кличний відмінок")
    timer_min: Optional[int] = Field(None, ge=0, le=180, description="Таймер, хв; 0 зупиняє")
    silent: Optional[bool] = None
    dnd: Optional[bool] = None


class CreateCalendarEventRequest(BaseModel):
    summary: str = Field(..., min_length=1, max_length=120)
    time_str: str = Field(..., description="Час початку '14:30' або ISO рядок")
    date_str: Optional[str] = Field(None, description="Дата 'YYYY-MM-DD' (якщо не вказано — сьогодні)")
    duration_min: Optional[int] = Field(60, ge=5, le=1440)
    description: Optional[str] = Field("", max_length=500)
    source: Optional[str] = Field("manual", description="'manual', 'bot', 'external'")


class SpotifyActionRequest(BaseModel):
    """Запит керування відтворенням Spotify."""
    action: str = Field(..., description="'next', 'previous', 'play', 'pause'")


class VolumeControlRequest(BaseModel):
    """Керування гучністю та звуковими режимами."""
    volume: Optional[int] = Field(None, ge=0, le=21)
    muted: Optional[bool] = None
    touch_beep: Optional[bool] = None


class VoiceConfigRequest(BaseModel):
    """Налаштування синтезатора мовлення та власного голосу."""
    provider: Optional[str] = Field("edge", description="'edge', 'elevenlabs', 'fish_audio'")
    voice_name: Optional[str] = Field(None, description="'uk-UA-OstapNeural', 'uk-UA-PolinaNeural' або назва клону")
    voice_id: Optional[str] = None
    api_key: Optional[str] = None


class AiPersonaConfigRequest(BaseModel):
    """Налаштування кастомного ШІ-духа шкатулки."""
    persona_name: str = Field("Затишний Дух MagicBox", max_length=40)
    system_prompt: str = Field(..., max_length=1200)
    temperature: float = Field(0.7, ge=0.0, le=1.5)


class AiAskRequest(BaseModel):
    custom_note: Optional[str] = ""
    speak: bool = False


class LedLayoutRequest(BaseModel):
    led_count: int = Field(60, ge=1, le=60)
    led_offset: int = Field(0, ge=0, le=59)
    led_reverse: bool = False
    led_max_ma: int = Field(2000, ge=500, le=2500)
    zone_top_s: int = Field(0, ge=0, le=59)
    zone_top_l: int = Field(15, ge=1, le=60)
    zone_rgt_s: int = Field(15, ge=0, le=59)
    zone_rgt_l: int = Field(15, ge=1, le=60)
    zone_bot_s: int = Field(30, ge=0, le=59)
    zone_bot_l: int = Field(15, ge=1, le=60)
    zone_lft_s: int = Field(45, ge=0, le=59)
    zone_lft_l: int = Field(15, ge=1, le=60)


class TimerRequest(BaseModel):
    minutes: int = Field(ge=0, le=180)


class BirthdayRequest(BaseModel):
    name: str = Field("", max_length=18)


class LampPersonRequest(BaseModel):
    person: str = Field("", max_length=20)


class LampNameRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)


class LoginRequest(BaseModel):
    password: str
