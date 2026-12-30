# Файл: oracle_server/app/api/endpoints_mcp.py
"""
MCP: Claude керує лампами від імені адміна.

Стандарт 2026-07-28 і старі клієнти з initialize. Вхід описано в services/claude_access.py, дії в services/lamp_tools.py.
"""
import base64
import binascii
import re
import time
import urllib.parse
from collections import deque
from typing import Any, Dict, Mapping, Optional, Tuple

import orjson
from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse

from app.core.config import settings
from app.core.lamp import MAIN_LAMP, show_only, use_lamp
from app.core.logger import logger
from app.core.security import check_login_rate_limit, clear_login_failures, get_client_ip, record_login_failure, same_secret
from app.core.tasks import spawn
from app.services import lamp_tools
from app.services.bot_service import bot_service
from app.services.claude_access import ISSUER, RESOURCE, SCOPE, Ask, Refused, claude_access, redirect_allowed
from app.services.database_service import db_service
from app.web.consent_html import consent_page
from app.web.notice_html import notice_page

router = APIRouter(include_in_schema=False)

MODERN, LEGACY = "2026-07-28", ("2025-11-25", "2025-06-18", "2025-03-26")
VERSIONS = [MODERN, *LEGACY]
META = "io.modelcontextprotocol/"
INFO = {"name": "smartlamp", "title": "Лампа", "version": settings.VERSION, "websiteUrl": ISSUER}
INSTRUCTIONS = ("Керує домашніми лампами з екраном. Час скрізь київський. Роби лише те, про що просить людина: лампа стоїть у кімнаті, і дію одразу видно. "
                "Якщо лампа не на зв'язку, так і скажи.")
NO_STORE = {"Cache-Control": "no-store"}
MAX_BODY = 32 * 1024
_ASK_FIELDS = ("response_type", "client_id", "redirect_uri", "code_challenge", "code_challenge_method", "state", "scope", "resource")


class _Limit:
    """Скільки запитів на хвилину дозволено одному відправнику."""

    def __init__(self, per_minute: int) -> None:
        self.per_minute, self.calls = per_minute, {}

    def ok(self, who: str) -> bool:
        now = time.monotonic()
        if len(self.calls) > 1000:
            self.calls = {k: q for k, q in self.calls.items() if q[-1] > now - 60}
        q = self.calls.setdefault(who, deque())
        while q and q[0] <= now - 60:
            q.popleft()
        if len(q) >= self.per_minute:
            return False
        q.append(now)
        return True


_oauth_limit, _call_limit = _Limit(30), _Limit(60)


# ---------------------------------------------------------------- вхід

@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
async def resource_metadata():
    return JSONResponse({"resource": RESOURCE, "authorization_servers": [ISSUER], "scopes_supported": [SCOPE],
                         "bearer_methods_supported": ["header"], "resource_name": "Лампа"}, headers=NO_STORE)


@router.get("/.well-known/oauth-authorization-server")
async def server_metadata():
    return JSONResponse({
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/oauth/authorize",
        "token_endpoint": f"{ISSUER}/oauth/token",
        "registration_endpoint": f"{ISSUER}/oauth/register",
        "revocation_endpoint": f"{ISSUER}/oauth/revoke",
        "scopes_supported": [SCOPE],
        "response_types_supported": ["code"],
        "response_modes_supported": ["query"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "code_challenge_methods_supported": ["S256"],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    }, headers=NO_STORE)


async def _body(request: Request) -> Optional[bytes]:
    """Тіло запиту або None, якщо воно завелике."""
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BODY:
            return None
    return bytes(data)


async def _form(request: Request) -> Dict[str, str]:
    pairs = urllib.parse.parse_qsl((await _body(request) or b"").decode("utf-8", "replace"), keep_blank_values=True)
    return _once(pairs)


def _once(pairs) -> Dict[str, str]:
    form = dict(pairs)
    if len(form) != len(pairs):
        raise Refused("invalid_request", "Параметр повторюється двічі.")
    return form


def _oauth_error(error: str, text: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": error, "error_description": text}, status_code=status, headers=NO_STORE)


def _refuse(err: Refused, q: Mapping[str, str]) -> Response:
    if err.back:
        return RedirectResponse(claude_access.back(q["redirect_uri"], q.get("state", ""), error=err.error, error_description=err.text), 303, NO_STORE)
    return notice_page("Доступ не надано", err.text, ok=False)


@router.get("/oauth/authorize")
async def ask_permission(request: Request):
    if not _oauth_limit.ok(get_client_ip(request)):
        return notice_page("Забагато спроб", "Зачекай хвилину й почни підключення в Claude знову.", ok=False)
    q: Dict[str, str] = {}
    try:
        q = _once(request.query_params.multi_items())
        ask = await claude_access.read(q)
    except Refused as err:
        return _refuse(err, q)
    return consent_page({k: q[k] for k in _ASK_FIELDS if k in q}, ask.host, ask.on_this_computer)


@router.post("/oauth/authorize")
async def give_permission(request: Request):
    """Пароль питаємо щоразу: відкритої студії в чужих руках для постійного доступу замало."""
    q: Dict[str, str] = {}
    try:
        q = await _form(request)
        ask = await claude_access.read(q)
    except Refused as err:
        return _refuse(err, q)
    if q.get("answer") != "yes":
        return RedirectResponse(claude_access.back(ask.redirect_uri, ask.state, error="access_denied"), 303, NO_STORE)
    fields, ip = {k: q[k] for k in _ASK_FIELDS if k in q}, get_client_ip(request)
    if not check_login_rate_limit(ip):
        return consent_page(fields, ask.host, ask.on_this_computer, "Забагато невдалих спроб. Зачекай 15 хвилин.", 429)
    if not same_secret(q.get("password", ""), settings.DASHBOARD_PASSWORD):
        record_login_failure(ip)
        return consent_page(fields, ask.host, ask.on_this_computer, "Пароль не підійшов.", 401)
    clear_login_failures(ip)
    return RedirectResponse(claude_access.back(ask.redirect_uri, ask.state, code=claude_access.give_code(ask)), 303, NO_STORE)


@router.post("/oauth/token")
async def give_token(request: Request):
    if not _oauth_limit.ok(get_client_ip(request)):
        return _oauth_error("temporarily_unavailable", "too many requests", 429)
    try:
        form = await _form(request)
        if form.get("grant_type") == "authorization_code":
            keys = claude_access.take_code(form)
            row = claude_access.who(keys["access_token"])
            use_lamp(MAIN_LAMP)
            db_service.log_event("admin", "mcp", "connect", {"host": row["host"]})
            spawn(bot_service.tell_claude_connected(row["id"], row["host"]))
        elif form.get("grant_type") == "refresh_token":
            keys = claude_access.refresh(form)
        else:
            raise Refused("unsupported_grant_type", "authorization_code or refresh_token is expected")
    except Refused as err:
        return _oauth_error(err.error, err.text)
    return JSONResponse(keys, headers=NO_STORE)


@router.post("/oauth/revoke")
async def take_token_back(request: Request):
    if _oauth_limit.ok(get_client_ip(request)):
        try:
            claude_access.revoke_token((await _form(request)).get("token", ""))
        except Refused as err:
            return _oauth_error(err.error, err.text)
    return Response(status_code=200, headers=NO_STORE)


@router.post("/oauth/register")
async def register_client(request: Request):
    """Для клієнтів, які ще не вміють назватися документом. Усі дістають той самий номер: дозвіл однаково дає лише пароль адміна."""
    if not _oauth_limit.ok(get_client_ip(request)):
        return _oauth_error("temporarily_unavailable", "too many requests", 429)
    try:
        uris = orjson.loads(await _body(request) or b"")["redirect_uris"]
        good = isinstance(uris, list) and 0 < len(uris) <= 8 and all(isinstance(u, str) and redirect_allowed(u) for u in uris)
    except (orjson.JSONDecodeError, KeyError, TypeError):
        return _oauth_error("invalid_client_metadata", "redirect_uris is required")
    if not good:
        return _oauth_error("invalid_redirect_uri", "only Claude may connect")
    return JSONResponse({"client_id": "claude", "client_id_issued_at": int(time.time()), "redirect_uris": uris, "token_endpoint_auth_method": "none",
                         "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"], "scope": SCOPE}, 201, NO_STORE)


# ---------------------------------------------------------------- протокол

class _Bad(Exception):
    def __init__(self, code: int, text: str, status: int = 400, data: Any = None):
        super().__init__(text)
        self.status, self.error = status, {"code": code, "message": text, **({"data": data} if data else {})}


_TYPES = {"string": str, "integer": int, "boolean": bool, "array": list}


def _wrong(key: str, value: Any, rule: Dict[str, Any]) -> Optional[str]:
    """Чому значення не підходить під схему інструмента."""
    if not isinstance(value, _TYPES[rule["type"]]) or (rule["type"] == "integer" and isinstance(value, bool)):
        return f"{key}: очікується {rule['type']}"
    if "enum" in rule and value not in rule["enum"]:
        return f"{key}: можна лише {', '.join(rule['enum'])}"
    if "pattern" in rule and not re.fullmatch(rule["pattern"], value):
        return f"{key}: не той формат, дивись опис"
    if "minimum" in rule and not rule["minimum"] <= value <= rule["maximum"]:
        return f"{key}: від {rule['minimum']} до {rule['maximum']}"
    size = len(value.strip() if isinstance(value, str) else value) if isinstance(value, (str, list)) else 0
    if size < rule.get("minLength", rule.get("minItems", 0)):
        return f"{key}: порожньо"
    if size > rule.get("maxLength", rule.get("maxItems", MAX_BODY)):
        return f"{key}: задовго, найбільше {rule.get('maxLength', rule.get('maxItems'))}"
    if "items" in rule:
        return next(filter(None, (_wrong(key, item, rule["items"]) for item in value)), None)
    return None


def _check(schema: Dict[str, Any], args: Any) -> Optional[str]:
    if not isinstance(args, dict):
        return "arguments: очікується об'єкт"
    missing = [k for k in schema.get("required", ()) if k not in args]
    if missing:
        return f"Не вистачає: {', '.join(missing)}"
    for key, value in args.items():
        rule = schema["properties"].get(key)
        if not rule:
            return f"Невідомий параметр {key[:40]}. Є: {', '.join(schema['properties'])}"
        wrong = _wrong(key, value, rule)
        if wrong:
            return wrong
    return None


async def _answer(method: str, params: Dict[str, Any], modern: bool) -> Dict[str, Any]:
    if method == "server/discover" and modern:
        return {"supportedVersions": VERSIONS, "capabilities": {"tools": {}}, "instructions": INSTRUCTIONS, "ttlMs": 300000, "cacheScope": "private"}
    if method == "initialize" and not modern:
        asked = params.get("protocolVersion")
        return {"protocolVersion": asked if asked in LEGACY else LEGACY[0], "capabilities": {"tools": {}}, "serverInfo": INFO, "instructions": INSTRUCTIONS}
    if method == "ping" and not modern:
        return {}
    if method == "tools/list":
        return {"tools": [t["card"] for t in lamp_tools.TOOLS.values()], **({"ttlMs": 300000, "cacheScope": "private"} if modern else {})}
    if method == "tools/call":
        name = params.get("name")
        tool = lamp_tools.TOOLS.get(name) if isinstance(name, str) else None
        if not tool:
            raise _Bad(-32602, f"Unknown tool: {str(name)[:60]}", 200)
        args = params.get("arguments") or {}
        problem = _check(tool["card"]["inputSchema"], args)
        if not problem:
            try:
                text, data = await lamp_tools.call(name, args)
                return {"content": [{"type": "text", "text": text}], **({"structuredContent": data} if data else {}), "isError": False}
            except lamp_tools.ToolError as err:
                problem = str(err)
            except Exception as err:
                logger.error("MCP tool %s failed: %s", name, err)
                problem = "На сервері лампи сталася помилка, дію не виконано"
        return {"content": [{"type": "text", "text": problem}], "isError": True}
    raise _Bad(-32601, f"Method not found: {method[:60]}", 404 if modern else 200)


def _plain(value: Optional[str]) -> Optional[str]:
    """Mcp-Name може бути закодований: =?base64?…?="""
    if value and value.startswith("=?base64?") and value.endswith("?="):
        try:
            return base64.b64decode(value[9:-2], validate=True).decode()
        except (binascii.Error, UnicodeDecodeError):
            return None
    return value


def _is_modern(method: str, params: Dict[str, Any], headers: Mapping[str, str]) -> bool:
    """Чи клієнт говорить новим стандартом. Заголовки мають збігатися з тілом запиту."""
    meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
    said, header = meta.get(META + "protocolVersion"), headers.get("mcp-protocol-version")
    if said is None and (header is None or header in LEGACY):
        return False
    if said is None and header == MODERN:
        raise _Bad(-32602, f"Missing _meta field {META}protocolVersion")
    if said is not None and header != said:
        raise _Bad(-32020, "Header mismatch: MCP-Protocol-Version does not match the request body")
    if (said or header) not in VERSIONS:
        raise _Bad(-32022, "Unsupported protocol version", data={"supported": VERSIONS, "requested": str(said or header)[:40]})
    if said == MODERN:
        if not isinstance(meta.get(META + "clientCapabilities"), dict):
            raise _Bad(-32602, f"Missing _meta field {META}clientCapabilities")
        if headers.get("mcp-method") != method:
            raise _Bad(-32020, "Header mismatch: Mcp-Method does not match the request body")
        if method == "tools/call" and _plain(headers.get("mcp-name")) != params.get("name"):
            raise _Bad(-32020, "Header mismatch: Mcp-Name does not match the request body")
    return True


async def _handle(body: bytes, headers: Mapping[str, str]) -> Tuple[int, Optional[Dict[str, Any]]]:
    key = None
    try:
        try:
            msg = orjson.loads(body)
        except orjson.JSONDecodeError:
            raise _Bad(-32700, "Parse error") from None
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            raise _Bad(-32600, "Expected one JSON-RPC 2.0 request")
        if "id" not in msg:
            return 202, None
        if isinstance(msg["id"], bool) or not isinstance(msg["id"], (str, int)):
            raise _Bad(-32600, "id must be a string or an integer")
        key, method, params = msg["id"], msg["method"], msg.get("params", {})
        if not isinstance(params, dict):
            raise _Bad(-32602, "params must be an object")
        modern = _is_modern(method, params, headers)
        result = await _answer(method, params, modern)
        if modern:
            result = {"resultType": "complete", **result, "_meta": {META + "serverInfo": INFO}}
        return 200, {"jsonrpc": "2.0", "id": key, "result": result}
    except _Bad as err:
        return err.status, {"jsonrpc": "2.0", **({"id": key} if key is not None else {}), "error": err.error}


def _rpc_error(status: int, text: str, headers: Optional[Dict[str, str]] = None) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "error": {"code": -32600, "message": text}}, status, {**NO_STORE, **(headers or {})})


@router.api_route("/mcp", methods=["GET", "POST", "DELETE"])
async def mcp(request: Request):
    if request.headers.get("origin") not in (None, ISSUER, "https://claude.ai"):
        return _rpc_error(403, "Origin is not allowed")
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    access = claude_access.who(token.strip()) if scheme.lower() == "bearer" else None
    if not access:
        challenge = f'Bearer resource_metadata="{ISSUER}/.well-known/oauth-protected-resource/mcp", scope="{SCOPE}"'
        return _rpc_error(401, "Sign in first", {"WWW-Authenticate": challenge + (', error="invalid_token"' if token else "")})
    if request.method != "POST":
        return _rpc_error(405, "Send POST", {"Allow": "POST"})
    if not _call_limit.ok(access["id"]):
        return _rpc_error(429, "Too many requests, wait a minute", {"Retry-After": "60"})
    body = await _body(request)
    if body is None:
        return _rpc_error(413, "Request is too large")
    show_only(None)
    use_lamp(MAIN_LAMP)
    status, data = await _handle(body, request.headers)
    return Response(status_code=status, headers=NO_STORE) if data is None else JSONResponse(data, status, NO_STORE)
