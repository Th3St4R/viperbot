"""Record provider usage for reporting only."""
import json
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from contextlib import contextmanager

TZ = ZoneInfo("Asia/Tehran")


def now():
    return datetime.now(TZ)


def estimate(text):
    return max(1, (len(text.encode()) + 1) // 2)


class Meter:
    def __init__(self, path):
        self.path = path
        with self.db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS calls(day TEXT, model TEXT, i INT, o INT, cost REAL, secs REAL, estimated INT)")
            if "guest" not in {r[1] for r in db.execute("PRAGMA table_info(calls)")}:
                db.execute("ALTER TABLE calls ADD COLUMN guest INTEGER")
            db.execute("""CREATE TABLE IF NOT EXISTS media_calls(
                day TEXT, uid TEXT, operation TEXT, requests INTEGER,
                PRIMARY KEY(day,uid,operation))""")
            db.execute("CREATE INDEX IF NOT EXISTS calls_day ON calls(day)")
            db.execute("CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT)")

    @contextmanager
    def db(self):
        conn = sqlite3.connect(self.path, timeout=10)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def get(self, key, default=None):
        with self.db() as db:
            r = db.execute("SELECT v FROM settings WHERE k=?", (key,)).fetchone()
            return json.loads(r[0]) if r else default

    def set(self, key, value):
        with self.db() as db:
            db.execute("INSERT OR REPLACE INTO settings VALUES(?,?)", (key, json.dumps(value)))

    def record(self, day, name, i, o, elapsed, estimated, guest=None):
        rates = self.get("rates", {}).get(name)
        cost = (i*rates[0]+o*rates[1])/1e6 if rates else None
        with self.db() as db:
            db.execute("INSERT INTO calls(day,model,i,o,cost,secs,estimated,guest) VALUES (?,?,?,?,?,?,?,?)",
                       (day,name,i,o,cost,elapsed,int(estimated),guest))

    def media(self, uid, operation):
        with self.db() as db:
            db.execute("""INSERT INTO media_calls VALUES(?,?,?,1)
                ON CONFLICT(day,uid,operation) DO UPDATE SET requests=requests+1""",
                (now().date().isoformat(),uid,operation))

    def media_report(self):
        names={"transcribe":"تبدیل صدا به متن","speak":"خواندن متن","image":"تصویر"}
        with self.db() as db:
            rows=db.execute("""SELECT operation,sum(requests) FROM media_calls
                WHERE day LIKE ? GROUP BY operation ORDER BY operation""",
                (now().date().isoformat()[:7]+"%",)).fetchall()
        return "  •  ".join(f"{names[op]} {n:,}" for op,n in rows) or "بدون درخواست"

    def guest_usage(self):
        month=now().date().isoformat()[:7]
        with self.db() as db:
            return db.execute("""SELECT guest,count(*),sum(i+o),sum(cost),count(*)-count(cost),sum(estimated)
                FROM calls WHERE guest IS NOT NULL AND day LIKE ? GROUP BY guest
                ORDER BY sum(i+o) DESC""",(month+"%",)).fetchall()

    def report(self):
        day = now().date().isoformat()
        with self.db() as db:
            today, month = db.execute("SELECT coalesce(sum(CASE WHEN day=? THEN i+o END),0),coalesce(sum(i+o),0) FROM calls WHERE day LIKE ?", (day,day[:7]+"%")).fetchone()
            rows = db.execute("SELECT model,sum(i),sum(o),avg(secs),sum(cost),sum(estimated),count(*)-count(cost) FROM calls WHERE day LIKE ? GROUP BY model", (day[:7]+"%",)).fetchall()
        lines = [f"امروز {today:,} توکن", f"ماه جاری {month:,} توکن"]
        for model,i,o,secs,cost,est,missing in rows:
            price = "تعرفه ثبت نشده" if missing else f"${cost:.5f}"
            lines.append(f"{model} • {i:,} ورودی / {o:,} خروجی • {secs or 0:.1f}s • {price}" + (" • تخمینی" if est else ""))
        lines.extend(["","درخواست‌های رسانه در ماه جاری",self.media_report(),"هزینه رسانه جداست."])
        return "\n".join(lines)


def call(meter, generate, p, model, messages, instruction, images=(), stream=None, guest=None):
    stats = {}
    name = p["uid"][:5] + "/" + model
    size = estimate(instruction)+sum(estimate(m["content"])+10 for m in messages)+len(images)*1200+30
    day = now().date().isoformat()
    start = time.monotonic()
    answer = ""
    try:
        answer = generate(dict(p, stats=stats, images=images, progress=stream), model, messages, instruction)
        return answer
    finally:
        # On ambiguous failures estimate the input only.
        meter.record(day, name, stats.get("i",size), stats.get("o",estimate(answer) if answer else 0),
                     time.monotonic()-start, not ("i" in stats and "o" in stats),guest)
