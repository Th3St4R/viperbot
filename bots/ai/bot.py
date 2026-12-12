"""Private, single-admin Telegram assistant."""
import json
import os
import time
import re
from suite import panel
from suite.desk import Desk, DESK
from suite.usage import Meter
from suite.files import fetch,jpeg
from suite.media import convert
from suite.session import Session
from suite.runtime import Runtime
from pathlib import Path

from agent import Work
from documents import deliver, receive
from configure import CONFIG
from providers import Error, generate, model_id, models, request, contains_credential

HOME = [["✨ گفتگوی جدید", "🧠 انتخاب مدل"], ["🔌 سرویس‌ها", "🎯 دستور ثابت"],
        ["🧪 تست اتصال", "📖 راهنما"]]
NEW, MODEL, SERVICE, PROMPT, TEST, HELP = sum(HOME, [])
MEMORY, TASKS = "💡 شناخت من", "📋 کارهای من"
ACCEPT, DECLINE, FORGET = "✅ به خاطر بسپار", "رد پیشنهاد", "حذف همه یادداشت‌ها"
CONFIRM, DROP = "تأیید حذف یادداشت‌ها", "📎 کنار گذاشتن فایل"

BACK = "🏠 بازگشت"
MANUAL = "✍️ شناسه دلخواه"
CLEAR = "🗑 حذف دستور"
NEXT, PREV = "بعدی ←", "→ قبلی"


def chunks(text):
    # At most 3800 UTF-16 units, including astral characters.
    while text:
        n = 3800
        if not text[:n].isascii() and len(text[:n].encode("utf-16-le")) > 7600:
            n = 1900
        if len(text) > n:
            cut = text.rfind("\n", n // 2, n)
            if cut >= 0:
                n = cut + 1
        yield text[:n]
        text = text[n:]


HOME=[[DESK,NEW],[TASKS,panel.PROJECT],[panel.USE,panel.MORE]]
ACTIONS=[[panel.RETRY,panel.SHORT,panel.LONG,panel.NEXT]]


class Bot(Session,panel.Panel):
    def __init__(self, token, admin, path):
        self.token=token
        self.bot_id=int(token.split(":")[0]) if token.split(":")[0].isdigit() else 0
        self.meter=Meter(path.with_suffix(".sqlite"))
        self.desk=None
        self.pictures=[]
        self.api = "https://api.telegram.org/bot" + token + "/"
        self.admin = admin
        self.path = path
        self.state = json.loads(path.read_text()) if path.exists() else {}
        self.mode = ""
        self.options = {}

    def transport(self,*args,**kwargs):
        return request(*args,**kwargs)

    def save(self):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.state))
        temp.replace(self.path)

    def send(self, text, rows=HOME):
        self.close_preview()
        labels={} if self.group else self.meter.get("labels",{})
        def button(label):
            if not isinstance(label,str) or label not in labels:
                return label
            title,icon=labels[label]
            return {"text":title,"icon_custom_emoji_id":icon} if icon else title
        keyboard=[[button(item) for item in row] for row in rows]
        if not getattr(self,"answering",False):
            text=labels.get(text,[text])[0]
        for i,part in enumerate(chunks(text)):
            if i:
                time.sleep(1.05)
            payload={"chat_id":self.target,"text":part,**self.routing(),
                     "link_preview_options":{"is_disabled":True}}
            if not self.group:
                payload["reply_markup"]={"keyboard":keyboard,"resize_keyboard":True,"is_persistent":True}
            if not self.group and not getattr(self,"answering",False):
                icons=[(title,icon) for title,icon in labels.values() if icon and title==part]
                if icons:
                    payload["text"]="⭐ "+part
                    payload["entities"]=[{"type":"custom_emoji","offset":0,"length":1,"custom_emoji_id":icons[0][1]}]
            if part.count("```") and not self.group and "entities" not in payload:
                import html
                payload["text"]=re.sub(r"```[a-zA-Z0-9_+-]*\n?(.*?)```",r"<pre>\1</pre>",html.escape(part),flags=re.S)
                payload["parse_mode"]="HTML"
            try:
                request(self.api+"sendMessage",payload,timeout=25)
            except Error as exc:
                if "400" not in str(exc):
                    raise
                payload.pop("entities",None)
                payload.pop("parse_mode",None)
                payload["text"]=part
                if "reply_markup" in payload:
                    payload["reply_markup"]["keyboard"]=[[item["text"] if isinstance(item,dict) and "icon_custom_emoji_id" in item else item for item in row] for row in keyboard]
                request(self.api+"sendMessage",payload,timeout=25)

    def select(self, name, p):
        stores = self.state.get("stores", {})
        if self.state:
            stores[self.state["uid"]] = {k: self.state[k] for k in panel.WORKSPACE+("projects","project","auto","vision","code","stream","keep","image","tts","stt","voice")
                                         if k in self.state}
        self.pictures=[]
        restored=stores.pop(p["uid"],{})
        self.state = dict(name=name,uid=p["uid"],model=p["model"],history=[],prompt="",stores=stores)
        self.state.update(restored)
        self.mode = ""
        self.save()

    def menu(self, page=0):
        self.page = page
        rows = [[label] for label in list(self.options)[page * 8:page * 8 + 8]]
        nav = ([PREV] if page else []) + ([NEXT] if len(self.options) > (page+1)*8 else [])
        if nav:
            rows.append(nav)
        if self.mode == "model":
            rows.append([MANUAL])
        self.send("انتخاب کن • حافظه هر سرویس جداست. حفظ گفتگو هنگام تغییر مدل از تنظیم مدل فعال می‌شود.", rows + [[BACK]])

    def handle(self, msg):
        chat=msg.get("chat",{})
        if (msg.get("from",{}).get("id")!=self.admin or msg.get("sender_chat")
                or chat.get("id")!=self.target or (not self.group and chat.get("type")!="private")):
            return
        text=msg.get("text","").strip()
        if not self.group:
            labels=self.meter.get("labels",{})
            if not msg.get("_local"):
                text=next((k for k,v in labels.items() if v[0]==text),text)
            if msg.get("web_app_data"):
                action=msg["web_app_data"].get("data","")
                allowed=[v for row in HOME+panel.OPTIONS+panel.MODES+ACTIONS for v in row]
                if action not in allowed+[MEMORY,MODEL,SERVICE,PROMPT,TEST,HELP]:
                    return
                text=action
        if self.group:
            text=text or msg.get("caption","")
            if text in [v for row in HOME+panel.OPTIONS for v in row]+[MODEL,SERVICE,PROMPT,MEMORY,TEST,HELP] or text.startswith("/"):
                return
        profiles = json.loads(CONFIG.read_text())
        if contains_credential(profiles,self.token,text,msg.get("caption"),msg.get("reply_to_message",{}).get("text")):
            if not self.group:
                self.mode=""
                if self.desk:
                    self.desk.waiting=None
                    self.desk.actions={}
                return self.send("این پیام شامل کلید فعاله و پردازش نشد. پیام رو از تلگرام حذف کن و کلید رو تغییر بده.")
            return
        s = self.state
        if not s:
            name = next(iter(profiles))
            self.select(name, profiles[name])
            s = self.state
        p = profiles.get(s["name"])
        if self.group and (not p or s["uid"]!=p["uid"]):
            self.state={}
            name=next(iter(profiles))
            self.select(name,profiles[name])
            return self.send("سرویس گروه تغییر کرده. پیام رو دوباره بفرست.")
        if not p or s["uid"] != p["uid"]:
            if self.mode == "service" and text in self.options:
                name = self.options[text]
                if self.profile_ids.get(name) == profiles.get(name, {}).get("uid"):
                    self.select(name, profiles[name])
                    return self.send("سرویس فعال • " + name + "\n" + self.state["model"])
            if self.mode == "service" and text in (NEXT, PREV):
                return self.menu(max(0, min((len(self.options)-1)//8,
                                            self.page + (1 if text == NEXT else -1))))
            self.mode = ""
            if text != SERVICE:
                return self.send("تنظیمات تغییر کرده. سرویس را دوباره انتخاب کن.", [[SERVICE]])
        if self.group:
            if msg.get("photo"):
                self.pictures=[jpeg(fetch(self.api,msg["photo"][-1]))]
                text=text or "تصویر را بررسی کن."
            if not text:
                return
            return self.respond(text,p,profiles,msg)
        if p and s["uid"]==p["uid"]:
            if self.desk is None:
                self.desk=Desk(self)
            if text=="/start" and not msg.get("_desk"):
                self.send("دستیار آماده‌ست. برای برگشت به این صفحه «پنل مدیریت» رو بزن.")
            if msg.get("_desk") or text in (DESK,"/start"):
                return self.desk.consume(msg,p)
            if self.desk.waiting:
                return self.desk.input(text,p)
            if not msg.get("_local"):
                self.desk.actions={}
        if text in sum(HOME,[])+[MODEL,SERVICE,PROMPT,MEMORY,TEST,HELP] or text=="/start":
            self.mode=""
        if p and s["uid"]==p["uid"] and self.panel(text,p,profiles,msg):
            return
        if msg.get("photo"):
            if len(self.pictures)>=4:
                raise Error("حداکثر چهار عکس. تحلیل یا بازگشت رو بزن.")
            self.pictures.append(jpeg(fetch(self.api,msg["photo"][-1])))
            if self.mode=="ui:photos" or msg.get("media_group_id"):
                self.mode="ui:photos"
                return self.send(f"{len(self.pictures)} عکس دریافت شد.",[[panel.ANALYZE],[BACK]])
            text=msg.get("caption") or "عکس را مختصر بررسی کن، متن مهم را استخراج کن."
            return self.respond(text,p,profiles,msg)
        if self.mode=="ui:photos" or text==panel.ANALYZE:
            if not self.pictures:
                return self.send("ابتدا عکس بفرست.",panel.MEDIA_ROWS)
            self.mode=""
            return self.respond("عکس‌ها را بررسی کن و نتیجه کوتاه بده." if text==panel.ANALYZE else text,p,profiles,msg)
        if msg.get("voice"):
            if p["kind"] not in ("chat","responses"):
                raise Error("برای ویس سرویس سازگار با OpenAI انتخاب کن.")
            transcript=self.media_call(convert,p,"transcribe",s,data=fetch(self.api,msg["voice"]))
            self.check()
            self.send("🎙 "+transcript)
            return self.respond(transcript,p,profiles,msg)
        if text in (panel.RETRY,panel.SHORT,panel.LONG,panel.NEXT):
            if not s["history"]:
                return self.send("اول یک سؤال بپرس.")
            return self.respond(text,p,profiles,msg)
        if text == SERVICE:
            self.mode = "service"
            self.options = {"🔹 " + k: k for k in profiles}
            self.profile_ids = {k: v["uid"] for k, v in profiles.items()}
            return self.menu()
        if text == BACK:
            return self.send("آماده‌ام. درخواستت رو بنویس یا پنل مدیریت رو باز کن.")
        if text in ("/start", HELP):
            self.mode = ""
            return self.send(f"Viper AI  •  {s['name']}\n{s['model']}\n\n"
                             "بگو روی چی کار می‌کنی و چه نتیجه‌ای می‌خوای. می‌تونی فایل متنی یا CSV هم بفرستی.\n"
                             "مثلاً «این جدول رو به تفکیک مشتری جمع بزن و گزارش رو فایل کن».\n"
                             "یادداشت‌های تأییدشده و کارها در گفتگوی جدید باقی می‌مونن.\n"
                             "متن و فایل برای سرویس فعال قابل استفاده‌ان. کلید و رمز نفرست.")
        if text == TASKS:
            self.mode = ""
            items = [f"{k} • {v}" for k, v in s.get("tasks", {}).items()]
            return self.send("📋 کارهای باز\n" + ("\n".join(items) or "هنوز کاری ثبت نشده.") +
                             "\n\nبرای ثبت یا تکمیل، خواسته‌ات رو بنویس. مثلاً «کار شماره ۲ انجام شد».")
        if text == MEMORY:
            self.mode = "memory"
            items = ["• " + v for v in s.get("notes", [])]
            rows = ([[ACCEPT, DECLINE]] if s.get("pending") else []) + [[FORGET], [BACK]]
            suggestion = "\n\nپیشنهاد برای ذخیره\n" + s["pending"] if s.get("pending") else ""
            return self.send("💡 یادداشت‌های تأییدشده\n" +
                             ("\n".join(items) or "هنوز چیزی ذخیره نکردی.") + suggestion, rows)
        if text == FORGET and self.mode == "memory":
            self.mode = "forget"
            return self.send("همه یادداشت‌های این سرویس حذف بشن؟", [[CONFIRM], [BACK]])
        if text == CONFIRM and self.mode == "forget":
            s.update(notes=[], pending=None)
            self.mode = ""
            self.save()
            return self.send("یادداشت‌ها حذف شدن. برای پاک کردن متن گفتگو، گفتگوی جدید رو بزن.")
        if text in (ACCEPT, DECLINE) and s.get("pending"):
            note = s.pop("pending")
            if text == ACCEPT:
                s.setdefault("notes", []).append(note)
            self.mode = ""
            self.save()
            return self.send("ذخیره شد." if text == ACCEPT else "پیشنهاد رد شد.")
        if text in (ACCEPT, DECLINE, CONFIRM, FORGET):
            return self.send("از «شناخت من» وضعیت فعلی رو ببین.")
        if text == DROP:
            s.pop("doc", None)
            self.save()
            return self.send("فایل کنار گذاشته شد. متن گفتگو همچنان در حافظه است.")
        if self.mode in ("memory", "forget"):
            self.mode = ""
        if msg.get("document"):
            if self.mode:
                return self.send("اول به صفحه اصلی برگرد و فایل رو دوباره بفرست.", [[BACK]])
            s["doc"] = receive(self.api, msg["document"])
            self.save()
            if s["doc"].get("partial"):
                self.send("فقط ۱۵۰ هزار نویسه اول قابل بررسیه.")
            text = (msg.get("caption") or "").strip()
            if not text:
                return self.send("فایل آماده است. چه کاری روش انجام بدم؟", [[DROP], [BACK]])
            text = "درخواست درباره فایل فعلی • " + text
        if text == MODEL:
            self.mode = "model"
            try:
                names = models(p)
            except (Error, TypeError, AttributeError):
                names = []
            self.options = {"▫️ " + v: v for v in dict.fromkeys([p["model"], *names])}
            return self.menu()
        if text == NEW:
            self.mode = ""
            panel.archive_chat(s)
            self.pictures=[]
            self.save()
            return self.send("گفتگوی جدید • قبلی در تاریخچه است.")
        if text == PROMPT:
            self.mode = "prompt"
            return self.send("دستور فعلی\n" + (s["prompt"] or "تنظیم نشده") +
                             "\n\nدستور جدید رو بفرست.", [[CLEAR], [BACK]])
        if text == TEST:
            self.mode = ""
            from suite.usage import now
            started=time.monotonic()
            ok=False
            try:
                self.inference(generate,p,profiles,"",[],test=True)(p,s["model"],[{"role":"user","content":"Reply OK"}])
                ok=True
            finally:
                self.meter.set("probe:"+p.get("revision",p["uid"])+":"+s["model"],
                               [ok,now().strftime("%Y-%m-%d %H:%M"),round(time.monotonic()-started,2)])
            return self.send("✅ پاسخ دریافت شد\n" + s["name"] + " • " + s["model"])
        if not text:
            return self.send("متن یا فایل متنی بفرست.", [[BACK]] if self.mode else HOME)
        if self.mode in ("service", "model"):
            if text in (NEXT, PREV):
                return self.menu(max(0, min((len(self.options)-1)//8,
                                            self.page + (1 if text == NEXT else -1))))
            if self.mode == "model" and text == MANUAL:
                self.mode = "manual"
                return self.send("شناسه دقیق مدل رو بفرست.", [[BACK]])
            if text not in self.options:
                return self.menu()
            name = self.options[text]
            if self.mode == "service":
                if self.profile_ids.get(name) != profiles.get(name, {}).get("uid"):
                    self.mode = ""
                    return self.send("فهرست تغییر کرد. دوباره انتخاب کن.")
                if name != s["name"]:
                    self.select(name, profiles[name])
                self.mode = ""
                return self.send("سرویس فعال • " + name + "\n" + self.state["model"])
            text = name
            self.mode = "manual"
        if self.mode == "manual":
            try:
                name = model_id(p["kind"], text)
            except ValueError:
                return self.send("شناسه معتبر نیست. دوباره بفرست.", [[BACK]])
            if name != s["model"]:
                if not s.get("keep"):
                    panel.archive_chat(s)
                    self.pictures=[]
                s["model"]=name
                self.save()
            self.mode = ""
            return self.send("مدل فعال • " + name)
        if self.mode == "prompt":
            s["prompt"] = "" if text == CLEAR else text
            self.mode = ""
            self.save()
            return self.send("دستور ثابت ذخیره شد." if s["prompt"] else "دستور حذف شد.")
        if text in (CLEAR, MANUAL, NEXT, PREV) or text.startswith(("🔹 ", "▫️ ")):
            return self.send("دوباره از منو انتخاب کن.")
        return self.respond(text,p,profiles,msg)

    def respond(self,text,p,profiles,msg):
        s=self.state
        hist=s["history"]
        detail=text==panel.LONG
        if text==panel.RETRY and len(hist)>=2:
            text=hist[-2]["content"]
            hist=hist[:-2]
        if (not self.pictures and not s.get("doc") and not msg.get("reply_to_message")
                and text.strip(" !.🙏") in ("مرسی","ممنون","سپاس","دمت گرم")):
            return self.send("خواهش می‌کنم 🙏")
        if text.lower() in ("سلام","سلامم") and not self.pictures and not s.get("doc"):
            return self.send("سلام، چه کاری برات انجام بدم؟")
        if (not self.group and not self.pictures and not s.get("doc") and len(text)<=240
                and text.startswith(("از این به بعد ","یادت بمونه ","دیگه این کارو نکن")) and len(s.get("notes",[]))<20):
            s["pending"]=text
            self.save()
            return self.send("این نکته رو برای دفعات بعد نگه دارم؟\n"+text,[[ACCEPT,DECLINE],[BACK]])
        images,self.pictures=self.pictures,[]
        question=text[:5000]
        hist=panel.trim(s,hist)
        quote=msg.get("reply_to_message",{}).get("text")
        if quote and (not hist or quote!=hist[-1]["content"]):
            question+="\nنقل قول: "+quote[:600]
        messages=hist+[dict(role="user",content=question)]
        context=dict(s,detail=detail)
        context["single_action"]=not self.group and not s.get("doc") and bool(
            re.search("یادت بمونه|به خاطر بسپار|فقط فایل|ثبت کن$",question)) and " و " not in question
        if self.group:
            context["prompt"]=msg.get("_rule","")
        for key,rule in s.get("skills",{}).items():
            if key.startswith("وقتی ") and key[5:].strip() and key[5:] in text:
                context["skill"]=rule
                break
        work=Work(context)
        invoke=self.inference(generate,p,profiles,question,images)
        reply=work.run(invoke,p,messages)
        self.check()
        for name,content in work.files.items():
            self.check()
            fid=deliver(self.api,self.target,name,content,extra=self.routing())
            self.store_file(name,fid)
        s.update(tasks=work.tasks, counter=work.counter)
        if work.note:
            s["pending"] = work.note
        if work.events:
            reply += "\n\n" + "\n".join(work.events)
        if work.files:
            reply += "\n📎 " + ", ".join(work.files)
        s["history"]=panel.trim(s,messages+[dict(role="assistant",content=reply)])
        self.save()
        rows = ACTIONS+HOME
        if s.get("doc"):
            rows = [[DROP]] + ACTIONS+HOME
        if work.note:
            reply += "\n\n💡 برای گفتگوهای بعدی ذخیره کنم؟\n" + work.note
            rows = [[ACCEPT, DECLINE]] + rows
        self.answering=True
        try:
            self.send(reply, rows)
        finally:
            self.answering=False

    def run(self):
        Runtime(self).run()


if __name__ == "__main__":
    os.umask(0o077)
    admin = int(os.environ["ADMIN_ID"])
    Bot(os.environ["BOT_TOKEN"], admin, Path(os.getenv('VIPER_AI_STATE','/var/lib/viper-ai')) / f'{admin}.json').run()
