"""Loopback-only Mini App. Reverse proxy MUST terminate HTTPS."""
import hashlib,hmac,json,os,time
from pathlib import Path
from urllib.parse import parse_qsl,urlsplit
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from email import policy
from email.parser import BytesParser
from store import Store,MailError

ROOT=Path(__file__).parent
def authenticate(init_data,token,now=None):
    if not isinstance(init_data,str) or len(init_data)>16384: raise ValueError("Invalid session")
    pairs=parse_qsl(init_data,keep_blank_values=True,strict_parsing=True)
    data=dict(pairs)
    if len(data)!=len(pairs): raise ValueError("Invalid session")
    signature=data.pop("hash","")
    check="\n".join(k+"="+v for k,v in sorted(data.items()))
    secret=hmac.digest(b"WebAppData",token.encode(),"sha256")
    expected=hmac.new(secret,check.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(signature,expected): raise ValueError("Invalid session")
    age=(time.time() if now is None else now)-int(data["auth_date"])
    if not -30<=age<=3600: raise ValueError("Expired session")
    user=json.loads(data["user"])["id"]
    if type(user) is not int or user<=0: raise ValueError("Invalid user")
    return user

def read_text(raw):
    m=BytesParser(policy=policy.default).parsebytes(raw)
    body=m.get_body(preferencelist=("plain",))
    text=body.get_content() if body else "این پیام متن ساده ندارد."
    return {"from":str(m.get("From",""))[:300],"subject":str(m.get("Subject",""))[:300],"text":text[:50000] if isinstance(text,str) else ""}

def handler(store,token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def respond(self,status,body,mime="application/json; charset=utf-8"):
            if not isinstance(body,bytes): body=json.dumps(body,ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self' https://telegram.org; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors https://web.telegram.org https://*.telegram.org")
            self.end_headers(); self.wfile.write(body)
        def do_GET(self):
            path=urlsplit(self.path).path
            names={"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}
            if path not in names: return self.respond(404,{"error":"Not found"})
            f,mime=names[path]
            self.respond(200,(ROOT/"web"/f).read_bytes(),mime+"; charset=utf-8")
        def do_POST(self):
            try:
                owner=authenticate(self.headers.get("X-Telegram-Init-Data",""),token)
            except (ValueError,KeyError,TypeError):
                return self.respond(401,{"error":"نشست نامعتبر؛ مینی‌اپ را دوباره از تلگرام باز کنید."})
            try:
                if self.headers.get_content_type()!="application/json": raise ValueError()
                size=int(self.headers.get("Content-Length","0"))
                if not 0<size<=8192: raise ValueError()
                body=json.loads(self.rfile.read(size))
                if not isinstance(body,dict): raise ValueError()
                path=urlsplit(self.path).path
                if path=="/api/state":
                    result={"boxes":store.boxes(owner),"messages":store.inbox(owner),"domains":sorted(store.domains)}
                elif path=="/api/create":
                    domain=body["domain"]; local=body.get("local") or None; sub=body.get("sub") or None
                    if not isinstance(domain,str) or any(x is not None and not isinstance(x,str) for x in (local,sub)): raise ValueError()
                    result={"address":store.create(owner,domain,local,sub)}
                elif path=="/api/read":
                    result=read_text(store.read(owner,int(body["id"])))
                elif path=="/api/delete":
                    if body.get("confirm") is not True: raise ValueError()
                    store.delete(owner,int(body["id"])); result={"ok":True}
                elif path=="/api/delete-message":
                    store.delete_message(owner,int(body["id"])); result={"ok":True}
                else: return self.respond(404,{"error":"Not found"})
                self.respond(200,result)
            except MailError as e: self.respond(400,{"error":str(e)})
            except (ValueError,KeyError,TypeError,OverflowError): self.respond(400,{"error":"درخواست نامعتبر"})
            except Exception: self.respond(503,{"error":"خطای موقت سرویس"})
    return Handler

def main():
    s=Store(os.environ["DB_PATH"],os.environ["MAIL_DOMAINS"].split(","))
    http=ThreadingHTTPServer(("127.0.0.1",int(os.getenv("WEB_PORT","8785"))),handler(s,os.environ["BOT_TOKEN"]))
    http.serve_forever()

if __name__=="__main__": main()
