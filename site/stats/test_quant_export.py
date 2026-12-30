import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import quant_export as q
import quant_pull


class Export(unittest.TestCase):
    def bot(self, env, rows):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "storage").mkdir()
        (root / ".env").write_text(env, encoding="utf-8")
        db = sqlite3.connect(root / "storage" / "trading_history.db")
        db.execute("CREATE TABLE equity_snapshots (id INTEGER PRIMARY KEY, timestamp, total_equity, is_artifact)")
        db.execute("CREATE TABLE v2_executions (order_status)")
        db.executemany("INSERT INTO equity_snapshots (timestamp, total_equity, is_artifact) VALUES (?, ?, ?)", rows)
        db.executemany("INSERT INTO v2_executions VALUES (?)", [("FILLED",), ("FILLED",), ("CANCELED",)])
        db.commit()
        db.close()
        return root

    def test_glitch_money_is_left_out_and_only_percent_goes_public(self):
        root = self.bot("DEMO_GLITCH_EQUITY_OFFSET_USD=100\n", [
            ("2026-12-03 10:00:00", 500, 0), ("2026-12-03 11:00:00", 490, 0),
            ("2026-12-03 12:00:51", 540, 0),                       # лише частина зайвих грошей: пропускаємо
            ("2026-12-03 13:00:57", 600, 0), ("2026-12-03 14:00:00", 9999, 1), ("2026-12-03 15:00:00", 610, 0)])
        out = q.collect(root)
        self.assertEqual([p[1] for p in out["points"]], [0.0, -2.0, 0.0, 2.0])
        self.assertEqual(out["orders"], 2)
        self.assertEqual(set(out), {"points", "orders"})
        self.assertNotIn("500", json.dumps(out["orders"]))

    def test_real_money_account_is_never_published(self):
        root = self.bot("USE_DEMO_TRADING=false\n", [("2026-12-03 10:00:00", 500, 0)])
        with self.assertRaises(SystemExit):
            q.collect(root)

    def test_thinning_keeps_the_deepest_drop_and_both_ends(self):
        points = [[i, 0.0] for i in range(5000)]
        points[1234][1], points[3210][1] = -9.0, 7.0
        few = q.thin(points)
        self.assertLessEqual(len(few), q.LIMIT + 2)
        self.assertEqual((few[0], few[-1]), (points[0], points[-1]))
        self.assertIn([1234, -9.0], few)
        self.assertIn([3210, 7.0], few)


class Pull(unittest.TestCase):
    def test_only_known_numbers_reach_the_site(self):
        raw = b'{"points":[[1,0.0],[2,-1.5]],"orders":3,"balance":5000}'
        self.assertEqual(json.loads(quant_pull.good(raw)), {"points": [[1, 0.0], [2, -1.5]], "orders": 3})

    def test_broken_answer_is_refused(self):
        for raw in (b"", b"<html>", b"{}", b'{"points":[[1,0]],"orders":1}', b'{"points":[[2,0],[1,0]],"orders":1}', b'{"points":[["<b>",0],[1,0]],"orders":1}'):
            with self.assertRaises((ValueError, KeyError, TypeError)):
                quant_pull.good(raw)


if __name__ == "__main__":
    unittest.main()
