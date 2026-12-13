import os, sqlite3, unittest, tempfile, io, time
from pathlib import Path
from unittest.mock import patch
import test_store, bot
import store as commerce


def pick(jobs, prefix):
    return next(
        b["callback_data"]
        for _, j in jobs
        for row in j.get("reply_markup", {}).get("inline_keyboard", [])
        for b in row
        if b["callback_data"].startswith(prefix)
    )


class Shop(unittest.TestCase):
    setUp = test_store.Tests.setUp
    act = test_store.Tests.act

    def admin(self, key, value):
        self.act(1, key)
        return self.act(1, text=value)

    def star(self, amount="5"):
        self.admin("ratio", "80")
        self.act(2, "topup")
        draft = self.act(2, text=amount)
        inv = self.act(2, pick(draft, "pay:star:"))[0][1]
        q = dict(
            currency="XTR",
            invoice_payload=inv["payload"],
            total_amount=inv["prices"][0]["amount"],
        )
        return q

    def approval(self, q, user=2):
        with self.s.db:
            return self.b.handle(
                {"pre_checkout_query": dict(q, id="a", **{"from": {"id": user}})}
            )[0][1]["ok"]

    def paid(self, q, charge="tg1"):
        with self.s.db:
            return self.b.handle(
                {
                    "message": {
                        "chat": {"type": "private", "id": 2},
                        "from": {"id": 2},
                        "successful_payment": dict(
                            q, telegram_payment_charge_id=charge
                        ),
                    }
                }
            )

    def test_stars_wallet(self):
        q = self.star()
        self.assertEqual(q["total_amount"], 400)
        self.assertFalse(self.approval(q, 3))
        self.assertFalse(self.approval(dict(q, total_amount=1)))
        self.assertTrue(self.approval(q))
        self.paid(q)
        self.assertFalse(self.paid(q))
        self.assertEqual(self.s.one("select balance from users where uid=2")[0], 500)
        pay = pick(self.act(2, "qty:1:150:1"), "pay:wallet")
        self.assertNotIn("code1", str(self.act(3, pay)))
        self.assertIn("code1", str(self.act(2, pay)))
        self.act(2, pay)
        self.assertEqual(self.s.one("select balance from users where uid=2")[0], 350)
        oid = self.s.one("select id from orders where pid=1")[0]
        self.assertNotIn("code1", str(self.act(3, "codes:" + oid)))
        replace = pick(self.admin("lookup", oid), "swap:")
        self.assertNotIn("code2", str(self.act(2, replace)))
        self.assertIn("code2", str(self.act(1, replace)))
        self.assertEqual(len(self.s.delivery(2, oid)), 2)
        self.assertIn("1.50", str(self.act(1, "stats")))

    def test_direct_and_cancel(self):
        self.admin("ratio", "80")

        def invoice():
            buy = pick(self.act(2, "p:1"), "qty:")
            return self.act(2, pick(self.act(2, buy), "pay:star:"))[0][1]["payload"]

        oid = invoice()
        self.act(2, "cancel:" + oid)
        q = dict(currency="XTR", invoice_payload=oid, total_amount=120)
        self.assertFalse(self.approval(q))
        q["invoice_payload"] = invoice()
        self.assertTrue(self.approval(q))
        self.assertIn("code1", str(self.paid(q)))
        self.assertEqual(self.s.available(1), 1)

    def test_bulk_discount(self):
        self.admin("load:1", "\n".join(str(i) for i in range(10)))
        self.admin("tiers:1", "10=1.20,12=1.00")
        self.admin("dealer", "2|10")
        self.admin("voucher", "VIP|20|1|1")
        with self.s.db:
            commerce.move(self.s, 2, 10000, "opening")
        draft = self.act(2, "qty:1:150:12")
        self.act(2, pick(draft, "promo:"))
        price = self.act(2, text="vip")
        self.assertIn("$9.60", str(price))
        self.act(2, pick(price, "pay:wallet"))
        self.assertEqual(self.s.available(1), 0)
        self.admin("load:1", "code3")
        with self.assertRaises(ValueError):
            commerce.price(self.s, 2, 1, 1, "VIP")

    def test_mismatch(self):
        q = self.star()
        self.assertTrue(self.approval(q))
        self.paid(dict(q, total_amount=3))
        self.assertEqual(self.s.one("select count(*) from issues")[0], 1)
        self.assertEqual(self.s.one("select balance from users where uid=2")[0], 0)

    def test_backup(self):
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, STORE_DIR=d):
            self.act(1, "snapshot")
            data = self.s.box.decrypt(next(Path(d).rglob("*.enc")).read_bytes())
            db = sqlite3.connect(":memory:")
            db.deserialize(data)
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
            db.close()

    def test_menu(self):
        self.admin("create", "AI/Pro | Demo | 2 | Details")
        a = self.act(2, "shop")
        b = self.act(2, pick(a, "browse:"))
        self.assertIn("Demo", str(self.act(2, pick(b, "browse:"))))
        self.act(2, "subject")
        self.act(2, text="Test subject")
        self.act(2, text="Message")
        self.assertIn("Test subject", str(self.act(2, "mine")))
        with self.assertRaises(ValueError):
            self.act(3, "thread:1")
        self.admin("label:shop", "خرید جدید")
        self.assertIn("خرید جدید", str(self.act(2, "home")))

    def test_files(self):
        import openpyxl

        book = openpyxl.Workbook()
        book.active.append(["Code"])
        buf = io.BytesIO()
        book.save(buf)
        with patch("bot.api", return_value={"file_path": "fake"}), patch(
            "urllib.request.urlopen", return_value=io.BytesIO(buf.getvalue())
        ):
            self.assertEqual(
                commerce.read_stock(dict(file_name="bulk.xlsx", file_id="1"), "fake"),
                ["Code"],
            )

    def test_maintenance(self):
        self.s.run("create table queue(method,payload)")
        self.act(2, "news")
        self.s.run("update members set seen=0")
        bot.maintenance(self.s)
        self.assertEqual(self.s.one("select count(*) from queue")[0], 1)

    def test_seed(self):
        self.act(1, "seed")
        n = self.s.one("select count(*) from product")[0]
        self.act(1, "seed")
        self.assertEqual(self.s.one("select count(*) from product")[0], n)
        self.act(1, "toggle:2")
        self.assertEqual(self.s.one("select active from product where id=2")[0], 0)
        self.admin("price:2", "1")
        self.admin("details:2", "test")
        self.act(1, "toggle:2")
        self.assertEqual(self.s.one("select active from product where id=2")[0], 1)

    def test_retry(self):
        test_store.Tests.fixture(self)
        with patch("bsc.receipt", side_effect=bot.bsc.PaymentError("pending")):
            btn = pick(self.act(2, text=self.link), "retry:")
        with patch("bsc.receipt", return_value=(self.ts, [self.log])):
            self.assertIn("code1", str(self.act(2, btn)))
        self.assertIn("swap:", str(self.act(1, "inspect:" + self.oid)))

    def test_supplier(self):
        with patch.dict(
            os.environ,
            SUPPLIER_URL="https://supplier.invalid/stock",
            SUPPLIER_KEY="fake",
        ), patch("urllib.request.build_opener") as opener:
            opener.return_value.open.return_value = io.BytesIO(
                b'{"codes":["code3","code3","code2"]}'
            )
            self.act(1, "pull:1")
            self.assertEqual(self.s.available(1), 3)
            self.act(2, "pull:1")
            self.assertEqual(opener.return_value.open.call_count, 1)

    def test_bank_topup(self):
        with patch.dict(os.environ, BANK_CARD="test", TOMAN_RATE="100"):
            self.act(2, "identity")
            self.act(2, photo="id")
            self.act(
                1,
                self.act(1, "kyc:2")[0][1]["reply_markup"]["inline_keyboard"][0][0][
                    "callback_data"
                ],
            )
            self.act(2, "topup")
            self.act(2, pick(self.act(2, text="۱٫۵۰"), "pay:card:"))
            oid = self.s.one("select id from orders")[0]
            self.act(2, photo="receipt")
            self.admin("bank:" + oid, "123456")
            self.assertEqual(
                self.s.one("select balance from users where uid=2")[0], 150
            )
            self.assertEqual(self.s.one("select count(*) from sales")[0], 0)

    def test_hidden_templates(self):
        self.act(1, "seed")
        self.assertEqual(
            self.s.one("select count(*) from product where not active")[0], 19
        )
        self.assertNotIn("Spotify", str(self.act(2, "shop")))
