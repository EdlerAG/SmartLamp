import asyncio
import time
from typing import Dict, Any
from app.core.config import settings
from app.core.http_client import http_pool
from app.core.logger import logger
from app.services.state_service import state_service, MODES_UA
from app.services.audio_service import audio_service

WMO_CODES_UA = {
    0: "☀️ Ясне небо",
    1: "🌤 Переважно ясно",
    2: "⛅ Мінлива хмарність",
    3: "☁️ Похмуро",
    45: "🌫 Туман",
    48: "🌫 Паморозь",
    51: "🌦 Легка мряка",
    53: "🌦 Помірна мряка",
    55: "🌦 Густа мряка",
    56: "🌧 Крижана мряка",
    57: "🌧 Крижана мряка",
    61: "🌧 Невеликий дощ",
    63: "🌧 Помірний дощ",
    65: "🌧 Сильна злива",
    66: "🌧 Крижаний дощ",
    67: "🌧 Крижаний дощ",
    71: "🌨 Невеликий сніг",
    73: "🌨 Снігопад",
    75: "🌨 Сильний сніг",
    77: "🌨 Снігова крупа",
    80: "🌦 Короткий дощ",
    81: "🌧 Зливовий дощ",
    82: "🌧 Сильна злива",
    85: "🌨 Короткий сніг",
    86: "🌨 Сильний сніг",
    95: "⛈ Гроза",
    96: "⛈ Гроза з градом",
    99: "⛈ Гроза з градом",
}
SNOW_CODES = frozenset({71, 73, 75, 77, 85, 86})
RAIN_CODES = frozenset({51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82, 95, 96, 99})


class WeatherAiService:
    """
    Об'єднаний метео-аналізатор (Open-Meteo + BMP280) та Кастомний ШІ-Дух шкатулки.
    Підтримує гарячу зміну особистості (System Prompt) без перезапуску сервера.
    """

    __slots__ = ("_weather_cache", "_last_weather_fetch", "_next_try", "_fetch_task")

    REFRESH_SEC = 1800.0
    RETRY_SEC = 60.0
    STALE_SEC = 6 * 3600.0

    def __init__(self) -> None:
        self._weather_cache: Dict[str, Any] = {}
        self._last_weather_fetch: float = 0.0
        self._next_try: float = 0.0
        self._fetch_task: Any = None

    async def _fetch_weather(self) -> None:
        url = (
            f"https://api.open-meteo.com/v1/forecast"
            f"?latitude={settings.WEATHER_LAT}&longitude={settings.WEATHER_LON}"
            f"&current=temperature_2m,relative_humidity_2m,weather_code,wind_speed_10m"
            f"&hourly=temperature_2m,precipitation_probability&forecast_days=2&timezone=Europe%2FKyiv"
        )
        try:
            resp = await http_pool.get().get(url, timeout=5.0)
            if resp.status_code != 200:
                logger.warning("Open-Meteo returned HTTP %s", resp.status_code)
                return
            raw = resp.json()
            cur = raw.get("current") or {}
            if cur.get("temperature_2m") is None:
                return
            all_probs = (raw.get("hourly") or {}).get("precipitation_probability") or [0]
            from datetime import datetime
            from app.services.google_calendar_service import KYIV_TZ
            cur_hour = datetime.now(KYIV_TZ).hour
            probs = [p for p in (all_probs[cur_hour : cur_hour + 6] or all_probs[:6]) if p is not None]
            w_code = int(cur.get("weather_code") or 0)
            self._weather_cache = {
                "outdoor_temp": float(cur["temperature_2m"]),
                "outdoor_hum": cur.get("relative_humidity_2m", 60),
                "wind_kmh": cur.get("wind_speed_10m", 0.0),
                "weather_code": w_code,
                "weather_desc": WMO_CODES_UA.get(w_code, "⛅ Мінлива хмарність"),
                "rain_prob_6h": max(probs) if probs else 0,
            }
            self._last_weather_fetch = time.time()
        except Exception as err:
            logger.warning("Weather fetch error: %s", type(err).__name__)

    def _needs_fetch(self) -> bool:
        now = time.time()
        return now >= self._next_try and (
            not self._weather_cache or now - self._last_weather_fetch > self.REFRESH_SEC
        )

    def _fresh_cache(self) -> Dict[str, Any]:
        """Остання відома погода. Дані, старші за 6 годин, краще не показувати взагалі."""
        if time.time() - self._last_weather_fetch > self.STALE_SEC:
            return {}
        return self._weather_cache

    def get_outdoor_nowait(self) -> Dict[str, Any]:
        """Погода для лампи без очікування: віддає кеш, а застарілий оновлює у фоні."""
        if self._needs_fetch() and (self._fetch_task is None or self._fetch_task.done()):
            self._next_try = time.time() + self.RETRY_SEC
            self._fetch_task = asyncio.create_task(self._fetch_weather())
        return self._fresh_cache()

    async def get_combined_weather(self) -> Dict[str, Any]:
        """Погода надворі разом із датчиками в кімнаті. Якщо погоди немає, outdoor_available = False."""
        if self._needs_fetch():
            self._next_try = time.time() + self.RETRY_SEC
            await self._fetch_weather()
        cache = self._fresh_cache()

        d = state_service.latest_telemetry
        indoor_t = float(d.get("t", 22.0))
        indoor_h = float(d.get("h", 50.0))
        pressure = float(d.get("p", 750.0))
        p_diff = float(d.get("p_diff", 0.0))

        if p_diff <= -1.5 or (pressure < 743 and cache.get("rain_prob_6h", 0) > 40):
            baro_verdict = "🌧 Барометр падає — насувається циклон / опади"
        elif p_diff >= 1.5 or pressure > 758:
            baro_verdict = "☀️ Тиск зростає — антициклон, буде ясно"
        else:
            baro_verdict = "🧭 Барометричний тиск стабільний"

        return {
            "outdoor_available": bool(cache),
            "outdoor_temp": None,
            "outdoor_hum": None,
            "wind_kmh": 0.0,
            "weather_code": 0,
            "weather_desc": "Погода тимчасово недоступна",
            "rain_prob_6h": 0,
            **cache,
            "indoor_temp": indoor_t,
            "indoor_hum": indoor_h,
            "pressure_mm": pressure,
            "pressure_diff": p_diff,
            "baro_verdict": baro_verdict,
        }

    async def _generate_custom_ai_response(self, w: Dict[str, Any], custom_note: str) -> str:
        if not settings.GEMINI_API_KEY:
            return ""

        outside = (
            f"{w['weather_desc']}, {w['outdoor_temp']:+.1f}°C, вітер {w['wind_kmh']} км/год, ризик опадів {w['rain_prob_6h']}%"
            if w["outdoor_available"] else "даних зараз немає, не згадуй погоду надворі"
        )
        prompt = (
            f"[Системна роль / Персона: {state_service.ai_persona_name}]\n"
            f"{state_service.ai_system_prompt}\n\n"
            f"[Контекст датчиків MagicBox]:\n"
            f"• У кімнаті: {w['indoor_temp']:.1f}°C, вологість {w['indoor_hum']:.0f}%, "
            f"барометр {w['pressure_mm']:.0f} мм ({w['pressure_diff']:+.1f} мм, {w['baro_verdict']}).\n"
            f"• На вулиці: {outside}.\n"
            f"{('• Побажання / Контекст від користувача: ' + custom_note) if custom_note else ''}\n\n"
            "Напиши коротке (2-3 речення) живе повідомлення українською мовою у своєму стилі."
        )

        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": state_service.ai_temperature,
                "maxOutputTokens": 220,
            },
        }
        headers = {"x-goog-api-key": settings.GEMINI_API_KEY, "Content-Type": "application/json"}

        model_candidates = list(dict.fromkeys([settings.GEMINI_MODEL, "gemini-2.5-flash", "gemini-2.0-flash"]))
        for model_name in model_candidates:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
            try:
                resp = await http_pool.get().post(url, json=payload, headers=headers, timeout=7.5)
                if resp.status_code == 200:
                    data = resp.json()
                    text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
                    if text:
                        return text
            except Exception:
                continue
        return ""

    async def generate_smart_briefing(self, custom_note: str = "", speak: bool = False) -> Dict[str, Any]:
        w = await self.get_combined_weather()
        in_t = w["indoor_temp"]
        out_t = w["outdoor_temp"]
        rain_p = w["rain_prob_6h"]
        p_mm = w["pressure_mm"]

        code = w["weather_code"]
        wet = code in RAIN_CODES or code in SNOW_CODES
        if rain_p >= 50 or wet or p_mm < 743:
            rec_mode = 3  # 🔥 Камін з іскрами
        elif in_t < 19.5 or (out_t is not None and out_t < 5.0):
            rec_mode = 2  # 🍯 Бурштинова свічка
        elif in_t > 25.0 or (out_t is not None and out_t > 26.0):
            rec_mode = 7  # 🌊 Океанський бриз
        else:
            rec_mode = 5  # 🌸 Сакура Неон

        ai_text = await self._generate_custom_ai_response(w, custom_note)
        if not ai_text:
            if out_t is None:
                outdoors = ""
            else:
                rain_tip = "" if code in SNOW_CODES else (" Візьми парасольку ☔" if rain_p >= 45 or code in RAIN_CODES else " Опадів не очікується")
                outdoors = f"{w['weather_desc']}, на вулиці {out_t:+.1f}°C (вітер {w['wind_kmh']:.0f} км/год).{rain_tip}\n"
            ai_text = (
                f"{outdoors}"
                f"У кімнаті {in_t:.1f}°C та {w['indoor_hum']:.0f}% вологості. "
                f"{w['baro_verdict']}.\n"
                f"💡 Рекомендована атмосфера: {MODES_UA[rec_mode]}!"
            )

        screen_msg = custom_note[:80] if custom_note else (
            f"Удома {in_t:.0f}°C" if out_t is None else f"Надворі {out_t:+.0f}°C, опади {rain_p}%. Удома {in_t:.0f}°C"
        )

        cmd_payload: Dict[str, Any] = {
            "set_mode": rec_mode,
            "sender": state_service.ai_persona_name[:28],
            "msg": screen_msg,
        }

        if speak:
            tts_res = await audio_service.speak_text(ai_text, enqueue=False)
            if tts_res.get("ok"):
                cmd_payload["play_url"] = tts_res["audio_url"]

        state_service.enqueue_raw(cmd_payload)

        return {
            "ok": True,
            "persona": state_service.ai_persona_name,
            "recommended_mode": rec_mode,
            "mode_name": MODES_UA[rec_mode],
            "screen_text": screen_msg,
            "ai_forecast": ai_text,
            "weather": w,
        }


weather_ai_service = WeatherAiService()
