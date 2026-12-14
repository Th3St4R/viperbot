import os, time, tempfile, unittest, sqlite3
from pathlib import Path
from unittest.mock import patch
import bot, store, test_store
from test_commerce import pick


class Operations(unittest.TestCase):
    setUp = test_store.Tests.setUp
    act = test_store.Tests.act

    def admin(self, action, value):
        self.act(1, action)
        return self.act(1, text=value)

    def pay(self, quote):
        self.s.run("update users set balance=5000 where uid=2")
        self.act(2, pick(quote, "pay:wallet:"))
        return self.s.one("select id from orders")[0]

    def doc(self, uid):
        with self.s.db:
            return self.b.handle(
                {
                    "message": {
                        "chat": {"type": "private", "id": uid},
                        "from": {"id": uid},
                        "document": {"file_id": "attachment"},
                        "caption": "document caption",
                    }
                }
            )

    def ticket(self):
        support = self.act(2, "support")
        self.act(2, pick(support, "subject"))
        self.act(2, text="Return")
        self.act(2, text="unused key")
        return self.act(2, "mine")

    def test_ticket_thread(self):
        mine = self.ticket()
        self.assertIn("Return", str(mine))
        self.act(1, "reply:1")
        self.assertIn("sendDocument", str(self.doc(1)))
        self.act(2, "follow:1")
        self.act(2, photo="testpic")
        self.assertEqual(self.s.one("select count(*) from tickets")[0], 1)
        messages = self.act(1, "desk:1")
        for value in ("unused key", "attachment", "testpic", "document caption"):
            self.assertIn(value, str(messages))
        self.assertNotIn(b"unused key", self.s.one("select content from posts")[0])
        self.assertNotIn("testpic", str(self.act(3, "desk:1")))
        self.act(1, "closecase:1")
        self.assertNotIn("follow:", str(self.act(2, "thread:1")))
        self.act(2, "reopen:1")
        self.assertIn("desk:1", str(self.act(1, "inbox")))
        self.assertNotIn("attachment", str(self.act(3, "inbox")))

    def test_roles(self):
        self.ticket()
        self.act(3, "home")
        self.act(1, pick(self.admin("assign:support", "3"), "applyuser:"))
        self.assertIn("unused key", str(self.act(3, "desk:1")))
        self.assertNotIn("سود", str(self.act(3, "report")))
        self.admin("newtemplate", "Hello")
        response = self.act(3, "reply:1")
        preview = self.act(3, pick(response, "useanswer:"))
        self.assertIn("Hello", str(self.act(3, pick(preview, "answer:"))))
        self.act(1, "removeagent:3")
        self.assertNotIn("unused key", str(self.act(3, "desk:1")))
        self.act(1, pick(self.admin("assign:analyst", "3"), "applyuser:"))
        self.assertIn("سود", str(self.act(3, "report")))
        self.assertNotIn("unused key", str(self.act(3, "desk:1")))
        self.assertNotIn("Hello", str(self.act(1, "audit")))

    def test_multi_email(self):
        self.act(1, "choosemethod:1:self")
        self.admin("load:1", "4")
        self.admin("duration:1", "30")
        self.admin("warranty:1", "7")
        self.act(2, "qty:1:150:1")
        q = self.act(2, text="test@example.com")
        self.act(2, pick(q, "custom:"))
        self.act(2, text="2")
        self.assertNotIn("pay:", str(self.act(2, text="a@example.com\na@example.com")))
        q = self.act(2, text="a@example.com\nb@example.com")
        oid = self.pay(q)
        self.assertEqual(self.s.available(1), 2)
        self.assertEqual(self.s.one("select total from orders")[0], 300)
        self.assertIsNone(self.s.one("select started from terms")[0])
        self.admin("duration:1", "90")
        self.act(1, "complete:" + oid)
        self.assertNotIn("finish:", str(self.act(1, text="https://example.com/a")))
        self.act(
            1,
            pick(
                self.act(1, text="https://example.com/a\nhttps://example.com/b"),
                "finish:",
            ),
        )
        order = self.act(2, "order:" + oid)
        self.assertIn("30 روز", str(order))
        self.act(2, pick(order, "claim:"))
        self.act(2, text="issue")
        self.assertEqual(self.s.one("select oid from cases")[0], oid)
        self.assertIn("گارانتی", str(self.act(1, "desk:1")))
        self.s.run("update terms set started=1")
        self.assertNotIn("claim:", str(self.act(2, "order:" + oid)))

    def test_reminders(self):
        self.admin("duration:1", "30")
        q = self.act(2, "qty:1:150:2")
        notices = []
        notify = lambda *args: notices.append(args)
        now = int(time.time())
        bot.scheduled(self.s, now + 1801, notify)
        bot.scheduled(self.s, now + 1802, notify)
        self.assertEqual(len(notices), 1)
        oid = self.pay(q)
        self.assertEqual(len(self.s.delivery(2, oid)), 2)
        for day in (27, 27, 29, 29, 30):
            bot.scheduled(self.s, now + day * 86400 + 60, notify)
        self.assertEqual(len(notices), 3)
        self.assertEqual(notices[-1][2], "order:" + oid)
        self.assertIn("$3.00", str(self.act(1, "report:day")))

    def test_backup_stock(self):
        with tempfile.TemporaryDirectory() as path, patch.dict(
            os.environ, ADMIN_ID="1", STORE_DIR=path
        ):
            notices = []
            for stamp in (100000, 100200):
                bot.scheduled(self.s, stamp, lambda *a: notices.append(a))
            self.assertEqual(len(notices), 1)
            self.assertEqual(len(list(Path(path).rglob("*.enc"))), 1)
            self.assertTrue(
                self.s.box.decrypt(
                    next(Path(path).rglob("*.enc")).read_bytes()
                ).startswith(b"SQLite")
            )
            self.assertIn("manage:1", str(notices))

    def test_restrictions(self):
        self.act(1, "switch:maintenance")
        self.assertNotIn("pay:", str(self.act(2, "qty:1:150:1")))
        self.ticket()
        self.act(1, "switch:maintenance")
        self.act(1, pick(self.admin("blockuser", "2"), "applyuser:"))
        self.assertNotIn("pay:", str(self.act(2, "qty:1:150:1")))
        self.act(1, pick(self.admin("unblockuser", "2"), "applyuser:"))
        self.assertIn("pay:", str(self.act(2, "qty:1:150:1")))
        for _ in range(28):
            res = self.act(2, "home")
        self.assertEqual([], res)

    def test_copy(self):
        self.admin("warranty:1", "20")
        self.act(1, "duplicate:1")
        self.assertEqual(self.s.setting("term:1"), self.s.setting("term:2"))
        self.assertEqual(self.s.available(2), 0)
        self.assertEqual(self.s.one("select active from product where id=2")[0], 0)

    def test_old_threads(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db"
            db = sqlite3.connect(path)
            db.execute(
                "create table tickets(id integer primary key,uid integer,body text,reply text)"
            )
            db.execute("insert into tickets values(11,2,'legacy','old reply')")
            db.commit()
            db.close()
            key = store.Fernet.generate_key()
            for _ in range(2):
                new = store.Store(path, key)
                self.assertEqual(
                    new.one("select count(*) from posts where tid=11")[0], 2
                )
                self.assertEqual(new.one("select state from cases")[0], "answered")
                new.db.close()

    def test_paid_or_muted_no_followup(self):
        self.pay(self.act(2, "qty:1:150:1"))
        self.assertIsNone(self.s.one("select 1 from abandoned"))
        self.act(2, "mutealerts")
        self.act(2, "qty:1:150:1")
        events = []
        bot.scheduled(self.s, int(time.time()) + 1801, lambda *a: events.append(a))
        self.assertEqual(events, [])

    def test_order_report_and_history(self):
        self.admin("duration:1", "30")
        oid = self.pay(self.act(2, "qty:1:150:1"))
        self.assertIn(oid, str(self.act(2, "subscriptions")))
        self.assertNotIn(oid, str(self.act(3, "subscriptions")))
        with self.assertRaises(ValueError):
            self.act(3, "issue:" + oid)
        self.act(2, "issue:" + oid)
        receipt = self.act(2, text="unusable")[-1][1]
        self.assertIn("تیکت #1", receipt["text"])
        self.assertEqual(
            [
                b["callback_data"]
                for row in receipt["reply_markup"]["inline_keyboard"]
                for b in row
            ],
            ["shop", "wallet", "profile", "support", "orders", "lang"],
        )
        for n in range(5):
            self.act(1, "reply:1")
            self.act(1, text=f"old{n}")
        self.assertIn("old0", str(self.act(2, "thread:1:1")))
        self.assertNotIn("old0", str(self.act(2, "thread:1")))
        self.assertEqual(self.s.one("select count(*) from cases")[0], 1)

    def test_revoke_card(self):
        self.s.run("insert into identity values(2,null,'verified')")
        self.act(1, pick(self.admin("unverify", "2"), "applyuser:"))
        self.assertFalse(self.s.verified(2))
