import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bot
from agent import Work, table
from providers import Error


def action(tool, **args):
    return json.dumps(dict(tool=tool, args=args))


class Assistant(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        config = Path(temp) / "config"
        config.write_text(json.dumps({name: dict(uid=name, model="test", kind="chat")
                                      for name in ("alpha", "beta")}))
        self.enterContext(patch("bot.CONFIG", config))
        self.enterContext(patch("bot.request"))
        self.generate = self.enterContext(patch("bot.generate"))
        self.upload = self.enterContext(patch("bot.deliver"))
        self.receive = self.enterContext(patch("bot.receive", return_value={
            "name": "table.csv", "text": 'client,cost\na,۲۵۰\nb,۹۰\na,"۱٬۰۰۰"\n'}))
        self.bot = bot.Bot("fake", 7, Path(temp) / "state")
        self.msg("/start")

    def msg(self, text="", **extra):
        self.bot.handle({"from": {"id": 7}, "chat": {"type": "private", "id": 7},
                         "text": text, **extra})

    def test_from_attachment_to_delivery(self):
        self.generate.side_effect = [action("table", column="cost", group="client"),
                                     action("file", name="result.csv", content="a,1250\nb,90"), "ok"]
        self.msg(document={"file_id": "id"}, caption="جمع بزن")
        self.assertIn("1250", self.generate.call_args.args[2][2]["content"])
        self.assertEqual(self.upload.call_args.args[2:], ("result.csv", "a,1250\nb,90"))
        self.msg(bot.NEW)
        self.assertNotIn("doc", self.bot.state)

    def test_memory_approval(self):
        self.generate.side_effect = [action("remember", note="short replies"), "ok", "hi"]
        self.msg("use short replies")
        self.assertFalse(self.bot.state.get("notes"))
        self.msg(bot.ACCEPT)
        self.msg(bot.NEW)
        self.bot = bot.Bot("fake", 7, self.bot.path)
        self.msg("next")
        self.assertIn("short replies", self.generate.call_args.args[3])
        self.msg(bot.MEMORY)
        self.msg(bot.FORGET)
        self.msg(bot.CONFIRM)
        self.assertFalse(self.bot.state["notes"])

    def test_isolation_and_completion(self):
        self.generate.side_effect = [action("task", title="private task"), "ok",
                                     "welcome", action("done", id=1), "done"]
        self.msg("add")
        self.msg(bot.SERVICE)
        self.msg("🔹 beta")
        self.msg("hi")
        self.assertNotIn("private task", str(self.generate.call_args))
        self.msg(bot.SERVICE)
        self.msg("🔹 alpha")
        self.assertEqual(self.bot.state["tasks"]["1"], "private task")
        self.msg("finish")
        self.assertEqual(self.bot.state["tasks"], {})

    def test_no_partial_mutation(self):
        self.generate.side_effect = [action("task", title="sample"), Error("offline")]
        with self.assertRaises(Error):
            self.msg("add")
        self.assertNotIn("tasks", self.bot.state)

    def test_action_limit(self):
        self.generate.return_value = action("read")
        with self.assertRaises(Error):
            self.msg("loop")
        self.assertEqual(self.generate.call_count, 2)

    def test_distinct_action_limit(self):
        self.generate.side_effect = [action("read", start=i) for i in range(6)]
        with self.assertRaises(Error):
            self.msg("loop")
        self.assertEqual(self.generate.call_count, 6)

    def test_no_execution_or_unsafe_names(self):
        work = Work(self.bot.state)
        for tool, args in [("shell", {}), ("file", dict(name="../x.py", content="1"))]:
            with self.assertRaises(ValueError):
                work.act(tool, args)

    def test_direct_export(self):
        self.generate.side_effect = [action("table", column="cost", group="client", export=True), "ok"]
        self.msg(document={"file_id": "id"}, caption="جمع بزن و فایل بده")
        self.assertEqual(self.upload.call_args.args[2:], ("totals.csv", "group,sum\r\na,1250\r\nb,90\r\n"))

    def test_numbers(self):
        with self.assertRaises(ValueError):
            table(dict(name="x.csv", text="a\n2\ninvalid"), "a")
        result = table(dict(name="x.tsv", text="a\n0.1\n0.2"), "a")
        self.assertEqual(result["sums"], {"total": "0.3"})

    def test_unauthorized_attachment(self):
        self.bot.handle({"from": {"id": 9}, "chat": {"type": "private", "id": 9},
                         "document": {"file_id": "id"}})
        self.receive.assert_not_called()
