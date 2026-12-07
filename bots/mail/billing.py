"""Telegram Stars one-time capacity purchases. Disabled unless PRICE_STARS is set."""
import os,secrets,time
from store import MailError

def init(store):
    with store.db(True) as c:
        c.execute("""CREATE TABLE IF NOT EXISTS invoices(
            payload TEXT PRIMARY KEY, owner INTEGER NOT NULL, stars INTEGER NOT NULL,
            slots INTEGER NOT NULL, days INTEGER NOT NULL, created INTEGER NOT NULL,
            charge TEXT UNIQUE, paid INTEGER)""")

def offer():
    try: stars=int(os.getenv("PRICE_STARS","0")); slots=int(os.getenv("PLAN_SLOTS","10")); days=int(os.getenv("PLAN_DAYS","30"))
    except ValueError: return None
    return (stars,slots,days) if 1<=stars<=100000 and 1<=slots<=100 and 1<=days<=366 else None

def invoice(tg,store,owner):
    plan=offer()
    if not plan: return tg.send(owner,"سه ایمیل رایگان است. خرید آنلاین هنوز فعال نیست؛ برای خرید ظرفیت با ادمین تماس بگیرید.")
    stars,slots,days=plan
    payload="vm-"+secrets.token_urlsafe(24)
    init(store)
    with store.db(True) as c:
        c.execute("INSERT INTO invoices(payload,owner,stars,slots,days,created) VALUES(?,?,?,?,?,?)",(payload,owner,stars,slots,days,int(time.time())))
    tg.api("sendInvoice",chat_id=owner,title="Viper Mail",description=f"{slots} ظرفیت اضافه برای {days} روز؛ ظرفیت حساب به مقدار بسته افزایش نمی‌یابد، بلکه جایگزین می‌شود. در صورت داشتن ظرفیت فعال بیشتر، خرید رد می‌شود.",payload=payload,currency="XTR",prices=[{"label":"Viper Mail","amount":stars}],provider_token="")

def matches(row,owner,p):
    return row and row["owner"]==owner and p.get("currency")=="XTR" and p.get("total_amount")==row["stars"]

def precheck(tg,store,q):
    init(store)
    owner=q.get("from",{}).get("id")
    now=int(time.time())
    with store.db() as c:
        row=c.execute("SELECT * FROM invoices WHERE payload=?",(q.get("invoice_payload"),)).fetchone()
        current=c.execute("SELECT extra,expires FROM grants WHERE owner=? AND expires>?",(owner,now)).fetchone()
        active=c.execute("SELECT COUNT(*) FROM boxes WHERE owner=? AND paid=1 AND deleted IS NULL AND expires>?",(owner,now)).fetchone()[0]
        ok=bool(matches(row,owner,q) and not row["charge"] and now-row["created"]<=1800 and row["slots"]>=active and (not current or row["slots"]>=current["extra"]))
    kwargs={"pre_checkout_query_id":q["id"],"ok":ok}
    if not ok: kwargs["error_message"]="این سفارش معتبر نیست یا ظرفیت آن از بسته فعلی کمتر است."
    tg.api("answerPreCheckoutQuery",**kwargs)

def fulfill(store,owner,p):
    """Atomic and idempotent on Telegram payment charge ID. Never trust a client grant."""
    charge=p.get("telegram_payment_charge_id")
    if not isinstance(charge,str) or not charge or len(charge)>512: raise MailError("Invalid payment")
    init(store)
    now=int(time.time())
    with store.db(True) as c:
        row=c.execute("SELECT * FROM invoices WHERE payload=?",(p.get("invoice_payload"),)).fetchone()
        if not matches(row,owner,p): raise MailError("Payment mismatch")
        if row["charge"]==charge: return False
        if row["charge"] or c.execute("SELECT 1 FROM invoices WHERE charge=?",(charge,)).fetchone(): raise MailError("Duplicate payment")
        current=c.execute("SELECT extra,expires FROM grants WHERE owner=? AND expires>?",(owner,now)).fetchone()
        slots=max(row["slots"],current["extra"] if current else 0)
        # Renew all paid slots together; commercial terms must disclose this.
        expiry=max(now,current["expires"] if current else 0)+row["days"]*86400
        c.execute("INSERT INTO grants VALUES(?,?,?) ON CONFLICT(owner) DO UPDATE SET extra=excluded.extra,expires=excluded.expires",(owner,slots,expiry))
        c.execute("UPDATE boxes SET expires=? WHERE owner=? AND paid=1 AND deleted IS NULL AND expires>?",(expiry,owner,now))
        c.execute("UPDATE invoices SET charge=?,paid=? WHERE payload=?",(charge,now,row["payload"]))
    return True
