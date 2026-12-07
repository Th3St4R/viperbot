import unittest,time,hmac,hashlib,json
from urllib.parse import urlencode
from webapp import authenticate
from presentation import set_setting,settings
from store import Store
from tempfile import TemporaryDirectory
from pathlib import Path

def sign(user=12,now=1000):
    d={"auth_date":str(now),"user":json.dumps({"id":user})}
    check="\n".join(k+"="+v for k,v in sorted(d.items()))
    d["hash"]=hmac.new(hmac.digest(b"WebAppData",b"token","sha256"),check.encode(),hashlib.sha256).hexdigest()
    return urlencode(d)
class Security(unittest.TestCase):
    def test_auth(self):
        self.assertEqual(authenticate(sign(),"token",1001),12)
    def test_wrong_token(self):
        with self.assertRaises(ValueError): authenticate(sign(),"wrong",1001)
    def test_expired(self):
        with self.assertRaises(ValueError): authenticate(sign(),"token",5000)
    def test_duplicate(self):
        with self.assertRaises(ValueError): authenticate(sign()+"&auth_date=1000","token",1001)
    def test_settings(self):
        with TemporaryDirectory() as d:
            s=Store(Path(d)/"db",["example.com"])
            set_setting(s,"emoji.new","12345")
            self.assertEqual(settings(s)["emoji.new"],"12345")
            with self.assertRaises(ValueError): set_setting(s,"emoji.new","bad")
