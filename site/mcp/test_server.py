import json
import re
import tempfile
import unittest
from email.message import Message
from pathlib import Path

import server as s
from facts import HAVE, LACK, PROJECTS

META = {"io.modelcontextprotocol/protocolVersion": s.MODERN, "io.modelcontextprotocol/clientCapabilities": {}}


def ask(method, params=None, headers=None, meta=META, **extra):
    params = {**(params or {}), **({"_meta": meta} if meta is not None else {})}
    h = Message()
    base = {"MCP-Protocol-Version": s.MODERN, "Mcp-Method": method, "Mcp-Name": params.get("name")} if meta is not None else {}
    for k, v in {**base, **(headers or {})}.items():
        if v is not None:
            h[k] = v
    return s.handle(json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params, **extra}).encode(), h)


def call(name, **args):
    code, r = ask("tools/call", {"name": name, "arguments": args})
    assert code == 200, r
    return r["result"]


class Protocol(unittest.TestCase):
    def test_modern_client_needs_no_handshake(self):
        code, r = ask("server/discover")
        self.assertEqual(code, 200)
        self.assertEqual(r["result"]["resultType"], "complete")
        self.assertIn(s.MODERN, r["result"]["supportedVersions"])
        code, r = ask("tools/list")
        self.assertEqual({t["name"] for t in r["result"]["tools"]}, {"match_vacancy", "projects", "resume", "demo_account"})
        self.assertGreaterEqual(r["result"]["ttlMs"], 0)

    def test_old_client_with_handshake_still_works(self):
        code, r = ask("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x", "version": "1"}}, meta=None)
        self.assertEqual((code, r["result"]["protocolVersion"]), (200, "2025-06-18"))
        code, r = ask("tools/list", meta=None, headers={"MCP-Protocol-Version": "2025-06-18"})
        self.assertEqual(code, 200)
        self.assertNotIn("resultType", r["result"])
        self.assertEqual(s.handle(b'{"jsonrpc":"2.0","method":"notifications/initialized"}', Message()), (202, None))

    def test_headers_must_match_the_body(self):
        for headers, code in (({"Mcp-Method": "tools/call"}, -32020), ({"Mcp-Method": None}, -32020), ({"MCP-Protocol-Version": None}, -32020),
                              ({"MCP-Protocol-Version": "2025-06-18"}, -32020)):
            status, r = ask("tools/list", headers=headers)
            self.assertEqual((status, r["error"]["code"]), (400, code), headers)
        status, r = ask("tools/call", {"name": "resume"}, headers={"Mcp-Name": "projects"})
        self.assertEqual((status, r["error"]["code"]), (400, -32020))
        self.assertEqual(ask("tools/call", {"name": "resume"}, headers={"Mcp-Name": "=?base64?cmVzdW1l?="})[0], 200)

    def test_unknown_version_lists_supported(self):
        status, r = ask("tools/list", meta={**META, "io.modelcontextprotocol/protocolVersion": "1900-01-01"}, headers={"MCP-Protocol-Version": "1900-01-01"})
        self.assertEqual((status, r["error"]["code"]), (400, -32022))
        self.assertIn(s.MODERN, r["error"]["data"]["supported"])

    def test_garbage_never_breaks_it(self):
        for body in (b"", b"{", b"[]", b"1", b'{"jsonrpc":"2.0","id":null,"method":"ping"}', b'{"jsonrpc":"2.0","id":1,"method":"ping","params":[]}', b"[" * 30000, b"\xff\xfe"):
            status, r = s.handle(body, Message())
            self.assertEqual(status, 400, body[:20])
            self.assertIn("error", r)
        self.assertEqual(ask("resources/list")[0], 404)
        self.assertEqual(ask("tools/call", {"name": "rm"})[1]["error"]["code"], -32602)
        for args in ({}, {"text": 5}, {"text": " "}, {"text": "x" * 12001}, {"text": "x", "path": "/etc"}, {"text": "x", "language": "fr"}):
            self.assertTrue(call("match_vacancy", **args)["isError"], str(args)[:40])

    def test_limit_forgets_after_a_minute(self):
        now = [0.0]
        limit = s.Limit(lambda: now[0])
        self.assertTrue(all(limit.ok("a") for _ in range(s.PER_MINUTE)))
        self.assertFalse(limit.ok("a"))
        self.assertTrue(limit.ok("b"))
        now[0] = 61
        self.assertTrue(limit.ok("a"))


class Facts(unittest.TestCase):
    def match(self, text, language="en"):
        d = call("match_vacancy", text=text, language=language)["structuredContent"]
        return {f["skill"] for f in d["found"]}, set(d["missing"]), d["notes"]

    def test_vacancy(self):
        found, missing, notes = self.match("Junior Python developer. FastAPI, PostgreSQL, Docker, Kubernetes. 2+ years of experience, English B2")
        self.assertEqual(found, {"Python", "FastAPI", "Docker"})
        self.assertEqual(missing, {"PostgreSQL", "Kubernetes"})
        self.assertEqual(len(notes), 2)
        found, missing, notes = self.match("Шукаємо інженера: C/C++, ESP32, мікроконтролери, досвід від 1 року. Компанії вже 12 років", "uk")
        self.assertEqual(found, {"C", "C++", "ESP32", "вбудовані системи"})
        self.assertIn(": 1.", notes[0])

    def test_similar_words_are_not_skills(self):
        for text in ("We go to the office and rest there", "Vitamin C is good, react fast", "JavaScripts-like", "B2B sales, our company is 12 years old", "MySQLite"):
            found, missing, notes = self.match(text)
            self.assertEqual((found - {"JavaScript"}, missing, notes), (set(), set(), []), text)
        self.assertEqual(self.match("Java, JavaScript, C#, .NET")[1], {"Java", "C# / .NET"})
        self.assertEqual(self.match("React, TypeScript, Go, Node.js")[1], {"React", "TypeScript", "Go", "Node.js"})

    def test_every_skill_has_a_proof_and_every_anchor_exists(self):
        for name, _, ids in HAVE:
            self.assertTrue(ids.split() and set(ids.split()) <= set(PROJECTS), name)
        self.assertFalse({h[0] for h in HAVE} & {x[0] for x in LACK})
        self.assertLessEqual(set(s.UK), {h[0] for h in HAVE})
        for page in ("index.html", "uk/index.html"):
            html = (s.HERE / page).read_text(encoding="utf-8")
            for key, p in PROJECTS.items():
                self.assertTrue(f'id="{p.get("at", key)}"' in html, (page, key))

    def test_resume_skills_are_known_here(self):
        html = (s.HERE / "cv/index.html").read_text(encoding="utf-8")
        skills = re.search(r'<dl class="skills">(.*?)</dl>', html, re.S)[1]
        for name in ("Python", "C++", "RabbitMQ", "PyTorch", "Grafana", "ESP32"):
            self.assertIn(name, skills)
        found, missing, _ = self.match(re.sub("<[^>]+>", " ", skills))
        self.assertEqual(missing, set())
        self.assertGreater(len(found), 22)

    def test_resume_is_clean_text(self):
        for language, word in (("en", "Bachelor"), ("uk", "Навички")):
            text = call("resume", language=language)["content"][0]["text"]
            self.assertIn(word, text)
            self.assertNotRegex(text, r"[<>]|&\w+;|@|\+380|uaedler|ualinkedin")

    def test_demo_account_only_percent(self):
        with tempfile.TemporaryDirectory() as d:
            old, s.QUANT = s.QUANT, Path(d) / "q.json"
            try:
                self.assertTrue(call("demo_account")["isError"])
                s.QUANT.write_text('{"points":[[1000000,0.0],[2000000,-3.0],[2600000,2.5]],"orders":7}')
                data = call("demo_account")["structuredContent"]
                self.assertEqual((data["since_start_percent"], data["last_7_days_points"], data["deepest_drop_percent"], data["orders_filled"]), (2.5, 5.5, -3.0, 7))
                self.assertFalse(data["real_money"])
            finally:
                s.QUANT = old


if __name__ == "__main__":
    unittest.main()
