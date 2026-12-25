# Файл: oracle_server/app/services/google_calendar_service.py
import asyncio
import ipaddress
import socket
import time
import datetime
import urllib.parse
import secrets
import zlib
from typing import Dict, Any, Optional, List
from zoneinfo import ZoneInfo

from app.core.config import settings
from app.core.http_client import http_pool
from app.core.ical import parse_events
from app.core.lamp import current_lamp
from app.core.logger import logger
from app.core.security import generate_oauth_state
from app.services.database_service import db_service
from app.services.state_service import state_service


class _KyivDstFallbackTz(datetime.tzinfo):
    """Резервний DST-часовий пояс EET/EEST (Україна), якщо системний tzdata відсутній."""

    @staticmethod
    def _last_sunday(year: int, month: int) -> datetime.date:
        last_day = datetime.date(year, month + 1, 1) - datetime.timedelta(days=1)
        return last_day - datetime.timedelta(days=(last_day.weekday() + 1) % 7)

    def dst(self, dt: Optional[datetime.datetime]) -> datetime.timedelta:
        if dt is None:
            return datetime.timedelta(0)
        start = datetime.datetime.combine(self._last_sunday(dt.year, 3), datetime.time(3, 0))
        end = datetime.datetime.combine(self._last_sunday(dt.year, 10), datetime.time(4, 0))
        naive = dt.replace(tzinfo=None)
        return datetime.timedelta(hours=1) if start <= naive < end else datetime.timedelta(0)

    def utcoffset(self, dt: Optional[datetime.datetime]) -> datetime.timedelta:
        return datetime.timedelta(hours=2) + self.dst(dt)

    def tzname(self, dt: Optional[datetime.datetime]) -> str:
        return "EEST" if self.dst(dt) else "EET"


def _get_kyiv_tz() -> datetime.tzinfo:
    for key in ("Europe/Kyiv", "Europe/Kiev"):
        try:
            return ZoneInfo(key)
        except Exception:
            continue
    return _KyivDstFallbackTz()


KYIV_TZ: datetime.tzinfo = _get_kyiv_tz()


class _LampCalendar:
    """Доступ і останні події календаря однієї лампи."""

    __slots__ = ("access_token", "token_expires_at", "cached_event", "last_poll_time", "external", "external_ts", "external_key")

    def __init__(self) -> None:
        self.access_token: Optional[str] = None
        self.token_expires_at: float = 0.0
        self.cached_event: Optional[Dict[str, Any]] = None
        self.last_poll_time: float = 0.0
        self.external: List[Dict[str, Any]] = []   # останній вдалий список із Google або iCal
        self.external_ts: float = 0.0
        self.external_key: str = ""


def _of_lamp(name: str) -> property:
    """Поле сервісу, що насправді живе в календарі поточної лампи."""
    return property(lambda self: getattr(self._mine, name), lambda self, value: setattr(self._mine, name, value))


class GoogleCalendarService:
    """
    Ключі додатка Google спільні для сервера, а підключений акаунт і події у кожної лампи свої.
    Уніфікований сервіс календаря (v5.5):
    - Підтримка Google Calendar iCal 1-клік синхронізації (без потреби в Google Cloud Console).
    - Підтримка Google Calendar OAuth2 (читання + запис подій).
    - Вбудована SQLite база подій для швидкого додавання через Telegram-бота.
    - Автоматичне злиття та дедуплікація подій: найближча подія миттєво з'являється на лампі (Smart Hub).
    """

    __slots__ = ("_lamps",)

    _access_token = _of_lamp("access_token")
    _token_expires_at = _of_lamp("token_expires_at")
    _cached_event = _of_lamp("cached_event")
    _last_poll_time = _of_lamp("last_poll_time")
    _external = _of_lamp("external")
    _external_ts = _of_lamp("external_ts")
    _external_key = _of_lamp("external_key")

    NEXT_EVENT_TTL_SEC = 60.0
    EXTERNAL_TTL_SEC = 300.0

    AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
    TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
    CALENDAR_API = "https://www.googleapis.com/calendar/v3/calendars/primary/events"
    SCOPES = "https://www.googleapis.com/auth/calendar.events"

    @property
    def client_id(self) -> str:
        return db_service.get_setting("google_client_id", settings.GOOGLE_CLIENT_ID or "").strip()

    @property
    def client_secret(self) -> str:
        return db_service.get_setting("google_client_secret", settings.GOOGLE_CLIENT_SECRET or "").strip()

    @property
    def ical_url(self) -> str:
        return db_service.get_setting("google_calendar_ical_url", "").strip()

    def save_credentials(self, client_id: str, client_secret: str) -> None:
        """Зберігає ключі Google OAuth у SQLite WAL для динамічного налаштування."""
        db_service.set_setting("google_client_id", client_id.strip())
        db_service.set_setting("google_client_secret", client_secret.strip())
        db_service.log_event("system", "google", "save_credentials", {"client_id": client_id[:6]})

    @staticmethod
    def validate_ical_url(url: str) -> str:
        """Захист від SSRF: дозволяє лише публічні HTTP(S) адреси зовнішніх iCal-серверів."""
        clean = (url or "").strip()
        if not clean:
            raise ValueError("URL iCal не може бути порожнім")
        if clean.lower().startswith("webcal://"):
            clean = "https://" + clean[len("webcal://"):]  # Apple та Outlook дають посилання webcal://
        parsed = urllib.parse.urlparse(clean)
        if parsed.scheme.lower() not in ("http", "https"):
            raise ValueError("Дозволені лише http:// або https:// посилання iCal")
        host = (parsed.hostname or "").strip().lower()
        if not host:
            raise ValueError("Некоректний домен iCal")
        if host in ("localhost", "localhost.localdomain") or host.endswith((".local", ".internal", ".localhost")):
            raise ValueError("Локальні адреси заборонені з міркувань безпеки (SSRF)")

        def _check_ip(ip_str: str) -> None:
            ip_obj = ipaddress.ip_address(ip_str)
            if (
                ip_obj.is_private
                or ip_obj.is_loopback
                or ip_obj.is_link_local
                or ip_obj.is_multicast
                or ip_obj.is_reserved
                or ip_obj.is_unspecified
            ):
                raise ValueError(f"Приватна або службова IP-адреса заборонена (SSRF): {ip_str}")

        try:
            _check_ip(host)
        except ValueError as err:
            if "SSRF" in str(err):
                raise
            # Це доменне ім'я — перевіряємо, чи не резолвиться у приватну/metadata IP
            try:
                infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
                for info in infos:
                    _check_ip(info[4][0])
            except socket.gaierror:
                pass
        return clean

    def save_ical_url(self, url: str) -> None:
        """Зберігає приватне iCal-посилання Google Календаря для 1-клік синхронізації без OAuth."""
        clean = self.validate_ical_url(url)
        db_service.set_setting("google_calendar_ical_url", clean)
        self.invalidate()
        db_service.log_event("system", "google", "save_ical_url", {"host": urllib.parse.urlparse(clean).hostname or ""})

    def __init__(self) -> None:
        self._lamps: Dict[str, _LampCalendar] = {}

    @property
    def _mine(self) -> _LampCalendar:
        return self._lamps.setdefault(current_lamp(), _LampCalendar())

    def forget_lamp(self, lamp_id: str) -> None:
        self._lamps.pop(lamp_id, None)

    def invalidate(self) -> None:
        """Скидає кеш подій: наступний запит піде по свіжі дані."""
        self._cached_event = None
        self._last_poll_time = 0.0
        self._external_ts = 0.0

    @property
    def cached_event(self) -> Optional[Dict[str, Any]]:
        return self._cached_event

    def _get_redirect_uri(self, base_url: str = "") -> str:
        if settings.GOOGLE_REDIRECT_URI:
            return settings.GOOGLE_REDIRECT_URI
        host = state_service.resolve_public_url(base_url)
        return f"{host}/api/v5/google/callback"

    def get_authorize_url(self, base_url: str = "") -> str:
        cid = self.client_id
        if not cid:
            return ""
        params = {
            "client_id": cid,
            "redirect_uri": self._get_redirect_uri(base_url),
            "response_type": "code",
            "scope": self.SCOPES,
            "state": generate_oauth_state("google", current_lamp()),
            "access_type": "offline",
            "prompt": "consent",
        }
        return f"{self.AUTH_ENDPOINT}?{urllib.parse.urlencode(params)}"

    def is_linked(self) -> bool:
        if self.ical_url:
            return True
        tokens = db_service.get_setting("google_calendar_tokens", {})
        return bool(tokens.get("refresh_token") and self.client_id and self.client_secret)

    def get_link_type(self) -> str:
        if self.ical_url:
            return "ical"
        if self.is_linked():
            return "oauth"
        return "none"

    async def handle_callback(self, code: str, base_url: str = "") -> bool:
        cid, csec = self.client_id, self.client_secret
        if not cid or not csec:
            logger.warning("Google Calendar client credentials not set")
            return False

        redirect_uri = self._get_redirect_uri(base_url)
        data = {
            "code": code,
            "client_id": cid,
            "client_secret": csec,
            "redirect_uri": redirect_uri,
            "grant_type": "authorization_code",
        }

        try:
            client = http_pool.get()
            res = await client.post(self.TOKEN_ENDPOINT, data=data, timeout=10.0)
            if res.status_code != 200:
                logger.error("Google token exchange error %d: %s", res.status_code, res.text)
                return False
            payload = res.json()
            self._access_token = payload.get("access_token")
            self._token_expires_at = time.time() + float(payload.get("expires_in", 3600)) - 60

            saved = db_service.get_setting("google_calendar_tokens", {})
            saved["refresh_token"] = payload.get("refresh_token", saved.get("refresh_token", ""))
            db_service.set_setting("google_calendar_tokens", saved)
            self.invalidate()
            logger.info("Google Calendar linked")
            return True
        except Exception as e:
            logger.error("Google callback exception: %s", e)
            return False

    async def link_problem(self) -> str:
        """Чому щойно підключений календар не віддає подій. Порожньо: усе гаразд або Google просто не відповів."""
        try:
            res = await http_pool.get().get(
                self.CALENDAR_API, params={"maxResults": "1"},
                headers={"Authorization": f"Bearer {self._access_token}"}, timeout=8.0,
            )
            if res.status_code != 403:
                return ""
            reasons = {e.get("reason", "") for e in (res.json().get("error") or {}).get("errors", [])}
        except Exception as e:
            logger.warning("Google Calendar check failed: %s", type(e).__name__)
            return ""
        logger.warning("Google Calendar linked but refused: %s", ", ".join(sorted(reasons)) or "403")
        if "insufficientPermissions" in reasons:
            self.disconnect()
            return "Доступ до подій календаря не дозволено. Підключи ще раз і залиш позначку біля календаря."
        if "accessNotConfigured" in reasons:
            return "У Google Cloud для цього додатка вимкнено Google Calendar API. Увімкни його там, і події з'являться самі."
        return ""

    def disconnect(self) -> None:
        db_service.set_setting("google_calendar_tokens", {})
        db_service.set_setting("google_calendar_ical_url", "")
        db_service.purge_google_calendar_events()
        self._access_token = None
        self._external = []
        self.invalidate()
        db_service.log_event("system", "calendar", "disconnect", {"status": "unlinked_and_purged"})
        logger.info("Google Calendar disconnected and events purged")

    async def _refresh_access_token(self) -> bool:
        tokens = db_service.get_setting("google_calendar_tokens", {})
        refresh_token = tokens.get("refresh_token")
        cid, csec = self.client_id, self.client_secret
        if not refresh_token or not cid or not csec:
            return False

        data = {
            "client_id": cid,
            "client_secret": csec,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }

        try:
            client = http_pool.get()
            res = await client.post(self.TOKEN_ENDPOINT, data=data, timeout=8.0)
            if res.status_code == 200:
                payload = res.json()
                self._access_token = payload.get("access_token")
                self._token_expires_at = time.time() + float(payload.get("expires_in", 3600)) - 60
                return True
            logger.warning("Google token refresh failed (%d): %s", res.status_code, res.text)
            return False
        except Exception as e:
            logger.warning("Google token refresh exception: %s", e)
            return False

    @staticmethod
    def _make_event(ev_id: str, summary: str, start: datetime.datetime, all_day: bool, source: str) -> Dict[str, Any]:
        local = start.astimezone(KYIV_TZ)
        return {
            "id": ev_id,
            "summary": (summary or "Подія без назви")[:90],
            "time": "весь день" if all_day else local.strftime("%H:%M"),
            "date": local.strftime("%d.%m"),
            "start_ts": local.timestamp(),
            "all_day": all_day,
            "source": source,
        }

    @staticmethod
    def _with_timing(ev: Dict[str, Any]) -> Dict[str, Any]:
        """Додає поля, що залежать від поточного часу: скільки лишилось, чи скоро, чи сьогодні."""
        now = time.time()
        diff_sec = float(ev.get("start_ts", now)) - now
        start = datetime.datetime.fromtimestamp(float(ev.get("start_ts", now)), KYIV_TZ)
        return {
            **ev,
            "is_today": start.date() == datetime.datetime.now(KYIV_TZ).date(),
            "is_soon": not ev.get("all_day") and 0 <= diff_sec <= 900,
            "min_until": max(0, int(diff_sec // 60)),
        }

    async def _fetch_ical_events(self) -> Optional[List[Dict[str, Any]]]:
        """Події з iCal-посилання або None, якщо календар зараз недоступний."""
        url = self.ical_url
        if not url:
            return []
        try:
            for _ in range(4):
                url = await asyncio.to_thread(self.validate_ical_url, url)
                res = await http_pool.get().get(url, timeout=10.0, follow_redirects=False)
                if res.status_code not in (301, 302, 303, 307, 308):
                    break
                loc = res.headers.get("location", "")
                if not loc:
                    return None
                url = urllib.parse.urljoin(url, loc)
            if res.status_code != 200:
                logger.warning("iCal calendar returned HTTP %s", res.status_code)
                return None
            now = datetime.datetime.now(KYIV_TZ)
            parsed = await asyncio.to_thread(parse_events, res.text, now, KYIV_TZ)
        except Exception as e:
            logger.warning("Failed to fetch iCal: %s", type(e).__name__)
            return None
        return [
            self._make_event(
                f"ical_{int(ev['start'].timestamp())}_{zlib.crc32((ev['uid'] + ev['summary']).encode('utf-8')) & 0xFFFFFFFF:08x}",
                ev["summary"], ev["start"], ev["all_day"], "google",
            )
            for ev in parsed
        ]

    async def _fetch_google_events(self) -> Optional[List[Dict[str, Any]]]:
        """Події через Google Calendar API або None, якщо Google зараз недоступний."""
        now = time.time()
        for attempt in range(2):
            if not self._access_token or time.time() >= self._token_expires_at:
                if not await self._refresh_access_token():
                    return None
            params = {
                "timeMin": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - 1800)),
                "maxResults": "40",
                "singleEvents": "true",
                "orderBy": "startTime",
            }
            try:
                res = await http_pool.get().get(
                    self.CALENDAR_API, params=params,
                    headers={"Authorization": f"Bearer {self._access_token}"}, timeout=8.0,
                )
            except Exception as e:
                logger.warning("Google Calendar fetch error: %s", e)
                return None
            if res.status_code == 401 and attempt == 0:
                self._access_token = None
                continue
            break
        if res.status_code != 200:
            logger.warning("Google Calendar returned HTTP %s", res.status_code)
            return None

        today = datetime.datetime.now(KYIV_TZ).date()
        events: List[Dict[str, Any]] = []
        for item in res.json().get("items", []):
            start = item.get("start") or {}
            all_day = "dateTime" not in start
            raw = start.get("dateTime") or start.get("date")
            if not raw or item.get("status") == "cancelled":
                continue
            try:
                at = datetime.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
            except ValueError:
                continue
            if at.tzinfo is None:
                at = at.replace(tzinfo=KYIV_TZ)
            # Google віддає й ті, що ще тривають: давно розпочаті «найближчими» не вважаємо
            if (all_day and at.date() < today) or (not all_day and at.timestamp() < now - 1800):
                continue
            events.append(self._make_event(item.get("id", ""), item.get("summary", ""), at, all_day, "google"))
        return events

    async def _external_events(self) -> List[Dict[str, Any]]:
        """Події з Google/iCal із кешем на 5 хв. Якщо джерело не відповіло, лишаються останні відомі."""
        if not self.is_linked():
            return []
        now = time.time()
        key = self.ical_url or "oauth"
        if key != self._external_key:
            self._external, self._external_ts, self._external_key = [], 0.0, key
        if now - self._external_ts >= self.EXTERNAL_TTL_SEC:
            self._external_ts = now
            fresh = await (self._fetch_ical_events() if self.ical_url else self._fetch_google_events())
            if fresh is None:
                self._external_ts = now - self.EXTERNAL_TTL_SEC + 60.0  # повторимо за хвилину
            else:
                self._external = fresh
        day_start = datetime.datetime.now(KYIV_TZ).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        return [ev for ev in self._external if ev["start_ts"] >= (day_start if ev["all_day"] else now - 1800)]

    async def get_next_event(self) -> Optional[Dict[str, Any]]:
        """
        Найближча подія з Google Calendar та власної бази (кеш 60 с, порожній результат теж кешується).
        Подія з часом важливіша за цілоденну: та показується, лише коли на сьогодні нічого іншого немає.
        """
        now = time.time()
        if now - self._last_poll_time >= self.NEXT_EVENT_TTL_SEC:
            self._last_poll_time = now
            events = await self._external_events()
            db_ev = db_service.get_next_calendar_event()
            if db_ev:
                events = events + [db_ev]
            events.sort(key=lambda x: x["start_ts"])
            timed = next((e for e in events if not e.get("all_day")), None)
            whole = next((e for e in events if e.get("all_day")), None)
            chosen = timed or whole
            if timed and whole and not self._with_timing(timed)["is_today"] and self._with_timing(whole)["is_today"]:
                chosen = whole
            self._cached_event = chosen
        return self._with_timing(self._cached_event) if self._cached_event else None

    async def create_event(
        self,
        summary: str,
        start_dt: datetime.datetime,
        end_dt: Optional[datetime.datetime] = None,
        description: str = "",
        source: str = "manual",
    ) -> Dict[str, Any]:
        """
        Створює подію:
        1. Зберігає у локальну SQLite базу (для миттєвої синхронізації з лампою).
        2. Якщо Google Calendar підключено — синхронізує її в офіційний Google Calendar.
        """
        if end_dt is None:
            end_dt = start_dt + datetime.timedelta(hours=1)

        start_ts = start_dt.timestamp()
        end_ts = end_dt.timestamp()
        time_str = start_dt.strftime("%H:%M")
        date_str = start_dt.strftime("%Y-%m-%d")
        event_id = f"ev_{int(start_ts)}_{secrets.token_hex(4)}"

        # 1. Запис у Google Calendar (якщо прив'язано)
        if self.get_link_type() == "oauth":
            now = time.time()
            if not self._access_token or now >= self._token_expires_at:
                await self._refresh_access_token()

            if self._access_token:
                body = {
                    "summary": summary,
                    "description": description or "Додано через SmartLamp Workspace",
                    "start": {"dateTime": start_dt.isoformat()},
                    "end": {"dateTime": end_dt.isoformat()},
                }
                headers = {"Authorization": f"Bearer {self._access_token}", "Content-Type": "application/json"}
                try:
                    client = http_pool.get()
                    res = await client.post(self.CALENDAR_API, json=body, headers=headers, timeout=8.0)
                    if res.status_code in (200, 201):
                        g_data = res.json()
                        event_id = g_data.get("id", event_id)
                        source = "google"
                        logger.info("Event successfully created in Google Calendar: %s", summary)
                except Exception as e:
                    logger.warning("Failed to push event to Google Calendar: %s", e)

        # 2. Збереження у локальну SQLite базу
        saved = db_service.save_calendar_event(
            event_id=event_id,
            summary=summary,
            start_ts=start_ts,
            end_ts=end_ts,
            time_str=time_str,
            date_str=date_str,
            source=source,
        )

        # Скидаємо кеш, щоб подія одразу з'явилась на лампі
        self.invalidate()
        return saved

    async def delete_event(self, event_id: str) -> bool:
        """Видаляє подію з бази та Google Calendar."""
        db_service.delete_calendar_event(event_id)
        if self.is_linked() and self._access_token and not event_id.startswith("ev_"):
            try:
                headers = {"Authorization": f"Bearer {self._access_token}"}
                url = f"{self.CALENDAR_API}/{urllib.parse.quote(event_id, safe='')}"
                await http_pool.get().delete(url, headers=headers, timeout=8.0)
            except Exception as e:
                logger.warning("Failed to delete event from Google Calendar: %s", e)

        self._external = [ev for ev in self._external if ev["id"] != event_id]
        self.invalidate()
        return True

    async def get_upcoming_events(self, max_results: int = 15) -> List[Dict[str, Any]]:
        """Повертає об'єднаний список майбутніх подій із сортуванням за часом."""
        # 1. Події з iCal або Google Calendar
        events: List[Dict[str, Any]] = list(await self._external_events())

        # 2. Події з локальної SQLite бази (додані з Telegram / окремого бота)
        db_events = db_service.list_upcoming_calendar_events(limit=max_results)
        for ev in db_events:
            events.append({
                "id": ev["id"],
                "summary": ev["summary"],
                "date": datetime.datetime.fromtimestamp(ev["start_ts"], KYIV_TZ).strftime("%d.%m"),
                "time": ev.get("time_str", "--:--"),
                "start_ts": ev["start_ts"],
                "all_day": False,
                "source": ev.get("source", "manual"),
            })

        # Дедуплікація за однаковою назвою та початковим часом (в межах 60 секунд)
        seen = set()
        deduped = []
        # Сортуємо хронологічно
        events.sort(key=lambda x: x.get("start_ts", 0))
        for ev in events:
            key = f"{ev['summary'].lower().strip()}_{int(ev.get('start_ts', 0) // 60)}"
            if key not in seen:
                seen.add(key)
                deduped.append(ev)

        return deduped[:max_results]


google_calendar_service = GoogleCalendarService()
