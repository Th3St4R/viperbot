import json
import tempfile
import unittest
from pathlib import Path

from bot import Bot, dollars
from store import Store, Fernet
from test_commerce import pick
import test_store


def buttons(jobs):
    return [b for _, m in jobs for row in m.get("reply_markup", {}).get("inline_keyboard", []) for b in row]


class Catalog(unittest.TestCase):
    act = test_store.Tests.act

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "shop.db"
        self.key = Fernet.generate_key()
        self.open_db()

    def open_db(self):
        self.s = Store(self.path, self.key)
        self.b = Bot(self.s, 1)
        self.addCleanup(self.s.db.close)

    def add(self, action, text):
        self.act(1, action)
        return self.act(1, text=text)

    def test_category_first(self):
        root = self.act(1, pick(self.act(1, "admin"), "tree:"))
        ai = self.add(pick(root, "addcat:"), "هوش مصنوعی")
        chat = self.add(pick(ai, "addcat:"), "ChatGPT")
        self.assertNotIn("هوش مصنوعی", str(self.act(2, "shop")))
        self.s.db.close()
        self.open_db()
        self.assertIn("ChatGPT", str(self.act(1, "tree:1")))
        for i, (amount, display) in enumerate([("15","15.00"),("15.1","15.10"),("15.01","15.01")],1):
            name = f"Plus {i}"
            self.assertIn("دلار", str(self.add(pick(chat, "inproduct:"), name)))
            self.act(1, text=amount)
            result = self.act(1, text="-")
            self.assertIn("$"+display, str(result))
            self.add(f"load:{i}", "example-"+str(i))
            self.assertIn("$"+display, str(self.act(2, f"p:{i}")))
            self.assertIn("$"+display, str(self.act(2, f"qty:{i}:{dollars(amount)}:1")))
        first = self.act(2, pick(self.act(2, "shop"), "browse:"))
        listing = self.act(2, pick(first, "browse:"))
        self.assertEqual(len([b for b in buttons(listing) if b["callback_data"].startswith("p:")]), 3)
        self.assertEqual(self.s.one("select count(*) from categories")[0], 2)
        self.assertIn("از قبل", str(self.add("addcat:1","chatgpt")))

    def test_amount_validation(self):
        for value in ("15.01", "۱۵٫۰۱", "$15.01", "15.01 دلار", "15.01 USD"):
            self.assertEqual(dollars(value), 1501)
        for value in ("-1","15.001","1e5","0","1000000.01","NaN",""):
            with self.assertRaises(ValueError):
                dollars(value)
        self.add("create", "AI | Plus | 15 دلار | demo")
        self.assertIn("دلار", str(self.add("price:1", "12.005")))
        self.assertEqual(self.s.one("select price from product")[0], 1500)
        self.act(1, text="15.01")
        self.assertEqual(self.s.one("select price from product")[0], 1501)
        self.add("cost:1","9.9")
        self.assertEqual(self.s.setting("cost:1"),"990")
        self.assertIn("9.90",str(self.act(1,"cost:1")))
        self.add("tiers:1","10=14.5،۲۰=۱۳٫۹۹")
        self.assertEqual(json.loads(self.s.setting("tiers:1")),[[10,1450],[20,1399]])
        self.assertIn("20=13.99",str(self.act(1,"tiers:1")))

    def test_colors(self):
        self.add("create","AI | Demo | 15.1 | Test")
        self.act(1,"shade:shop:success")
        self.act(2,"shade:shop:danger")
        self.assertEqual(buttons(self.act(2,"home"))[0]["style"], "success")
        self.act(1,"shade:c1:danger")
        self.assertEqual(buttons(self.act(2,"shop"))[0]["style"], "danger")
        self.act(1,"shade:p1:default")
        self.assertNotIn("style",buttons(self.act(2,"cat:1"))[0])
        self.act(1,"shade:p1:reset")
        self.assertEqual(buttons(self.act(2,"cat:1"))[0]["style"],"primary")
        self.assertNotIn("addcat:",str(self.act(2,"tree:0")))

    def test_upgrade(self):
        with self.s.db:
            self.s.run("insert into product(category,name,price,details) values('AI/ChatGPT','Demo',1501,'')")
            self.s.run("drop table categories")
            self.s.run("delete from settings where k='dollar-input-v1'")
            self.s.run("insert into users(uid,step,balance) values(1,'price:1',500)")
            self.s.save("tiers:1","[[10,1450]]")
        self.s.db.close()
        self.open_db()
        self.assertEqual(self.s.one("select price from product")[0],1501)
        self.assertEqual(self.s.setting("tiers:1"),"[[10,1450]]")
        self.assertEqual(tuple(self.s.one("select step,balance from users")),("",500))
        self.assertIn("AI",str(self.act(1,"tree:0")))
        self.assertIn("ChatGPT",str(self.act(1,"tree:1")))
