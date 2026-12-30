# Файл: oracle_server/app/services/claude_access.py
"""
Вхід для Claude: OAuth 2.1 з PKCE, де дозвіл дає лише адмін своїм паролем від студії.

Виданий ключ підходить тільки до /mcp і лежить у базі як хеш. Кожне підключення можна забрати кнопкою в Telegram,
а зміна DASHBOARD_PASSWORD забирає всі одразу.
"""
import base64
import hashlib
import re
import secrets
import time
import urllib.parse
from dataclasses import dataclass
from typing import Any, Dict, Mapping, Optional

from app.core.config import settings
from app.core.http_client import http_pool
from app.core.logger import logger
from app.core.security import _hmac_hex, same_secret
from app.services.database_service import db_service

ISSUER = settings.PUBLIC_SERVER_URL
RESOURCE = f"{ISSUER}/mcp"
SCOPE = "lamp"
ACCESS_SEC, REFRESH_SEC, CODE_SEC = 3600, 90 * 86400, 60
GRACE_SEC = 60                       # відповідь із новим ключем могла загубитися: тоді попередній ще хвилину чинний

CLAUDE_WEB = "https://claude.ai/api/mcp/auth_callback"
_LOOPBACK = re.compile(r"http://(?:localhost|127\.0\.0\.1)(?::\d{1,5})?(/[\w./-]*)")
_CLIENT_PAGE = re.compile(r"https://claude\.ai/oauth/[\w-]{1,80}")
_REGISTERED = "claude"               # відповідь на динамічну реєстрацію: нічого не зберігаємо, адреси повернення й так відомі


class Refused(Exception):
    """Відмова за правилами OAuth. back=True: про неї можна сказати самому Claude, бо адресу повернення вже перевірено."""

    def __init__(self, error: str, text: str, back: bool = False):
        super().__init__(text)
        self.error, self.text, self.back = error, text, back


@dataclass(frozen=True)
class Ask:
    client_id: str
    redirect_uri: str
    challenge: str
    state: str

    @property
    def on_this_computer(self) -> bool:
        return self.redirect_uri.startswith("http://")

    @property
    def host(self) -> str:
        return urllib.parse.urlsplit(self.redirect_uri).hostname or ""


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _password_mark() -> str:
    return _hmac_hex("claude-access", settings.DASHBOARD_PASSWORD)


def redirect_allowed(uri: str) -> bool:
    return uri == CLAUDE_WEB or bool(_LOOPBACK.fullmatch(uri))


def _without_port(uri: str) -> str:
    """Claude Code щоразу слухає інший порт, тож для нього порт не порівнюємо (RFC 8252)."""
    return re.sub(r"^(http://(?:localhost|127\.0\.0\.1)):\d+", r"\1", uri)


class ClaudeAccess:
    def __init__(self) -> None:
        self._clients: Dict[str, tuple[float, frozenset[str]]] = {}
        self._codes: Dict[str, Dict[str, Any]] = {}

    # --- Хто просить доступ ---
    async def _client_redirects(self, client_id: str) -> Optional[frozenset[str]]:
        """Адреси повернення з документа клієнта. Читаємо лише документи claude.ai, тож змусити сервер піти деінде не можна."""
        if not _CLIENT_PAGE.fullmatch(client_id):
            return None
        known = self._clients.get(client_id)
        if known and known[0] > time.time():
            return known[1]
        try:
            resp = await http_pool.get().get(client_id, timeout=6.0, follow_redirects=False, headers={"Accept": "application/json"})
            doc = resp.json() if resp.status_code == 200 and len(resp.content) <= 16384 else {}
            uris = doc.get("redirect_uris")
            if doc.get("client_id") != client_id or not isinstance(uris, list):
                raise ValueError(f"unexpected document, HTTP {resp.status_code}")
            redirects = frozenset(u for u in uris if isinstance(u, str))
        except Exception as err:
            logger.warning("Claude client document is not available: %s", err)
            return known[1] if known else None
        if len(self._clients) >= 16:
            self._clients.clear()
        self._clients[client_id] = (time.time() + 86400, redirects)
        return redirects

    async def read(self, q: Mapping[str, str]) -> Ask:
        """Перевіряє запит на дозвіл. Спершу клієнт і адреса повернення: доки вони не підтверджені, туди нічого не надсилаємо."""
        client_id, redirect = q.get("client_id", ""), q.get("redirect_uri", "")
        if not redirect_allowed(redirect):
            raise Refused("invalid_request", "Доступ може просити лише Claude, а ця адреса повернення йому не належить.")
        if client_id != _REGISTERED:
            redirects = await self._client_redirects(client_id)
            if redirects is None:
                raise Refused("invalid_client", "Не вдалося перевірити, що доступ просить саме Claude. Спробуй ще раз за хвилину.")
            if _without_port(redirect) not in {_without_port(u) for u in redirects}:
                raise Refused("invalid_request", "Адреса повернення не збігається з тією, яку назвав Claude.")
        if q.get("response_type") != "code":
            raise Refused("unsupported_response_type", "only response_type=code is supported", back=True)
        if q.get("code_challenge_method") != "S256" or not re.fullmatch(r"[\w-]{43}", q.get("code_challenge", ""), re.ASCII):
            raise Refused("invalid_request", "PKCE with S256 is required", back=True)
        if not self.same_resource(q.get("resource", "")):
            raise Refused("invalid_target", "unknown resource", back=True)
        if set(q.get("scope", "").split()) - {SCOPE}:
            raise Refused("invalid_scope", f"the only scope is {SCOPE}", back=True)
        return Ask(client_id, redirect, q["code_challenge"], q.get("state", "")[:2048])

    @staticmethod
    def same_resource(resource: str) -> bool:
        return not resource or resource.rstrip("/") == RESOURCE

    @staticmethod
    def back(ask_or_uri: str, state: str, **params: str) -> str:
        pairs = {**params, **({"state": state} if state else {}), "iss": ISSUER}
        return f"{ask_or_uri}?{urllib.parse.urlencode(pairs)}"

    # --- Одноразовий код ---
    def give_code(self, ask: Ask) -> str:
        now = time.time()
        self._codes = {k: c for k, c in self._codes.items() if c["until"] > now - 600}
        code = secrets.token_urlsafe(32)
        self._codes[_hash(code)] = {"ask": ask, "until": now + CODE_SEC, "access_id": None}
        return code

    def take_code(self, form: Mapping[str, str]) -> Dict[str, Any]:
        kept = self._codes.get(_hash(form.get("code", "")))
        if not kept:
            raise Refused("invalid_grant", "unknown code")
        if kept["access_id"]:                                    # код показали вдруге: хтось його перехопив
            self.revoke(kept["access_id"])
            raise Refused("invalid_grant", "code was already used")
        ask: Ask = kept["ask"]
        verifier = form.get("code_verifier", "")
        digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("utf-8", "replace")).digest()).rstrip(b"=").decode()
        if (kept["until"] < time.time() or form.get("client_id") != ask.client_id or form.get("redirect_uri") != ask.redirect_uri
                or not re.fullmatch(r"[\w.~-]{43,128}", verifier, re.ASCII) or not same_secret(digest, ask.challenge)
                or not self.same_resource(form.get("resource", ""))):
            raise Refused("invalid_grant", "code does not match the request")
        kept["access_id"] = secrets.token_hex(8)
        return self._issue({"id": kept["access_id"], "client": ask.client_id, "host": ask.host, "created_at": time.time()})

    # --- Ключі ---
    def _issue(self, row: Dict[str, Any], old_hash: str = "") -> Dict[str, Any]:
        now, access, refresh = time.time(), f"lamp_at_{secrets.token_urlsafe(32)}", f"lamp_rt_{secrets.token_urlsafe(32)}"
        db_service.save_claude_access({
            **row, "password_mark": _password_mark(),
            "access_hash": _hash(access), "access_until": now + ACCESS_SEC,
            "refresh_hash": _hash(refresh), "refresh_until": now + REFRESH_SEC,
            "old_hash": old_hash, "old_until": now + GRACE_SEC if old_hash else 0.0,
        })
        return {"access_token": access, "token_type": "Bearer", "expires_in": ACCESS_SEC, "refresh_token": refresh, "scope": SCOPE}

    def refresh(self, form: Mapping[str, str]) -> Dict[str, Any]:
        given = _hash(form.get("refresh_token", ""))
        row = db_service.find_claude_access("refresh_hash", given)
        late = None if row else db_service.find_claude_access("old_hash", given)
        if late and late["old_until"] < time.time():             # старий ключ у чужих руках: забираємо доступ зовсім
            logger.warning("Claude refresh token was replayed, access %s is revoked", late["id"])
            self.revoke(late["id"])
            late = None
        row = row or late
        if (not row or row["refresh_until"] < time.time() or row["client"] != form.get("client_id") or not self._password_same(row)
                or not self.same_resource(form.get("resource", ""))):
            raise Refused("invalid_grant", "refresh token is not valid")
        return self._issue({k: row[k] for k in ("id", "client", "host", "created_at")}, old_hash=given)

    @staticmethod
    def _password_same(row: Mapping[str, Any]) -> bool:
        return same_secret(row["password_mark"], _password_mark())

    def who(self, token: str) -> Optional[Dict[str, Any]]:
        """Підключення, якому належить чинний ключ."""
        row = db_service.find_claude_access("access_hash", _hash(token)) if token.startswith("lamp_at_") else None
        return row if row and row["access_until"] > time.time() and self._password_same(row) else None

    @staticmethod
    def revoke(access_id: str) -> bool:
        return db_service.delete_claude_access(access_id)

    def revoke_token(self, token: str) -> None:
        for column in ("access_hash", "refresh_hash"):
            row = db_service.find_claude_access(column, _hash(token))
            if row:
                self.revoke(row["id"])


claude_access = ClaudeAccess()
