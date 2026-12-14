import unittest
import test_store
import bot
from test_commerce import pick


def spans(payload, kind):
    data = payload["text"].encode("utf-16-le")
    return [
        data[e["offset"] * 2 : (e["offset"] + e["length"]) * 2].decode("utf-16-le")
        for e in payload.get("entities", [])
        if e["type"] == kind
    ]


class Alerts(unittest.TestCase):
    setUp = test_store.Tests.setUp
    act = test_store.Tests.act

    def admin(self, action, value):
        self.act(1, action)
        return self.act(1, text=value)

    def customer(self, jobs, uid=2):
        return [j for _, j in jobs if j["chat_id"] == uid]

    def edit(self, item, text, symbol):
        self.act(1, "designedit:fa:" + item)
        msg = {
            "chat": {"type": "private", "id": 1},
            "from": {"id": 1},
            "text": text,
            "entities": [
                dict(
                    type="custom_emoji",
                    offset=bot.units(text[: text.index(symbol)]),
                    length=bot.units(symbol),
                    custom_emoji_id="876543",
                )
            ],
        }
        with self.s.db:
            jobs = self.b.handle({"message": msg})
        self.act(1, pick(jobs, "designsave:"))
        return jobs[0][1]

    def test_price(self):
        self.admin("price:1", "12.69")
        self.act(2, "watch:1")
        self.act(2, "news")
        self.act(3, "en")
        self.act(3, "news")
        self.act(4, "home")
        self.admin("toman", "300000")
        jobs = self.admin("price:1", "11.71")
        self.assertEqual(len(self.customer(jobs)), 1)
        self.assertFalse(self.customer(jobs, 4))
        payload = self.customer(jobs)[0]
        self.assertEqual(spans(payload, "strikethrough"), ["$12.69"])
        self.assertIn("$11.71 (≈ 3,513,000 تومان)", spans(payload, "bold"))
        self.assertIn("8٪ ارزان‌تر", payload["text"])
        self.assertIn("8% off", self.customer(jobs, 3)[0]["text"])
        self.assertEqual(pick(jobs, "p:"), "p:1")
        for value in ("11.71", "15"):
            self.assertFalse(self.customer(self.admin("price:1", value)))

    def test_stock(self):
        self.act(2, "news")
        self.act(1, "choosemethod:1:manual")
        self.edit("category1", "🧠 AI", "🧠")
        self.edit("name1", "🐍 Plus", "🐍")
        self.edit("alertbuy", "🛒 سفارش", "🛒")
        preview = self.edit("available", "سلام 😎\n{product}\n{price} · {stock}", "😎")
        self.assertIn("😎", spans(preview, "custom_emoji"))
        jobs = self.admin("number:1", "۳۰")
        payload = self.customer(jobs)[0]
        self.assertEqual(spans(payload, "custom_emoji"), ["😎", "🧠", "🐍"])
        self.assertIn("30", payload["text"])
        buy = payload["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(
            (buy["text"], buy["icon_custom_emoji_id"], buy["callback_data"]),
            ("سفارش", "876543", "p:1"),
        )
        self.assertFalse(self.customer(self.admin("number:1", "35")))
        self.assertFalse(self.customer(self.admin("number:1", "0")))
        self.assertEqual(len(self.customer(self.admin("load:1", "5"))), 1)

    def test_custom_price(self):
        self.act(2, "news")
        self.edit("drop", "🔥 ویژه\n{product}\n{price} {percent} {old}", "🔥")
        payload = self.customer(self.admin("price:1", "1.20"))[0]
        self.assertEqual(spans(payload, "strikethrough"), ["$1.50"])
        self.assertEqual(spans(payload, "custom_emoji"), ["🔥"])
        self.assertNotIn("تومان", payload["text"])
        self.assertTrue(bot.plain_fallback(payload))
        self.assertEqual(spans(payload, "strikethrough"), ["$1.50"])
        self.assertFalse(spans(payload, "custom_emoji"))
        self.assertNotIn(
            "designsave", str(self.admin("designedit:fa:drop", "{product} {price}"))
        )

    def test_management(self):
        menu = self.act(1, "admin")
        shortcut = self.act(1, pick(menu, "alertsettings"))
        self.assertIn("designitem:fa:available", str(shortcut))
        self.assertIn("designitem:fa:alertbuy", str(shortcut))
        self.assertNotIn("designitem:", str(self.act(2, "alertsettings")))
        self.edit("subs_btn", "🔔 سرویس‌ها", "🔔")
        btn = self.act(2, "orders")[0][1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(btn["icon_custom_emoji_id"], "876543")
        self.assertEqual(btn["callback_data"], "subscriptions")
        self.edit("category1", "📁 دسته", "📁")
        first = self.act(2, "shop")[0][1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(first["text"], "دسته")
        self.assertIn("Test", str(self.act(2, first["callback_data"])))

    def test_hidden_and_blocked(self):
        self.act(2, "news")
        self.act(3, "news")
        self.s.save("blocked:3", "1")
        self.act(1, "toggle:1")
        self.act(1, "choosemethod:1:manual")
        self.assertFalse(self.customer(self.admin("load:1", "4")))
        jobs = self.act(1, "toggle:1")
        self.assertEqual(len(self.customer(jobs)), 1)
        self.assertFalse(self.customer(jobs, 3))
        self.act(1, "toggle:1")
        self.assertFalse(self.customer(self.act(1, "toggle:1")))

    def test_scheduled_warning_preserves_product_emoji(self):
        import json
        from unittest.mock import patch

        self.edit("category1", "🧠 هوش مصنوعی", "🧠")
        self.edit("name1", "🤖 ChatGPT plus", "🤖")
        self.edit("stock_warning", "📦 هشدار\n{product} · {stock}", "📦")
        self.edit("stock_manage", "🚀 مدیریت", "🚀")
        self.s.run("create table queue(method,payload)")
        self.s.save("flag:backup","0")
        with patch.dict(bot.os.environ, ADMIN_ID="1"):
            bot.maintenance(self.s)
            self.s.save("maintenance","0")
            bot.maintenance(self.s)
        jobs = self.s.run("select payload from queue").fetchall()
        self.assertEqual(len(jobs),1)
        payload = json.loads(self.s.box.decrypt(jobs[0][0]))
        self.assertEqual(payload["chat_id"],1)
        self.assertEqual(spans(payload,"custom_emoji"),["📦","🧠","🤖"])
        self.assertIn("ChatGPT plus · 2", payload["text"])
        btn = payload["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(btn["callback_data"],"manage:1")
        self.assertEqual(btn["icon_custom_emoji_id"],"876543")
        self.assertTrue(bot.plain_fallback(payload))
        self.assertNotIn("icon_custom_emoji_id",btn)
        self.assertEqual(spans(payload,"custom_emoji"),["📦","🧠","🤖"])

    def test_private_stock_preview(self):
        self.act(2, "watch:1")
        self.act(3, "news")
        self.edit("name1", "🤖 ChatGPT plus", "🤖")
        jobs = self.act(1,pick(self.act(1,"manage:1"),"stockpreview:"))
        self.assertEqual([p["chat_id"] for _,p in jobs],[1,1,1])
        for _, payload in jobs[1:]:
            self.assertEqual(spans(payload,"custom_emoji"),["🤖"])
        self.assertEqual(pick(jobs,"p:"),"p:1")
        self.assertEqual(pick(jobs,"manage:"),"manage:1")
        self.assertNotIn("manage:1",str(self.act(2,"stockpreview:1")))
        self.assertFalse(self.s.setting("warn:1"))
