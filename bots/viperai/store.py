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
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY,v TEXT);
        """)
        self.payments()
        if self.one("select 1 from stock limit 1"):
            self.box.decrypt(self.one("select secret from stock limit 1")[0])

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
        if (
            not p
            or price != p["price"]
            or not 1 <= qty <= 10
            or self.available(pid) < qty
        ):
            raise ValueError
        if self.one(
            "select 1 from orders where uid=? and status in ('pending','review')", uid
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
        if o["status"] not in ("pending", "review"):
            raise ValueError
        if self.one("select count(*) from stock where oid=?", oid)[0] != o["qty"]:
            raise ValueError
        self.run("update orders set status='paid',ref=? where id=?", ref, oid)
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
