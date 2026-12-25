import unittest
import time
from unittest.mock import patch

from app.services.database_service import db_service
from app.services.setup_service import setup_service
from app.services.state_service import state_service
from app.services.routine_service import routine_service
from app.services.reminder_service import reminder_service
from app.services.bot_service import bot_service, TelegramBotService
from app.services.spotify_service import SpotifyService, spotify_service
from app.services.google_calendar_service import GoogleCalendarService, google_calendar_service
from app.services.lamp_service import lamp_service


class TestOnboardingStage5(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        # Очищуємо та ініціалізуємо тестовий стан
        lamp_service.give("main", "777000123")
        setup_service.advance_step("pairing", "done")
        db_service.set_setting("theme_mood", "chornobyl")
        db_service.set_setting("reminder_last_check_day", "")
        db_service.set_setting("reminder_count_spotify", 0)
        db_service.set_setting("reminder_ts_spotify", 0.0)
        db_service.set_setting("reminder_count_calendar", 0)
        db_service.set_setting("reminder_ts_calendar", 0.0)

        # Очищуємо токени Spotify та Календаря
        spotify_service.disconnect()
        google_calendar_service.disconnect()
        setup_service.advance_step("spotify", "pending")
        setup_service.advance_step("calendar", "pending")

        # Встановлюємо лампу онлайн
        state_service.last_seen = time.time()

        # Мокаємо TelegramBotService._api
        self.sent_messages = []
        async def mock_api(inst, method, payload=None, timeout=None):
            self.sent_messages.append({"method": method, "payload": payload})
            if method == "sendMessage":
                return {"ok": True, "result": {"message_id": len(self.sent_messages)}}
            return {"ok": True}

        self.orig_api = TelegramBotService._api
        TelegramBotService._api = mock_api

    async def asyncTearDown(self):
        TelegramBotService._api = self.orig_api

    async def test_01_reminder_offline_guard(self):
        """Нагадування не надсилається, якщо лампа офлайн."""
        # Емулюємо офлайн (старий timestamp)
        state_service.last_seen = time.time() - 1000.0
        self.assertFalse(state_service.is_online())

        sent = await reminder_service.check_and_send_reminders(force_check=False)
        self.assertFalse(sent)
        self.assertEqual(len(self.sent_messages), 0)

    async def test_02_reminder_quiet_hours_guard(self):
        """Нагадування не надсилається під час тихих годин."""
        state_service.last_seen = time.time()
        self.assertTrue(state_service.is_online())

        routine_service.set_quiet_hours(True, "00:00", "23:59")
        sent = await reminder_service.check_and_send_reminders(force_check=False)
        self.assertFalse(sent)
        self.assertEqual(len(self.sent_messages), 0)

    async def test_03_send_spotify_reminder_and_record_ts(self):
        """Відправка нагадування про Spotify та фіксація timestamp і лічильника."""
        state_service.last_seen = time.time()
        self.assertTrue(state_service.is_online())
        routine_service.set_quiet_hours(False)

        # Без ключів сервісу кнопка нікуди не веде, тож і нагадувати нема про що
        with patch.object(SpotifyService, "client_id", ""), patch.object(GoogleCalendarService, "client_id", ""):
            self.assertFalse(await reminder_service.check_and_send_reminders(force_check=True))

        for service in (SpotifyService, GoogleCalendarService):
            keys = patch.object(service, "client_id", "test-client")
            keys.start()
            self.addCleanup(keys.stop)
        sent = await reminder_service.check_and_send_reminders(force_check=True)
        self.assertTrue(sent)
        link = self.sent_messages[-1]["payload"]["reply_markup"]["inline_keyboard"][0][0]["url"]
        self.assertIn("/connect/spotify/main?", link)

        # Перевіряємо, що збережено лічильник і timestamp
        count = int(db_service.get_setting("reminder_count_spotify", 0))
        self.assertEqual(count, 1)

        # Друга спроба одразу має надіслати календар
        sent2 = await reminder_service.check_and_send_reminders(force_check=True)
        self.assertTrue(sent2)
        cal_count = int(db_service.get_setting("reminder_count_calendar", 0))
        self.assertEqual(cal_count, 1)

        # Третя спроба — обидва вже мають timestamp менше 24h тому
        sent3 = await reminder_service.check_and_send_reminders(force_check=True)
        self.assertFalse(sent3)

    async def test_04_bot_reminder_callbacks(self):
        """Обробка кнопок [Пізніше] та [Більше не нагадувати]."""
        # 1. reminder_later
        cb_later = {
            "id": "cb1",
            "from": {"id": 777000123},
            "message": {"message_id": 100, "chat": {"id": 777000123}},
            "data": "reminder_later:spotify",
        }
        await bot_service._handle_callback(cb_later)
        ts = float(db_service.get_setting("reminder_ts_spotify", 0.0))
        self.assertGreater(ts, 0.0)

        # 2. reminder_dismiss
        cb_dismiss = {
            "id": "cb2",
            "from": {"id": 777000123},
            "message": {"message_id": 101, "chat": {"id": 777000123}},
            "data": "reminder_dismiss:spotify",
        }
        await bot_service._handle_callback(cb_dismiss)
        st = db_service.get_setup_state().get("spotify", {}).get("status")
        self.assertEqual(st, "dismissed")

    async def test_05_bot_setup_and_reset_commands(self):
        """Перевірка команд /setup та /reset."""
        # /setup
        msg_setup = {
            "message_id": 102,
            "chat": {"id": 777000123},
            "text": "/setup",
            "from": {"id": 777000123}
        }
        await bot_service._handle_message(msg_setup)
        self.assertGreater(len(self.sent_messages), 0)

        # /reset
        msg_reset = {
            "message_id": 103,
            "chat": {"id": 777000123},
            "text": "/reset",
            "from": {"id": 777000123}
        }
        await bot_service._handle_message(msg_reset)

        # reset_act:accounts
        cb_reset_acc = {
            "id": "cb3",
            "from": {"id": 777000123},
            "message": {"message_id": 104, "chat": {"id": 777000123}},
            "data": "reset_act:accounts",
        }
        await bot_service._handle_callback(cb_reset_acc)
        self.assertFalse(spotify_service.is_linked())
        self.assertFalse(google_calendar_service.is_linked())


if __name__ == "__main__":
    unittest.main()
