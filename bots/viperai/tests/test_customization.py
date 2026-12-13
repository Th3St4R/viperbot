import os, json, unittest, urllib.error
from unittest.mock import patch
import bot, store, test_store
from test_commerce import pick


class Customization(unittest.TestCase):
    setUp = test_store.Tests.setUp
    act = test_store.Tests.act

    def change(self, ref, text):
        self.act(1, "designedit:" + ref)
        pending = self.act(1, text=text)
        return self.act(1, pick(pending, "designsave:"))

    def test_all_editors_render(self):
        for lang in ("fa", "en"):
            for name in store.UI_ITEMS:
                jobs = self.act(1, f"designitem:{lang}:{name}")
                self.assertIn(
                    store.UI_ITEMS[name][2 if lang == "fa" else 3],
                    [j["text"] for _, j in jobs],
                )
                for _, job in jobs:
                    self.assertTrue(job["text"].strip())
                    for row in job.get("reply_markup", {}).get("inline_keyboard", []):
                        for b in row:
                            self.assertLessEqual(len(b["callback_data"].encode()), 64)
                            self.assertIn(
                                b.get("style"), (None, "success", "primary", "danger")
                            )

    def test_partial_and_default(self):
        original = store.UI_ITEMS["welcome"][2]
        self.assertIn(original, [j["text"] for _, j in self.act(1, "welcome")])
        self.act(1, "designfind:fa:welcome")
        self.act(1, text="viperai")
        pending = self.act(1, text="Viper Ping")
        self.assertEqual(self.act(2, "home")[0][1]["text"], original)
        jobs = self.act(1, pick(pending, "designsave:"))
        self.assertIn(original, [j["text"] for _, j in jobs])
        self.assertEqual(
            self.act(2, "home")[0][1]["text"], original.replace("viperai", "Viper Ping")
        )
        self.act(1, "designreset:fa:welcome:yes")
        self.assertEqual(self.act(2, "home")[0][1]["text"], original)

    def test_product_and_premium(self):
        self.act(1, "details:1")
        self.act(1, text="📦 Test 📦")
        self.act(1, "designpick:fa:details1:1")
        msg = {
            "chat": {"type": "private", "id": 1},
            "from": {"id": 1},
            "text": "🚀",
            "entities": [
                {
                    "type": "custom_emoji",
                    "offset": 0,
                    "length": 2,
                    "custom_emoji_id": "123",
                }
            ],
        }
        with self.s.db:
            jobs = self.b.handle({"message": msg})
        self.act(1, pick(jobs, "designsave:"))
        self.assertEqual(self.s.one("select details from product")[0], "📦 Test 🚀")
        self.act(1, "designfind:fa:details1")
        self.act(1, text="Test")
        jobs = self.act(1, text="بلندتر")
        self.act(1, pick(jobs, "designsave:"))
        card = self.act(2, "p:1")[0][1]
        e = card["entities"][0]
        self.assertEqual(e["custom_emoji_id"], "123")
        self.assertEqual(e["offset"], bot.units(card["text"].split("🚀")[0]))
        self.act(1, "designreset:fa:details1:yes")
        self.assertEqual(self.s.one("select details from product")[0], "details")

    def test_access_and_colors(self):
        self.act(2, "designcolor:fa:shop:danger")
        self.assertFalse(self.s.setting("ui:fa:shop"))
        self.change("fa:shop", "محصولات")
        self.act(1, "designcolor:fa:shop:danger")
        btn = self.act(2, "home")[0][1]["reply_markup"]["inline_keyboard"][0][0]
        self.assertEqual(
            (btn["text"], btn["style"], btn["callback_data"]),
            ("محصولات", "danger", "shop"),
        )
        self.assertIn("Shop", str(self.act(2, "en")))
        self.act(1, "designcolor:en:shop:default")
        self.assertNotIn(
            "style", self.act(2, "home")[0][1]["reply_markup"]["inline_keyboard"][0][0]
        )

    def test_template(self):
        self.act(1, "designedit:fa:product")
        self.assertNotIn("designsave", str(self.act(1, text="no fields")))
        self.change("fa:product", "{price}\n{product}\n{sold} / {stock}{tiers}")
        self.assertTrue(self.act(2, "p:1")[0][1]["text"].startswith("$1.50"))
        self.change("fa:wallet_text", "اعتبار {balance}")
        self.assertIn("اعتبار $0.00", str(self.act(2, "wallet")))

    def setup_invoice(self):
        self.s.run(
            "create table queue(id integer primary key,method text,payload blob)"
        )
        self.act(1, "ratio")
        self.act(1, text="80")
        quote = self.act(2, "qty:1:150:1")
        jobs = self.act(2, pick(quote, "pay:star:"))
        with self.s.db:
            bot.queue_results(self.s, jobs)
        return self.s.one("select * from queue")

    def test_invoice_rejection_releases_stock(self):
        job = self.setup_invoice()
        err = urllib.error.HTTPError("", 400, "Bad Request", {}, None)
        with patch.dict(os.environ, ADMIN_ID="1"), patch("bot.api", side_effect=err):
            bot.dispatch("fake", self.s, job)
        self.assertEqual(self.s.available(1), 2)
        self.assertEqual(self.s.one("select status from orders")[0], "expired")
        self.assertIn(
            "ارسال نشد",
            json.loads(self.s.box.decrypt(self.s.one("select payload from queue")[0]))[
                "text"
            ],
        )

    def test_approval_and_success(self):
        job = self.setup_invoice()
        with patch("bot.api") as api:
            bot.dispatch("fake", self.s, job)
            self.assertNotIn("_after_invoice", api.call_args.kwargs)
            inv = api.call_args.kwargs
        q = dict(invoice_payload=inv["payload"], currency="XTR", total_amount=120)
        with self.s.db:
            jobs = self.b.handle(
                {"pre_checkout_query": dict(q, id="abc", **{"from": {"id": 2}})}
            )
            jid = bot.queue_results(self.s, jobs)
        with patch("bot.api") as api:
            bot.dispatch(
                "fake", self.s, self.s.one("select * from queue where id=?", jid)
            )
            api.assert_called_once_with(
                "fake", "answerPreCheckoutQuery", pre_checkout_query_id="abc", ok=True
            )
        self.assertFalse(self.s.delivery(2, inv["payload"]))
        update = {
            "message": {
                "chat": {"type": "private", "id": 2},
                "from": {"id": 2},
                "successful_payment": dict(q, telegram_payment_charge_id="tx1"),
            }
        }
        with self.s.db:
            self.assertIn("code1", str(self.b.handle(update)))
            self.assertEqual(self.b.handle(update), [])
