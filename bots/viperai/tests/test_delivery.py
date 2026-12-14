import json, unittest
import test_store
import test_commerce
from test_commerce import pick
from store import UI_ITEMS


class Delivery(unittest.TestCase):
    setUp = test_store.Tests.setUp
    act = test_store.Tests.act
    approval = test_commerce.Shop.approval
    paid = test_commerce.Shop.paid

    def stock(self, kind, data="2"):
        self.s.run("update users set balance=500 where uid=2")
        self.act(1, "choosemethod:1:" + kind)
        self.assertEqual(self.s.method(1), kind)
        self.act(1, "load:1")
        self.act(1, text=data)

    def pay(self, quote):
        jobs = self.act(2, pick(quote, "pay:wallet"))
        return self.s.one("select id from orders")[0], jobs

    def test_invite(self):
        self.stock("email")
        self.assertIn("ایمیل", str(self.act(2, "qty:1:150:1")))
        self.assertNotIn("pay:", str(self.act(2, text="a@example.org pass")))
        quote = self.act(2, text="a@example.org")
        self.assertIn("a@example.org", str(quote))
        self.assertNotIn("a@example.org", self.s.one("select data from drafts")[0])
        oid, jobs = self.pay(quote)
        self.assertIn("انتظار", str(jobs))
        self.assertEqual(self.s.delivery(2, oid), [])
        self.assertIn(oid, str(self.act(1, "waiting")))
        self.assertNotIn("a@example.org", str(self.act(2, "inspect:" + oid)))
        self.assertIn("a@example.org", str(self.act(1, "inspect:" + oid)))
        self.act(1, "complete:" + oid)
        confirmation = pick(self.act(1, text="sent"), "finish:")
        self.act(2, confirmation)
        self.assertEqual(self.s.delivery(2, oid), [])
        self.act(1, confirmation)
        self.assertIsNone(self.s.fulfillment(oid)["email"])
        self.assertEqual(self.s.delivery(2, oid), ["sent"])
        self.assertNotIn(oid, str(self.act(1, "waiting")))
        self.assertNotIn("sent", str(self.act(1, confirmation)))
        self.assertIn("sent", str(self.act(2, "codes:" + oid)))

    def test_self_stars(self):
        self.stock("self")
        self.s.save("ratio", "80")
        self.act(2, "qty:1:150:1")
        quote = self.act(2, text="me@example.org")
        inv = self.act(2, pick(quote, "pay:star:"))[0][1]
        q = dict(
            currency="XTR",
            invoice_payload=inv["payload"],
            total_amount=inv["prices"][0]["amount"],
        )
        oid = self.s.one("select id from orders")[0]
        self.assertNotIn("me@example.org", str(self.act(1, "inspect:" + oid)))
        self.assertTrue(self.approval(q))
        self.s.set_method(1, "legacy")
        self.paid(q)
        self.assertEqual(self.s.fulfillment(oid)["state"], "waiting")
        self.assertNotIn("finish:", str(self.act(1, "complete:" + oid)))
        self.assertNotIn("finish:", str(self.act(1, text="http://example.org")))
        link = "https://example.org/activate"
        self.act(1, pick(self.act(1, text=link), "finish:"))
        self.assertEqual(self.s.delivery(2, oid), [link])
        self.assertEqual(self.s.delivery(1, oid), [])

    def test_account(self):
        self.stock("account", "invalid")
        self.assertEqual(self.s.available(1), 0)
        self.stock("account", "new@example.org|initial123")
        oid, jobs = self.pay(self.act(2, "qty:1:150:1"))
        secrets = [j for _, j in jobs if "initial123" in str(j)]
        self.assertEqual(len(secrets), 1)
        self.assertTrue(secrets[0]["protect_content"])
        self.assertEqual(secrets[0]["chat_id"], 2)
        self.s.set_method(1, "legacy")
        self.assertEqual(self.s.available(1), 2)
        self.assertIn("initial123", str(self.act(2, "codes:" + oid)))
        self.assertNotIn("initial123", str(self.act(1, "codes:" + oid)))

    def test_stock_partition(self):
        self.stock("key", "gift123")
        quote = self.act(2, "qty:1:150:1")
        self.stock("link", "http://example.org")
        self.assertEqual(self.s.available(1), 0)
        self.stock("link", "https://example.org/gift")
        self.act(2, pick(quote, "pay:wallet"))
        self.assertFalse(self.s.one("select id from orders"))
        oid, jobs = self.pay(self.act(2, "qty:1:150:1"))
        self.assertIn("https://example.org/gift", str(jobs))
        self.s.set_method(1, "key")
        self.assertEqual(self.s.available(1), 1)
        self.assertNotIn("gift123", str(jobs))

    def test_manual(self):
        self.stock("manual")
        oid, jobs = self.pay(self.act(2, "qty:1:150:1"))
        self.assertEqual(self.s.fulfillment(oid)["state"], "waiting")
        self.assertFalse(self.s.delivery(2, oid))
        self.assertIn(oid, str(self.act(2, "orders")))

    def test_hide_sales(self):
        for lang in ("fa", "en"):
            self.act(2, lang)
            self.s.save(
                "ui:" + lang + ":product",
                json.dumps(
                    {"text": "TestCard {product}\nSold {sold}\n{price} {stock}{tiers}"}
                ),
            )
            page = str(self.act(2, "p:1"))
            self.assertIn("TestCard", page)
            self.assertNotIn("Sold", page)
        self.assertNotIn("{sold}", str(UI_ITEMS["product"]))

    def test_correct_email(self):
        self.stock("email")
        self.act(2, "qty:1:150:1")
        old = self.act(2, text="a@example.org")
        self.act(2, pick(old, "editemail:"))
        new = self.act(2, text="b@example.org")
        self.act(2, pick(old, "pay:wallet"))
        self.assertFalse(self.s.one("select id from orders"))
        oid, _ = self.pay(new)
        self.assertIn("b@example.org", str(self.act(1, "inspect:" + oid)))

    def test_custom_emoji_survives(self):
        from bot import StoreUI, units

        old = "{product}\n🔥 Sold {sold}\n📦 {stock} {price}{tiers}"
        icon = dict(
            type="custom_emoji",
            offset=units(old.split("📦")[0]),
            length=2,
            custom_emoji_id="123",
        )
        self.s.save("ui:fa:product", json.dumps(dict(text=old, icons=[icon])))
        rendered = StoreUI(self.s, False).current("product")
        self.assertEqual(rendered.icons[0]["offset"], units("{product}\n"))

    def test_existing_product_editor(self):
        title = self.s.one("select name from product where id=1")[0]
        self.assertNotIn("methods:", str(self.act(2, "p:1")))
        self.assertEqual(pick(self.act(1, "p:1"), "methods:"), "methods:1")
        self.act(2, "choosemethod:1:email")
        self.assertEqual(self.s.method(1), "legacy")
        with self.s.db:
            oid = self.s.reserve(2, 1, 1, 150)
            self.s.run("update product set active=0 where id=1")
        manage = pick(self.act(1, "inventory"), "manage:")
        card = self.act(1, manage)
        menu = self.act(1, pick(card, "methods:"))
        self.assertIn(title, menu[0][1]["text"])
        result = self.act(1, pick(menu, "choosemethod:1:email"))
        self.assertIn("ذخیره شد", result[0][1]["text"])
        self.assertIn("ظرفیت", result[0][1]["text"])
        self.assertEqual(self.s.method(1), "email")
        self.assertEqual(self.s.available(1), 0)
        self.assertEqual(self.s.one("select active from product where id=1")[0], 0)
        with self.s.db:
            self.s.settle(2, oid, 150, "original")
        self.assertEqual(self.s.delivery(2, oid), ["code1"])
        menu = self.act(1, pick(self.act(1, manage), "methods:"))
        self.act(1, pick(menu, "choosemethod:1:legacy"))
        self.assertEqual(self.s.available(1), 1)

    def test_quick_completion(self):
        self.stock("email")
        self.act(2, "qty:1:150:1")
        oid, _ = self.pay(self.act(2, text="a@example.org"))
        card = self.act(1, "inspect:" + oid)
        self.assertIn("✅ تکمیل سفارش", str(card))
        preview = self.act(1, pick(card, "complete:"), text="a@example.org")
        self.assertNotIn("a@example.org", str(preview))
        self.assertEqual(self.s.fulfillment(oid)["state"], "waiting")
        confirm = pick(preview, "finish:")
        jobs = self.act(1, confirm)
        notices = [j for _, j in jobs if j["chat_id"] == 2]
        self.assertEqual(len(notices), 1)
        message = notices[0]["text"]
        self.assertEqual(message, preview[-1][1]["text"])
        self.assertIn("تکمیل شد", message)
        self.assertIn(oid, message)
        self.assertIn("Test", message)
        self.assertEqual(self.s.delivery(2, oid), [message])
        self.assertFalse(any(j["chat_id"] == 2 for _, j in self.act(1, confirm)))
        self.assertNotIn("finish:", str(self.act(1, "complete:" + oid)))

    def test_custom_completion(self):
        self.stock("manual")
        oid, _ = self.pay(self.act(2, "qty:1:150:1"))
        shortcut = pick(self.act(1, "waiting"), "designitem:fa:completion_notice")
        editor = self.act(1, shortcut)
        self.act(1, pick(editor, "designedit:"))
        msg = {
            "chat": {"type": "private", "id": 1}, "from": {"id": 1},
            "text": "🎉 انجام شد",
            "entities": [{"type": "custom_emoji", "offset": 0, "length": 2, "custom_emoji_id": "123"}],
        }
        with self.s.db:
            jobs = self.b.handle({"message": msg})
        self.act(1, pick(jobs, "designsave:"))
        preview = self.act(1, "complete:" + oid)
        jobs = self.act(1, pick(preview, "finish:"))
        notice = next(j for _, j in jobs if j["chat_id"] == 2)
        self.assertEqual(notice["text"], msg["text"])
        self.assertEqual(notice["entities"], msg["entities"])
        self.assertEqual(self.act(2, "codes:" + oid)[0][1]["entities"], msg["entities"])

    def test_completion_language_and_cancel(self):
        self.stock("manual")
        oid, _ = self.pay(self.act(2, "qty:1:150:1"))
        self.act(2, "en")
        preview = self.act(1, "complete:" + oid)
        self.assertIn("Your order is complete", str(preview))
        self.act(1, "inspect:" + oid)
        self.act(1, pick(preview, "finish:"))
        self.assertEqual(self.s.fulfillment(oid)["state"], "waiting")
