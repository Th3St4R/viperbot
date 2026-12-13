import os
import unittest
from unittest.mock import patch
import test_store
from test_commerce import pick


@patch.dict(os.environ, BANK_CARD="destination", TOMAN_RATE="100")
class CardReview(unittest.TestCase):
    act = test_store.Tests.act
    setUp = test_store.Tests.setUp

    def request(self):
        self.act(2, "identity")
        self.act(2, text="invalid")
        self.act(2, photo="masked")
        photo = self.act(1, "kyc:2")
        self.assertTrue(photo[0][1]["protect_content"])
        return pick(photo, "yes:"), pick(photo, "no:")

    def test_decision_is_owner_only_and_bound_to_photo(self):
        yes, no = self.request()
        self.act(2, yes)
        self.assertFalse(self.s.verified(2))
        self.act(1, no)
        self.assertIsNone(self.s.one("select proof from identity where uid=2")[0])
        current, _ = self.request()
        self.assertNotEqual(current, yes)
        for old in ("yes:2", yes, no):
            self.act(1, old)
            self.assertFalse(self.s.verified(2))
        self.act(1, current)
        self.assertTrue(self.s.verified(2))
        self.assertIsNone(self.s.one("select proof from identity where uid=2")[0])

    def test_both_checkouts_require_approval(self):
        for state in ("new", "review", "rejected"):
            if state == "review":
                yes, no = self.request()
            if state == "rejected":
                self.act(1, no)
            self.act(2, "topup")
            for mode in ("topup", "purchase"):
                quote = (
                    self.act(2, text="2")
                    if mode == "topup"
                    else self.act(2, "qty:1:150:1")
                )
                self.assertIn("identity", str(quote))
                self.assertNotIn("destination", str(quote))
                self.assertNotIn("pay:card:", str(quote))
                draft = self.s.one(
                    "select token from drafts order by rowid desc limit 1"
                )[0]
                with self.assertRaises(ValueError):
                    self.act(2, "pay:card:" + draft)
            self.assertIsNone(self.s.one("select id from orders"))

    def test_recheck_at_receipt_and_settlement(self):
        self.act(1, self.request()[0])
        self.act(2, "card:1:150:1")
        oid = self.s.one("select id from orders")[0]
        with self.s.db:
            self.s.run("update identity set state='rejected' where uid=2")
        with self.assertRaises(ValueError):
            self.act(2, photo="receipt")
        self.assertIn("identity", str(self.act(2, "order:" + oid)))
        self.act(1, self.request()[0])
        self.act(2, "order:" + oid)
        self.act(2, photo="receipt")
        with self.s.db:
            self.s.run("update identity set state='rejected' where uid=2")
        self.act(1, "bank:" + oid)
        with self.assertRaises(ValueError):
            self.act(1, text="123456")
        self.assertFalse(self.s.delivery(2, oid))
        self.assertEqual(self.s.one("select status from orders")[0], "review")
