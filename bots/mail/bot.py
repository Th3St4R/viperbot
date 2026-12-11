"""Private Telegram UI. Secrets come from systemd EnvironmentFile, never source."""
import json
import logging
import os
import re
import time
import urllib.request
import urllib.error
from email import policy
from email.parser import BytesParser
from store import Store, MailError
import presentation
import billing
import menus

LOG = logging.getLogger("viper-mail")
MENU = {"keyboard":[["➕ ساخت ایمیل","📬 صندوق دریافت"],["📧 ایمیل‌های من","💎 خرید ظرفیت"]],"resize_keyboard":True}
HELP = """✉️ Viper Mail
سه ایمیل رایگان فعال برای هر کاربر.
ساخت ایمیل رندوم: /new
نام دلخواه: /new name
ساب‌دامین رندوم: /new name *
ساب‌دامین اختصاصی (حساب دارای ظرفیت پولی): /new name shop
انتخاب دامنه: /new name shop example.com
برای نام رندوم به جای name از * استفاده کنید؛ برای بدون ساب‌دامین از - استفاده کنید.
دامنه‌ها: /domains
ایمیل‌های من: /boxes
صندوق دریافت: /inbox
مشاهده پیام: /read ID
حذف پیام: /delmsg ID
حذف ایمیل و پیام‌های آن: /delete ID confirm
قیمت و خرید: /buy
@viperping"""

class Telegram:
    def __init__(self, token):
        if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+",token):
            raise ValueError("Invalid Telegram token")
        self.base="https://api.telegram.org/bot"+token+"/"
        self.opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    def api(self, method, **kwargs):
        req=urllib.request.Request(self.base+method,data=json.dumps(kwargs).encode(),headers={"Content-Type":"application/json"})
        with self.opener.open(req,timeout=25) as response:
            data=json.load(response)
        if not data.get("ok"):
            raise RuntimeError("Telegram API rejected request")
        return data["result"]
    def send(self, user, text, menu=False):
        args={"chat_id":user,"text":text[:3900],"link_preview_options":{"is_disabled":True}}
        if menu: args["reply_markup"]=MENU
        return self.api("sendMessage",**args)

def handle(tg, store, admin, msg):
    if msg.get("chat",{}).get("type")!="private":
        return
    owner=msg.get("from",{}).get("id")
    if not isinstance(owner,int) or owner<=0 or msg["chat"]["id"]!=owner:
        return
    if msg.get("successful_payment"):
        if billing.fulfill(store,owner,msg["successful_payment"]):
            tg.send(owner,"✅ پرداخت ثبت شد و ظرفیت حساب فعال شد.")
        return
    text=msg.get("text","").strip()
    if not text:
        return
    if not text.startswith("/"):
        try:
            if menus.input_value(tg,store,owner,admin,msg): return
        except (MailError,ValueError):
            menus.send(tg,owner,"⚠️ مقدار نامعتبر؛ دوباره وارد کنید.",[[menus.HOME]])
            return
        menus.home(tg,store,owner,admin)
        return
    text={"➕ ساخت ایمیل":"/new","📬 صندوق دریافت":"/inbox","📧 ایمیل‌های من":"/boxes","💎 خرید ظرفیت":"/buy"}.get(text,text)
    args=text.split()
    cmd=args.pop(0).split("@")[0]
    try:
        if cmd in ("/start","/help"):
            menus.home(tg,store,owner,admin)
        elif cmd=="/admin" and owner==admin:
            menus.admin(tg,store,owner)
        elif cmd=="/ui" and owner==admin and len(args)>=2:
            presentation.set_setting(store,args[0]," ".join(args[1:]))
            tg.send(owner,"✅ متن ذخیره شد.")
        elif cmd=="/emoji" and owner==admin and len(args)==2:
            presentation.set_setting(store,"emoji."+args[0],args[1])
            tg.send(owner,"✅ ایموجی ذخیره شد.")
        elif cmd=="/emojiid" and owner==admin:
            reply=msg.get("reply_to_message",{})
            ids=[e["custom_emoji_id"] for e in reply.get("entities",[]) if e.get("type")=="custom_emoji"]
            tg.send(owner,"\n".join(ids) or "به پیام دارای ایموجی پرمیوم ریپلای کنید.")
        elif cmd=="/domains":
            tg.send(owner,"\n".join(sorted(store.domains)))
        elif cmd=="/new":
            if len(args)>3:
                raise MailError("Usage: /new name subdomain domain")
            local=args[0] if args and args[0]!="*" else None
            sub=args[1] if len(args)>1 and args[1]!="-" else None
            domain=args[2] if len(args)>2 else sorted(store.domains)[0]
            addr=store.create(owner,domain,local,sub)
            tg.send(owner,"✅ ایمیل ساخته شد:\n"+addr)
        elif cmd=="/boxes":
            rows=store.boxes(owner)
            tg.send(owner,"📧 ایمیل‌های فعال\n"+("\n".join(str(r["id"])+" | "+r["address"] for r in rows) or "ایمیلی ندارید."))
        elif cmd=="/inbox":
            rows=store.inbox(owner)
            tg.send(owner,"📬 آخرین پیام‌ها\n"+("\n".join(str(r["id"])+" | "+r["address"]+" | "+r["sender"] for r in rows) or "پیامی ندارید.")+"\n/read ID")
        elif cmd=="/read" and len(args)==1:
            raw=store.read(owner,int(args[0]))
            parsed=BytesParser(policy=policy.default).parsebytes(raw)
            body=parsed.get_body(preferencelist=("plain",))
            content=body.get_content() if body else "این پیام متن ساده ندارد؛ HTML و فایل در نسخه بعدی."
            if not isinstance(content,str):
                content="متن قابل نمایش نیست."
            tg.send(owner,"From: "+str(parsed.get("From",""))[:300]+"\nSubject: "+str(parsed.get("Subject",""))[:300]+"\n\n"+content)
        elif cmd=="/delmsg" and len(args)==1:
            store.delete_message(owner,int(args[0]))
            tg.send(owner,"✅ پیام حذف شد.")
        elif cmd=="/delete" and len(args)==2 and args[1]=="confirm":
            store.delete(owner,int(args[0]))
            tg.send(owner,"✅ ایمیل و پیام‌ها حذف شدند. آدرس دوباره واگذار نمی‌شود.")
        elif cmd=="/paysupport":
            tg.send(owner,os.getenv("PAY_SUPPORT","برای پیگیری پرداخت به پشتیبانی اعلام کنید: @vipersupp"))
        elif cmd=="/buy":
            billing.invoice(tg,store,owner)
        elif cmd=="/grant" and owner==admin and len(args)==3:
            store.grant(*(int(x) for x in args))
            tg.send(owner,"✅ ظرفیت دستی ثبت شد.")
        else:
            menus.home(tg,store,owner,admin)
    except (MailError,ValueError) as err:
        tg.send(owner,"⚠️ "+str(err)[:300])

def main():
    logging.basicConfig(level=logging.INFO,format="%(levelname)s %(message)s")
    store=Store(os.environ["DB_PATH"],os.environ["MAIL_DOMAINS"].split(","))
    tg=Telegram(os.environ["BOT_TOKEN"])
    admin=int(os.environ["ADMIN_ID"])
    offset=0
    while True:
        try:
            for update in tg.api("getUpdates",offset=offset,timeout=5,allowed_updates=["message","callback_query","pre_checkout_query"]):
                try:
                    if update.get("pre_checkout_query"):
                        billing.precheck(tg,store,update["pre_checkout_query"])
                        offset=update["update_id"]+1
                        continue
                    q=update.get("callback_query")
                    if q:
                        tg.api("answerCallbackQuery",callback_query_id=q["id"])
                        m=q.get("message",{})
                        owner=q.get("from",{}).get("id")
                        if isinstance(owner,int) and owner>0 and m.get("chat",{}).get("type")=="private" and m["chat"]["id"]==owner:
                            menus.callback(tg,store,owner,admin,q.get("data",""))
                    else:
                        handle(tg,store,admin,update.get("message",{}))
                except Exception:
                    LOG.warning("Message handling failed")
                    # Do not acknowledge payment updates that have not been durably recorded.
                    if update.get("message",{}).get("successful_payment") or update.get("pre_checkout_query"):
                        raise
                offset=update["update_id"]+1
            for n in store.notifications():
                try:
                    menus.send(tg,n["owner"],"📬 پیام جدید برای "+n["address"],[[menus.b("مشاهده پیام","msg:"+str(n["id"])),menus.HOME]])
                    store.mark_notified(n["id"])
                except urllib.error.HTTPError as err:
                    if err.code in (400,403):
                        store.mark_notified(n["id"])
                    else:
                        raise
        except Exception:
            # Never log HTTP URLs, authorization, message bodies or tokens.
            LOG.warning("Telegram connection or storage error; retrying")
            time.sleep(5)

if __name__=="__main__":
    main()
