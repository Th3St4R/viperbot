"""Viper Mail storage and authorization. No outbound mail or public mailbox access."""
import contextlib
import re
import secrets
import sqlite3
import time
from pathlib import Path

LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\Z")
LOCAL = re.compile(r"[a-z0-9](?:[a-z0-9._-]{0,62}[a-z0-9])?\Z")
RESERVED = {"admin", "abuse", "postmaster", "root", "hostmaster", "security", "support", "webmaster", "mail", "mx", "smtp", "imap", "pop", "www", "api", "autodiscover", "autoconfig", "dmarc"}
FREE = 3
MAX_MESSAGE = 1024 * 1024
MAX_MESSAGES = 100
MAX_BYTES = 10 * 1024 * 1024

class MailError(Exception):
    pass

def domain_name(value):
    value = value.strip().lower()
    if len(value) > 253 or "." not in value or not all(LABEL.fullmatch(x) for x in value.split(".")):
        raise MailError("Invalid domain")
    return value

class Store:
    def __init__(self, path, domains):
        self.path = str(path)
        self.domains = frozenset(domain_name(d) for d in domains)
        if not self.domains:
            raise MailError("Configure at least one dedicated domain")
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript("""
            CREATE TABLE IF NOT EXISTS grants (
                owner INTEGER PRIMARY KEY, extra INTEGER NOT NULL, expires INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS namespaces (
                name TEXT PRIMARY KEY, owner INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS boxes (
                id INTEGER PRIMARY KEY, owner INTEGER NOT NULL,
                address TEXT UNIQUE NOT NULL, domain TEXT NOT NULL,
                paid INTEGER NOT NULL, created INTEGER NOT NULL,
                expires INTEGER, deleted INTEGER
            );
            CREATE INDEX IF NOT EXISTS boxes_owner ON boxes(owner);
            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY, box INTEGER NOT NULL REFERENCES boxes(id),
                sender TEXT NOT NULL, raw BLOB NOT NULL, received INTEGER NOT NULL,
                notified INTEGER NOT NULL DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS messages_box ON messages(box,id);
            """)
    @contextlib.contextmanager
    def db(self, write=False):
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            if write:
                c.execute("BEGIN IMMEDIATE")
            yield c
            c.commit()
        except BaseException:
            c.rollback()
            raise
        finally:
            c.close()

    def grant(self, owner, extra, days):
        """Admin-only caller; records a manual entitlement, not a payment."""
        if owner <= 0 or not 1 <= extra <= 100 or not 1 <= days <= 366:
            raise MailError("Invalid capacity or duration")
        now = int(time.time())
        expiry = now + days * 86400
        with self.db(True) as c:
            active = c.execute("SELECT COUNT(*) FROM boxes WHERE owner=? AND paid=1 AND deleted IS NULL AND expires>?", (owner, now)).fetchone()[0]
            if extra < active:
                raise MailError("Cannot reduce capacity below active paid mailboxes")
            previous = c.execute("SELECT expires FROM grants WHERE owner=?", (owner,)).fetchone()
            expiry = max(expiry, previous[0] if previous else 0)
            c.execute("INSERT INTO grants VALUES(?,?,?) ON CONFLICT(owner) DO UPDATE SET extra=excluded.extra,expires=excluded.expires", (owner, extra, expiry))
            c.execute("UPDATE boxes SET expires=? WHERE owner=? AND paid=1 AND deleted IS NULL AND expires>?", (expiry, owner, now))
        return expiry

    def create(self, owner, domain, local=None, sub=None):
        """Use sub='*' for a random subdomain; local=None for a random local part."""
        domain = domain_name(domain)
        if domain not in self.domains or owner <= 0:
            raise MailError("Domain unavailable")
        now = int(time.time())
        with self.db(True) as c:
            if c.execute("SELECT COUNT(*) FROM boxes WHERE owner=? AND created>?", (owner, now-86400)).fetchone()[0] >= 10:
                raise MailError("Daily creation limit reached")
            if c.execute("SELECT COUNT(*) FROM boxes WHERE deleted IS NULL AND (expires IS NULL OR expires>?)", (now,)).fetchone()[0] >= 5000:
                raise MailError("Service capacity reached")
            free = c.execute("SELECT COUNT(*) FROM boxes WHERE owner=? AND paid=0 AND deleted IS NULL", (owner,)).fetchone()[0]
            paid = free >= FREE
            expiry = None
            g = c.execute("SELECT extra,expires FROM grants WHERE owner=? AND expires>?", (owner, now)).fetchone()
            if paid:
                used = c.execute("SELECT COUNT(*) FROM boxes WHERE owner=? AND paid=1 AND deleted IS NULL AND expires>?", (owner, now)).fetchone()[0]
                if not g or used >= g["extra"]:
                    raise MailError("No available email slots")
                expiry = g["expires"]
            if sub is not None:
                if sub == "*":
                    while True:
                        sub = "s" + secrets.token_hex(6)
                        if not c.execute("SELECT 1 FROM namespaces WHERE name=?", (sub+"."+domain,)).fetchone():
                            break
                else:
                    sub = sub.lower()
                    if not g:
                        raise MailError("Custom subdomains require paid capacity")
                if not LABEL.fullmatch(sub) or sub in RESERVED or sub.startswith("xn--"):
                    raise MailError("Invalid or reserved subdomain")
                host = sub + "." + domain
                if len(host) > 253 or host in self.domains:
                    raise MailError("Reserved domain")
                ns = c.execute("SELECT owner FROM namespaces WHERE name=?", (host,)).fetchone()
                if ns and ns["owner"] != owner:
                    raise MailError("Subdomain unavailable")
                c.execute("INSERT OR IGNORE INTO namespaces VALUES(?,?)", (host, owner))
            else:
                host = domain
            if local is None:
                while True:
                    local = "v" + secrets.token_hex(6)
                    if not c.execute("SELECT 1 FROM boxes WHERE address=?", (local+"@"+host,)).fetchone():
                        break
            local = local.lower()
            if not LOCAL.fullmatch(local) or ".." in local or local in RESERVED:
                raise MailError("Invalid or reserved email name")
            address = local+"@"+host
            if len(address) > 254:
                raise MailError("Address too long")
            try:
                c.execute("INSERT INTO boxes(owner,address,domain,paid,created,expires) VALUES(?,?,?,?,?,?)", (owner,address,domain,int(paid),now,expiry))
            except sqlite3.IntegrityError:
                raise MailError("Address unavailable") from None
            return address

    def boxes(self, owner):
        with self.db() as c:
            return [dict(r) for r in c.execute("SELECT id,address,paid,expires FROM boxes WHERE owner=? AND deleted IS NULL AND (expires IS NULL OR expires>?) ORDER BY id", (owner,int(time.time()))) if any(r["address"].endswith("@"+d) or r["address"].endswith("."+d) for d in self.domains)]

    def delete(self, owner, box):
        with self.db(True) as c:
            r = c.execute("UPDATE boxes SET deleted=? WHERE owner=? AND id=? AND deleted IS NULL", (int(time.time()),owner,box))
            if r.rowcount != 1:
                raise MailError("Mailbox not found")
            c.execute("DELETE FROM messages WHERE box=?", (box,))
            # Never reassign an old address or dedicated namespace to another account.

    def _recipient(self, c, address, now):
        r = c.execute("SELECT id,domain FROM boxes WHERE address=? AND deleted IS NULL AND (expires IS NULL OR expires>?)", (address.lower(),now)).fetchone()
        return r["id"] if r and r["domain"] in self.domains else None

    def accepts(self, address):
        with self.db() as c:
            return self._recipient(c,address,int(time.time())) is not None

    def deliver(self, recipients, sender, raw):
        if not recipients or len(raw)>MAX_MESSAGE:
            raise MailError("Message size or recipients invalid")
        now = int(time.time())
        with self.db(True) as c:
            ids = {self._recipient(c,a,now) for a in recipients}
            if None in ids:
                raise MailError("Unknown or expired recipient")
            for box in ids:
                n, size = c.execute("SELECT COUNT(*),COALESCE(SUM(length(raw)),0) FROM messages WHERE box=?", (box,)).fetchone()
                if n>=MAX_MESSAGES or size+len(raw)>MAX_BYTES:
                    raise MailError("Mailbox full")
            for box in ids:
                c.execute("INSERT INTO messages(box,sender,raw,received) VALUES(?,?,?,?)", (box,sender[:254],raw,now))

    def inbox(self, owner):
        with self.db() as c:
            rows = c.execute("SELECT m.id,m.sender,m.received,b.address,b.domain FROM messages m JOIN boxes b ON b.id=m.box WHERE b.owner=? AND b.deleted IS NULL AND (b.expires IS NULL OR b.expires>?) ORDER BY m.id DESC LIMIT 20", (owner,int(time.time())))
            return [dict(r) for r in rows if r["domain"] in self.domains]

    def read(self, owner, msg):
        with self.db() as c:
            r=c.execute("SELECT m.raw,b.domain FROM messages m JOIN boxes b ON b.id=m.box WHERE m.id=? AND b.owner=? AND b.deleted IS NULL AND (b.expires IS NULL OR b.expires>?)", (msg,owner,int(time.time()))).fetchone()
            if not r or r["domain"] not in self.domains:
                raise MailError("Message not found")
            return r["raw"]

    def delete_message(self, owner, msg):
        with self.db(True) as c:
            r=c.execute("DELETE FROM messages WHERE id=? AND box IN (SELECT id FROM boxes WHERE owner=? AND deleted IS NULL)", (msg,owner))
            if r.rowcount!=1:
                raise MailError("Message not found")

    def notifications(self):
        with self.db() as c:
            rows=c.execute("SELECT m.id,b.owner,b.address,b.domain FROM messages m JOIN boxes b ON b.id=m.box WHERE m.notified=0 AND b.deleted IS NULL AND (b.expires IS NULL OR b.expires>?) ORDER BY m.id LIMIT 30", (int(time.time()),))
            return [dict(r) for r in rows if r["domain"] in self.domains]

    def mark_notified(self, msg):
        with self.db(True) as c:
            c.execute("UPDATE messages SET notified=1 WHERE id=?", (msg,))
