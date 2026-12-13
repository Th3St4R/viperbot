import os, unittest, sqlite3
from unittest.mock import patch, Mock
import bsc
from store import Store, Fernet
from bot import Bot


class Tests(unittest.TestCase):
    def setUp(self):
        self.s = s = Store(":memory:", Fernet.generate_key())
        self.b = Bot(s, 1)
        self.act(1, "create")
        self.act(1, text="AI | Test | 1.50 | details")
        self.act(1, "load:1")
        self.act(1, text="code1\ncode1\ncode2")
        self.act(2, "home")
        self.addCleanup(s.db.close)

    def act(self, uid, action="", text="", photo=""):
        m = {"from": {"id": uid}, "chat": {"id": uid, "type": "private"}, "text": text}
        if photo:
            m["photo"] = [{"file_id": photo, "file_unique_id": photo}]
        with self.s.db:
            return self.b.handle(
                {"callback_query": {"message": m, "from": m["from"], "data": action}}
                if action
                else {"message": m}
            )

    def test_menu(self):
        self.assertEqual(self.s.available(1), 2)
        rows = self.act(2, "admin")[0][1]["reply_markup"]["inline_keyboard"]
        self.assertEqual([len(x) for x in rows], [1, 2, 2, 1])
        self.assertIn("Shop", str(self.act(2, "en")))
        self.assertIn("Test", str(self.act(2, "cat:1")))
        self.assertNotIn("code1", str(self.act(2, "load:1")))
        self.assertNotIn("qty:", str(self.act(2, "p:1")))

    def test_stock(self):
        s = self.s
        with s.db:
            oid = s.reserve(2, 1, 2, 150)
        with self.assertRaises(ValueError), s.db:
            s.reserve(1, 1, 1, 150)
        self.assertEqual(s.available(1), 0)
        s.run("update orders set expires=0")
        self.act(2, "home")
        self.assertEqual(s.available(1), 2)
        with self.assertRaises(ValueError), s.db:
            s.settle(2, oid, 300, "ref")

    def test_card(self):
        with patch.dict(os.environ, BANK_CARD="test", TOMAN_RATE="100"):
            with self.assertRaises(ValueError):
                self.act(2, "card:1:150:1")
            self.act(2, "identity")
            self.act(2, photo="id")
            self.act(2, "yes:2")
            with self.assertRaises(ValueError):
                self.act(2, "card:1:150:1")
            self.act(
                1,
                self.act(1, "kyc:2")[0][1]["reply_markup"]["inline_keyboard"][0][0][
                    "callback_data"
                ],
            )
            self.act(2, "card:1:150:1")
            oid = self.s.one("select id from orders")[0]
            self.act(2, photo="proof")
            self.assertFalse(self.s.delivery(2, oid))
            self.assertIn("sendPhoto", str(self.act(1, "see:" + oid)))
            self.act(1, "bank:" + oid)
            self.act(1, text="123456")
            self.assertEqual(self.s.delivery(2, oid), ["code1"])
            self.assertFalse(self.s.delivery(1, oid))
            self.act(2, "card:1:150:1")
            with self.assertRaises(sqlite3.IntegrityError):
                self.act(2, photo="proof")

    def fixture(self):
        self.address = "0x" + "2" * 40
        self.tx = "0x" + "a" * 64
        self.link = "https://bscscan.com/tx/" + self.tx + "#eventlog"
        with patch.dict(os.environ, BSC_ADDRESS=self.address):
            self.assertIn("BEP20", str(self.act(2, "qty:1:150:1")))
            self.assertIn("BscScan", str(self.act(2, "bsc:1:150:1")))
        self.oid, self.ts, self.micro = self.s.one(
            "select id,created,micro from orders join crypto on id=oid"
        )
        self.log = dict(
            transactionHash=self.tx,
            address=bsc.USDT,
            topics=[
                bsc.TRANSFER,
                "0x" + "0" * 24 + "1" * 40,
                "0x" + "0" * 24 + "2" * 40,
            ],
            data=f"0x{self.micro*10**12:064x}",
        )

    def test_hash_formats(self):
        tx = "0x" + "c" * 64
        for value in (
            tx.upper(),
            tx[2:],
            "https://bscscan.com/tx/" + tx + "?x=1",
            "www.bscscan.com/tx/" + tx,
        ):
            self.assertEqual(bsc.parse_hash(value), tx)
        for value in (
            "https://bscscan.com.evil.test/tx/" + tx,
            "https://testnet.bscscan.com/tx/" + tx,
            tx[:-1],
            "https://bscscan.com/address/" + tx,
        ):
            with self.assertRaises(bsc.PaymentError):
                bsc.parse_hash(value)

    def test_mismatch(self):
        self.fixture()
        log = self.log
        for changes in [
            dict(data=f"0x{self.micro*10**12+1:064x}"),
            dict(address=self.address),
            dict(topics=log["topics"][:2] + ["0x" + "f" * 64]),
            dict(removed=True),
            dict(transactionHash="0x" + "b" * 64),
        ]:
            with patch(
                "bsc.receipt", return_value=(self.ts, [dict(log, **changes)])
            ), self.assertRaises(bsc.PaymentError):
                self.s.verify(2, self.oid, self.tx)
        for ts in (self.ts - 1, self.ts + 1200):
            with patch("bsc.receipt", return_value=(ts, [log])), self.assertRaisesRegex(
                bsc.PaymentError, "time"
            ):
                self.s.verify(2, self.oid, self.tx)
        self.assertFalse(self.s.delivery(2, self.oid))

    def test_telegram_delivery(self):
        self.fixture()
        with patch("bsc.receipt", side_effect=bsc.PaymentError("pending")):
            self.assertIn("نهایی", str(self.act(2, text=self.link)))
        with patch("bsc.receipt", return_value=(self.ts, [self.log])):
            self.assertIn("code1", str(self.act(2, text=self.link)))
        self.assertFalse(self.s.verify(2, self.oid, self.tx.upper()))
        with self.s.db:
            other = self.s.reserve(1, 1, 1, 150)
            self.s.quote(1, other, self.address)
        with self.assertRaisesRegex(bsc.PaymentError, "used"):
            self.s.verify(1, other, self.tx[2:])
        self.assertFalse(self.s.delivery(1, other))

    def test_finality(self):
        self.fixture()
        h = "0x" + "b" * 64
        r = dict(
            transactionHash=self.tx,
            status="0x1",
            blockNumber="0xc",
            blockHash=h,
            logs=[self.log],
        )
        block = dict(
            number="0xc", hash=h, timestamp=hex(self.ts), transactions=[self.tx]
        )

        def check(*values):
            return bsc.receipt(self.tx, Mock(side_effect=values))

        self.assertEqual(check("0x38", r, block, block), (self.ts, [self.log]))
        for vals in [
            ("0x1",),
            ("0x38", None),
            ("0x38", dict(r, status="0x0")),
            ("0x38", r, dict(number="0xb")),
            ("0x38", r, block, dict(block, hash="bad")),
            (TimeoutError(),),
        ]:
            with self.assertRaises(bsc.PaymentError):
                check(*vals)

    def test_tickets(self):
        self.act(2, "support")
        self.act(2, text="hello")
        self.act(1, "reply:1")
        self.assertEqual(self.act(1, text="OK")[0][1]["chat_id"], 2)
