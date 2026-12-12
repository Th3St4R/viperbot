import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bot
import providers as api


def profile(kind="chat", uid="A"):
    return dict(kind=kind, base=api.DEFAULTS[kind], model="test", uid=uid, key="secret")


class Adapters(unittest.TestCase):
    def test_formats(self):
        cases = [
            ("chat", "/chat/completions", "messages", "Authorization",
             {"choices": [{"message": {"content": "ok"}}]}),
            ("responses", "/responses", "input", "Authorization",
             {"output": [{"type": "message", "content": [{"type": "output_text", "text": "ok"}]}]}),
            ("claude", "/messages", "messages", "x-api-key",
             {"content": [{"type": "text", "text": "ok"}]}),
            ("gemini", "/models/test:generateContent", "contents", "x-goog-api-key",
             {"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})]
        for kind, path, field, header, response in cases:
            with self.subTest(kind=kind), patch("providers.request", return_value=response) as req:
                self.assertEqual(api.generate(profile(kind), "test",
                                 [{"role": "user", "content": "hi"}], "brief"), "ok")
                url, body, headers = req.call_args.args
                self.assertEqual(url, api.DEFAULTS[kind] + path)
                self.assertNotIn("max_output_tokens",body)
                self.assertNotIn("max_completion_tokens",body)
                self.assertNotIn("maxOutputTokens",body.get("generationConfig",{}))
                self.assertEqual(body.get("max_tokens"),4096 if kind=="claude" else None)
                self.assertIn(field, body)
                self.assertIn(header, headers)
                self.assertIn("brief", str(body))
                self.assertNotIn("secret", url + str(body))

    def test_urls(self):
        self.assertEqual(api.base_url("chat", "https://example.org/v1/chat/completions/"),
                         "https://example.org/v1")
        for url in ["http://example.org", "https://a:b@host", "https://example.org?key=x"]:
            with self.assertRaises(ValueError):
                api.base_url("chat", url)

    def test_chunks(self):
        text = "سلام\n🌍" * 2500
        parts = list(bot.chunks(text))
        self.assertEqual("".join(parts), text)
        self.assertTrue(all(len(v.encode("utf-16-le")) <= 8192 for v in parts))

    @patch("providers.request", return_value={"error": "secret"})
    def test_missing_answer(self, req):
        with self.assertRaises(api.Error) as caught:
            api.generate(profile(), "test", [])
        self.assertNotIn("secret", str(caught.exception))


class Chat(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.config = base / "config"
        self.config.write_text(json.dumps({"one": profile(), "two": profile(uid="B")}))
        self.b = bot.Bot("token", 42, base / "state")
        self.enterContext(patch("bot.CONFIG", self.config))
        self.tg = self.enterContext(patch("bot.request"))
        self.ai = self.enterContext(patch("bot.generate", return_value="reply"))

    def msg(self, text, user=42, kind="private"):
        self.b.handle({"chat": {"type": kind, "id": user}, "from": {"id": user}, "text": text})

    def test_access(self):
        self.msg("test", 13)
        self.msg("test", kind="group")
        self.ai.assert_not_called()
        self.tg.assert_not_called()

    def test_history(self):
        self.msg(bot.PROMPT)
        self.msg("brief")
        self.msg("hello")
        self.b = bot.Bot("token", 42, self.b.path)
        self.msg("next")
        self.assertEqual(len(self.ai.call_args.args[2]), 3)
        self.assertIn("User style:\nbrief", self.ai.call_args.args[3])
        self.msg(bot.NEW)
        self.assertEqual(self.b.state["history"], [])
        self.assertNotIn("secret", self.b.path.read_text())

    def test_switch(self):
        self.msg("hello")
        self.msg(bot.SERVICE)
        self.msg("🔹 two")
        self.assertEqual(self.b.state["uid"], "B")
        self.assertFalse(self.b.state["history"])

    def test_rotation(self):
        self.msg("private")
        self.config.write_text(json.dumps({"one": profile(uid="new")}))
        self.msg("private again")
        self.ai.assert_called_once()
        self.msg(bot.SERVICE)
        self.msg("🔹 one")
        self.assertEqual(self.b.state["uid"], "new")
        self.assertFalse(self.b.state["history"])

    @patch("bot.models", side_effect=api.Error("offline"))
    def test_manual(self, models):
        self.msg(bot.MODEL)
        self.msg(bot.MANUAL)
        self.msg("org/my-model")
        self.msg(bot.TEST)
        self.assertEqual(self.ai.call_args.args[1], "org/my-model")
        self.assertFalse(self.b.state["history"])

    def test_failure(self):
        self.ai.side_effect = api.Error("offline")
        with self.assertRaises(api.Error):
            self.msg("hi")
        self.assertFalse(self.b.state["history"])
