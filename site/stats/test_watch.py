"""Сторож мовчить, доки все гаразд, не панікує через одну невдачу й не повторюється."""
import json
import unittest
from unittest import mock

import watch


class Watch(unittest.TestCase):
    def run_steps(self, *steps):
        state, said = {}, []
        for now, trouble in steps:
            state, lines = watch.step(state, {"Сайт": trouble}, now)
            said.append(lines)
        return said

    def test_one_failure_is_not_a_disaster(self):
        self.assertEqual(self.run_steps((0, None), (300, "помилка 502"), (600, None)), [[], [], []])

    def test_says_once_and_then_that_it_works(self):
        said = self.run_steps((0, "помилка 502"), (300, "помилка 502"), (600, "помилка 502"), (900, None), (1200, None))
        self.assertEqual(said, [[], ["🔴 Сайт: помилка 502"], [], ["🟢 Сайт: знову працює, перерва 15 хв"], []])

    def test_reminds_once_a_day(self):
        said = self.run_steps((0, "x"), (300, "x"), (300 + watch.AGAIN - 1, "x"), (300 + watch.AGAIN, "x"))
        self.assertEqual([len(s) for s in said], [0, 1, 0, 1])
        self.assertIn("Уже 24 год", said[3][0])

    def test_broken_check_is_a_trouble_without_details_of_the_error(self):
        def broken():
            raise TimeoutError("секрет")
        self.assertEqual(watch.attempt(broken), "не відповідає (TimeoutError)")

    def test_old_chart(self):
        for age, bad in ((3600, False), (5 * 3600, True)):
            with mock.patch.object(watch, "fetch", lambda url: (url, json.dumps({"points": [[1000, 1.0]]}))):
                self.assertEqual(bool(watch.chart(now=lambda: 1000 + age)), bad)

    def test_redirect_to_another_page_is_noticed(self):
        with mock.patch.object(watch, "fetch", lambda url: ("https://lampa.example/", "ok")):
            self.assertTrue(watch.page("https://site.example/", "ok")())

    def test_stopped_service_is_named(self):
        with mock.patch.object(watch.subprocess, "run", lambda *a, **k: mock.Mock(stdout="active\nfailed\nactive\nactive\n")):
            self.assertEqual(watch.services(), "не працює caddy")

    def test_undelivered_message_is_sent_again(self):
        import os, tempfile
        path = os.path.join(tempfile.mkdtemp(), "state.json")
        sent, works = [], [False]

        def send(text, quiet=False):
            sent.append(text)
            return works[0]
        with mock.patch.dict(os.environ, WATCH_STATE=path, STATS_ENV="-"), mock.patch.object(watch, "telegram", lambda env: send), \
                mock.patch.object(watch, "CHECKS", {"Сайт": lambda: "біда"}), mock.patch.object(watch.sys, "argv", ["watch"]), mock.patch("builtins.print"):
            watch.main(), watch.main()
            works[0] = True
            watch.main(), watch.main()
        self.assertEqual(len(sent), 2)


if __name__ == "__main__":
    unittest.main()
