"""Claude керує лампами: дозвіл дає лише пароль адміна, ключ підходить тільки до /mcp, небезпечних дій немає."""
import base64
import dataclasses
import hashlib
import urllib.parse

import pytest
from fastapi.testclient import TestClient

from app.api import endpoints_mcp
from app.core import security
from app.core.config import settings
from app.core.lamp import MAIN_LAMP, for_lamp
from app.services import claude_access as access_module
from app.services import lamp_tools
from app.services.bot_service import bot_service
from app.services.claude_access import CLAUDE_WEB, ISSUER, RESOURCE, claude_access
from app.services.database_service import db_service
from app.services.lamp_service import ADMIN, lamp_service
from app.services.routine_service import routine_service
from app.services.spotify_service import spotify_service
from app.services.state_service import state_service
from main import app

VERIFIER = "v" * 64
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).rstrip(b"=").decode()
HERS = "a1b2c3d4e5f6"
WEB_CLIENT = "https://claude.ai/oauth/mcp-oauth-client-metadata"
CODE_CLIENT = "https://claude.ai/oauth/claude-code-client-metadata"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for lamp_id in lamp_service.ids():
        lamp_service.forget(lamp_id)
        state_service.forget_lamp(lamp_id)
    lamp_service._save({"id": MAIN_LAMP, "name": "Лампа", "chip": "", "key_hash": "", "created_at": 1.0})
    db_service.clear_pending_commands()
    db_service._get_conn().execute("DELETE FROM claude_access")
    db_service._get_conn().commit()
    security._login_failures.clear()
    for limit in (endpoints_mcp._oauth_limit, endpoints_mcp._call_limit):
        limit.calls.clear()
    claude_access._codes.clear()
    claude_access._clients = {
        WEB_CLIENT: (9e12, frozenset({CLAUDE_WEB})),
        CODE_CLIENT: (9e12, frozenset({"http://localhost/callback", "http://127.0.0.1/callback"})),
    }
    told = []

    async def tell(access_id, host):
        told.append((access_id, host))

    monkeypatch.setattr(type(bot_service), "tell_claude_connected", staticmethod(tell))
    quiet = routine_service.get_quiet_hours()
    yield told
    # Інші тести чекають на чисту лампу
    routine_service.set_quiet_hours(quiet["enabled"], quiet["start"], quiet["end"])
    db_service._get_conn().execute("DELETE FROM calendar_events")
    db_service._get_conn().commit()


@pytest.fixture()
def client():
    return TestClient(app, follow_redirects=False)


def ask(**change):
    q = {"response_type": "code", "client_id": WEB_CLIENT, "redirect_uri": CLAUDE_WEB, "code_challenge": CHALLENGE, "code_challenge_method": "S256",
         "state": "s-1", "scope": "lamp", "resource": RESOURCE, **change}
    return {k: v for k, v in q.items() if v is not None}


def params(response):
    assert response.status_code == 303, response.text
    return dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(response.headers["location"]).query))


def allow(client, password=None, **change):
    return client.post("/oauth/authorize", data={**ask(**change), "answer": "yes", "password": password or settings.DASHBOARD_PASSWORD})


def exchange(client, code, **change):
    return client.post("/oauth/token", data={"grant_type": "authorization_code", "code": code, "client_id": WEB_CLIENT, "redirect_uri": CLAUDE_WEB,
                                             "code_verifier": VERIFIER, "resource": RESOURCE, **change})


def refresh(client, token, **change):
    return client.post("/oauth/token", data={"grant_type": "refresh_token", "refresh_token": token, "client_id": WEB_CLIENT, **change})


@pytest.fixture()
def keys(client):
    r = exchange(client, params(allow(client))["code"])
    assert r.status_code == 200, r.text
    return r.json()


def rpc(client, token, method, body=None, headers=None):
    return client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": body or {}},
                       headers={**({"Authorization": f"Bearer {token}"} if token else {}), **(headers or {})})


def use(client, keys, tool, /, **args):
    r = rpc(client, keys["access_token"], "tools/call", {"name": tool, "arguments": args})
    assert r.status_code == 200, r.text
    return r.json()["result"]


def online(lamp=MAIN_LAMP, **telemetry):
    with for_lamp(lamp):
        state_service.last_seen = access_module.time.time()
        state_service.latest_telemetry = {"t": 21.5, "h": 45, "p": 748.0, "scr": 0, "b_pct": 60, "muted": True, **telemetry}


def queue(lamp=MAIN_LAMP):
    with for_lamp(lamp):
        return list(state_service.command_queue)


@pytest.fixture()
def fast(monkeypatch):
    """Лампа в тестах команд не забирає, тож не чекаємо підтвердження по три секунди."""
    async def landed():
        return True
    monkeypatch.setattr(lamp_tools, "_landed", landed)


# --- Знайомство ---
def test_discovery_leads_from_401_to_sign_in(client):
    r = rpc(client, "", "tools/list")
    assert r.status_code == 401
    where = r.headers["www-authenticate"].split('resource_metadata="')[1].split('"')[0]
    resource = client.get(where.removeprefix(ISSUER)).json()
    assert resource["resource"] == RESOURCE and resource["authorization_servers"] == [ISSUER]
    meta = client.get("/.well-known/oauth-authorization-server").json()
    assert meta["issuer"] == ISSUER and meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["client_id_metadata_document_supported"] and "none" in meta["token_endpoint_auth_methods_supported"]
    assert client.get("/mcp").status_code == 401


def test_full_sign_in(client, clean):
    page = client.get("/oauth/authorize", params=ask())
    assert page.status_code == 200 and "claude.ai" in page.text and "frame-ancestors 'none'" in page.headers["content-security-policy"]
    back = params(allow(client))
    assert back["state"] == "s-1" and back["iss"] == ISSUER
    r = exchange(client, back["code"])
    assert r.headers["cache-control"] == "no-store"
    assert rpc(client, r.json()["access_token"], "tools/list").status_code == 200
    assert len(clean) == 1 and clean[0][1] == "claude.ai"          # адмін дізнався в Telegram


def test_keys_are_not_stored_openly(client, keys):
    row = dict(db_service._get_conn().execute("SELECT * FROM claude_access").fetchone())
    assert keys["access_token"] not in str(row) and keys["refresh_token"] not in str(row)


# --- Хто може дозволити ---
@pytest.mark.parametrize("who", ["OWNER_PASSWORD", "DEMO_PASSWORD", "wrong"])
def test_only_admin_password_allows(client, monkeypatch, who):
    changed = dataclasses.replace(settings, OWNER_PASSWORD="her-password-1", DEMO_PASSWORD="guest-password-1")
    monkeypatch.setattr(endpoints_mcp, "settings", changed)
    password = getattr(changed, who, "not-the-password")
    r = allow(client, password=password)
    assert r.status_code == 401 and "location" not in r.headers and password not in r.text


@pytest.mark.parametrize("role,person", [("admin", ""), ("owner", "424242")])
def test_open_studio_is_not_enough(client, role, person):
    db_service.create_session("studio", role=role, duration_sec=60, person=person)
    client.cookies.set("mb_session", "studio")
    assert client.post("/oauth/authorize", data={**ask(), "answer": "yes"}).status_code == 401
    assert client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}).status_code == 401
    assert rpc(client, "studio", "tools/list").status_code == 401


def test_studio_secrets_do_not_open_mcp(client):
    for secret in (settings.API_KEY, settings.DASHBOARD_PASSWORD):
        assert rpc(client, secret, "tools/list").status_code == 401


def test_password_guessing_is_limited(client):
    for _ in range(5):
        assert allow(client, password="nope").status_code == 401
    assert allow(client).status_code == 429


def test_cancel(client):
    r = client.post("/oauth/authorize", data={**ask(), "answer": "no"})
    assert params(r)["error"] == "access_denied"


# --- Куди повертатися ---
@pytest.mark.parametrize("uri", [
    "https://evil.example/cb", "https://claude.ai.evil.example/api/mcp/auth_callback", "https://claude.ai/api/mcp/auth_callback/../x",
    "https://claude.ai/api/mcp/auth_callback?x=1", "http://localhost.evil.example/callback", "http://localhost:80@evil.example/callback",
    "http://127.0.0.1:99999999/callback", "javascript:alert(1)", "http://localhost:1/callback\n", "", None,
])
def test_foreign_redirect_is_never_followed(client, uri):
    for r in (client.get("/oauth/authorize", params=ask(redirect_uri=uri)), allow(client, redirect_uri=uri, client_id="claude")):
        assert r.status_code == 400 and "location" not in r.headers


def test_client_may_return_only_to_its_own_address(client):
    assert client.get("/oauth/authorize", params=ask(redirect_uri="http://localhost:5000/callback")).status_code == 400
    page = client.get("/oauth/authorize", params=ask(client_id=CODE_CLIENT, redirect_uri="http://localhost:5000/callback"))
    assert page.status_code == 200 and "цьому комп" in page.text
    assert client.get("/oauth/authorize", params=ask(client_id=CODE_CLIENT, redirect_uri="http://localhost:5000/other")).status_code == 400


@pytest.mark.parametrize("client_id", ["https://evil.example/oauth/x", "http://claude.ai/oauth/x", "https://claude.ai/oauth/../x", "http://169.254.169.254/oauth/x", "x", None])
def test_server_does_not_fetch_foreign_documents(client, monkeypatch, client_id):
    def never(_):
        raise AssertionError("сервер звернувся за чужою адресою")
    monkeypatch.setattr(type(access_module.http_pool), "get", never)
    assert client.get("/oauth/authorize", params=ask(client_id=client_id)).status_code == 400


def test_client_document_is_checked(client, monkeypatch):
    """Документ читаємо з claude.ai, але довіряємо лише тому, який називає себе так само й лежить без переадресацій."""
    claude_access._clients = {}
    asked = []

    class Web:
        doc, status_code = {"client_id": WEB_CLIENT, "redirect_uris": [CLAUDE_WEB]}, 200
        content = b"{}"

        async def get(self, url, **options):
            asked.append((url, options["follow_redirects"]))
            return self

        def json(self):
            return self.doc

    web = Web()
    monkeypatch.setattr(type(access_module.http_pool), "get", lambda _: web)
    web.doc = {"client_id": "https://claude.ai/oauth/other", "redirect_uris": [CLAUDE_WEB]}
    assert client.get("/oauth/authorize", params=ask()).status_code == 400
    web.doc, web.status_code = Web.doc, 302
    assert client.get("/oauth/authorize", params=ask()).status_code == 400
    web.status_code = 200
    assert client.get("/oauth/authorize", params=ask()).status_code == 200
    assert client.get("/oauth/authorize", params=ask()).status_code == 200
    assert asked == [(WEB_CLIENT, False)] * 3                      # добрий документ удруге не просимо


@pytest.mark.parametrize("change,error", [
    ({"response_type": "token"}, "unsupported_response_type"), ({"code_challenge": None}, "invalid_request"), ({"code_challenge_method": "plain"}, "invalid_request"),
    ({"resource": "https://other.example/mcp"}, "invalid_target"), ({"scope": "lamp admin"}, "invalid_scope"),
])
def test_bad_request_goes_back_with_a_reason(client, change, error):
    back = params(client.get("/oauth/authorize", params=ask(**change)))
    assert back["error"] == error and back["iss"] == ISSUER and "code" not in back


def test_repeated_parameter_is_refused(client):
    assert client.get("/oauth/authorize?" + urllib.parse.urlencode(ask()) + "&redirect_uri=https://evil.example").status_code == 400


def test_page_escapes_what_it_shows(client):
    page = client.get("/oauth/authorize", params=ask(state='"><script>alert(1)</script>'))
    assert "<script" not in page.text


# --- Код і ключі ---
@pytest.mark.parametrize("change", [{"code_verifier": "x" * 64}, {"code_verifier": ""}, {"redirect_uri": "http://localhost/callback"},
                                    {"client_id": "claude"}, {"resource": "https://other.example/mcp"}, {"code": "guess"}])
def test_code_needs_the_same_request(client, change):
    code = params(allow(client))["code"]
    r = exchange(client, **{"code": code, **change})
    assert r.status_code == 400 and r.json()["error"] == "invalid_grant"


def test_code_works_once_and_a_replay_takes_the_access_back(client):
    code = params(allow(client))["code"]
    keys = exchange(client, code).json()
    assert exchange(client, code).json()["error"] == "invalid_grant"
    assert rpc(client, keys["access_token"], "tools/list").status_code == 401


def test_code_expires(client, monkeypatch):
    code = params(allow(client))["code"]
    real = access_module.time.time
    monkeypatch.setattr(access_module.time, "time", lambda: real() + 61)
    assert exchange(client, code).json()["error"] == "invalid_grant"


def test_access_expires_and_refresh_renews_it(client, keys, monkeypatch):
    real = access_module.time.time
    monkeypatch.setattr(access_module.time, "time", lambda: real() + 3601)
    r = rpc(client, keys["access_token"], "tools/list")
    assert r.status_code == 401 and 'error="invalid_token"' in r.headers["www-authenticate"]
    fresh = refresh(client, keys["refresh_token"]).json()
    assert fresh["refresh_token"] != keys["refresh_token"]
    assert rpc(client, fresh["access_token"], "tools/list").status_code == 200
    assert refresh(client, fresh["refresh_token"], client_id="claude").json()["error"] == "invalid_grant"


def test_lost_answer_is_forgiven_but_a_later_replay_is_not(client, keys, monkeypatch):
    refresh(client, keys["refresh_token"])
    fresh = refresh(client, keys["refresh_token"])                # відповідь загубилася, Claude питає ще раз
    assert fresh.status_code == 200
    real = access_module.time.time
    monkeypatch.setattr(access_module.time, "time", lambda: real() + 61)
    assert refresh(client, keys["refresh_token"]).json()["error"] == "invalid_grant"
    assert refresh(client, fresh.json()["refresh_token"]).json()["error"] == "invalid_grant"


def test_new_password_takes_every_access_back(client, keys, monkeypatch):
    monkeypatch.setattr(access_module, "settings", dataclasses.replace(settings, DASHBOARD_PASSWORD="another-password"))
    assert rpc(client, keys["access_token"], "tools/list").status_code == 401
    assert refresh(client, keys["refresh_token"]).json()["error"] == "invalid_grant"


def test_revoke(client, keys):
    assert client.post("/oauth/revoke", data={"token": keys["refresh_token"]}).status_code == 200
    assert rpc(client, keys["access_token"], "tools/list").status_code == 401


def test_claude_key_does_not_open_the_studio(client, keys):
    for headers in ({"Authorization": f"Bearer {keys['access_token']}"}, {"X-Device-Key": keys["access_token"]}, {"Cookie": f"mb_session={keys['access_token']}"}):
        assert client.get("/api/v5/state", headers=headers).status_code == 401
        assert client.post("/api/v5/system/reboot", headers=headers).status_code == 401


def test_registration_only_for_claude(client):
    r = client.post("/oauth/register", json={"client_name": "Claude", "redirect_uris": [CLAUDE_WEB]})
    assert r.status_code == 201 and r.json()["client_id"] == "claude"
    code = params(allow(client, client_id="claude"))["code"]
    assert exchange(client, code, client_id="claude").status_code == 200
    for bad in ({"redirect_uris": ["https://evil.example/"]}, {"redirect_uris": []}, {}, [], {"redirect_uris": "x"}):
        assert client.post("/oauth/register", json=bad).status_code == 400
    assert client.post("/oauth/register", content=b"{").status_code == 400


# --- Протокол ---
def test_legacy_and_modern_clients(client, keys):
    token = keys["access_token"]
    r = rpc(client, token, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}).json()
    assert r["result"]["protocolVersion"] == "2025-06-18"
    meta = {"_meta": {"io.modelcontextprotocol/protocolVersion": "2026-07-28", "io.modelcontextprotocol/clientCapabilities": {}}}
    head = {"MCP-Protocol-Version": "2026-07-28", "Mcp-Method": "tools/list"}
    r = rpc(client, token, "tools/list", meta, head).json()["result"]
    assert r["resultType"] == "complete" and r["cacheScope"] == "private"
    assert rpc(client, token, "tools/list", meta, {**head, "Mcp-Method": "x"}).json()["error"]["code"] == -32020
    r = rpc(client, token, "tools/list", None, {"MCP-Protocol-Version": "2030-01-01"})
    assert r.status_code == 400 and r.json()["error"]["code"] == -32022
    assert client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}, headers={"Authorization": f"Bearer {token}"}).status_code == 202


def test_transport_limits(client, keys):
    head = {"Authorization": f"Bearer {keys['access_token']}"}
    assert rpc(client, keys["access_token"], "tools/list", None, {"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/mcp", headers=head).status_code == 405
    assert client.post("/mcp", content=b"x" * 40000, headers=head).status_code == 413
    assert client.post("/mcp", content=b"{", headers=head).json()["error"]["code"] == -32700
    for _ in range(60):
        last = rpc(client, keys["access_token"], "ping")
    assert last.status_code == 429


# --- Дії ---
def test_nothing_dangerous_is_offered(client, keys):
    tools = rpc(client, keys["access_token"], "tools/list").json()["result"]["tools"]
    assert [t["name"] for t in tools] == ["lamp_status", "send_message", "remind", "cancel_reminder", "set_timer", "set_screen", "show_gif", "stop_gif", "music", "set_alarm", "set_quiet_hours"]
    assert [t["name"] for t in tools if t["annotations"]["readOnlyHint"]] == ["lamp_status"]
    allowed = {k for t in tools for k in t["inputSchema"]["properties"]}
    assert not allowed & {"sys_cmd", "ota_url", "volume", "muted", "dnd", "set_oracle_url"}


def test_message_and_timer_on_a_live_lamp(client, keys, fast, monkeypatch):
    online()
    monkeypatch.setattr(type(routine_service), "is_quiet_hours_now", lambda _: False)
    r = use(client, keys, "send_message", text="Обід  готовий", **{"from": "Кухня"})
    assert not r["isError"] and r["content"][0]["text"] == "Повідомлення на екрані"
    assert (queue()[-1]["msg"], queue()[-1]["sender"], "silent" in queue()[-1]) == ("Обід готовий", "Кухня", False)
    monkeypatch.setattr(type(routine_service), "is_quiet_hours_now", lambda _: True)
    use(client, keys, "send_message", text="Тихо")
    assert queue()[-1]["silent"] is True and queue()[-1]["sender"] == "Claude"
    assert "15 хв" in use(client, keys, "set_timer", minutes=15)["content"][0]["text"]
    assert queue()[-1]["timer_min"] == 15 and "muted" not in str(queue())
    use(client, keys, "set_timer", minutes=0)
    assert queue()[-1]["timer_min"] == 0


def test_lamp_that_is_off(client, keys):
    r = use(client, keys, "send_message", text="Привіт")
    assert "щойно лампа з'явиться" in r["content"][0]["text"] and queue()[-1]["ttl_sec"] == 86400
    before = len(queue())
    r = use(client, keys, "set_timer", minutes=5)
    assert r["isError"] and "не на зв'язку" in r["content"][0]["text"] and len(queue()) == before
    assert not use(client, keys, "lamp_status")["structuredContent"]["lamps"][0]["online"]


def test_unconfirmed_command_is_said_honestly(client, keys, monkeypatch):
    online()

    async def lost():
        return False
    monkeypatch.setattr(lamp_tools, "_landed", lost)
    assert "ще не підтвердила" in use(client, keys, "set_screen", brightness=40)["content"][0]["text"]


def test_screen_alarm_and_quiet_hours(client, keys, fast):
    online()
    use(client, keys, "set_screen", screen="music", brightness=30)
    assert (queue()[-1]["set_screen"], queue()[-1]["brt_pct"]) == (2, 30)
    assert use(client, keys, "set_screen")["isError"]
    r = use(client, keys, "set_alarm", enabled=True, time="06:45", days=["mon", "sat"])
    assert "06:45, пн, сб" in r["content"][0]["text"] and "не задзвонить" in r["content"][0]["text"]
    assert routine_service.get_alarm_config() == {"enabled": True, "time": "06:45", "days": [0, 5]}
    use(client, keys, "set_alarm", enabled=False)
    assert routine_service.get_alarm_config()["time"] == "06:45"
    assert use(client, keys, "set_alarm", enabled=True)["isError"]
    use(client, keys, "set_quiet_hours", enabled=True, start="22:30")
    assert routine_service.get_quiet_hours()["start"] == "22:30"


def test_wrong_arguments_do_nothing(client, keys):
    for name, args in (("set_timer", {"minutes": 181}), ("set_timer", {"minutes": True}), ("set_timer", {"minutes": "5"}), ("set_timer", {}),
                       ("send_message", {"text": "  "}), ("send_message", {"text": "x" * 301}), ("send_message", {"text": "x", "sys_cmd": "reboot"}),
                       ("set_alarm", {"enabled": True, "time": "25:00"}), ("set_alarm", {"enabled": True, "time": "07:00", "days": ["пн"]}),
                       ("set_screen", {"screen": "timer"}), ("music", {"action": "volume"}), ("show_gif", {"name": "немає"})):
        assert use(client, keys, name, **args)["isError"], (name, args)
    assert not queue()
    assert rpc(client, keys["access_token"], "tools/call", {"name": "reboot"}).json()["error"]["code"] == -32602


def test_her_lamp_only_when_named(client, keys, fast):
    lamp_service._save({"id": HERS, "name": "Її лампа", "chip": HERS, "key_hash": "", "created_at": 2.0})
    lamp_service.give(MAIN_LAMP, ADMIN)
    online(), online(HERS)
    use(client, keys, "send_message", text="мені")
    assert len(queue()) == 1 and not queue(HERS)
    r = use(client, keys, "send_message", text="їй", lamp="її лампа")
    assert r["content"][0]["text"].startswith("Її лампа: ") and queue(HERS)[-1]["msg"] == "їй" and len(queue()) == 1
    assert "Є такі: Лампа, Її лампа" in use(client, keys, "send_message", text="?", lamp="третя")["content"][0]["text"]
    assert use(client, keys, "send_message", text="?", lamp="лампа")["isError"] is False       # точна назва важливіша за схожу
    assert len(use(client, keys, "lamp_status")["structuredContent"]["lamps"]) == 2


def test_calendar_and_songs_stay_private(client, keys, monkeypatch):
    online()
    monkeypatch.setattr(type(spotify_service._mine()), "get_cached_state", lambda _: {"playing": True, "title": "Таємна пісня", "artist": "Хтось"})
    db_service.save_calendar_event("e1", "Таємна зустріч", 9e9, 9e9 + 60)
    text = str(use(client, keys, "lamp_status"))
    assert "'music_playing': True" in text and "Таємна" not in text


def test_journal_keeps_no_message_text(client, keys):
    use(client, keys, "send_message", text="дуже особисте")
    events = db_service.get_recent_events(20, category="mcp")
    assert any(e["action"] == "send_message" for e in events) and "особисте" not in str(events)
