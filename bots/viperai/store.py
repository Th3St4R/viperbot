import os, io, json, zipfile, urllib.request, re
from pathlib import Path
import bsc
import sqlite3, hashlib, time, secrets
from cryptography.fernet import Fernet

# Stock is partitioned by delivery method; existing rows keep the legacy method.
METHODS = {
    "account": ("📧 حساب آماده با رمز اولیه", "📧 Ready account and initial password"),
    "email": ("✉️ دعوت یا فعال‌سازی با ایمیل", "✉️ Email invitation or activation"),
    "self": (
        "🔐 فعال‌سازی روی حساب شخصی با لینک سرویس",
        "🔐 Personal account activation via service link",
    ),
    "link": ("🔗 لینک فعال‌سازی", "🔗 Activation link"),
    "key": ("🎟 کد لایسنس یا گیفت‌کارت", "🎟 License or gift code"),
    "manual": ("🛠 انجام دستی توسط پشتیبانی", "🛠 Manual fulfillment"),
    "legacy": ("📦 تحویل خودکار از انبار", "📦 Automatic delivery"),
}
MANUAL = {"email", "self", "manual"}
NEEDS_EMAIL = {"email", "self"}


def valid_email(value):
    if len(value) > 254 or not re.fullmatch(
        r"[a-zA-Z0-9._%+\-]{1,64}@[a-zA-Z0-9.-]+", value
    ):
        return False
    local, domain = value.split("@")
    parts = domain.split(".")
    return (
        not local.startswith(".")
        and not local.endswith(".")
        and ".." not in local
        and len(parts) > 1
        and parts[-1].isalpha()
        and len(parts[-1]) >= 2
        and all(
            0 < len(p) <= 63 and not p.startswith("-") and not p.endswith("-")
            for p in parts
        )
    )


def valid_emails(value, qty):
    lines = value.splitlines()
    return (
        len(value) <= 2000
        and len(lines) == qty
        and len(set(value.lower().splitlines())) == qty
        and all(map(valid_email, lines))
    )


def valid_links(value, qty):
    links = value.splitlines()
    return len(links) == qty and len(set(links)) == qty and all(map(valid_link, links))


def valid_link(value):
    from urllib.parse import urlsplit

    try:
        url = urlsplit(value)
        return bool(
            url.scheme == "https"
            and url.hostname
            and "." in url.hostname
            and not url.username
            and "@" not in url.netloc
            and "\\" not in value
            and not re.search(r"[\s\x00-\x1f]", value)
            and url.port in (None, 443)
            and len(value) <= 1000
        )
    except ValueError:
        return False


def normalize_stock(kind, line):
    line = line.strip()
    if not line or len(line.encode()) > 1000 or "\n" in line or "\r" in line:
        raise ValueError
    if kind == "account":
        email, sep, password = line.partition("|")
        if not sep or not valid_email(email.strip()) or not password.strip():
            raise ValueError
        line = email.strip() + "|" + password.strip()
    if kind == "link" and not valid_link(line):
        raise ValueError
    return line


def format_delivery(kind, line, en=False):
    if kind == "account":
        email, password = line.split("|", 1)
        if en:
            return f"📧 Email\n{email}\n🔑 Initial password\n{password}\nChange it at first sign-in."
        return f"📧 ایمیل\n{email}\n🔑 رمز اولیه\n{password}\nپس از اولین ورود رمز را تغییر دهید."
    if kind in ("link", "self"):
        return ("🔗 Activation link" if en else "🔗 لینک فعال‌سازی") + "\n" + line
    if kind == "key":
        return ("🎟 Redeem code" if en else "🎟 کد فعال‌سازی") + "\n" + line
    return line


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
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS cases(id INTEGER PRIMARY KEY REFERENCES tickets(id), subject TEXT, oid TEXT, state TEXT, updated INTEGER);
        CREATE TABLE IF NOT EXISTS posts(id INTEGER PRIMARY KEY, tid INTEGER REFERENCES tickets(id), sender INTEGER, staff INTEGER, stamp INTEGER, content BLOB);
        CREATE INDEX IF NOT EXISTS by_case ON posts(tid,id);
        CREATE TABLE IF NOT EXISTS staff(uid INTEGER PRIMARY KEY,role TEXT);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,uid INTEGER,stamp INTEGER,event TEXT);
        CREATE TABLE IF NOT EXISTS limits(uid INTEGER PRIMARY KEY,stamp INTEGER,n INTEGER);
        CREATE TABLE IF NOT EXISTS terms(oid TEXT PRIMARY KEY REFERENCES orders(id),days INTEGER,warranty INTEGER,started INTEGER,three INTEGER DEFAULT 0,one INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS abandoned(uid INTEGER PRIMARY KEY,pid INTEGER,qty INTEGER,stamp INTEGER);
        CREATE TABLE IF NOT EXISTS canned(id INTEGER PRIMARY KEY,body TEXT);
        """)
        if not self.setting("threads-v1"):
            with self.db:
                for r in self.run(
                    "select * from tickets where id not in (select id from cases)"
                ).fetchall():
                    subject = (r["body"] or "").split("\n")[0][:80]
                    self.run(
                        "insert into cases values(?,?,null,?,0)",
                        r["id"],
                        subject,
                        "answered" if r["reply"] else "open",
                    )
                    for staff, body in enumerate((r["body"], r["reply"])):
                        if body:
                            self.post(
                                r["id"],
                                0 if staff else r["uid"],
                                staff,
                                [body, "", ""],
                                0,
                            )
                    self.run(
                        "update tickets set body='',reply=null where id=?", r["id"]
                    )
                self.save("threads-v1", "1")
        self.payments()
        init(self)
        with self.db:
            if "kind" not in {r[1] for r in self.run("pragma table_info(stock)")}:
                self.run(
                    "alter table stock add column kind text not null default 'legacy'"
                )
            self.run("create index if not exists stock_mode on stock(pid,kind,oid)")
            if not self.setting("dollar-input-v1"):
                # Never interpret a pending old price prompt as a dollar amount.
                self.run(
                    """update users set step='' where step in ('create','newcat','newprice','newdetails')
                            or step like 'price:%' or step like 'cost:%' or step like 'tiers:%'"""
                )
                self.run("delete from settings where k like 'product-draft:%'")
                self.save("dollar-input-v1", "1")
            for row in self.run("select distinct category from product").fetchall():
                self.category_id(row[0])
        if self.one("select 1 from stock limit 1"):
            self.box.decrypt(self.one("select secret from stock limit 1")[0])

    def post(self, tid, uid, staff, data, now):
        self.run(
            "insert into posts(tid,sender,staff,stamp,content) values(?,?,?,?,?)",
            tid,
            uid,
            int(staff),
            now,
            self.box.encrypt(json.dumps(data).encode()),
        )
        self.run(
            "update cases set state=?,updated=? where id=?",
            "answered" if staff else "open",
            now,
            tid,
        )

    def category_id(self, path):
        parent = 0
        parts = path.split("/")
        for i in range(len(parts)):
            partial = "/".join(parts[: i + 1])
            row = self.one("select id from categories where path=?", partial)
            if row:
                parent = row[0]
            else:
                parent = self.run(
                    "insert into categories(parent,path) values(?,?)", parent, partial
                ).lastrowid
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

    def method(self, pid):
        return self.setting("delivery:" + str(int(pid)), "legacy") if pid else "legacy"

    def set_method(self, pid, kind):
        if kind not in METHODS or not self.one("select 1 from product where id=?", pid):
            raise ValueError
        self.save("delivery:" + str(int(pid)), kind)

    def fulfillment(self, oid):
        return self.one("select * from fulfillment where oid=?", oid)

    def finish(self, oid, result):
        row = self.one(
            "select f.*,o.uid,o.qty from fulfillment f join orders o on o.id=f.oid where f.oid=? and o.status='paid' and f.state='waiting'",
            oid,
        )
        if not row or not result or len(result) > 3500:
            raise ValueError
        if row["kind"] == "self" and not valid_links(result, row["qty"]):
            raise ValueError
        if not self.run(
            "update fulfillment set result=?,email=null,state='done' where oid=? and state='waiting'",
            self.box.encrypt(result.encode()),
            oid,
        ).rowcount:
            raise ValueError
        self.run("update terms set started=? where oid=?", int(time.time()), oid)
        return row["uid"]

    def supply(self, pid, lines, capacity=False):
        kind = self.method(pid)
        if (kind in MANUAL) != capacity:
            raise ValueError
        # Supplier adapters submit individual fulfillment codes through this interface.
        count = 0
        for line in lines:
            if not line.strip():
                continue
            data = normalize_stock(kind, line).encode()
            if data and len(data) <= 1000:
                count += self.run(
                    "insert or ignore into stock(pid,secret,digest,kind) values(?,?,?,?)",
                    pid,
                    self.box.encrypt(data),
                    hashlib.sha256(
                        b"account:" + data.split(b"|", 1)[0].lower()
                        if kind == "account"
                        else data
                    ).digest(),
                    kind,
                ).rowcount
        return count

    def available(self, pid):
        return self.one(
            "select count(*) from stock where pid=? and oid is null and kind=?",
            pid,
            self.method(pid),
        )[0]

    def capacity(self, pid, kind):
        if kind not in MANUAL:
            raise ValueError
        return self.one(
            """select count(*) filter (where stock.oid is null) as free,
                      count(*) filter (where f.state in ('reserved','waiting')) as busy
               from stock left join fulfillment f on f.oid=stock.oid
               where stock.pid=? and stock.kind=?""",
            pid,
            kind,
        )

    def set_capacity(self, pid, kind, target):
        # The caller runs in the same transaction as reservation and menu updates.
        if not 0 <= target <= 10000 or kind not in MANUAL:
            raise ValueError
        free, busy = self.capacity(pid, kind)
        if target < busy:
            raise ValueError
        self.set_method(pid, kind)
        delta = target - busy - free
        if delta > 0:
            self.supply(
                pid, (secrets.token_hex(16) for _ in range(delta)), capacity=True
            )
        elif delta < 0:
            self.run(
                """delete from stock where id in (
                       select id from stock where pid=? and kind=? and oid is null
                       order by id desc limit ?
                   )""",
                pid,
                kind,
                -delta,
            )
        return target - busy

    def expire(self):
        self.run(
            "update orders set status='expired' where status='pending' and expires<=?",
            int(time.time()),
        )
        self.run(
            "update stock set oid=null where oid in (select id from orders where status='expired')"
        )

        self.run(
            "update fulfillment set email=null,state='expired' where state='reserved' and oid in (select id from orders where status='expired')"
        )
        self.run("delete from drafts where until<=?", int(time.time()))

    def reserve(self, uid, pid, qty, price, email=""):
        kind = self.method(pid)
        if kind in NEEDS_EMAIL and qty > 10:
            raise ValueError
        if kind in NEEDS_EMAIL and not valid_emails(email, qty):
            raise ValueError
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
                "update stock set oid=? where id in (select id from stock where pid=? and kind=? and oid is null order by id limit ?)",
                oid,
                pid,
                kind,
                qty,
            ).rowcount
            != qty
        ):
            raise ValueError
        self.run(
            "insert into fulfillment(oid,kind,email,state) values(?,?,?,'reserved')",
            oid,
            kind,
            self.box.encrypt(email.encode()) if kind in NEEDS_EMAIL else None,
        )
        days, warranty = json.loads(self.setting("term:" + str(pid), "[0,0]"))
        self.run(
            "insert into terms(oid,days,warranty) values(?,?,?)", oid, days, warranty
        )
        self.run("delete from abandoned where uid=? and pid=?", uid, pid)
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
        if (
            self.setting("rate:" + oid)
            or ref.startswith("bank:")
            or o["status"] == "review"
        ):
            if not (
                self.verified(uid)
                and o["status"] == "review"
                and ref.startswith("bank:")
                and self.one(
                    "select 1 from receipts where oid=? and proof is not null", oid
                )
            ):
                raise ValueError
        if self.one("select count(*) from stock where oid=?", oid)[0] != o["qty"]:
            raise ValueError
        self.run("update orders set status='paid',ref=? where id=?", ref, oid)
        f = self.fulfillment(oid)
        if f:
            self.run(
                "update fulfillment set state=? where oid=?",
                "waiting" if f["kind"] in MANUAL else "done",
                oid,
            )
        if o["pid"]:
            self.run("delete from abandoned where uid=? and pid=?", uid, o["pid"])
            if not f or f["kind"] not in MANUAL:
                self.run(
                    "update terms set started=? where oid=?", int(time.time()), oid
                )
        paid(self, o)
        return True

    def delivery(self, uid, oid):
        f = self.one(
            "select f.* from fulfillment f join orders o on f.oid=o.id where o.uid=? and o.id=? and o.status='paid'",
            uid,
            oid,
        )
        if f and f["kind"] in MANUAL:
            return [self.box.decrypt(f["result"]).decode()] if f["result"] else []
        return [
            self.box.decrypt(row[0]).decode()
            for row in self.run(
                "select secret from stock join orders on orders.id=stock.oid where oid=? and uid=? and status='paid' and kind not in ('manual','self','email')",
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

    def verified(self, uid):
        return bool(
            self.one("select 1 from identity where uid=? and state='verified'", uid)
        )

    @staticmethod
    def review_id(proof):
        # Fernet generates a fresh ciphertext even when resubmitting the same photo.
        return hashlib.sha256(proof).hexdigest()[:24]

    def identify(self, uid, proof):
        if not proof:
            raise ValueError
        if not self.run(
            "insert into identity values(?,?,'review') on conflict(uid) do update set proof=excluded.proof,state='review' where identity.state='rejected'",
            uid,
            self.box.encrypt(proof.encode()),
        ).rowcount:
            raise ValueError

    def check_identity(self, uid, ok, token):
        row = self.one("select proof from identity where uid=? and state='review'", uid)
        if (
            not row
            or not row[0]
            or not secrets.compare_digest(self.review_id(row[0]), token)
        ):
            return False
        if not self.run(
            "update identity set proof=null,state=? where uid=? and state='review' and proof=?",
            "verified" if ok else "rejected",
            uid,
            row[0],
        ).rowcount:
            raise ValueError
        return True

    def receipt(self, uid, oid, proof, unique, toman):
        self.expire()
        if (
            not proof
            or not unique
            or toman <= 0
            or not self.verified(uid)
            or not self.setting("rate:" + oid)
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
 CREATE TABLE IF NOT EXISTS wallet_codes(id integer primary key,digest text unique not null,amount integer not null check(amount>0),expires integer not null,claimed_by integer references users(uid),claimed_at integer,revoked integer not null default 0);
 CREATE TABLE IF NOT EXISTS discounts(oid text primary key,code text);
 CREATE TABLE IF NOT EXISTS stars(oid text primary key,amount integer,approval text);
 CREATE TABLE IF NOT EXISTS members(uid integer primary key,seen integer,news integer default 0,reminded integer default 0);
 CREATE TABLE IF NOT EXISTS sales(oid text primary key,cost integer,title text,stamp integer);
 CREATE TABLE IF NOT EXISTS replacements(oid text,stockid integer unique,stamp integer);
 CREATE TABLE IF NOT EXISTS notices(oid text primary key);
 CREATE TABLE IF NOT EXISTS drafts(token text primary key,uid integer,data text,until integer);
 CREATE TABLE IF NOT EXISTS fulfillment(oid text primary key references orders(id),kind text not null,email blob,state text not null,result blob);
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



def issue_wallet_code(s, amount, days):
    """Issue a one-use promotional credit code; store only its hash."""
    if not isinstance(amount, int) or not 1 <= amount <= 100000000 or not isinstance(days, int) or not 1 <= days <= 365:
        raise ValueError
    code = "VP-" + secrets.token_hex(16).upper()
    digest = hashlib.sha256(code.encode()).hexdigest()
    row = s.run("insert into wallet_codes(digest,amount,expires) values(?,?,?)",
                digest, amount, int(time.time()) + days * 86400)
    return row.lastrowid, code


def redeem_wallet_code(s, uid, code):
    code = code.strip().upper()
    if not re.fullmatch(r"VP-[0-9A-F]{32}", code):
        raise ValueError
    digest = hashlib.sha256(code.encode()).hexdigest()
    now = int(time.time())
    # Savepoint keeps claiming and ledger credit atomic even if the caller catches an error.
    s.run("SAVEPOINT wallet_redeem")
    try:
        row = s.one("select id,amount from wallet_codes where digest=? and revoked=0 and claimed_by is null and expires>?", digest, now)
        if not row or not s.run("update wallet_codes set claimed_by=?,claimed_at=? where id=? and claimed_by is null and revoked=0 and expires>?", uid, now, row["id"], now).rowcount:
            raise ValueError
        move(s, uid, row["amount"], "gift:" + str(row["id"]))
        s.run("RELEASE wallet_redeem")
        return row["amount"]
    except Exception:
        s.run("ROLLBACK TO wallet_redeem")
        s.run("RELEASE wallet_redeem")
        raise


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


def reserve(s, uid, pid, qty, total, code, email=""):
    if pid:
        if price(s, uid, pid, qty, code) != total:
            raise ValueError
        oid = s.reserve(
            uid, pid, qty, s.one("select price from product where id=?", pid)[0], email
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


# group, kind (text/button), Persian, English, default button style
UI_TITLES = {
    "welcome": "پیام خوش\u200cآمدگویی",
    "product": "کارت محصول",
    "wallet_text": "موجودی کیف پول",
    "profile_text": "پروفایل",
    "order_card": "جزئیات سفارش",
    "buy_ok": "تأیید خرید",
    "credit_ok": "تأیید شارژ",
    "stars_btn": "پرداخت با استارز",
}
UI_ITEMS = {
    "t_admin_db9ec": (
        "admin",
        "t",
        "تعداد Stars برای یک دلار. صفر برای توقف صدور فاکتور جدید",
        "تعداد Stars برای یک دلار. صفر برای توقف صدور فاکتور جدید",
        "",
    ),
    "t_admin_bb14f": (
        "admin",
        "t",
        "نرخ نمایشی تومان برای هر دلار",
        "نرخ نمایشی تومان برای هر دلار",
        "",
    ),
    "t_admin_4aa2b": (
        "admin",
        "t",
        "شناسه عددی مشتری | درصد نمایندگی (صفر برای حذف)",
        "شناسه عددی مشتری | درصد نمایندگی (صفر برای حذف)",
        "",
    ),
    "t_admin_34742": (
        "admin",
        "t",
        "کد | درصد | اعتبار به روز | ظرفیت کل",
        "کد | درصد | اعتبار به روز | ظرفیت کل",
        "",
    ),
    "t_admin_f3945": (
        "admin",
        "t",
        "متن خبرنامه برای اعضایی که رضایت داده\u200cاند",
        "متن خبرنامه برای اعضایی که رضایت داده\u200cاند",
        "",
    ),
    "t_admin_e97a6": ("admin", "t", "نام جدید محصول", "نام جدید محصول", ""),
    "t_admin_71d0e": (
        "admin",
        "t",
        "متن جدید توضیحات و ضمانت",
        "متن جدید توضیحات و ضمانت",
        "",
    ),
    "t_admin_b1a0d": (
        "admin",
        "t",
        "هزینه تأمین هر واحد به دلار، مثلاً 12.50",
        "هزینه تأمین هر واحد به دلار، مثلاً 12.50",
        "",
    ),
    "t_admin_96524": (
        "admin",
        "t",
        "حداقل تعداد و قیمت واحد به دلار، مثال 10=14.5,20=13.99 یا 0 برای حذف",
        "حداقل تعداد و قیمت واحد به دلار، مثال 10=14.5,20=13.99 یا 0 برای حذف",
        "",
    ),
    "t_admin_2d55e": (
        "admin",
        "t",
        "شماره سفارش را بفرستید",
        "شماره سفارش را بفرستید",
        "",
    ),
    "t_admin_87d99": (
        "admin",
        "t",
        "نام جدید دکمه را بفرستید. برای بازنشانی - بفرستید.",
        "نام جدید دکمه را بفرستید. برای بازنشانی - بفرستید.",
        "",
    ),
    "t_admin_06614": (
        "admin",
        "t",
        "شماره سفارش برای جایگزینی یک کد از انبار",
        "شماره سفارش برای جایگزینی یک کد از انبار",
        "",
    ),
    "t_admin_d5a21": (
        "admin",
        "t",
        "الگوها به\u200cصورت مخفی و بدون موجودی ساخته می\u200cشوند. قیمت اولیه ۰٫۰۱ دلار فقط جای\u200cنگهدار است. قبل از نمایش، قیمت و شرایط واقعی را ثبت کنید.",
        "الگوها به\u200cصورت مخفی و بدون موجودی ساخته می\u200cشوند. قیمت اولیه ۰٫۰۱ دلار فقط جای\u200cنگهدار است. قبل از نمایش، قیمت و شرایط واقعی را ثبت کنید.",
        "",
    ),
    "t_admin_a54b0": (
        "admin",
        "t",
        "الگوها در انبار هستند.",
        "الگوها در انبار هستند.",
        "",
    ),
    "t_admin_359d0": (
        "admin",
        "t",
        "سفارش\u200cهای فروشگاه",
        "سفارش\u200cهای فروشگاه",
        "",
    ),
    "t_admin_a8287": ("admin", "t", "تنظیمات فروشگاه", "تنظیمات فروشگاه", ""),
    "t_admin_6560e": ("admin", "t", "دکمه را انتخاب کنید", "دکمه را انتخاب کنید", ""),
    "t_admin_9db85": ("admin", "t", "⚙️ مدیریت viperai", "⚙️ مدیریت viperai", ""),
    "t_admin_4c1cd": ("admin", "t", "رزرو آزاد شد", "رزرو آزاد شد", ""),
    "b_admin_74538": ("admin", "b", "➕ محصول", "➕ محصول", "success"),
    "b_admin_a1737": ("admin", "b", "🎨 رنگ دسته", "🎨 رنگ دسته", "primary"),
    "b_admin_23e99": ("admin", "b", "بازگشت", "بازگشت", "primary"),
    "b_admin_e03eb": (
        "admin",
        "b",
        "ساخت الگوهای فروشگاه",
        "ساخت الگوهای فروشگاه",
        "primary",
    ),
    "b_admin_eef86": ("admin", "b", "انبار", "انبار", "primary"),
    "b_admin_6b0cd": ("admin", "b", "⭐ نرخ Stars", "⭐ نرخ Stars", "primary"),
    "b_admin_10c14": ("admin", "b", "نرخ تومان", "نرخ تومان", "primary"),
    "b_admin_7bf6a": ("admin", "b", "نماینده", "نماینده", "primary"),
    "b_admin_f13a7": ("admin", "b", "کد تخفیف", "کد تخفیف", "primary"),
    "b_admin_5444e": ("admin", "b", "خبرنامه", "خبرنامه", "primary"),
    "b_admin_d6cca": ("admin", "b", "نام دکمه\u200cها", "نام دکمه\u200cها", "primary"),
    "b_admin_a7d64": (
        "admin",
        "b",
        "🎨 رنگ دکمه\u200cها",
        "🎨 رنگ دکمه\u200cها",
        "primary",
    ),
    "b_admin_1fd9e": (
        "admin",
        "b",
        "بکاپ رمزدار روی سرور",
        "بکاپ رمزدار روی سرور",
        "primary",
    ),
    "b_admin_8b8ce": (
        "admin",
        "b",
        "📁 دسته\u200cها و محصولات",
        "📁 دسته\u200cها و محصولات",
        "primary",
    ),
    "b_admin_c893d": ("admin", "b", "➕ ثبت سریع", "➕ ثبت سریع", "primary"),
    "b_admin_40eec": ("admin", "b", "📦 انبار", "📦 انبار", "primary"),
    "b_admin_5ce91": ("admin", "b", "الگوهای محصولات", "الگوهای محصولات", "primary"),
    "b_admin_0a1ef": (
        "admin",
        "b",
        "همه سفارش\u200cها",
        "همه سفارش\u200cها",
        "primary",
    ),
    "b_admin_599c3": ("admin", "b", "🎫 تیکت\u200cها", "🎫 تیکت\u200cها", "primary"),
    "b_admin_1b4ab": ("admin", "b", "متن شروع", "متن شروع", "primary"),
    "b_admin_d4cc1": ("admin", "b", "📊 آمار", "📊 آمار", "primary"),
    "b_admin_d381c": ("admin", "b", "صف بررسی", "صف بررسی", "primary"),
    "b_admin_cd867": ("admin", "b", "سفارش و جایگزینی", "سفارش و جایگزینی", "primary"),
    "b_admin_c9d49": ("admin", "b", "تنظیمات", "تنظیمات", "primary"),
    "t_alerts_4d830": (
        "alerts",
        "t",
        "متن شروع حداکثر ۲۰۰۰ حرف است.",
        "متن شروع حداکثر ۲۰۰۰ حرف است.",
        "",
    ),
    "timeout": (
        "alerts",
        "t",
        "⌛️ #{id} · مهلت پرداخت تمام شد. اگر پرداخت کرده\u200cاید با پشتیبانی تماس بگیرید.",
        "⌛️ #{id} · Expired. Contact support if already paid.",
        "",
    ),
    "reminder": (
        "alerts",
        "t",
        "👋 سری به محصولات جدید viperai بزنید.",
        "👋 Discover new products",
        "",
    ),
    "t_bank_09eb7": (
        "bank",
        "t",
        "برای پرداخت ریالی عکس روی کارت بانکی خودتان را بفرستید. فقط نام صاحب کارت و چهار رقم آخر دیده شود. بقیه شماره، تاریخ انقضا و CVV2 را قبل از ارسال بپوشانید. رمز یا کد پیامک نفرستید. عکس را مدیر بررسی می‌کند. تا تأیید مدیر پرداخت ریالی غیرفعال است.",
        "Send a photo of your own bank card showing only the cardholder name and last four digits. Cover all other digits, expiry and CVV before sending. Never send a PIN or SMS code. Bank transfer requires admin approval of the photo.",
        "",
    ),
    "t_bank_2cc1e": (
        "bank",
        "t",
        "رسید برای بررسی واریز ثبت شد.",
        "رسید برای بررسی واریز ثبت شد.",
        "",
    ),
    "t_bank_5136c": ("bank", "t", "صف بررسی", "صف بررسی", ""),
    "t_bank_ca486": ("bank", "t", "ثبت شد.", "ثبت شد.", ""),
    "t_bank_80ac1": ("bank", "t", "رد شد.", "رد شد.", ""),
    "t_bank_1746c": (
        "bank",
        "t",
        "فقط پس از مشاهده واریز قطعی، شناسه یکتای گردش حساب بانکی را وارد کنید.",
        "فقط پس از مشاهده واریز قطعی، شناسه یکتای گردش حساب بانکی را وارد کنید.",
        "",
    ),
    "t_bank_de08f": ("bank", "t", "تأیید شد.", "تأیید شد.", ""),
    "t_wallet_credit_d83cc": ("bank", "t", "💳 شارژ کیف پول", "💳 Wallet credit", ""),
    "t_20_minutes_from_22f36": (
        "bank",
        "t",
        "مهلت از صدور فاکتور ۲۰ دقیقه است. مبلغ دقیق باید بعد از کسر کارمزد برسد. لینک تراکنش BscScan یا هش را بفرستید.",
        "20 minutes from issue. Send the exact amount after fees, then paste the BscScan link or hash.",
        "",
    ),
    "t_bank_ec6a6": ("bank", "t", "درخواست احراز جدید", "درخواست احراز جدید", ""),
    "t_bank_daba9": (
        "bank",
        "t",
        "⏳ عکس کارت دریافت شد. منتظر تأیید مدیر بمانید.",
        "⏳ Photo received. Awaiting admin approval.",
        "",
    ),
    "t_payment_under_r_26c52": (
        "bank",
        "t",
        "پرداخت نیاز به بررسی دارد، دوباره پرداخت نکنید.",
        "Payment under review. Do not pay again.",
        "",
    ),
    "t_under_review_7c5fe": ("bank", "t", "در انتظار بررسی مدیر", "Under review", ""),
    "t_already_verifie_a8d73": (
        "bank",
        "t",
        "قبلاً تأیید شده است",
        "Already verified",
        "",
    ),
    "b_bank_3dd87": ("bank", "b", "تأیید", "تأیید", "primary"),
    "b_bank_a7196": ("bank", "b", "رد", "رد", "danger"),
    "b_bank_92148": ("bank", "b", "ثبت شناسه بانکی", "ثبت شناسه بانکی", "primary"),
    "b_bank_d381c": ("bank", "b", "صف بررسی", "صف بررسی", "primary"),
    "t_already_deliver_b025f": (
        "bank",
        "t",
        "این سفارش قبلاً تحویل شده.",
        "Already delivered.",
        "",
    ),
    "t_send_a_bscscan__3ff12": (
        "bank",
        "t",
        "لینک تراکنش BscScan یا هش ۶۴ رقمی را بفرستید.",
        "Send a BscScan transaction link or 64-digit hash.",
        "",
    ),
    "t_network_unavail_74740": (
        "bank",
        "t",
        "ارتباط با شبکه برقرار نشد. کمی بعد دوباره بررسی کنید.",
        "Network unavailable. Retry later.",
        "",
    ),
    "t_not_found_or_aw_cb97e": (
        "bank",
        "t",
        "تراکنش پیدا نشد یا هنوز نهایی نشده. کمی بعد دوباره هش را بفرستید.",
        "Not found or awaiting finality. Retry later.",
        "",
    ),
    "t_transaction_fai_6ff79": (
        "bank",
        "t",
        "تراکنش موفق نیست.",
        "Transaction failed.",
        "",
    ),
    "t_no_unique_bep20_a4bb9": (
        "bank",
        "t",
        "انتقال یکتای USDT روی BEP20 به آدرس فاکتور پیدا نشد.",
        "No unique BEP20 USDT transfer to this address.",
        "",
    ),
    "t_transfer_outsid_a7b6a": (
        "bank",
        "t",
        "زمان تراکنش با مهلت فاکتور تطابق ندارد.",
        "Transfer outside invoice window.",
        "",
    ),
    "t_amount_mismatch_d4b73": (
        "bank",
        "t",
        "مبلغ دریافتی با مبلغ دقیق فاکتور تطابق ندارد.",
        "Amount mismatch.",
        "",
    ),
    "t_transaction_alr_2b777": (
        "bank",
        "t",
        "این تراکنش قبلاً ثبت شده.",
        "Transaction already used.",
        "",
    ),
    "t_invoice_closed__4d8de": (
        "bank",
        "t",
        "مهلت فاکتور تمام شده. با پشتیبانی تماس بگیرید.",
        "Invoice closed. Contact support.",
        "",
    ),
    "t_incompatible_in_6e114": (
        "bank",
        "t",
        "این فاکتور مربوط به شبکه فعلی نیست.",
        "Incompatible invoice network.",
        "",
    ),
    "t_do_not_pay_twic_b74b4": (
        "bank",
        "t",
        "دوباره پرداخت نکنید.",
        "Do not pay twice.",
        "",
    ),
    "b_check_payment_53652": (
        "bank",
        "b",
        "✅ بررسی پرداخت",
        "Check payment",
        "primary",
    ),
    "b_support_7c56b": ("bank", "b", "پشتیبانی", "Support", "primary"),
    "t_support_vipersu_363ee": (
        "help",
        "t",
        "❤️ بخش پشتیبانی",
        "🎧 Support · @vipersupp\nWrite a message or choose below.",
        "",
    ),
    "t_subject_8d7e1": ("help", "t", "موضوع تیکت را بنویسید:", "Subject", ""),
    "t_message_never_s_3f8f1": (
        "help",
        "t",
        "پیام خود را بنویسید:\nعکس یا فایل هم پذیرفته می‌شود. رمز یا کد ورود نفرستید.",
        "Message. Never send passwords or login codes.",
        "",
    ),
    "t_which_product_d_81200": (
        "help",
        "t",
        "چه محصولی نیاز دارید؟",
        "Which product do you need?",
        "",
    ),
    "t_describe_the_is_ff612": (
        "help",
        "t",
        "مشکل این سفارش را توضیح دهید.",
        "Describe the issue.",
        "",
    ),
    "t_my_tickets_4055c": ("help", "t", "تیکت\u200cهای من", "My tickets", ""),
    "t_your_message_0190d": ("help", "t", "پیام خود را بنویسید", "Your message", ""),
    "t_help_2274d": ("help", "t", "پاسخ ثبت شد", "پاسخ ثبت شد", ""),
    "t_ticket_submitte_8e75c": ("help", "t", "تیکت ثبت شد", "Ticket submitted", ""),
    "t_waiting_08b23": ("help", "t", "در انتظار پاسخ", "Waiting", ""),
    "b_help_cb0d4": ("help", "b", "پاسخ", "پاسخ", "primary"),
    "b_new_ticket_a2d5b": ("help", "b", "تیکت جدید", "New ticket", "primary"),
    "b_my_tickets_7c89d": ("help", "b", "تیکت\u200cهای من", "My tickets", "primary"),
    "b_order_issue_bd583": ("help", "b", "مشکل سفارش", "Order issue", "primary"),
    "b_follow_up_bc790": ("help", "b", "پیگیری", "Follow up", "primary"),
    "t_main_bd2fa": ("main", "t", "🌐 زبان / Language", "🌐 زبان / Language", ""),
    "welcome": (
        "main",
        "t",
        "🛍 فروشگاه viperai\nهر چیزی که نیاز داری اینجا هست\n\n🏪 فروشگاه — موجودی لحظه\u200cای و خرید سریع\n\n💳 کیف پول — افزایش موجودی\n\n👤 پروفایل — اطلاعات کاربر\n\n📦 سفارش\u200cها — مشاهده\u200cی لیست سفارش\u200cها\n\n🎧 پشتیبانی — راهنمایی و مشکلات سفارش\n\nیکی از گزینه\u200cهای زیر را انتخاب کنید 👇\n\n@viperping",
        "🛍 viperai\nChoose an option below 👇\n@viperping",
        "",
    ),
    "shop": ("main", "b", "🏪 فروشگاه", "🏪 Shop", "primary"),
    "wallet": ("main", "b", "💳 کیف پول", "💳 Wallet", "primary"),
    "profile": ("main", "b", "👤 پروفایل", "👤 Profile", "primary"),
    "support": ("main", "b", "🎧 پشتیبانی", "🎧 Support", "danger"),
    "orders": ("main", "b", "📦 سفارش\u200cها", "📦 Orders", "primary"),
    "lang": ("main", "b", "🌐 زبان", "🌐 Language", "success"),
    "b_main_d56a1": ("main", "b", "فارسی", "فارسی", "primary"),
    "b_main_333d3": ("main", "b", "English", "English", "primary"),
    "b_nav_11978": ("nav", "b", "⚙️ مدیریت", "⚙️ مدیریت", "primary"),
    "b_home_cd3de": ("nav", "b", "🏠 منوی اصلی", "🏠 Home", "primary"),
    "invalid": (
        "nav",
        "t",
        "ورودی نامعتبر یا تکراری است. دوباره تلاش کنید.",
        "Invalid or duplicate input.",
        "",
    ),
    "t_orders_a8c43": ("orders", "t", "📦 سفارش\u200cها", "Orders", ""),
    "b_report_issue_f1f31": ("orders", "b", "پشتیبانی", "Report issue", "primary"),
    "b_orders_72cf9": ("orders", "b", "لیست سفارش\u200cها", "Orders", "primary"),
    "b_show_delivery_7cf21": (
        "orders",
        "b",
        "📁 اطلاعات تحویل\u200cشده",
        "Show delivery",
        "primary",
    ),
    "b_buy_again_92752": ("orders", "b", "خرید مجدد", "Buy again", "primary"),
    "order_card": (
        "orders",
        "t",
        "🧾 #{id}\n📌 {title} × {qty}\n{status}\n💵 {total}\n⏱ {date}",
        "🧾 #{id}\n📌 {title} × {qty}\n{status}\n💵 {total}\n⏱ {date}",
        "",
    ),
    "buy_ok": (
        "orders",
        "t",
        "✅ خرید موفق · #{id} · {total}",
        "✅ Purchased · #{id} · {total}",
        "",
    ),
    "t_top_up_is_unava_b54e5": (
        "pay",
        "t",
        "\nشارژ هنوز فعال نشده.",
        "\nTop-up is unavailable.",
        "",
    ),
    "t_amount_in_usd_m_84ea3": (
        "pay",
        "t",
        "💵 مبلغ شارژ به دلار، حداقل ۱ دلار",
        "Amount in USD, minimum $1",
        "",
    ),
    "t_cancelled_conta_c737e": (
        "pay",
        "t",
        "لغو شد. اگر پرداخت کرده\u200cاید به پشتیبانی پیام دهید.",
        "Cancelled. Contact support if already paid.",
        "",
    ),
    "t_enter_quantity_8ecc5": ("pay", "t", "تعداد را بنویسید", "Enter quantity", ""),
    "t_enter_promo_cod_b892e": (
        "pay",
        "t",
        "کد تخفیف را بفرستید",
        "Enter promo code",
        "",
    ),
    "t_insufficient_cr_fa50a": (
        "pay",
        "t",
        "موجودی کافی نیست.",
        "Insufficient credit.",
        "",
    ),
    "t_you_have_an_ope_49693": (
        "pay",
        "t",
        "یک فاکتور باز دارید.",
        "You have an open invoice.",
        "",
    ),
    "t_pay_within_20_m_aefa0": (
        "pay",
        "t",
        "مهلت پرداخت ۲۰ دقیقه",
        "Pay within 20 minutes",
        "",
    ),
    "b_pay_f5ae7": ("pay", "b", "−", "−", "primary"),
    "b_pay_f9073": ("pay", "b", "+", "+", "primary"),
    "b_pay_78fe6": ("pay", "b", "USDT · BEP20", "USDT · BEP20", "primary"),
    "t_quote_expired_o_2e094": (
        "pay",
        "t",
        "فاکتور منقضی شده یا استفاده شده است.",
        "Quote expired or used.",
        "",
    ),
    "b_cancel_ca764": ("pay", "b", "لغو", "Cancel", "primary"),
    "b_custom_quantity_d1494": (
        "pay",
        "b",
        "تعداد دلخواه",
        "Custom quantity",
        "primary",
    ),
    "b_promo_code_cdd24": ("pay", "b", "کد تخفیف دارم", "Promo code", "primary"),
    "b_buy_all_5b865": ("pay", "b", "🛒 خرید همه", "Buy all", "primary"),
    "b_pay_from_wallet_7a265": (
        "pay",
        "b",
        "💳 پرداخت از کیف پول",
        "Pay from wallet",
        "primary",
    ),
    "b_bank_transfer_385df": ("pay", "b", "کارت به کارت", "Bank transfer", "primary"),
    "b_verify_card_67be9": (
        "pay",
        "b",
        "🪪 احراز هویت برای پرداخت ریالی",
        "Verify card",
        "primary",
    ),
    "t_invalid_or_expi_78c50": (
        "pay",
        "t",
        "کد نامعتبر، مصرف\u200cشده یا منقضی است.",
        "Invalid or expired code.",
        "",
    ),
    "b_top_up_c506e": ("pay", "b", "افزایش موجودی", "Top up", "primary"),
    "stars_btn": ("pay", "b", "⭐ {stars} Stars", "⭐ {stars} Stars", "success"),
    "b_back_4cbfa": ("shop", "b", "بازگشت", "Back", "primary"),
    "t_product_name_00b46": ("shop", "t", "نام محصول را بنویسید", "Product name", ""),
    "t_choose_a_catego_598ae": (
        "shop",
        "t",
        "📁 دسته\u200cها را انتخاب کنید",
        "📁 Choose a category",
        "",
    ),
    "t_results_62914": ("shop", "t", "نتایج", "Results", ""),
    "b_buy_1b6d2": ("shop", "b", "خرید", "Buy", "success"),
    "b_unsubscribe_47429": ("shop", "b", "🔕 لغو اعلان", "Unsubscribe", "primary"),
    "b_stock_and_price_c31bf": (
        "shop",
        "b",
        "🔔 خبرم کن وقتی موجود شد یا قیمت کم شد",
        "Stock and price alerts",
        "primary",
    ),
    "b_search_039c3": ("shop", "b", "🔎 جستجو", "Search", "primary"),
    "b_request_product_8cd58": (
        "shop",
        "b",
        "درخواست محصول",
        "Request product",
        "primary",
    ),
    "b_refresh_ce0ee": ("shop", "b", "به\u200cروزرسانی", "Refresh", "primary"),
    "product": (
        "shop",
        "t",
        "{product}\n\n📦 موجودی · {stock}\n💵 {price}{tiers}",
        "{product}\n\n📦 Stock · {stock}\n💵 {price}{tiers}",
        "",
    ),
    "t_stock_bac8d": ("stock", "t", "ثبت شد ✅", "ثبت شد ✅", ""),
    "t_stock_d0a5a": ("stock", "t", "کد جایگزین ثبت شد.", "کد جایگزین ثبت شد.", ""),
    "t_stock_bec60": ("stock", "t", "در صف ارسال", "در صف ارسال", ""),
    "t_stock_32d56": ("stock", "t", "📦 انبار", "📦 انبار", ""),
    "t_stock_8b193": ("stock", "t", "تیکت\u200cهای باز", "تیکت\u200cهای باز", ""),
    "t_stock_56567": ("stock", "t", "موجودی کافی نیست", "موجودی کافی نیست", ""),
    "t_stock_56176": (
        "stock",
        "t",
        "نام دسته باید ۱ تا ۴۵ حرف و بدون / و | باشد. حداکثر طول مسیر ۲۵۰ حرف است.",
        "نام دسته باید ۱ تا ۴۵ حرف و بدون / و | باشد. حداکثر طول مسیر ۲۵۰ حرف است.",
        "",
    ),
    "t_stock_89cd7": (
        "stock",
        "t",
        "این دسته از قبل وجود دارد. نام دیگری بفرستید.",
        "این دسته از قبل وجود دارد. نام دیگری بفرستید.",
        "",
    ),
    "t_stock_7053c": (
        "stock",
        "t",
        "هر سطح دسته باید ۱ تا ۴۵ حرف باشد. ورودی را دوباره بفرستید.",
        "هر سطح دسته باید ۱ تا ۴۵ حرف باشد. ورودی را دوباره بفرستید.",
        "",
    ),
    "t_stock_2f4e6": (
        "stock",
        "t",
        "این محصول قبلاً ثبت شده. از انبار ویرایش کنید یا دسته | نام جدید بفرستید.",
        "این محصول قبلاً ثبت شده. از انبار ویرایش کنید یا دسته | نام جدید بفرستید.",
        "",
    ),
    "t_stock_c56fa": (
        "stock",
        "t",
        "ابتدا قیمت واقعی و توضیحات را ثبت کنید.",
        "ابتدا قیمت واقعی و توضیحات را ثبت کنید.",
        "",
    ),
    "t_stock_aa95c": (
        "stock",
        "t",
        "نام محصول حداکثر ۴۵ حرف باشد.",
        "نام محصول حداکثر ۴۵ حرف باشد.",
        "",
    ),
    "t_stock_e21a4": (
        "stock",
        "t",
        "نام تکراری است. نام دیگری بفرستید.",
        "نام تکراری است. نام دیگری بفرستید.",
        "",
    ),
    "b_stock_1da5d": ("stock", "b", "افزودن موجودی", "افزودن موجودی", "primary"),
    "b_stock_bbc37": ("stock", "b", "قیمت", "قیمت", "primary"),
    "b_stock_4d27e": ("stock", "b", "نام", "نام", "primary"),
    "b_stock_bd271": ("stock", "b", "توضیحات", "توضیحات", "primary"),
    "b_stock_5732a": ("stock", "b", "قیمت پلکانی", "قیمت پلکانی", "primary"),
    "b_stock_cb93b": ("stock", "b", "هزینه تأمین", "هزینه تأمین", "primary"),
    "b_stock_bdeec": (
        "stock",
        "b",
        "➕ محصول دیگر در همین دسته",
        "➕ محصول دیگر در همین دسته",
        "primary",
    ),
    "b_stock_eb4cb": ("stock", "b", "🎨 رنگ محصول", "🎨 رنگ محصول", "primary"),
    "b_stock_60cd3": ("stock", "b", "📁 دسته محصول", "📁 دسته محصول", "primary"),
    "t_stock_a64b5": (
        "stock",
        "t",
        "ایموجی یا دسته و نام را با | جدا کنید.\nمثال\n🤖 | ChatGPT Plus",
        "ایموجی یا دسته و نام را با | جدا کنید.\nمثال\n🤖 | ChatGPT Plus",
        "",
    ),
    "t_stock_f03e0": (
        "stock",
        "t",
        "نام محصول باید بین ۱ تا ۴۵ حرف باشد. دوباره بفرستید.",
        "نام محصول باید بین ۱ تا ۴۵ حرف باشد. دوباره بفرستید.",
        "",
    ),
    "t_stock_206e1": (
        "stock",
        "t",
        "نام دسته را بفرستید. مثال\nهوش مصنوعی/ChatGPT",
        "نام دسته را بفرستید. مثال\nهوش مصنوعی/ChatGPT",
        "",
    ),
    "t_stock_ca26a": ("stock", "t", "دسته | نام محصول", "دسته | نام محصول", ""),
    "b_stock_a5a7e": ("stock", "b", "محصول", "محصول", "primary"),
    "t_stock_e7c14": (
        "stock",
        "t",
        "نام را همراه ایموجی حداکثر در ۴۵ حرف بفرستید.",
        "نام را همراه ایموجی حداکثر در ۴۵ حرف بفرستید.",
        "",
    ),
    "b_stock_dd6ff": (
        "stock",
        "b",
        "دریافت از تأمین\u200cکننده",
        "دریافت از تأمین\u200cکننده",
        "primary",
    ),
    "b_stock_a81d8": ("stock", "b", "تأیید ارسال", "تأیید ارسال", "primary"),
    "t_stock_c5809": (
        "stock",
        "t",
        "عنوان دکمه حداکثر ۴۵ حرف است.",
        "عنوان دکمه حداکثر ۴۵ حرف است.",
        "",
    ),
    "b_stock_13e72": (
        "stock",
        "b",
        "فقط پس از بررسی عدم وصول Stars، آزادسازی",
        "فقط پس از بررسی عدم وصول Stars، آزادسازی",
        "danger",
    ),
    "b_stock_6faf4": (
        "stock",
        "b",
        "ارسال یک کد جایگزین از انبار",
        "ارسال یک کد جایگزین از انبار",
        "danger",
    ),
    "catalog_banner": ("stock", "b", "🖼 تصویر اختصاصی", "🖼 Custom image", "primary"),
    "catalog_banner_prompt": ("stock", "t", "عکس اختصاصی این بخش را به صورت Photo بفرستید.", "Send the custom image as a Telegram photo.", ""),
    "catalog_banner_saved": ("stock", "t", "تصویر ذخیره شد.", "Image saved.", ""),
    "catalog_banner_remove": ("stock", "b", "حذف تصویر", "Remove image", "danger"),
    "wallet_history_empty": ("wallet", "t", "هنوز تراکنشی ثبت نشده است.", "No transactions yet.", ""),
    "wallet_identity": ("wallet", "t", "احراز کارت: {status}", "Card verification: {status}", ""),
    "wallet_redeem": ("wallet", "b", "🎁 کد هدیه کیف پول", "🎁 Wallet gift code", "primary"),
    "wallet_code_prompt": ("wallet", "t", "کد هدیه یک‌بارمصرف خود را وارد کنید.", "Enter your single-use gift code.", ""),
    "wallet_code_invalid": ("wallet", "t", "کد نامعتبر، استفاده‌شده یا منقضی است.", "Invalid, used or expired code.", ""),
    "wallet_code_success": ("wallet", "t", "✅ اعتبار هدیه اضافه شد: {total}", "✅ Gift credit added: {total}", ""),
    "wallet_code_admin": ("admin", "b", "🎁 مدیریت کد هدیه", "🎁 Manage gift codes", "primary"),
    "wallet_code_create": ("admin", "b", "ساخت کد هدیه", "Create gift code", "success"),
    "wallet_code_revoke": ("admin", "b", "لغو کد # {id}", "Revoke code # {id}", "danger"),
    "wallet_code_create_prompt": ("admin", "t", "مبلغ اعتبار هدیه به دلار | تعداد روز اعتبار. مثال: 5.50|30", "Gift credit in USD | validity in days. Example: 5.50|30", ""),
    "wallet_code_created": ("admin", "t", "کد هدیه #{id} ساخته شد. مبلغ: {total}. کد فقط یک بار نمایش داده می‌شود.", "Gift code #{id} created. Credit: {total}. The code is shown only once.", ""),
    "wallet_code_list": ("admin", "t", "کدهای هدیه اخیر", "Recent gift codes", ""),
    "wallet_code_revoked": ("admin", "t", "کد غیرفعال شد.", "Code revoked.", ""),
    "b_top_up_cb09d": ("wallet", "b", "افزایش موجودی", "Top up", "success"),
    "b_transactions_1dcf1": ("wallet", "b", "گردش حساب", "Transactions", "primary"),
    "b_orders_40424": ("wallet", "b", "سفارش\u200cها", "Orders", "primary"),
    "b_wallet_a8503": ("wallet", "b", "کیف پول", "Wallet", "primary"),
    "b_mute_news_fadcd": ("wallet", "b", "🔕 لغو خبرنامه", "Mute news", "primary"),
    "b_subscribe_to_ne_b1346": (
        "wallet",
        "b",
        "🔔 عضویت در خبرنامه",
        "Subscribe to news",
        "primary",
    ),
    "wallet_text": (
        "wallet",
        "t",
        "💳 موجودی کیف پول\n{balance}",
        "Wallet balance\n{balance}",
        "",
    ),
    "profile_text": (
        "wallet",
        "t",
        "👤 {uid}\n💳 {balance}\n📦 {count} · {spent}\nتخفیف نمایندگی · {discount}",
        "👤 {uid}\n💳 {balance}\n📦 {count} · {spent}\nReseller discount · {discount}",
        "",
    ),
    "credit_ok": (
        "wallet",
        "t",
        "✅ کیف پول شارژ شد · #{id} · {total}",
        "✅ Wallet credited · #{id} · {total}",
        "",
    ),
}

UI_ITEMS.update(
    {
        "prev": ("nav", "b", "◀", "◀", "primary"),
        "next": ("nav", "b", "▶", "▶", "primary"),
        "subcategory": ("stock", "b", "➕ زیردسته", "➕ Subcategory", "primary"),
        "rootcat": ("stock", "b", "➕ دسته اصلی", "➕ Category", "primary"),
        "delivered": ("orders", "b", "📦", "📦", "primary"),
        "returnhome": ("orders", "b", "🏠", "🏠", "primary"),
        "inspectbtn": ("admin", "b", "جزئیات", "Details", "primary"),
        "alertbuy": ("alerts", "b", "🛒 خرید", "🛒 Buy", "primary"),
        "noticebtn": ("alerts", "b", "🛍", "🛍", "primary"),
        "available": (
            "alerts",
            "t",
            "😎 موجود شد!\n\n{product}\n💵 {price}",
            "😎 Back in stock!\n\n{product}\n💵 {price}",
            "",
        ),
        "drop": (
            "alerts",
            "t",
            "🏷️ کاهش قیمت!\n\n{product}\n💵 {old} ← {price} ({percent} ارزان‌تر)",
            "🏷️ Price drop!\n\n{product}\n💵 {old} → {price} ({percent} off)",
            "",
        ),
        "historytitle": ("wallet", "t", "💳 گردش حساب", "💳 Transactions", ""),
        "state_paid": ("orders", "t", "تأیید شده", "Paid", ""),
        "state_pending": ("orders", "t", "در انتظار پرداخت", "Pending", ""),
        "state_authorized": ("orders", "t", "در حال پردازش", "Processing", ""),
        "state_review": ("orders", "t", "در حال بررسی", "Under review", ""),
        "state_expired": ("orders", "t", "بسته شده", "Closed", ""),
    }
)
UI_ITEMS["invoice_error"] = (
    "pay",
    "t",
    "فاکتور #{id} ارسال نشد. رزرو آزاد شد. برای بررسی با پشتیبانی تماس بگیرید.",
    "Invoice #{id} could not be sent. Reservation released. Contact support.",
    "",
)

UI_ITEMS.update(
    {
        "checkout": (
            "pay",
            "t",
            "روش پرداخت را انتخاب کنید\n📦 {title}\n✅ {stock}\n{qty} × {price}{savings}\n🧮 جمع کل · {total}",
            "Select payment\n📦 {title}\n✅ {stock}\n{qty} × {price}{savings}\n🧮 Total · {total}",
            "",
        ),
        "charge_quote": (
            "pay",
            "t",
            "💳 شارژ کیف پول\n🧮 جمع کل · {total}",
            "💳 Wallet top-up\n🧮 Total · {total}",
            "",
        ),
        "hide_product": ("stock", "b", "مخفی کردن", "Hide", "primary"),
        "show_product": ("stock", "b", "نمایش", "Show", "primary"),
    }
)
UI_TITLES.update(
    {
        "checkout": "صورتحساب خرید",
        "charge_quote": "صورتحساب شارژ",
        "drop": "اعلان کاهش قیمت",
        "available": "اعلان موجودی",
    }
)

for _kind, (_fa, _en) in METHODS.items():
    UI_ITEMS["method_" + _kind] = ("shop", "t", _fa, _en, "")
UI_ITEMS.update(
    {
        "ask_email": (
            "pay",
            "t",
            "فقط ایمیل حساب را بفرستید. بعد از پرداخت، مدیر فروشگاه آن را برای فعال‌سازی می‌بیند. رمز یا کد ورود نفرستید.",
            "Enter only your email. The store admin will see it after payment for activation. Never send passwords or login codes.",
            "",
        ),
        "edit_email": ("pay", "b", "✏️ تغییر ایمیل", "Edit email", "primary"),
        "pending_work": (
            "orders",
            "t",
            "⏳ پرداخت تأیید شد · در انتظار انجام",
            "Paid · Awaiting fulfillment",
            "",
        ),
        "finished_msg": ("orders", "t", "✅ تحویل شد", "✅ Fulfilled", ""),
        "work_queue": (
            "admin",
            "b",
            "⏳ صف فعال‌سازی",
            "Pending activations",
            "primary",
        ),
        "numeric_stock": (
            "stock",
            "b",
            "🔢 تنظیم موجودی عددی",
            "Set numeric stock",
            "primary",
        ),
        "add_capacity": ("stock", "b", "افزودن ظرفیت", "Add capacity", "primary"),
        "choose_delivery": (
            "stock",
            "b",
            "🚚 تغییر روش تحویل",
            "Change delivery method",
            "primary",
        ),
    }
)

UI_ITEMS.update(
    {
        "unfinished": (
            "alerts",
            "t",
            "🛍 خریدتان نیمه‌کاره ماند. قیمت و موجودی را دوباره بررسی کنید.",
            "Your checkout was not completed. Check current availability and price.",
            "",
        ),
        "renew3": (
            "alerts",
            "t",
            "⏳ تا پایان اشتراک حداکثر ۳ روز مانده.",
            "Your subscription ends within 3 days.",
            "",
        ),
        "renew1": (
            "alerts",
            "t",
            "⏰ اشتراک شما در ۲۴ ساعت آینده به پایان می‌رسد.",
            "Your subscription expires within 24 hours.",
            "",
        ),
        "ops": ("admin", "b", "⚙️ مدیریت پیشرفته", "Management", "primary"),
        "policy": (
            "stock",
            "b",
            "🛡 اشتراک، گارانتی و موجودی",
            "Subscription, warranty and stock",
            "primary",
        ),
    }
)

UI_ITEMS.update(
    {
        "case_received": (
            "help",
            "t",
            "✅ گزارش شما ثبت شد (تیکت #{id}). به‌زودی بررسی می‌شود.",
            "✅ Report received (ticket #{id}). We’ll review it shortly.",
            "",
        ),
        "case_reply": (
            "help",
            "t",
            "💬 پاسخ جدید برای تیکت #{id}:",
            "💬 New reply for ticket #{id}:",
            "",
        ),
        "close_ticket": ("help", "b", "بستن تیکت", "Close ticket", "danger"),
        "reopen_ticket": ("help", "b", "بازگشایی", "Reopen", "primary"),
        "claim_ticket": (
            "orders",
            "b",
            "🛡 درخواست گارانتی",
            "Warranty claim",
            "primary",
        ),
        "repeat_subscription": (
            "orders",
            "b",
            "🔄 خرید مجدد اشتراک",
            "Buy subscription again",
            "primary",
        ),
    }
)


UI_TITLES["alertbuy"] = "دکمه خرید زیر اعلان‌ها"
UI_ITEMS.update(
    {
        "alert_edit": (
            "admin",
            "b",
            "🔔 متن و دکمه اعلان‌ها",
            "🔔 Product alerts",
            "primary",
        ),
        "category_edit": (
            "stock",
            "b",
            "✏️ عنوان و ایموجی دسته",
            "Edit category button",
            "primary",
        ),
        "subs_btn": ("orders", "b", "📅 اشتراک‌های من", "My subscriptions", "primary"),
        "mute_on": (
            "wallet",
            "b",
            "🔔 یادآوری خرید و تمدید",
            "🔔 Purchase reminders",
            "primary",
        ),
        "mute_off": (
            "wallet",
            "b",
            "🔕 یادآوری خرید و تمدید",
            "🔕 Purchase reminders",
            "primary",
        ),
        "quantity_btn": ("pay", "b", "{qty}", "{qty}", "primary"),
    }
)

UI_ITEMS.update(
    {
        "older_btn": ("nav", "b", "قدیمی\u200cتر", "Older", "primary"),
        "newer_btn": ("nav", "b", "جدیدتر", "Newer", "primary"),
        "active_btn": ("help", "b", "فعال", "Open", "primary"),
        "closed_btn": ("help", "b", "بسته\u200cشده", "Closed", "primary"),
        "switch_maintenance": ("tools", "b", "حالت تعمیرات", "حالت تعمیرات", "primary"),
        "switch_backup": (
            "tools",
            "b",
            "بکاپ خودکار روزانه",
            "بکاپ خودکار روزانه",
            "primary",
        ),
        "switch_renew": ("tools", "b", "یادآوری تمدید", "یادآوری تمدید", "primary"),
        "switch_cart": (
            "tools",
            "b",
            "یادآوری خرید نیمه\u200cکاره",
            "یادآوری خرید نیمه\u200cکاره",
            "primary",
        ),
        "switch_stock": (
            "tools",
            "b",
            "هشدار کمبود موجودی",
            "هشدار کمبود موجودی",
            "primary",
        ),
        "switch_spam": ("tools", "b", "کنترل اسپم", "کنترل اسپم", "primary"),
        "ctrl_0b6e2c1": ("tools", "b", "بازگشت", "بازگشت", "primary"),
        "ctrl_67acf55": ("tools", "b", "انصراف", "انصراف", "primary"),
        "ctrl_c0b231c": ("tools", "b", "✏️ ویرایش", "✏️ ویرایش", "primary"),
        "ctrl_15825b2": ("tools", "b", "🎨 رنگ", "🎨 رنگ", "primary"),
        "ctrl_94af4ff": (
            "tools",
            "b",
            "جایگزینی بخشی از متن",
            "جایگزینی بخشی از متن",
            "primary",
        ),
        "ctrl_9701a1e": ("tools", "b", "فقط ایموجی", "فقط ایموجی", "primary"),
        "ctrl_fb394cd": ("tools", "b", "📊 گزارش و سود", "📊 گزارش و سود", "primary"),
        "ctrl_eacdc4a": (
            "tools",
            "b",
            "🧑\u200d💻 مدیران",
            "🧑\u200d💻 مدیران",
            "primary",
        ),
        "ctrl_47ae524": (
            "tools",
            "b",
            "🚫 محدودیت کاربران",
            "🚫 محدودیت کاربران",
            "primary",
        ),
        "ctrl_57cfa87": (
            "tools",
            "b",
            "📋 فعالیت مدیران",
            "📋 فعالیت مدیران",
            "primary",
        ),
        "ctrl_d24d2f1": (
            "tools",
            "b",
            "پاسخ\u200cهای آماده",
            "پاسخ\u200cهای آماده",
            "primary",
        ),
        "ctrl_d054208": ("tools", "b", "لغو احراز کارت", "لغو احراز کارت", "primary"),
        "ctrl_6dd407c": ("tools", "b", "فارسی", "فارسی", "primary"),
        "ctrl_9e41828": ("tools", "b", "English", "English", "primary"),
        "ctrl_3607686": (
            "tools",
            "b",
            "📁 دسته\u200cها و محصولات",
            "📁 دسته\u200cها و محصولات",
            "primary",
        ),
        "ctrl_aaea70f": ("tools", "b", "ذخیره", "ذخیره", "success"),
        "ctrl_e11747e": ("tools", "b", "بازنشانی", "بازنشانی", "danger"),
        "ctrl_f39afa3": ("tools", "b", "مشاهده", "مشاهده", "primary"),
        "ctrl_cce0eb0": ("tools", "b", "صندوق", "صندوق", "primary"),
        "ctrl_da352e6": ("tools", "b", "پاسخ", "پاسخ", "primary"),
        "ctrl_bd4cd5a": ("tools", "b", "امروز", "امروز", "primary"),
        "ctrl_b57c3c1": ("tools", "b", "۷ روز", "۷ روز", "primary"),
        "ctrl_1668b30": ("tools", "b", "۳۰ روز", "۳۰ روز", "primary"),
        "ctrl_c64876e": ("tools", "b", "مسدود", "مسدود", "primary"),
        "ctrl_f8f7894": ("tools", "b", "رفع مسدودی", "رفع مسدودی", "primary"),
        "ctrl_329252f": ("tools", "b", "تأیید", "تأیید", "danger"),
        "ctrl_3345761": ("tools", "b", "مدت اشتراک", "مدت اشتراک", "primary"),
        "ctrl_fc280ae": ("tools", "b", "مدت گارانتی", "مدت گارانتی", "primary"),
        "ctrl_15f3e94": ("tools", "b", "حد هشدار", "حد هشدار", "primary"),
        "ctrl_c652189": ("tools", "b", "هزینه خرید", "هزینه خرید", "primary"),
        "ctrl_92ffc26": ("tools", "b", "کپی محصول", "کپی محصول", "primary"),
        "ctrl_21ae4b5": ("tools", "b", "پشتیبان", "پشتیبان", "primary"),
        "ctrl_0412236": ("tools", "b", "تحلیلگر", "تحلیلگر", "primary"),
        "ctrl_e2fbb8c": ("tools", "b", "هر دو", "هر دو", "primary"),
        "ctrl_97c11cf": ("tools", "b", "قدیمی\u200cتر", "قدیمی\u200cتر", "primary"),
        "ctrl_aec088a": ("tools", "b", "ویرایش محصول", "ویرایش محصول", "primary"),
        "ctrl_1b58d39": ("tools", "b", "لغو", "لغو", "primary"),
        "ctrl_cd85219": ("tools", "b", "🎫 پشتیبانی", "🎫 پشتیبانی", "primary"),
        "ctrl_ee1baec": ("tools", "b", "📊 گزارش", "📊 گزارش", "primary"),
        "ctrl_01ef1fe": ("tools", "b", "افزودن به ابتدا", "افزودن به ابتدا", "primary"),
        "ctrl_dff7bdb": ("tools", "b", "حذف", "حذف", "danger"),
        "ctrl_2431af8": ("tools", "b", "ارسال", "ارسال", "primary"),
        "ctrl_5b60855": ("tools", "b", "بررسی و انجام", "بررسی و انجام", "primary"),
        "ctrl_d49ff50": ("tools", "b", "بررسی عکس کارت", "بررسی عکس کارت", "primary"),
        "ctrl_38ab683": ("tools", "b", "تأیید و ارسال", "تأیید و ارسال", "success"),
        "ctrl_83b8a0d": (
            "tools",
            "b",
            "صف فعال\u200cسازی",
            "صف فعال\u200cسازی",
            "primary",
        ),
        "ctrl_e0f6222": (
            "tools",
            "b",
            "🎨 شخصی\u200cسازی متن و دکمه\u200cها",
            "🎨 شخصی\u200cسازی متن و دکمه\u200cها",
            "success",
        ),
        "ctrl_ee7c1fb": ("tools", "b", "افزودن", "افزودن", "primary"),
        "ctrl_b36f12b": (
            "tools",
            "b",
            "ثبت به عنوان یک کد",
            "ثبت به عنوان یک کد",
            "primary",
        ),
        "ctrl_b5ba8db": (
            "tools",
            "b",
            "رنگ دسته\u200cها و محصولات",
            "رنگ دسته\u200cها و محصولات",
            "primary",
        ),
        "ctrl_da3e068": (
            "tools",
            "b",
            "✅ تکمیل سفارش",
            "✅ Complete order",
            "success",
        ),
    }
)
UI_ITEMS.update(
    {
        "order_button": ("orders", "b", "📦 #{id}", "📦 #{id}", "primary"),
        "case_button": ("help", "b", "🎫 #{id}", "🎫 #{id}", "primary"),
        "case_open_btn": (
            "help",
            "b",
            "⏳ #{id} · {title}",
            "⏳ #{id} · {title}",
            "primary",
        ),
        "case_answered_btn": (
            "help",
            "b",
            "💬 #{id} · {title}",
            "💬 #{id} · {title}",
            "primary",
        ),
        "case_closed_btn": (
            "help",
            "b",
            "🔒 #{id} · {title}",
            "🔒 #{id} · {title}",
            "primary",
        ),
        "remove_staff": (
            "tools",
            "b",
            "حذف {uid} · {title}",
            "حذف {uid} · {title}",
            "danger",
        ),
        "kyc_button": ("bank", "b", "احراز {uid}", "احراز {uid}", "primary"),
        "receipt_button": ("bank", "b", "رسید {id}", "رسید {id}", "primary"),
        "order_row": (
            "orders",
            "b",
            "#{id} · {title} · {status}",
            "#{id} · {title} · {status}",
            "primary",
        ),
        "subscription_row": (
            "orders",
            "b",
            "{status} · {title} · #{id}",
            "{status} · {title} · #{id}",
            "primary",
        ),
        "pending_btn": ("admin", "b", "#{id} · {title}", "#{id} · {title}", "primary"),
        "template_reply": ("help", "b", "{title}", "{title}", "primary"),
        "template_row": ("help", "b", "#{id} · {title}", "#{id} · {title}", "primary"),
        "section_main": ("tools", "b", "خانه و زبان", "خانه و زبان", "primary"),
        "section_shop": ("tools", "b", "فروشگاه و جستجو", "فروشگاه و جستجو", "primary"),
        "section_pay": ("tools", "b", "خرید و پرداخت", "خرید و پرداخت", "primary"),
        "section_wallet": (
            "tools",
            "b",
            "کیف پول و پروفایل",
            "کیف پول و پروفایل",
            "primary",
        ),
        "section_orders": ("tools", "b", "سفارش و تحویل", "سفارش و تحویل", "primary"),
        "section_help": ("tools", "b", "پشتیبانی", "پشتیبانی", "primary"),
        "section_alerts": ("tools", "b", "اعلان\u200cها", "اعلان\u200cها", "primary"),
        "section_bank": ("tools", "b", "بررسی پرداخت", "بررسی پرداخت", "primary"),
        "section_admin": ("tools", "b", "پنل مدیریت", "پنل مدیریت", "primary"),
        "section_stock": ("tools", "b", "مدیریت محصول", "مدیریت محصول", "primary"),
        "section_nav": (
            "tools",
            "b",
            "مسیریابی و خطاها",
            "مسیریابی و خطاها",
            "primary",
        ),
        "section_tools": (
            "tools",
            "b",
            "دکمه\u200cهای مدیریت و ویرایش",
            "دکمه\u200cهای مدیریت و ویرایش",
            "primary",
        ),
    }
)

for _code, _label in {
    "primary": "🔵 آبی",
    "success": "🟢 سبز",
    "danger": "🔴 قرمز",
    "default": "پیش‌فرض تلگرام",
    "reset": "بازنشانی",
}.items():
    UI_ITEMS["palette_" + _code] = (
        "tools",
        "b",
        _label,
        _label,
        _code if _code != "reset" else "default",
    )

UI_TITLES.update({
    "stock_warning": "هشدار کمبود مدیر",
    "stock_manage": "دکمه مدیریت موجودی",
})
UI_ITEMS.update({
    "stock_warning": (
        "alerts", "t",
        "📦 هشدار کمبود موجودی\n\n{product}\nموجودی قابل فروش · {stock}",
        "📦 Low stock\n\n{product}\nAvailable · {stock}", "",
    ),
    "stock_manage": ("alerts", "b", "📦 مدیریت موجودی", "Manage stock", "primary"),
    "stock_preview": ("stock", "b", "👁 پیش‌نمایش اعلان‌ها", "Preview alerts", "primary"),
})

UI_ITEMS.update({
    "completion_notice": (
        "orders", "t",
        "🎉 سفارش شما با موفقیت تکمیل شد!\n\n📦 {title} × {qty}\n🧾 شماره سفارش #{id}\n\n💛 ممنون که به وایپر اعتماد کردید.",
        "🎉 Your order is complete!\n\n📦 {title} × {qty}\n🧾 Order #{id}\n\n💛 Thanks for choosing Viper.",
        "",
    ),
    "completion_edit": (
        "tools", "b", "✏️ ویرایش پیام تکمیل سفارش", "✏️ Edit completion message", "",
    ),
})
UI_TITLES["completion_notice"] = "پیام تکمیل سفارش دستی"
