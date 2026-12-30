# Файл: oracle_server/tests/test_onboarding_stage2.py
import unittest
import os
import sys
from unittest.mock import patch

# Додаємо кореневий каталог oracle_server до sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from app.services.database_service import db_service
from app.services.state_service import state_service
from app.core.config import settings
from app.services.bot_service import bot_service
from app.services.blackout_service import blackout_service
from app.services.lamp_service import lamp_service
from app.services.routine_service import routine_service
from app.services.setup_service import setup_service


class TestOnboardingStage2(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        lamp_service.give("main", "")          # інші тести могли віддати лампу

    async def asyncSetUp(self):
        # Очищаємо тестовий стан
        db_service.purge_sandbox_test_data()
        db_service.set_viewer_alerts_enabled(True)
        bot_service.admin_preview_girl = False
        self.sent_messages = []

        # Підміняємо _api бота для запису викликів на рівні класу TelegramBotService
        from app.services.bot_service import TelegramBotService
        async def mock_api(self_instance, method: str, payload: dict):
            self.sent_messages.append({"method": method, "payload": payload})
            if method == "sendMessage":
                return {"ok": True, "result": {"message_id": len(self.sent_messages)}}
            return {"ok": True}

        self.orig_api = TelegramBotService._api
        TelegramBotService._api = mock_api

    async def asyncTearDown(self):
        from app.services.bot_service import TelegramBotService
        TelegramBotService._api = self.orig_api

    async def test_01_bot_start_claim_deeplink(self):
        """Тест автоматичної прив'язки через /start c_<secret> і запитання про перше світло."""
        secret = "BOTCLAIM777"
        owner_chat = "99887711"
        db_service.register_device_claim(secret)

        msg = {
            "chat": {"id": int(owner_chat)},
            "from": {"first_name": "Owner"},
            "text": f"/start c_{secret}",
        }
        await bot_service._handle_message(msg)

        # Перевіряємо прив'язку
        self.assertEqual(lamp_service.person(), owner_chat)
        self.assertTrue(setup_service.get_full_status()["claimed"])

        # Перевіряємо відправку привітання та клавіатури вибору атмосфери
        self.assertTrue(len(self.sent_messages) > 0)
        sent = self.sent_messages[-1]
        self.assertEqual(sent["method"], "sendMessage")
        self.assertIn("Лампа тепер твоя", sent["payload"]["text"])
        kb = sent["payload"]["reply_markup"]["inline_keyboard"]
        callback_data_list = [btn["callback_data"] for row in kb for btn in row]
        self.assertIn("setup_mood:cozy", callback_data_list)
        self.assertIn("setup_mood:sakura", callback_data_list)

    async def _press(self, data, msg_id=42, chat_id="99887711"):
        await bot_service._handle_callback({
            "id": "cb", "data": data, "message": {"chat": {"id": int(chat_id)}, "message_id": msg_id},
        })
        return [m for m in self.sent_messages if m["method"] == "editMessageText"][-1]["payload"]

    async def test_02_first_light_then_one_list_with_everything_optional(self):
        state_service.clear_queue()
        shown = await self._press("setup_mood:sakura")
        self.assertEqual(db_service.get_theme_mood(), "sakura")
        self.assertEqual(state_service.command_queue[-1]["set_mode"], 5)
        self.assertIn("вже можна користуватися", shown["text"])
        labels = [b["text"] for row in shown["reply_markup"]["inline_keyboard"] for b in row]
        self.assertTrue(any("Spotify" in x for x in labels) and any("Календар" in x for x in labels), labels)

        # Тиша вночі: одна кнопка веде по колу й повертається туди, звідки почали
        before = routine_service.get_quiet_hours()
        for _ in bot_service._QUIET_CHOICES:
            await self._press("setup_quiet")
        self.assertEqual(routine_service.get_quiet_hours(), before)

        # Кнопки зі старих повідомлень не мертві
        for old in ("setup_skip:spotify", "setup_next:calendar", "setup_qh:22_08"):
            self.assertIn("/setup", (await self._press(old))["text"])

        self.assertIn("Кнопки на лампі", (await self._press("setup_done"))["text"])
        self.assertEqual(db_service.get_setup_state()["portal_tour"]["status"], "done")

    async def test_02a_connect_link_from_the_bot_lives_longer_than_the_login_page(self):
        from fastapi.testclient import TestClient
        from main import app
        from app.services.spotify_service import SpotifyService

        with patch.object(SpotifyService, "is_linked", return_value=False), \
             patch.object(SpotifyService, "get_authorize_url", return_value="https://accounts.example/login"):
            _, kb = bot_service._setup_view()
            url = next(b["url"] for row in kb["inline_keyboard"] for b in row if "/connect/spotify" in b.get("url", ""))
            path = "/connect/" + url.split("/connect/")[1]
            client = TestClient(app, follow_redirects=False)
            r = client.get(path)
            self.assertEqual((r.status_code, r.headers["location"]), (307, "https://accounts.example/login"))
            self.assertNotEqual(client.get(path.replace("sig=", "sig=0")).status_code, 307)
            self.assertNotEqual(client.get("/connect/spotify").status_code, 307)

    async def test_02b_list_gets_its_tick_after_the_person_returns(self):
        await self._press("setup_mood:cozy", msg_id=77)
        self.sent_messages.clear()
        await bot_service.refresh_setup()
        self.assertEqual(self.sent_messages[-1]["payload"]["message_id"], 77)

    async def test_02c_lamp_waits_until_the_owner_really_opens_the_bot(self):
        """Одного TG_GIRL_ID на сервері мало: інакше лампа не покаже код, і про бота ніхто не дізнається."""
        db_service.purge_sandbox_test_data()
        self.assertFalse(setup_service.get_setup_bitmask() & setup_service.BIT_OWNER_PAIRED)
        girl = 1231231
        lamp_service.give("main", str(girl))
        await bot_service._handle_message({"chat": {"id": girl}, "from": {"first_name": "Owner"}, "text": "/start"})
        self.assertTrue(setup_service.get_setup_bitmask() & setup_service.BIT_OWNER_PAIRED)
        self.assertIn("Лампа тепер твоя", self.sent_messages[-1]["payload"]["text"])

    def test_02d_lamp_is_told_whose_code_to_show(self):
        from fastapi.testclient import TestClient
        from app.core.config import settings
        from app.services.bot_service import TelegramBotService
        from main import app

        client, body = TestClient(app), {"t": 21.0, "h": 45, "p": 748, "m": 0}
        for name, expected in (("MyLampBot", "MyLampBot"), ("", ""), (None, None)):
            with patch.object(TelegramBotService, "public_name", return_value=name):
                r = client.post("/api/v5/box/sync", json=body, headers={"X-Device-Key": settings.API_KEY})
            self.assertEqual(r.json().get("bot"), expected)

    async def test_03_viewer_calendar_read_only(self):
        """Тест режиму перегляду календаря для глядача: події видно, редагування заблоковано."""
        # 1. Перегляд календаря для глядача
        text, kb = await bot_service._calendar_view("", is_viewer=True)
        self.assertIn("КАЛЕНДАР ТА РОЗКЛАД", text)
        self.assertIn("Режим перегляду", text)

        # Перевіряємо, що кнопки видалення подій відсутні
        cb_data = [btn.get("callback_data", "") for row in kb.get("inline_keyboard", []) for btn in row]
        for cb in cb_data:
            self.assertFalse(cb.startswith("cal_act:del_"))
            self.assertNotEqual(cb, "cal_act:disconnect")

        # 2. Спроба глядача створити подію з тексту блокується
        admin_chat = settings.TG_ADMIN_ID
        state_service.save_admin_id(admin_chat)
        lamp_service.give("main", settings.TG_GIRL_ID)
        msg = {
            "chat": {"id": int(admin_chat)},
            "from": {"first_name": "Viewer"},
            "text": "16:00 Тестова зустріч",
        }
        await bot_service._handle_message(msg)
        sent = self.sent_messages[-1]
        self.assertIn("Режим перегляду", sent["payload"]["text"])

    async def test_04_viewer_alerts_toggle_and_blackout(self):
        """Тест перемикання сповіщень глядача та придушення блекаут-тривог при вимкненні."""
        admin_chat = settings.TG_ADMIN_ID
        state_service.save_admin_id(admin_chat)

        # Перевіряємо перемикання через callback
        cb_alert = {
            "id": "cba",
            "data": "admin:toggle_alerts",
            "message": {"chat": {"id": int(admin_chat)}, "message_id": 10},
        }
        # За замовчуванням True -> після кліку стане False
        await bot_service._handle_callback(cb_alert)
        self.assertFalse(db_service.get_viewer_alerts_enabled())

        # Перевірка blackout_service: якщо alerts вимкнені, send_tg_alert нічого не надсилає
        # Підміняємо http_pool для перевірки
        mock_http_calls = []
        class MockHttp:
            async def post(self, url, **kwargs):
                mock_http_calls.append({"url": url, "kwargs": kwargs})

        from unittest.mock import patch
        from app.core.http_client import SharedHttpClient
        from types import SimpleNamespace
        fake_settings = SimpleNamespace(TG_BOT_TOKEN="123:test")  # тест не залежить від токена в оточенні
        with patch.object(SharedHttpClient, "get", return_value=MockHttp()), \
             patch("app.services.blackout_service.settings", fake_settings):
            await blackout_service.send_tg_alert("Блекаут!", chat_id=admin_chat)
            self.assertEqual(len(mock_http_calls), 0)

            # Вмикаємо назад
            db_service.set_viewer_alerts_enabled(True)
            await blackout_service.send_tg_alert("Блекаут!", chat_id=admin_chat)
            self.assertEqual(len(mock_http_calls), 1)


if __name__ == "__main__":
    unittest.main()
