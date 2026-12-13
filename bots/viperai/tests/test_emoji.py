import unittest
from bot import Bot, plain_fallback, units
from store import Store, Fernet


class EmojiTests(unittest.TestCase):
    def setUp(self):
        self.db = Store(":memory:", Fernet.generate_key())
        self.addCleanup(self.db.db.close)
        self.bot = Bot(self.db, 1)
        self.click("create")

    def click(self, action, uid=1):
        m = {"chat": {"type": "private", "id": uid}}
        with self.db.db:
            jobs = self.bot.handle({"callback_query": {
                "message": m, "from": {"id": uid}, "data": action,
            }})
        return jobs[-1][1]

    def enter(self, text, *icons):
        entities = []
        for i, icon in enumerate(icons):
            entities.append(dict(type="custom_emoji", custom_emoji_id=str(i+100),
                                 offset=units(text[:text.index(icon)]), length=units(icon)))
        m = {"chat": {"type": "private", "id": 1}, "from": {"id": 1},
             "text": text, "entities": entities}
        with self.db.db:
            return self.bot.handle({"message": m})[-1][1]

    def symbols(self, payload):
        data = payload["text"].encode("utf-16-le")
        return [data[2*e["offset"]:2*(e["offset"]+e["length"])].decode("utf-16-le")
                for e in payload["entities"]]

    def test_shortcut(self):
        self.assertIn("دسته", self.enter("🤖 | ChatGpt plus 1 month ( full warranty )", "🤖")["text"])
        self.assertIn("سنت", self.enter("AI/ChatGPT")["text"])
        self.assertIn("سنت", self.enter("oops")["text"])
        self.assertIn("توضیحات", self.enter("۱۵۰۰")["text"])
        self.assertIsNone(self.db.one("select id from product"))
        self.assertEqual(self.symbols(self.enter("ضمانت 🔥", "🔥")), ["🤖", "🔥"])
        self.assertEqual(self.symbols(self.click("p:1", 2)), ["🤖", "🔥"])
        btn = self.click("cat:1", 2)["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(btn["icon_custom_emoji_id"], "100")
        self.assertNotIn("🤖", btn["text"])
        self.click("load:1")
        self.enter("code")
        self.assertEqual(self.symbols(self.click("qty:1:1500:1", 2)), ["🤖"])

    def test_nested_and_edit(self):
        msg = "  🎁 AI/💎 Team | 🧑‍💻 Plus | 200 | ✅ فارسی | 🔥  "
        self.enter(msg, "🎁", "💎", "🧑‍💻", "✅", "🔥")
        payload = self.click("p:1", 2)
        self.assertEqual(self.symbols(payload), ["🎁", "💎", "🧑‍💻", "✅", "🔥"])
        self.assertEqual(self.click("shop", 2)["reply_markup"]["inline_keyboard"][0][0]["icon_custom_emoji_id"], "100")
        self.assertEqual(self.symbols(self.click("rename:1")), ["🧑‍💻"])
        self.enter("New ⭐", "⭐")
        self.click("details:1")
        self.enter("plain")
        self.assertEqual(self.symbols(self.click("p:1", 2)), ["🎁", "💎", "⭐"])
        self.assertTrue(plain_fallback(payload))
        self.assertFalse(plain_fallback(payload))
        self.assertIn("✅", payload["text"])

    def test_welcome(self):
        self.click("welcome")
        self.assertEqual(self.symbols(self.enter("سلام 👋", "👋")), ["👋"])
        self.assertEqual(self.symbols(self.click("home", 2)), ["👋"])
        self.click("label:shop")
        self.enter("⭐ فروشگاه", "⭐")
        btn = self.click("home", 2)["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(btn["text"], "فروشگاه")
        self.assertTrue(plain_fallback({"reply_markup":{"inline_keyboard":[[btn]]}}))
        self.assertNotIn("icon_custom_emoji_id", btn)

    def test_cancel(self):
        self.enter("AI | Demo")
        self.click("home")
        self.enter("150")
        self.assertIsNone(self.db.one("select id from product"))
