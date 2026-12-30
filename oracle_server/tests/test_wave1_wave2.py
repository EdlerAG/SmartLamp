# Файл: oracle_server/tests/test_wave1_wave2.py
import hashlib
import hmac
import os
import sys
import threading
import time
import unittest
import urllib.parse

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import orjson
from fastapi.testclient import TestClient

from main import app
from app.core.config import settings
from app.core.security import (
    generate_oauth_state,
    sign_box_url,
    validate_telegram_init_data,
    verify_oauth_state,
)
from app.services.bot_service import TelegramBotService, bot_service
from app.services.database_service import db_service
from app.services.lamp_service import lamp_service
from app.services.ota_service import ota_service
from app.services.state_service import state_service


class TestWave1SecurityAndWave2Queue(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.admin_headers = {"Authorization": f"Bearer {settings.API_KEY}"}

    def setUp(self):
        state_service.clear_queue()

    def tearDown(self):
        state_service.clear_queue()

    def test_01_hardcoded_0511_login_removed(self):
        """PIN '0511' не повинен працювати як бекдор, якщо він не заданий як пароль у .env."""
        if settings.DASHBOARD_PASSWORD == "0511" or settings.OWNER_PASSWORD == "0511":
            self.skipTest("Test environment explicitly uses 0511 as configured password")
        resp = self.client.post("/api/v5/auth/login", json={"password": "0511"})
        self.assertEqual(resp.status_code, 401)

    def test_02_box_download_endpoints_require_auth_or_hmac_sig(self):
        """Бінарні ендпоінти шкатулки відхиляють неавторизовані запити, але приймають валідний HMAC-підпис."""
        for path in (
            "/api/v1/ota/firmware.bin",
            "/api/v5/media/live.mbx",
            "/api/v5/spotify/vinyl.rgb565",
            "/api/v5/spotify/cover.rgb565",
            "/api/v1/ota/latest",
        ):
            r = self.client.get(path)
            self.assertEqual(r.status_code, 401, f"Expected 401 for {path}, got {r.status_code}")

        # Підписаний URL проходить авторизацію (може повернути 200 або 404 якщо файлу ще немає, але НЕ 401)
        signed = sign_box_url("http://testserver/api/v1/ota/firmware.bin?sha=abc123", ttl_sec=60)
        parsed = urllib.parse.urlsplit(signed)
        r_ok = self.client.get(f"{parsed.path}?{parsed.query}")
        self.assertNotEqual(r_ok.status_code, 401)

        # Підроблений підпис відхиляється (401)
        r_bad = self.client.get(f"{parsed.path}?exp=9999999999&sig=0000000000000000")
        self.assertEqual(r_bad.status_code, 401)

    def test_03_oauth_state_hmac_validation(self):
        """OAuth2 state захищає callbacks Spotify та Google від CSRF."""
        st_sp = generate_oauth_state("spotify")
        self.assertTrue(verify_oauth_state("spotify", st_sp))
        self.assertFalse(verify_oauth_state("google", st_sp))
        self.assertFalse(verify_oauth_state("spotify", st_sp + "x"))

        r_sp = self.client.get("/api/v5/spotify/callback?code=fake")
        self.assertEqual(r_sp.status_code, 400)
        r_g = self.client.get("/api/v5/google/callback?code=fake&state=bad.123.sig")
        self.assertEqual(r_g.status_code, 400)

    def test_04_telegram_init_data_replay_protection(self):
        """Telegram initData з простроченим auth_date відхиляється навіть із валідним HMAC."""
        if not settings.TG_BOT_TOKEN:
            self.skipTest("TG_BOT_TOKEN not set")
        old_ts = str(int(time.time()) - 200000)
        user_json = orjson.dumps({"id": int(settings.TG_ADMIN_ID), "first_name": "Admin"}).decode("utf-8")
        pairs = {"auth_date": old_ts, "user": user_json}
        check_str = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
        secret = hmac.new(b"WebAppData", settings.TG_BOT_TOKEN.encode("utf-8"), hashlib.sha256).digest()
        sig = hmac.new(secret, check_str.encode("utf-8"), hashlib.sha256).hexdigest()
        init_data = urllib.parse.urlencode({**pairs, "hash": sig})

        from fastapi import HTTPException
        with self.assertRaises(HTTPException) as ctx:
            validate_telegram_init_data(init_data, max_age_sec=86400)
        self.assertEqual(ctx.exception.status_code, 401)

    def test_05_offline_10_otas_coalesce_to_single_latest(self):
        """10 прошивок у черзі при вимкненій шкатулці стискаються до ОДНІЄЇ (10-ї) в RAM і SQLite."""
        for i in range(1, 11):
            sha = f"{i:064x}"
            state_service.enqueue_raw({
                "ota_url": f"http://example.com/api/v1/ota/firmware.bin?sha={sha[:10]}",
                "ota_sha256": sha,
            })

        self.assertEqual(len(state_service.command_queue), 1)
        expected_sha = f"{10:064x}"
        self.assertEqual(state_service.command_queue[0]["ota_sha256"], expected_sha)

        persisted = db_service.load_pending_commands()
        self.assertEqual(len(persisted), 1)
        self.assertEqual(persisted[0]["ota_sha256"], expected_sha)

        # Idempotent OTA Guard: якщо плата вже має цей SHA256 -> команда пропускається
        resp_skip = state_service.pop_next_sync_response(box_ota_sha=expected_sha)
        self.assertFalse(resp_skip["has_cmd"])
        self.assertEqual(len(state_service.command_queue), 0)

    def test_06_media_singleton_and_chronological_coalescing(self):
        """Нова media_url замінює попередню, а коалесинг не перестрибує через msg."""
        state_service.enqueue_raw({"set_mode": 1})
        state_service.enqueue_raw({"msg": "Привіт"})
        state_service.enqueue_raw({"set_mode": 5})

        # Має бути 3 елементи (set_mode:5 НЕ повинен злитися в set_mode:1 перед msg!)
        self.assertEqual(len(state_service.command_queue), 3)
        self.assertEqual(state_service.command_queue[0]["set_mode"], 1)
        self.assertEqual(state_service.command_queue[1]["msg"], "Привіт")
        self.assertEqual(state_service.command_queue[2]["set_mode"], 5)

        # Послідовні налаштування на хвості зливаються в один пакет
        state_service.enqueue_raw({"volume": 14})
        self.assertEqual(len(state_service.command_queue), 3)
        self.assertEqual(state_service.command_queue[2]["volume"], 14)

        # 5 кліків GIF офлайн -> лише 1 остання media_url
        for i in range(5):
            state_service.enqueue_raw({"media_url": f"http://x/m{i}.mbx", "media_name": f"m{i}"})
        media_cmds = [c for c in state_service.command_queue if "media_url" in c]
        self.assertEqual(len(media_cmds), 1)
        self.assertEqual(media_cmds[0]["media_name"], "m4")

    def test_07_peek_send_pop_is_lossless(self):
        """Peek не видаляє команду, доки не викликано confirm_pop_front з правильним qid."""
        state_service.enqueue_raw({"msg": "Важливе повідомлення"})
        qid, cmd = state_service.peek_next_sync_response()
        self.assertIsNotNone(qid)
        self.assertEqual(cmd["msg"], "Важливе повідомлення")
        # Після peek команда досі в черзі (якщо WS впав — нічого не втрачено)
        self.assertEqual(len(state_service.command_queue), 1)

        # Невірний qid не видаляє команду
        self.assertFalse(state_service.confirm_pop_front(qid + 999))
        self.assertEqual(len(state_service.command_queue), 1)

        # Вірний qid видаляє команду
        self.assertTrue(state_service.confirm_pop_front(qid))
        self.assertEqual(len(state_service.command_queue), 0)

    def test_08_ota_validation_and_size_limit(self):
        """OTA перевіряє заголовок 0xE9 і не приймає прошивку, більшу за розділ лампи."""
        from pathlib import Path

        from fastapi import HTTPException
        table = Path(__file__).resolve().parents[2] / "partitions.csv"
        slots = [int(row.split(",")[4], 16) for row in table.read_text(encoding="utf-8").splitlines() if row.startswith("app")]
        self.assertEqual([settings.MAX_FW_SIZE] * 2, slots)

        with self.assertRaises(HTTPException) as ctx1:
            ota_service.save_binary_bytes(b"\x00" * 200_000, "http://127.0.0.1:8000")
        self.assertEqual(ctx1.exception.status_code, 400)

        with self.assertRaises(HTTPException) as ctx2:
            ota_service.save_binary_bytes(b"\xE9" + b"\x00" * (settings.MAX_FW_SIZE + 10), "http://127.0.0.1:8000")
        self.assertEqual(ctx2.exception.status_code, 413)

    def test_09_encrypted_kv_and_threadsafe_sqlite(self):
        """Чутливі токени шифруються в SQLite, а багатопотоковий доступ під RLock не падає."""
        db_service.set_setting("spotify_refresh_token", "super-secret-refresh-token")
        # Скидаємо RAM-кеш, щоб прочитати з диска та перевірити сирий рядок БД
        db_service._kv_cache.pop("spotify_refresh_token", None)
        raw_row = db_service._get_conn().execute(
            "SELECT value FROM kv_settings WHERE key = 'spotify_refresh_token'"
        ).fetchone()
        self.assertIsNotNone(raw_row)
        try:
            import cryptography  # noqa: F401
            self.assertTrue(raw_row["value"].startswith("enc:v1:"))
        except ImportError:
            pass
        self.assertEqual(db_service.get_setting("spotify_refresh_token"), "super-secret-refresh-token")
        db_service.set_setting("spotify_refresh_token", "")

        errors = []
        def worker(idx: int):
            try:
                for j in range(15):
                    db_service.set_setting(f"rlock_test_{idx}", j)
                    _ = db_service.get_setting(f"rlock_test_{idx}")
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])

    def test_10_queue_clear_endpoint(self):
        state_service.enqueue_raw({"set_mode": 4})
        self.assertEqual(len(state_service.command_queue), 1)
        r = self.client.post("/api/v5/queue/clear", headers=self.admin_headers)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json().get("pending_commands"), 0)
        self.assertEqual(len(state_service.command_queue), 0)


class TestWave1BotSecurityAsync(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        db_service.purge_sandbox_test_data()
        state_service.clear_queue()
        self.sent = []

        async def mock_api(self_inst, method: str, payload: dict):
            self.sent.append({"method": method, "payload": payload})
            return {"ok": True, "result": {"message_id": len(self.sent)}}

        self._orig_api = TelegramBotService._api
        TelegramBotService._api = mock_api

    async def asyncTearDown(self):
        TelegramBotService._api = self._orig_api
        state_service.clear_queue()

    async def test_stranger_cannot_hijack_owner_via_iam_owner_or_fake_claim(self):
        """Сторонній користувач не може захопити роль через /iam_owner, /start link_x або вигаданий c_fake."""
        stranger = 555666777
        for cmd in ("/iam_owner", "/iam_nastia", "/iam_girl", "/start link_hack", "/start c_FABRICATED999"):
            await bot_service._handle_message({
                "chat": {"id": stranger},
                "from": {"first_name": "Stranger"},
                "text": cmd,
            })
        self.assertNotEqual(lamp_service.person(), str(stranger))
        self.assertNotIn(str(stranger), lamp_service.guests())

        # Сторонній не може викликати setup_mood callback
        await bot_service._handle_callback({
            "id": "cb_evil",
            "data": "setup_mood:sakura",
            "message": {"chat": {"id": stranger}, "message_id": 10},
        })
        self.assertEqual(len(state_service.command_queue), 0)


if __name__ == "__main__":
    unittest.main()
