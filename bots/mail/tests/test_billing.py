import unittest,time
from tempfile import TemporaryDirectory
from pathlib import Path
from store import Store,MailError
from billing import init,fulfill
class Billing(unittest.TestCase):
    def test_verified_payment_once(self):
        with TemporaryDirectory() as d:
            s=Store(Path(d)/"db",["example.com"]);init(s)
            with s.db(True) as c:
                c.execute("INSERT INTO invoices(payload,owner,stars,slots,days,created) VALUES(?,?,?,?,?,?)",("order",123,20,10,30,int(time.time())))
            p={"invoice_payload":"order","telegram_payment_charge_id":"charge","total_amount":20,"currency":"XTR"}
            with self.assertRaises(MailError): fulfill(s,999,p)
            with self.assertRaises(MailError): fulfill(s,123,dict(p,total_amount=1))
            self.assertTrue(fulfill(s,123,p))
            self.assertFalse(fulfill(s,123,p))
            with s.db() as c:
                self.assertEqual(c.execute("SELECT extra FROM grants WHERE owner=123").fetchone()[0],10)
