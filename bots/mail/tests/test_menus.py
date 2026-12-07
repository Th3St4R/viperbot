import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from store import Store
import menus
class Fake:
    def __init__(self): self.sent=[]
    def api(self,m,**kw): self.sent.append(kw);return {}
class Menus(unittest.TestCase):
    def test_create_and_owner(self):
        with TemporaryDirectory() as d:
            s=Store(Path(d)/"db",["example.com"]);t=Fake()
            menus.callback(t,s,12,99,"ui:new")
            n,_=menus.load(s,12);menus.callback(t,s,13,99,"w:"+n+":0")
            self.assertIsNone(menus.load(s,13)[1])
            for choice in ("0","random","none","yes"):
                n,_=menus.load(s,12);menus.callback(t,s,12,99,"w:"+n+":"+choice)
            self.assertEqual(len(s.boxes(12)),1)
            menus.callback(t,s,12,99,"w:"+n+":yes")
            self.assertEqual(len(s.boxes(12)),1)
    def test_admin_guard(self):
        with TemporaryDirectory() as d:
            s=Store(Path(d)/"db",["example.com"]);t=Fake()
            menus.callback(t,s,12,99,"adm:grant")
            self.assertIsNone(menus.load(s,12)[1])
