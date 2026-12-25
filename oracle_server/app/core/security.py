# Файл: oracle_server/app/core/security.py
import base64
import hashlib
import hmac
import secrets
import time
import urllib.parse
from typing import Any, Dict, List, Optional, Tuple

import orjson
from fastapi import Cookie, Header, HTTPException, Request, status
from starlette.requests import HTTPConnection

from app.core.config import settings
from app.core.lamp import MAIN_LAMP, show_only, use_lamp
from app.core.logger import logger
from app.services.database_service import db_service
from app.services.lamp_service import lamp_service

# Rate limiter для невдалих спроб логіну (IP -> список timestamps)
_login_failures: Dict[str, List[float]] = {}

NO_LAMP_YET = "Твою лампу ще не вибрано. Наведи камеру на код на її екрані або попроси адміністратора"

try:
    from cryptography.fernet import Fernet, InvalidToken
except ImportError:  # pragma: no cover
    Fernet = None  # type: ignore[assignment]
    InvalidToken = Exception  # type: ignore[assignment,misc]

_ENC_PREFIX = "enc:v1:"


def same_secret(given: str, expected: str) -> bool:
    """Порівнює за сталий час. Кодує в байти, бо compare_digest падає на кирилиці, а пароль може бути й українською."""
    return secrets.compare_digest(given.encode("utf-8", "surrogatepass"), expected.encode("utf-8", "surrogatepass"))


def _make_fernet(secret_seed: str) -> Optional["Fernet"]:
    if Fernet is None or not secret_seed:
        return None
    digest = hashlib.sha256(f"mb-kv-enc:{secret_seed}".encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def _get_fernet() -> Optional["Fernet"]:
    seed = settings.DB_ENCRYPTION_KEY or settings.API_KEY
    return _make_fernet(seed)


def encrypt_secret(plaintext: str) -> str:
    """Шифрує чутливе значення для зберігання в SQLite (Fernet AES-128-CBC + HMAC-SHA256)."""
    if not plaintext or plaintext.startswith(_ENC_PREFIX):
        return plaintext
    fernet = _get_fernet()
    if fernet is None:
        return plaintext
    token = fernet.encrypt(plaintext.encode("utf-8")).decode("ascii")
    return f"{_ENC_PREFIX}{token}"


def decrypt_secret(stored: str) -> str:
    """Прозоро розшифровує значення з префіксом enc:v1: або повертає legacy plaintext."""
    if not isinstance(stored, str) or not stored.startswith(_ENC_PREFIX):
        return stored
    fernet = _get_fernet()
    if fernet is None:
        return ""
    raw = stored[len(_ENC_PREFIX):].encode("ascii")
    try:
        return fernet.decrypt(raw).decode("utf-8")
    except (InvalidToken, ValueError, TypeError) as err:
        # Якщо DB_ENCRYPTION_KEY додали пізніше — fallback на legacy API_KEY
        if settings.DB_ENCRYPTION_KEY and settings.DB_ENCRYPTION_KEY != settings.API_KEY:
            legacy = _make_fernet(settings.API_KEY)
            if legacy is not None:
                try:
                    return legacy.decrypt(raw).decode("utf-8")
                except (InvalidToken, ValueError, TypeError):
                    pass
        logger.warning("Failed to decrypt stored KV secret (key changed?): %s", err)
        return ""


def _hmac_hex(purpose: str, payload: str, length: int = 32) -> str:
    key = f"{purpose}:{settings.API_KEY}".encode("utf-8")
    return hmac.new(key, payload.encode("utf-8"), hashlib.sha256).hexdigest()[:length]


def sign_box_url(url: str, ttl_sec: int = 86400) -> str:
    """
    Додає компактний HMAC-SHA256 підпис (exp + sig) до URL завантаження для ESP32.
    Працює без кастомних HTTP-заголовків (сумісно з ESP32-audioI2S та поточною прошивкою).
    """
    if not url:
        return url
    parsed = urllib.parse.urlsplit(url)
    exp = int(time.time()) + max(30, int(ttl_sec))
    sig = _hmac_hex("box-url", f"{parsed.path}:{exp}", length=16)
    query_pairs = [
        (k, v)
        for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        if k not in ("exp", "sig")
    ]
    query_pairs.append(("exp", str(exp)))
    query_pairs.append(("sig", sig))
    new_query = urllib.parse.urlencode(query_pairs)
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, parsed.path, new_query, parsed.fragment))


def lamp_link(url: str) -> str:
    """
    Скорочує підписане посилання на власний сервер до шляху: лампа сама додає адресу, якою ходить до сервера.
    Публічна адреса для людей (тунель) може бути іншою і для лампи недосяжною. Чужі посилання та OTA_BASE_URL не чіпає.
    """
    parsed = urllib.parse.urlsplit(url or "")
    if settings.OTA_BASE_URL or not parsed.netloc or not parsed.path.startswith("/api/"):
        return url
    if "sig" not in urllib.parse.parse_qs(parsed.query):
        return url
    return urllib.parse.urlunsplit(("", "", parsed.path, parsed.query, ""))


def verify_signed_box_request(request: Request) -> bool:
    """Перевіряє HMAC-підпис URL-параметрів exp та sig відносно шляху запиту."""
    exp_raw = request.query_params.get("exp", "")
    sig = request.query_params.get("sig", "")
    if not exp_raw or not sig:
        return False
    try:
        exp = int(exp_raw)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    expected = _hmac_hex("box-url", f"{request.url.path}:{exp}", length=16)
    return same_secret(sig, expected)


def generate_oauth_state(provider: str, lamp: str = "") -> str:
    """Генерує криптографічний OAuth2 state (nonce.ts.sig або nonce.ts.sig.лампа) для захисту від CSRF."""
    nonce = secrets.token_urlsafe(12)
    ts = str(int(time.time()))
    tail = f".{lamp}" if lamp else ""
    sig = _hmac_hex(f"oauth:{provider}", f"{nonce}.{ts}{tail}", length=24)
    return f"{nonce}.{ts}.{sig}{tail}"


def oauth_state_lamp(state: str) -> str:
    """Для якої лампи починали вхід. Спершу перевір підпис через verify_oauth_state."""
    parts = state.split(".")
    return parts[3] if len(parts) == 4 else ""


def verify_oauth_state(provider: str, state: Optional[str], max_age_sec: int = 900) -> bool:
    """Перевіряє підпис і термін дії OAuth2 state."""
    if not state or state.count(".") not in (2, 3):
        return False
    nonce, ts_raw, sig, *lamp = state.split(".")
    try:
        ts = int(ts_raw)
    except ValueError:
        return False
    now = int(time.time())
    if ts > now + 60 or (now - ts) > max_age_sec:
        return False
    expected = _hmac_hex(f"oauth:{provider}", ".".join((nonce, ts_raw, *lamp)), length=24)
    return same_secret(sig, expected)


def validate_telegram_init_data(init_data: str, max_age_sec: int = 86400) -> Dict[str, Any]:
    """
    Перевіряє підпис Telegram WebApp initData (HMAC-SHA256) та свіжість auth_date.
    Повертає розпарсений словник user або піднімає HTTPException.
    """
    if not init_data or not settings.TG_BOT_TOKEN:
        raise HTTPException(status_code=400, detail="Відсутні init_data або токен бота")

    parsed = dict(urllib.parse.parse_qsl(init_data, keep_blank_values=True))
    hash_val = parsed.pop("hash", None)
    if not hash_val:
        raise HTTPException(status_code=400, detail="Відсутній хеш підпису")

    # Захист від replay-атак: перевіряємо свіжість auth_date
    auth_date_raw = parsed.get("auth_date", "")
    try:
        auth_date = int(auth_date_raw)
    except ValueError:
        raise HTTPException(status_code=401, detail="Некоректний auth_date Telegram")
    now = int(time.time())
    if auth_date > now + 300 or (now - auth_date) > max_age_sec:
        raise HTTPException(status_code=401, detail="Сесія Telegram Mini App застаріла. Відкрийте повторно.")

    data_check_string = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", settings.TG_BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
    calc_hash = hmac.new(secret_key, data_check_string.encode("utf-8"), hashlib.sha256).hexdigest()

    if not same_secret(hash_val, calc_hash):
        raise HTTPException(status_code=401, detail="Невалідний підпис Telegram")

    try:
        user = orjson.loads(parsed.get("user", "{}"))
    except Exception:
        raise HTTPException(status_code=400, detail="Некоректні дані користувача Telegram")
    if not isinstance(user, dict) or not user.get("id"):
        raise HTTPException(status_code=400, detail="Відсутній Telegram user id")
    return user


def get_client_ip(request: Request) -> str:
    """Коректно визначає IP клієнта за локальним Cloudflare Tunnel / Nginx (без spoofing ззовні)."""
    peer = request.client.host if request.client else "unknown"
    if peer in ("127.0.0.1", "::1", "localhost"):
        cf_ip = request.headers.get("cf-connecting-ip", "").strip()
        if cf_ip:
            return cf_ip
        xff = request.headers.get("x-forwarded-for", "").strip()
        if xff:
            return xff.split(",")[0].strip()
    return peer


def is_https_request(request: HTTPConnection) -> bool:
    """Визначає HTTPS навіть за реверс-проксі / Cloudflare Tunnel."""
    if request.url.scheme in ("https", "wss"):
        return True
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return proto == "https"


def _prune_login_failures(now: float) -> None:
    if len(_login_failures) > 256:
        cutoff = now - 900.0
        stale = [ip for ip, ts_list in _login_failures.items() if not any(t > cutoff for t in ts_list)]
        for ip in stale:
            _login_failures.pop(ip, None)


def check_login_rate_limit(client_ip: str) -> bool:
    now = time.time()
    cutoff = now - 900.0  # 15 хвилин
    attempts = [t for t in _login_failures.get(client_ip, []) if t > cutoff]
    if attempts:
        _login_failures[client_ip] = attempts
    else:
        _login_failures.pop(client_ip, None)
    return len(attempts) < 5


def record_login_failure(client_ip: str) -> None:
    now = time.time()
    _prune_login_failures(now)
    cutoff = now - 900.0
    attempts = [t for t in _login_failures.get(client_ip, []) if t > cutoff]
    attempts.append(now)
    _login_failures[client_ip] = attempts
    logger.warning("Failed login attempt from IP '%s' (total: %d/5)", client_ip, len(attempts))


def clear_login_failures(client_ip: str) -> None:
    _login_failures.pop(client_ip, None)


def enter_lamp(role: str, person: str, wanted: str = "") -> bool:
    """
    Вибирає лампу для того, хто увійшов: адмін може взяти будь-яку, решта лише свою.
    False: для цієї людини лампи немає.
    """
    if role == "admin":
        show_only(None)
        use_lamp(wanted if lamp_service.exists(wanted) else MAIN_LAMP)
        return True
    lamps = lamp_service.lamps_of(person)
    if not lamps:
        return False
    show_only(lamps)
    use_lamp(wanted if wanted in lamps else lamps[0])
    return True


async def verify_access(
    request: Request,
    x_device_key: Optional[str] = Header(None),
    mb_session: Optional[str] = Cookie(None),
    authorization: Optional[str] = Header(None),
) -> str:
    """
    Перевіряє доступ і запам'ятовує, про яку лампу запит: лампу видає її ключ, Студія називає вибрану в X-Lamp.
    """
    role, person = await _verify_role(request, x_device_key, mb_session, authorization)
    request.state.person = person
    if role != "device" and not enter_lamp(role, person, request.headers.get("x-lamp") or ""):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=NO_LAMP_YET)
    return role


async def _verify_role(
    request: Request,
    x_device_key: Optional[str],
    mb_session: Optional[str],
    authorization: Optional[str],
) -> Tuple[str, str]:
    """
    Універсальна перевірка доступу (Device, Session або Admin API-Key). Повертає роль і людину:
    - Для плати ESP32-S3: заголовок X-Device-Key
    - Для Web Studio: випадковий криптографічний токен у Cookie 'mb_session'
    - Для API / curl: заголовок 'Authorization: Bearer <token>' або прямий ключ
    """
    bearer_token = ""
    if authorization and authorization.startswith("Bearer "):
        bearer_token = authorization.split("Bearer ", 1)[1].strip()

    token = x_device_key or mb_session or bearer_token or ""
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Unauthorized: Відсутній ключ авторизації або токен сесії",
        )

    # 1. Перевірка валідності збереженої сесії в БД (криптографічний хеш)
    who = db_service.session_of(token)
    if who:
        return who

    # Для прямих заголовків/Bearer застосовуємо brute-force rate limit
    is_direct_secret = bool(x_device_key or bearer_token)
    client_ip = get_client_ip(request) if is_direct_secret else ""
    if is_direct_secret and not check_login_rate_limit(client_ip):
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Забагато невдалих спроб авторизації. Зачекайте 15 хвилин.",
        )

    # 2. Апаратний ключ плати (X-Device-Key) НІКОЛИ не ескалується в admin, навіть якщо паролі співпадають
    if x_device_key:
        lamp_id = lamp_service.authenticate(x_device_key, request.headers.get("x-lamp-id") or "")
        if lamp_id is not None:
            use_lamp(lamp_id)
            show_only((lamp_id,))
            clear_login_failures(client_ip)
            return "device", ""

    # 3. Пряма перевірка пароля панелі адміністратора
    if same_secret(token, settings.DASHBOARD_PASSWORD):
        if is_direct_secret:
            clear_login_failures(client_ip)
        return "admin", ""

    # 4. Якщо запит надійшов із заголовком Authorization: Bearer <API_KEY> (адміністративний API-доступ)
    if bearer_token and same_secret(bearer_token, settings.API_KEY):
        clear_login_failures(client_ip)
        return "admin", ""

    if is_direct_secret:
        record_login_failure(client_ip)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Unauthorized: Недійсний ключ доступу або сесію завершено",
    )


async def verify_box_download(
    request: Request,
    x_device_key: Optional[str] = Header(None),
    mb_session: Optional[str] = Cookie(None),
    authorization: Optional[str] = Header(None),
) -> str:
    """
    Захист бінарних ендпоінтів роздачі для ESP32 (OTA, медіа, аудіо, вініл):
    Дозволяє або HMAC-підписаний URL (?exp=...&sig=...), або стандартну авторизацію.
    """
    if verify_signed_box_request(request):
        # Лампа називає себе й тут: так вона отримає свій файл, а не той, що готували для іншої
        lamp_id = lamp_service.authenticate(x_device_key or "", request.headers.get("x-lamp-id") or "")
        use_lamp(lamp_id or MAIN_LAMP)
        return "signed_box"
    return await verify_access(request, x_device_key, mb_session, authorization)


async def verify_admin_access(
    request: Request,
    x_device_key: Optional[str] = Header(None),
    mb_session: Optional[str] = Cookie(None),
    authorization: Optional[str] = Header(None),
) -> str:
    """Захист для операцій керування пристроєм та інтеграціями (доступно власниці або адміністратору)."""
    role = await verify_access(request, x_device_key, mb_session, authorization)
    if role not in ("admin", "owner"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Доступ дозволено лише власниці або адміністратору",
        )
    return role


async def verify_system_admin_access(
    request: Request,
    x_device_key: Optional[str] = Header(None),
    mb_session: Optional[str] = Cookie(None),
    authorization: Optional[str] = Header(None),
) -> str:
    """Суворий технічний захист (OTA оновлення прошивки, оновлення коду сервера, бекапи)."""
    role = await verify_access(request, x_device_key, mb_session, authorization)
    if role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Forbidden: Доступ дозволено виключно системному адміністратору",
        )
    return role
