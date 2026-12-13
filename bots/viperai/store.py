import os, io, json, zipfile, urllib.request, re
from pathlib import Path
import bsc
import sqlite3, hashlib, time, secrets
from cryptography.fernet import Fernet


class Store:
    def __init__(self, path, key):
        self.box = Fernet(key)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.row_factory = sqlite3.Row
        # Payments schema is initialized after the inventory tables.
        self.db.executescript("""
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS users(uid INTEGER PRIMARY KEY,lang TEXT DEFAULT 'fa',balance INTEGER DEFAULT 0 CHECK(balance>=0),step TEXT DEFAULT '');
        CREATE TABLE IF NOT EXISTS product(id INTEGER PRIMARY KEY,category TEXT,name TEXT,price INTEGER CHECK(price>0),details TEXT,active INTEGER DEFAULT 1,UNIQUE(category,name));
        CREATE TABLE IF NOT EXISTS orders(id TEXT PRIMARY KEY,uid INTEGER REFERENCES users,pid INTEGER REFERENCES product,qty INTEGER,total INTEGER,status TEXT,expires INTEGER,ref TEXT UNIQUE,created INTEGER);
        CREATE TABLE IF NOT EXISTS stock(id INTEGER PRIMARY KEY,pid INTEGER REFERENCES product,secret BLOB,digest BLOB UNIQUE,oid TEXT REFERENCES orders);
        CREATE INDEX IF NOT EXISTS stock_lookup ON stock(pid,oid);
        CREATE TABLE IF NOT EXISTS watch(uid INTEGER,pid INTEGER,PRIMARY KEY(uid,pid));
        CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY,uid INTEGER,body TEXT,reply TEXT);
        CREATE TABLE IF NOT EXISTS categories(id INTEGER PRIMARY KEY,parent INTEGER NOT NULL,path TEXT NOT NULL UNIQUE);
        CREATE INDEX IF NOT EXISTS category_parent ON categories(parent);
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
        """)
        self.payments()
        init(self)
        with self.db:
            if not self.setting("dollar-input-v1"):
                # Never interpret a pending old price prompt as a dollar amount.
                self.run("""update users set step='' where step in ('create','newcat','newprice','newdetails')
                            or step like 'price:%' or step like 'cost:%' or step like 'tiers:%'""")
                self.run("delete from settings where k like 'product-draft:%'")
                self.save("dollar-input-v1", "1")
            for row in self.run("select distinct category from product").fetchall():
                self.category_id(row[0])
        if self.one("select 1 from stock limit 1"):
            self.box.decrypt(self.one("select secret from stock limit 1")[0])

    def category_id(self, path):
        parent = 0
        parts = path.split("/")
        for i in range(len(parts)):
            partial = "/".join(parts[:i + 1])
            row = self.one("select id from categories where path=?", partial)
            if row:
                parent = row[0]
            else:
                parent = self.run("insert into categories(parent,path) values(?,?)",
                                  parent, partial).lastrowid
        return parent

    def run(self, q, *args):
        return self.db.execute(q, args)

    def one(self, *args):
        return self.run(*args).fetchone()

    def setting(self, key, default=""):
        row = self.one("select v from settings where k=?", key)
        return row[0] if row else default

    def save(self, key, value):
        self.run("replace into settings values(?,?)", key, value)

    def supply(self, pid, lines):
        # Supplier adapters submit individual fulfillment codes through this interface.
        count = 0
        for line in lines:
            data = line.strip().encode()
            if data and len(data) <= 1000:
                count += self.run(
                    "insert or ignore into stock(pid,secret,digest) values(?,?,?)",
                    pid,
                    self.box.encrypt(data),
                    hashlib.sha256(data).digest(),
                ).rowcount
        return count

    def available(self, pid):
        return self.one("select count(*) from stock where pid=? and oid is null", pid)[
            0
        ]

    def expire(self):
        self.run(
            "update orders set status='expired' where status='pending' and expires<=?",
            int(time.time()),
        )
        self.run(
            "update stock set oid=null where oid in (select id from orders where status='expired')"
        )

    def reserve(self, uid, pid, qty, price):
        self.expire()
        p = self.one("select * from product where id=? and active=1", pid)
        if not p or price != p["price"] or not 1 <= qty or self.available(pid) < qty:
            raise ValueError
        if self.one(
            "select 1 from orders where uid=? and status in ('pending','review','authorized')",
            uid,
        ):
            raise ValueError
        oid = secrets.token_hex(6)
        now = int(time.time())
        self.run(
            "insert into orders values(?,?,?,?,?,'pending',?,NULL,?)",
            oid,
            uid,
            pid,
            qty,
            price * qty,
            now + 1200,
            now,
        )
        if (
            self.run(
                "update stock set oid=? where id in (select id from stock where pid=? and oid is null order by id limit ?)",
                oid,
                pid,
                qty,
            ).rowcount
            != qty
        ):
            raise ValueError
        return oid

    def settle(self, uid, oid, total, ref):
        self.expire()
        o = self.one(
            "select * from orders where id=? and uid=? and total=?", oid, uid, total
        )
        if not o or not ref:
            raise ValueError
        if o["status"] == "paid" and o["ref"] == ref:
            return False
        if o["status"] not in ("pending", "review", "authorized"):
            raise ValueError
        if self.one("select count(*) from stock where oid=?", oid)[0] != o["qty"]:
            raise ValueError
        self.run("update orders set status='paid',ref=? where id=?", ref, oid)
        paid(self, o)
        return True

    def delivery(self, uid, oid):
        return [
            self.box.decrypt(row[0]).decode()
            for row in self.run(
                "select secret from stock join orders on orders.id=stock.oid where oid=? and uid=? and status='paid'",
                oid,
                uid,
            )
        ]

    # Settlement interface for independently initiated orders. Call within a db transaction.
    def payments(self):
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS identity(uid INTEGER PRIMARY KEY REFERENCES users,proof BLOB,state TEXT);
        CREATE TABLE IF NOT EXISTS receipts(oid TEXT PRIMARY KEY REFERENCES orders,proof BLOB,digest BLOB UNIQUE,toman INTEGER);
        CREATE TABLE IF NOT EXISTS crypto(oid TEXT PRIMARY KEY REFERENCES orders,micro INTEGER,address TEXT);
        """)

    def identify(self, uid, proof):
        if not proof:
            raise ValueError
        self.run(
            "insert into identity values(?,?,'review') on conflict(uid) do update set proof=excluded.proof,state='review' where identity.state='rejected'",
            uid,
            self.box.encrypt(proof.encode()),
        )

    def check_identity(self, uid, ok):
        if not self.run(
            "update identity set proof=null,state=? where uid=? and state='review'",
            "verified" if ok else "rejected",
            uid,
        ).rowcount:
            raise ValueError

    def receipt(self, uid, oid, proof, unique, toman):
        self.expire()
        if (
            not proof
            or not unique
            or toman <= 0
            or not self.one(
                "select 1 from identity where uid=? and state='verified'", uid
            )
        ):
            raise ValueError
        if not self.run(
            "update orders set status='review' where uid=? and id=? and status='pending' and not exists(select 1 from crypto where oid=?)",
            uid,
            oid,
            oid,
        ).rowcount:
            raise ValueError
        self.run(
            "insert into receipts values(?,?,?,?)",
            oid,
            self.box.encrypt(proof.encode()),
            hashlib.sha256(unique.encode()).digest(),
            toman,
        )

    def reconcile(self, oid, reference=None):
        o = self.one(
            "select * from orders join receipts on id=oid where id=? and status='review'",
            oid,
        )
        if not o:
            raise ValueError
        if reference:
            self.settle(o["uid"], oid, o["total"], "bank:" + reference)
        else:
            self.run("update orders set status='expired' where id=?", oid)
            self.expire()
        self.run("update receipts set proof=null where oid=?", oid)
        return o["uid"]

    def quote(self, uid, oid, address):
        address = bsc.wallet(address)
        self.expire()
        order = self.one(
            "select * from orders where uid=? and id=? and status='pending'", uid, oid
        )
        if not order:
            raise ValueError
        for _ in range(50):
            micro = order["total"] * 10000 + secrets.randbelow(9999) + 1
            if not self.one(
                "select 1 from crypto join orders on id=oid where micro=? and expires>=?",
                micro,
                order["created"],
            ):
                self.run("insert into crypto values(?,?,?)", oid, micro, address)
                return micro
        raise ValueError

    def verify(self, uid, oid, value):
        tx = bsc.parse_hash(value)
        ref = "bsc:56:" + tx
        row = self.one(
            "select * from crypto join orders on id=oid where id=? and uid=?", oid, uid
        )
        if not row:
            raise bsc.PaymentError("expired")
        if row["ref"] == ref and row["status"] == "paid":
            return False
        if row["status"] != "pending" or time.time() >= row["expires"]:
            raise bsc.PaymentError("expired")
        if self.one("select 1 from orders where ref=?", ref):
            raise bsc.PaymentError("used")
        address = bsc.wallet(row["address"])
        timestamp, logs = bsc.receipt(tx)
        if not row["created"] <= timestamp < row["expires"]:
            raise bsc.PaymentError("time")
        # Six displayed decimal places, 18 on-chain. No float or rounded comparisons.
        if bsc.amount(logs, tx, address) != row["micro"] * 10**12:
            raise bsc.PaymentError("amount")
        if time.time() >= row["expires"]:
            raise bsc.PaymentError("expired")
        return self.settle(uid, oid, row["total"], ref)


def init(s):
    s.db.executescript("""
 CREATE TABLE IF NOT EXISTS ledger(id integer primary key,uid integer,delta integer,reason text unique,stamp integer);
 CREATE TABLE IF NOT EXISTS coupons(code text primary key,pct integer,until integer,uses integer);
 CREATE TABLE IF NOT EXISTS discounts(oid text primary key,code text);
 CREATE TABLE IF NOT EXISTS stars(oid text primary key,amount integer,approval text);
 CREATE TABLE IF NOT EXISTS members(uid integer primary key,seen integer,news integer default 0,reminded integer default 0);
 CREATE TABLE IF NOT EXISTS sales(oid text primary key,cost integer,title text,stamp integer);
 CREATE TABLE IF NOT EXISTS replacements(oid text,stockid integer unique,stamp integer);
 CREATE TABLE IF NOT EXISTS notices(oid text primary key);
 CREATE TABLE IF NOT EXISTS drafts(token text primary key,uid integer,data text,until integer);
 CREATE TABLE IF NOT EXISTS issues(charge text primary key,uid integer,oid text,amount integer);
 """)


def move(s, uid, amount, reason):
    if not s.run(
        "update users set balance=balance+? where uid=? and balance+?>=0",
        amount,
        uid,
        amount,
    ).rowcount:
        raise ValueError
    s.run(
        "insert into ledger(uid,delta,reason,stamp) values(?,?,?,?)",
        uid,
        amount,
        reason,
        int(time.time()),
    )


def price(s, uid, pid, qty, code=""):
    p = s.one("select * from product where id=? and active", pid)
    if not p or not 1 <= qty <= s.available(pid):
        raise ValueError
    unit = p["price"]
    for n, c in json.loads(s.setting("tiers:" + str(pid), "[]")):
        if qty >= n:
            unit = min(unit, c)
    pct = int(s.setting("dealer:" + str(uid), "0"))
    if code:
        r = s.one(
            """select pct from coupons where code=? and until>? and uses>(
   select count(*) from discounts join orders on id=oid where code=? and status!='expired')
   and not exists(select 1 from discounts join orders on id=oid where code=? and uid=? and status!='expired')""",
            code,
            time.time(),
            code,
            code,
            uid,
        )
        if not r:
            raise ValueError
        pct = max(pct, r[0])
    return max(1, (unit * qty * (100 - pct) + 99) // 100)


def reserve(s, uid, pid, qty, total, code):
    if pid:
        if price(s, uid, pid, qty, code) != total:
            raise ValueError
        oid = s.reserve(
            uid, pid, qty, s.one("select price from product where id=?", pid)[0]
        )
        s.run("update orders set total=? where id=?", total, oid)
        if code:
            s.run("insert into discounts values(?,?)", oid, code)
    else:
        if not 100 <= total <= 10000000 or s.one(
            "select 1 from orders where uid=? and status in ('pending','review','authorized')",
            uid,
        ):
            raise ValueError
        oid = secrets.token_hex(6)
        now = int(time.time())
        s.run(
            "insert into orders values(?,?,null,0,?,'pending',?,null,?)",
            oid,
            uid,
            total,
            now + 1200,
            now,
        )
    return oid


def paid(s, o):
    if not o["pid"]:
        move(s, o["uid"], o["total"], "+" + o["id"])
    else:
        title = s.one("select category||' › '||name from product where id=?", o["pid"])[
            0
        ]
        s.run(
            "insert into sales values(?,?,?,?)",
            o["id"],
            int(s.setting("cost:" + str(o["pid"]), "0")) * o["qty"],
            title,
            int(time.time()),
        )


def review_stars(s, q, uid, confirm=False):
    row = s.one(
        "select * from orders join stars on oid=id where uid=? and oid=? and amount=?",
        uid,
        q["invoice_payload"],
        q["total_amount"],
    )
    if not row or q["currency"] != "XTR":
        return False
    if confirm:
        ref = "stars:" + q["telegram_payment_charge_id"]
        if row["status"] == "paid" and row["ref"] == ref:
            return True
        if row["status"] != "authorized":
            return False
        return s.settle(uid, row["id"], row["total"], ref)
    if row["status"] == "authorized":
        return row["approval"] == q["id"]
    if row["status"] != "pending" or row["expires"] <= time.time():
        return False
    s.run("update stars set approval=? where oid=?", q["id"], row["id"])
    s.run("update orders set status='authorized' where id=?", row["id"])
    return True


def read_stock(document, token):
    name = document.get("file_name", "").lower()
    if not name.endswith((".txt", ".xlsx")) or document.get("file_size", 0) > 2000000:
        raise ValueError
    from bot import api

    try:
        path = api(token, "getFile", file_id=document["file_id"])["file_path"]
        with urllib.request.urlopen(
            "https://api.telegram.org/file/bot" + token + "/" + path, timeout=12
        ) as res:
            data = res.read(2000001)
        if len(data) > 2000000:
            raise ValueError
        if name.endswith(".txt"):
            return data.decode("utf-8-sig").splitlines()
        import openpyxl

        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > 12000000:
                raise ValueError
        book = openpyxl.load_workbook(
            io.BytesIO(data), read_only=True, keep_links=False
        )
        try:
            return [
                str(c.value)
                for c, in book.active.iter_rows(max_col=1, max_row=10001)
                if c.value is not None and c.data_type != "f"
            ]
        finally:
            book.close()
    except Exception as e:
        raise ValueError from e


def pull(pid):
    url = os.environ.get("SUPPLIER_URL", "")
    if not url.startswith("https://") or not os.getenv("SUPPLIER_KEY"):
        raise ValueError

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *a):
            raise ValueError

    try:
        req = urllib.request.Request(
            url.rstrip("/") + "/" + str(int(pid)),
            headers={"Authorization": "Bearer " + os.environ["SUPPLIER_KEY"]},
        )
        with urllib.request.build_opener(NoRedirect).open(req, timeout=8) as r:
            lines = json.loads(r.read(2000001))["codes"]
        if not isinstance(lines, list) or not all(isinstance(x, str) for x in lines):
            raise ValueError
        return lines
    except Exception as e:
        raise ValueError from e


def snapshot(s):
    dest = Path(os.environ["STORE_DIR"]) / "backups"
    dest.mkdir(mode=0o700, exist_ok=True)
    name = dest / (time.strftime("%Y%m%d-%H%M%S") + "-" + secrets.token_hex(3) + ".enc")
    name.write_bytes(s.box.encrypt(s.db.serialize()))
    for old in sorted(dest.glob("*.enc"))[:-7]:
        old.unlink()
    return name.name
