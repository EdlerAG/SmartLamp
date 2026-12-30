"""python -m unittest discover -s site/stats"""
import json
import os
import socket
import tempfile
import threading
import unittest
import urllib.request
from datetime import datetime, timedelta

import stats as st

PHONE = "Mozilla/5.0 (Linux; Android 15) Chrome/140 Mobile Safari/537.36"
PC = "Mozilla/5.0 (Windows NT 10.0) Chrome/140 Safari/537.36"
WEDNESDAY = datetime(2026, 12, 30, 12, 0, tzinfo=st.KYIV).timestamp()


class StatsTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "s.db")
        self.now, self.out, self.online = WEDNESDAY, [], True
        self.s = st.Stats(self.path, self.send, lambda: self.now)

    def tearDown(self):
        self.s.db.close()
        self.dir.cleanup()

    def send(self, text):
        if self.online:
            self.out.append(text)
        return self.online

    def go(self, e, ip="10.1.2.3", ua=PC, **more):
        return self.s.event(ip, ua, {"e": e, "p": "/", "r": "", "v": "", **more})

    def visits(self):
        return self.s.db.execute("SELECT tag,source,phone,seen FROM visits ORDER BY id").fetchall()

    def test_one_visit_collects_events(self):
        for e in ("open", "iron", "play", "play", "bye"):
            self.assertTrue(self.go(e, r="www.linkedin.com"))
        self.assertEqual(self.visits(), [("", "LinkedIn", 0, "iron play")])

    def test_visitors_and_returns(self):
        self.go("open"); self.go("open", ip="10.1.2.4"); self.go("open", ua=PHONE)
        self.assertEqual(len(self.visits()), 3)
        self.now += st.SAME + 1
        self.go("open")
        self.assertEqual(len(self.visits()), 4)

    def test_rejects_robots_and_junk(self):
        self.assertFalse(self.go("open", ua="LinkedInBot/1.0"))
        self.assertFalse(self.go("open", ua=""))
        self.assertFalse(self.go("nope"))
        self.assertFalse(self.go("bye"))
        self.assertEqual(self.visits(), [])

    def test_bad_tag_is_dropped(self):
        for v in ("a b", "x" * 41, "<b>", "'; drop table visits", 5 * "https://"):
            self.go("open", v=v)
        self.assertEqual({r[0] for r in self.visits()}, {""})

    def test_tag_message_after_visit_ends(self):
        self.go("open", v="Acme", ua=PHONE)
        self.now += 180
        self.go("iron", ua=PHONE); self.go("pdf", ua=PHONE)
        self.s.tick()
        self.assertEqual(self.out, [])
        self.now += st.IDLE + 1
        self.s.tick(); self.s.tick()
        self.assertEqual(self.out, ["🔗 Відкрили посилання «acme»\n30.12 о 12:00, з телефона, приблизно 3 хв\n"
                                    "Дивилися: паяльник\nЩе завантажили PDF"])

    def test_message_waits_for_telegram(self):
        self.go("open", v="acme")
        self.now += st.IDLE + 1
        self.online = False; self.s.tick()
        self.online = True; self.s.tick()
        self.assertEqual(len(self.out), 1)

    def test_no_flood(self):
        for i in range(30):
            self.go("open", ip=f"10.0.0.{i}", v=f"t{i}")
        self.now += st.IDLE + 1
        for _ in range(5):
            self.s.tick()
        self.assertEqual(len(self.out), st.MAX_NOTES)

    def test_week_report_once(self):
        self.s.tick()                                    # перший запуск у середу: звіту ще немає
        for i in range(3):
            self.go("open", ip=f"10.0.0.{i}", r="www.linkedin.com" if i else "")
            self.go("iron", ip=f"10.0.0.{i}")
        self.go("open", ip="10.0.0.9", p="/uk/cv/")
        monday = datetime(2027, 1, 4, 9, 59, tzinfo=st.KYIV)
        self.now = monday.timestamp(); self.s.tick()
        self.assertEqual(self.out, [])
        self.now += 120
        self.s.tick(); self.s.tick()
        self.assertEqual(self.out, ["📊 Сайт за тиждень, 28.12 – 03.01\n4 відвідування, 2 з LinkedIn\n"
                                    "Найчастіше дивилися: паяльник 3\nТакож: відкрили резюме 1"])
        self.now = (monday + timedelta(days=9)).timestamp(); self.s.tick()
        self.assertEqual(self.out[1:], ["📊 Сайт за тиждень, 04.01 – 10.01\nВідвідувань не було."])

    def test_ip_never_reaches_disk(self):
        self.go("open", ip="203.0.113.77", v="acme")
        self.s.db.execute("PRAGMA wal_checkpoint(FULL)")
        for name in os.listdir(self.dir.name):
            with open(os.path.join(self.dir.name, name), "rb") as f:
                self.assertNotIn(b"203.0.113", f.read())
        columns = [r[1] for r in self.s.db.execute("PRAGMA table_info(visits)")]
        self.assertEqual(columns, ["id", "started", "last", "tag", "source", "phone", "seen", "told"])

    def test_sleeps_when_nobody_comes(self):
        self.assertFalse(self.s.idle())
        self.now += 60
        self.assertTrue(self.s.idle())                   # запуск лише заради звіту
        self.go("open")
        self.now += st.SAME - 1
        self.assertFalse(self.s.idle())
        self.now += 2
        self.assertTrue(self.s.idle())

    def test_day_limit(self):
        limit, st.MAX_VISITS = st.MAX_VISITS, 5
        try:
            for i in range(9):
                self.go("open", ip=f"10.0.1.{i}")
        finally:
            st.MAX_VISITS = limit
        self.assertEqual(len(self.visits()), 5)

    def test_plural(self):
        self.assertEqual([st.plural(n, "a", "b", "c")[-1] for n in (1, 2, 5, 11, 12, 21, 112, 24)], list("abcccacb"))

    def test_http(self):
        listener = socket.create_server(("127.0.0.1", 0))
        srv = st.server(self.s, listener)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{listener.getsockname()[1]}"

        def post(body, path="/seen", **headers):
            req = urllib.request.Request(url + path, body, {"User-Agent": PC, "X-Forwarded-For": "10.9.9.9", **headers})
            with urllib.request.urlopen(req, timeout=5) as r:
                self.assertEqual(r.status, 204)

        good = json.dumps({"e": "open", "p": "/", "r": "", "v": ""}).encode()
        try:
            post(b"{"); post(b"[]"); post(b"\xff\xfe"); post(good + b" " * 700); post(good, "/other")
            post(json.dumps({"e": ["open"], "v": {}}).encode()); post(json.dumps({"e": "open", "p": 1, "r": [], "v": 7}).encode(), **{"Sec-Fetch-Site": "cross-site"})
            self.assertEqual(self.visits(), [])
            post(good)
            self.assertEqual(len(self.visits()), 1)
        finally:
            srv.shutdown(); srv.server_close()


if __name__ == "__main__":
    unittest.main()
