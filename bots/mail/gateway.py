"""Postfix socketmap on loopback; validates recipients against live mailbox state."""
import os,socketserver
from store import Store,domain_name,MailError

MAX=1024
def frame(data):
    return str(len(data)).encode()+b":"+data+b","
def read_frame(f):
    digits=b""
    while True:
        ch=f.read(1)
        if ch==b"" and not digits: return None
        if ch==b":": break
        if ch not in b"0123456789" or not ch or len(digits)>=4: raise ValueError()
        digits+=ch
    n=int(digits)
    if not 0<n<=MAX: raise ValueError()
    data=f.read(n)
    if len(data)!=n or f.read(1)!=b",": raise ValueError()
    return data.decode("ascii")
def lookup(store,query):
    name,sep,key=query.partition(" ")
    if not sep or not key: return b"PERM Invalid query"
    if name=="recipient":
        return b"OK 1" if store.accepts(key) else b"NOTFOUND "
    if name=="domain":
        # Only root and immediate children of explicitly configured mail domains.
        try: d=domain_name(key)
        except MailError: return b"NOTFOUND "
        return b"OK 1" if d in store.domains or d.partition(".")[2] in store.domains else b"NOTFOUND "
    return b"PERM Unknown map"
def handler(store):
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(10)
            try:
                while True:
                    data=read_frame(self.rfile)
                    if data is None: return
                    try: answer=lookup(store,data)
                    except Exception: answer=b"TEMP Storage unavailable"
                    self.wfile.write(frame(answer));self.wfile.flush()
            except (OSError,ValueError): return
    return Handler
def main():
    s=Store(os.environ["DB_PATH"],os.environ["MAIL_DOMAINS"].split(","))
    with socketserver.ThreadingTCPServer(("127.0.0.1",8786),handler(s)) as server: server.serve_forever()
if __name__=="__main__": main()
