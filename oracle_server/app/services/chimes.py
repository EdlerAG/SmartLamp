# Файл: oracle_server/app/services/chimes.py
"""
Вбудовані звуки будильника та сповіщення. Синтезуються один раз і лягають у storage/sounds.
Власний файл alarm.mp3 або notification.mp3, завантажений у Студії, має перевагу.
"""
import os
import wave
from typing import List, Tuple

from app.core.config import settings
from app.core.logger import logger
from app.core.security import sign_box_url
from app.services.database_service import db_service
from app.services.state_service import state_service

_RATE = 22050
# (нота в Гц, початок у секундах)
_ALARM_PHRASE: List[Tuple[float, float]] = [
    (523.25, 0.0), (659.26, 0.45), (783.99, 0.9), (987.77, 1.35), (783.99, 2.1), (659.26, 2.55),
]
_NOTICE: List[Tuple[float, float]] = [(783.99, 0.0), (1046.5, 0.22)]


def _bell(freq: float, seconds: float):
    """М'який дзвоник: основний тон і два згасаючі обертони."""
    import numpy as np
    t = np.arange(int(_RATE * seconds)) / _RATE
    tone = (
        np.sin(2 * np.pi * freq * t) * np.exp(-t * 2.2)
        + 0.35 * np.sin(2 * np.pi * freq * 2.0 * t) * np.exp(-t * 4.0)
        + 0.12 * np.sin(2 * np.pi * freq * 3.01 * t) * np.exp(-t * 7.0)
    )
    attack = np.minimum(1.0, t / 0.012)
    return tone * attack


def _render(kind: str):
    import numpy as np
    if kind == "alarm":
        phrase_len, repeats, ring = 4.0, 8, 2.6
        out = np.zeros(int(_RATE * (phrase_len * repeats + ring)))
        for rep in range(repeats):
            loud = 0.18 + 0.82 * min(1.0, rep / 5.0)  # перші фрази тихі, далі гучніше
            for freq, at in _ALARM_PHRASE:
                note = _bell(freq, ring) * loud
                pos = int(_RATE * (rep * phrase_len + at))
                out[pos:pos + len(note)] += note
    else:
        out = np.zeros(int(_RATE * 1.6))
        for freq, at in _NOTICE:
            note = _bell(freq, 1.3)
            pos = int(_RATE * at)
            out[pos:pos + len(note)] += note
    out *= 0.82 / max(1e-6, float(np.abs(out).max()))
    return (out * 32767).astype("<i2").tobytes()


def chime_url(kind: str) -> str:
    """Підписане посилання на звук «alarm» або «notification» (порожньо, якщо адреса сервера невідома)."""
    host = state_service.resolve_public_url().rstrip("/")
    if not host:
        return ""
    fname = f"{db_service.free_media_name(kind)}.mp3"           # свій звук кожної лампи лежить під її назвою
    if not os.path.isfile(os.path.join(settings.SOUNDS_DIR, fname)) or fname != f"{kind}.mp3" and not db_service.get_media_by_name(fname[:-4]):
        fname = f"{kind}.wav"
        path = os.path.join(settings.SOUNDS_DIR, fname)
        if not os.path.isfile(path):
            try:
                os.makedirs(settings.SOUNDS_DIR, exist_ok=True)
                with wave.open(path + ".tmp", "wb") as w:
                    w.setnchannels(1)
                    w.setsampwidth(2)
                    w.setframerate(_RATE)
                    w.writeframes(_render(kind))
                os.replace(path + ".tmp", path)
            except Exception as err:
                logger.error("Chime synthesis failed: %s", err)
                return ""
    return sign_box_url(f"{host}/api/v1/media/sound/{fname}", ttl_sec=3600)
