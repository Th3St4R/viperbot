"""Reserve a budget across threads and restarts, then reconcile provider usage."""
import json
import sqlite3
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from contextlib import contextmanager

from providers import Error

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

    def reserve(self, name, size, cap):
        day = now().date().isoformat()
        daily, monthly = self.get("limits", [30000, 450000])
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            today, month = db.execute("SELECT coalesce(sum(CASE WHEN day=? THEN i+o END),0),coalesce(sum(i+o),0) FROM calls WHERE day LIKE ?", (day, day[:7]+"%")).fetchone()
            if min(daily-today, monthly-month) < size + cap:
                raise Error("سهمیه کافی نیست. «مصرف» رو ببین یا گفتگوی جدید باز کن.")
            return db.execute("INSERT INTO calls VALUES (?,?,?,?,NULL,NULL,1)", (day,name,size,cap)).lastrowid

    def finish(self, row, name, i, o, elapsed, estimated):
        rates = self.get("rates", {}).get(name)
        cost = (i*rates[0]+o*rates[1])/1e6 if rates else None
        with self.db() as db:
            db.execute("UPDATE calls SET i=?,o=?,cost=?,secs=?,estimated=? WHERE rowid=?",
                       (i,o,cost,elapsed,int(estimated),row))

    def report(self):
        day = now().date().isoformat()
        daily, monthly = self.get("limits", [30000, 450000])
        with self.db() as db:
            today, month = db.execute("SELECT coalesce(sum(CASE WHEN day=? THEN i+o END),0),coalesce(sum(i+o),0) FROM calls WHERE day LIKE ?", (day,day[:7]+"%")).fetchone()
            rows = db.execute("SELECT model,sum(i),sum(o),avg(secs),sum(cost),sum(estimated),count(*)-count(cost) FROM calls WHERE day LIKE ? GROUP BY model", (day[:7]+"%",)).fetchall()
        lines = [f"امروز {today:,} از {daily:,} توکن", f"ماه جاری {month:,} از {monthly:,}"]
        for model,i,o,secs,cost,est,missing in rows:
            price = "تعرفه ثبت نشده" if missing else f"${cost:.5f}"
            lines.append(f"{model} • {i:,} ورودی / {o:,} خروجی • {secs or 0:.1f}s • {price}" + (" • تخمینی" if est else ""))
        return "\n".join(lines)


def call(meter, generate, p, model, messages, instruction, cap, images=(), stream=None):
    stats = {}
    name = p["uid"][:5] + "/" + model
    size = estimate(instruction)+sum(estimate(m["content"])+10 for m in messages)+len(images)*1200+30
    row = meter.reserve(name, size, cap)
    start = time.monotonic()
    answer = ""
    try:
        answer = generate(dict(p, limit=cap, stats=stats, images=images, progress=stream), model, messages, instruction)
        return answer
    finally:
        # Keep reservation on ambiguous failures. Never count them as free retries.
        if answer or stats.get("i"):
            meter.finish(row, name, stats.get("i",size), stats.get("o",estimate(answer)),
                         time.monotonic()-start, not ("i" in stats and "o" in stats))
