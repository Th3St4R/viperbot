import unittest,io
from pathlib import Path
from tempfile import TemporaryDirectory
from gateway import frame,read_frame,lookup
from backup import backup
from store import Store
class Gateway(unittest.TestCase):
    def test_netstring(self):
        self.assertEqual(read_frame(io.BytesIO(frame(b"domain example.com"))),"domain example.com")
        with self.assertRaises(ValueError): read_frame(io.BytesIO(b"99999:x,"))
    def test_recipients(self):
        with TemporaryDirectory() as d:
            s=Store(Path(d)/"db",["example.com"])
            address=s.create(12,"example.com","hello")
            self.assertEqual(lookup(s,"recipient "+address),b"OK 1")
            self.assertEqual(lookup(s,"recipient unknown@example.com"),b"NOTFOUND ")
            self.assertEqual(lookup(s,"recipient "+address+".invalid"),b"NOTFOUND ")
            self.assertEqual(lookup(s,"domain sub.example.com"),b"OK 1")
            self.assertEqual(lookup(s,"domain unrelated.net"),b"NOTFOUND ")
            self.assertEqual(lookup(s,"domain a.b.example.com"),b"NOTFOUND ")
            s.delete(12,s.boxes(12)[0]["id"])
            self.assertEqual(lookup(s,"recipient "+address),b"NOTFOUND ")
    def test_backup(self):
        with TemporaryDirectory() as d:
            s=Store(Path(d)/"db",["example.com"]);address=s.create(12,"example.com")
            dest=backup(s.path,Path(d)/"backups")
            self.assertEqual(Store(dest,["example.com"]).boxes(12)[0]["address"],address)
