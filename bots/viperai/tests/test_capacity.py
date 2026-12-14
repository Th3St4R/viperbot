import unittest

import test_store
from test_commerce import pick


class Capacity(unittest.TestCase):
    setUp = test_store.Tests.setUp
    act = test_store.Tests.act

    def choose(self, kind):
        load = self.act(1, "load:1")
        choices = self.act(1, pick(load, "number:"))
        return self.act(1, pick(choices, "numkind:1:" + kind))

    def test_existing_product(self):
        self.choose("email")
        self.assertEqual(self.s.method(1), "legacy")
        self.act(1, text="۳۰")
        self.assertEqual(self.s.available(1), 30)
        self.act(1, "number:1")
        self.act(1, text="30")
        self.assertEqual(self.s.available(1), 30)
        self.act(1, "load:1")
        self.act(1, text="2")
        self.assertEqual(self.s.available(1), 32)
        self.act(1, "number:1")
        self.act(1, text="0")
        self.assertEqual(self.s.available(1), 0)
        self.assertFalse(self.s.one("select 1 from stock where kind='email'"))
        self.s.set_method(1, "legacy")
        self.assertEqual(self.s.available(1), 2)

    def test_reservations_waiting_and_done(self):
        self.choose("manual")
        self.act(1, text="30")
        with self.s.db:
            oid = self.s.reserve(2, 1, 3, 150)
        self.assertEqual(self.s.available(1), 27)
        self.act(1, "number:1")
        self.act(1, text="2")
        self.assertEqual(self.s.available(1), 27)
        self.act(1, text="10")
        self.assertEqual(self.s.available(1), 7)
        with self.s.db:
            self.s.settle(2, oid, 450, "ref")
        self.act(1, "number:1")
        self.act(1, text="3")
        self.assertEqual(self.s.available(1), 0)
        self.assertEqual(self.s.delivery(2, oid), [])
        with self.s.db:
            self.s.finish(oid, "activated")
        self.assertEqual(tuple(self.s.capacity(1, "manual")), (0, 0))
        self.assertEqual(self.s.delivery(2, oid), ["activated"])

    def test_expiry_and_access(self):
        self.choose("self")
        self.act(1, text="30")
        self.act(2, "number:1")
        self.act(2, text="5")
        self.assertEqual(self.s.available(1), 30)
        with self.s.db:
            self.s.reserve(2, 1, 1, 150, "a@example.org")
            self.s.run("update orders set expires=0")
        self.assertEqual(self.s.available(1), 29)
        self.act(2, "home")
        self.assertEqual(self.s.available(1), 30)

    def test_numeric_code(self):
        self.act(1, "load:1")
        choices = self.act(1, text="0030")
        self.assertEqual(self.s.available(1), 2)
        token = pick(choices, "singlecode:")
        self.act(1, token)
        self.act(1, token)
        self.assertEqual(self.s.available(1), 3)
        self.assertEqual(self.s.box.decrypt(self.s.one("select secret from stock order by id desc")[0]), b"0030")
