import re
import sqlite3
import time
import unittest

import test_store
import store


class WalletCodes(unittest.TestCase):
    setUp = test_store.Tests.setUp
    act = test_store.Tests.act

    def issue(self, amount="5.50|30"):
        self.act(1, "walletissue")
        jobs = self.act(1, text=amount)
        return re.search(r"VP-[0-9A-F]{32}", jobs[0][1]["text"]).group()

    def redeem(self, uid, code):
        self.act(uid, "walletredeem")
        return self.act(uid, text=code)

    def test_owner_issue_one_claim_and_ledger(self):
        self.assertIn("walletredeem", str(self.act(2, "wallet")))
        self.act(2, "walletissue")
        self.act(2, text="100|30")
        self.assertEqual(self.s.one("select count(*) from wallet_codes")[0], 0)
        code = self.issue()
        self.assertNotIn(code, str(dict(self.s.one("select * from wallet_codes"))))
        self.redeem(2, code.lower())
        self.redeem(2, code)
        self.redeem(3, code)
        self.assertEqual(self.s.one("select balance from users where uid=2")[0], 550)
        self.assertEqual(self.s.one("select balance from users where uid=3")[0], 0)
        self.assertEqual(self.s.one("select count(*) from ledger")[0], 1)
        self.assertNotIn(code, str(self.act(2, "history")))

    def test_expiry_revoke_and_no_credit(self):
        expired = self.issue()
        self.s.run("update wallet_codes set expires=?", int(time.time()) - 1)
        self.redeem(2, expired)
        code = self.issue()
        cid = self.s.one("select max(id) from wallet_codes")[0]
        self.act(2, "walletrevoke:" + str(cid))
        self.assertEqual(self.s.one("select revoked from wallet_codes where id=?", cid)[0], 0)
        self.act(1, "walletrevoke:" + str(cid))
        self.redeem(2, code)
        self.assertEqual(self.s.one("select balance from users where uid=2")[0], 0)

    def test_failed_ledger_rolls_back_claim(self):
        code = self.issue()
        cid = self.s.one("select max(id) from wallet_codes")[0]
        self.s.run("insert into ledger(uid,delta,reason,stamp) values(?,?,?,?)", 2, 0, "gift:" + str(cid), 0)
        with self.assertRaises(sqlite3.IntegrityError):
            store.redeem_wallet_code(self.s, 2, code)
        self.assertIsNone(self.s.one("select claimed_by from wallet_codes where id=?", cid)[0])
        self.assertEqual(self.s.one("select balance from users where uid=2")[0], 0)

    def test_history_pagination_and_identity(self):
        for i in range(17):
            store.move(self.s, 2, 1, "test:" + str(i))
        first = str(self.act(2, "history"))
        self.assertIn("history:1", first)
        self.assertNotIn("test:0", first)
        second = str(self.act(2, "history:1"))
        self.assertIn("test:0", second)
        self.assertIn("history:0", second)
        self.assertNotIn("test:16", second)
        self.assertIn("ثبت نشده", str(self.act(2, "profile")))
