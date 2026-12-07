import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from store import Store, MailError

class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.s=Store(Path(self.tmp.name)/"mail.db",["example.com","other.example"])
    def tearDown(self):
        self.tmp.cleanup()
    def test_free_capacity(self):
        for _ in range(3): self.s.create(1,"example.com")
        with self.assertRaises(MailError): self.s.create(1,"example.com")
        self.assertEqual(len(self.s.boxes(1)),3)
        self.s.grant(1,2,30)
        for _ in range(2): self.s.create(1,"example.com")
        self.assertEqual(len(self.s.boxes(1)),5)
        with self.assertRaises(MailError): self.s.create(1,"example.com")
    def test_concurrent_capacity(self):
        def create(_):
            try: self.s.create(1,"example.com"); return True
            except MailError: return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(create,range(8))),3)
    def test_inbox_isolation(self):
        a=self.s.create(1,"example.com","alice")
        self.s.deliver([a],"sender@example.org",b"Subject: hi\r\n\r\nsecret")
        m=self.s.inbox(1)[0]["id"]
        self.assertEqual(self.s.inbox(2),[])
        with self.assertRaises(MailError): self.s.read(2,m)
        with self.assertRaises(MailError): self.s.delete_message(2,m)
        self.assertIn(b"secret",self.s.read(1,m))
    def test_deleted_address_never_reused(self):
        a=self.s.create(1,"example.com","alice")
        self.s.delete(1,self.s.boxes(1)[0]["id"])
        self.assertFalse(self.s.accepts(a))
        with self.assertRaises(MailError): self.s.create(2,"example.com","alice")
    def test_subdomain_ownership(self):
        self.s.grant(1,1,30)
        self.s.grant(2,1,30)
        self.s.create(1,"example.com","hello","shop")
        with self.assertRaises(MailError): self.s.create(2,"example.com","other","shop")
        self.assertTrue(self.s.create(2,"example.com",sub="*").endswith(".example.com"))
    def test_expired_paid_inaccessible(self):
        for _ in range(3): self.s.create(1,"example.com")
        self.s.grant(1,1,30)
        a=self.s.create(1,"example.com")
        with self.s.db(True) as c: c.execute("UPDATE boxes SET expires=? WHERE address=?",(int(time.time())-1,a))
        self.assertFalse(self.s.accepts(a))
        self.assertEqual(len(self.s.boxes(1)),3)
    def test_reject_unknown_and_no_partial_delivery(self):
        a=self.s.create(1,"other.example")
        with self.assertRaises(MailError): self.s.deliver([a,"bad@else.example"],"sender",b"body")
        self.assertEqual(self.s.inbox(1),[])
        self.assertFalse(self.s.accepts("nobody@example.com"))
    def test_reserved_names(self):
        with self.assertRaises(MailError): self.s.create(1,"example.com","postmaster")
        with self.assertRaises(MailError): self.s.create(1,"unconfigured.example")
    def test_message_limit(self):
        a=self.s.create(1,"example.com")
        for _ in range(100): self.s.deliver([a],"sender",b"x")
        with self.assertRaises(MailError): self.s.deliver([a],"sender",b"x")

if __name__=="__main__":
    unittest.main()
