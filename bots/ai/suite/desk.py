"""One private control panel per owner. Callback data contains opaque one-use IDs."""
import json
import secrets
import shutil
import time
from datetime import datetime
from providers import Error
from suite import panel, brief
from suite.files import upload
from suite.inbox import Inbox
from suite.usage import now, TZ
from suite.guest import active

DESK="💠 پنل مدیریت"
CANCEL="انصراف و بازگشت"
START=time.monotonic()


class Desk:
    def __init__(self, bot):
        self.bot=bot
        self.box=Inbox(bot.meter)
        self.actions={}
        self.waiting=None
        self.mid=None

    def show(self, text, rows, back="home"):
        labels=self.bot.meter.get("labels",{})
        actions={}
        keys=[]
        for row in rows+([[("‹ بازگشت",back)]] if back else []):
            buttons=[]
            for title, action in row:
                key="vp:"+secrets.token_urlsafe(10)
                actions[key]=action
                label,icon=labels.get(title,(title,None))
                button={"text":label,"callback_data":key}
                if icon:
                    button["icon_custom_emoji_id"]=icon
                buttons.append(button)
            keys.append(buttons)
        body=dict(chat_id=self.bot.admin,text=text[:3500],reply_markup={"inline_keyboard":keys},
                  link_preview_options={"is_disabled":True})
        if self.mid:
            try:
                self.bot.transport(self.bot.api+"editMessageText",dict(body,message_id=self.mid))
            except Error:
                self.mid=None
        if not self.mid:
            result=self.bot.transport(self.bot.api+"sendMessage",body)
            self.mid=result.get("result",{}).get("message_id") if isinstance(result,dict) else None
        self.actions=actions
        self.expires=time.monotonic()+1800

    def ask(self, field, hint, back):
        self.show(hint,[[("انصراف",back)]],None)
        self.waiting=field

    def consume(self,msg,p):
        key=msg.get("_desk")
        if key:
            if key not in self.actions or time.monotonic()>self.expires or self.mid!=msg.get("_mid"):
                return self.bot.send("این دکمه قدیمیه. پنل مدیریت رو دوباره باز کن.")
            action=self.actions[key]
        else:
            action="home"
            self.mid=None
        self.actions={}
        self.waiting=None
        self.bot.mode=""
        self.bot.pictures=[]
        self.page(action,p)

    def input(self,text,p):
        field=self.waiting
        self.waiting=None
        self.actions={}
        self.mid=None
        if text in (CANCEL,panel.BACK,"/start",DESK):
            return self.page("home",p)
        if time.monotonic()>self.expires:
            raise Error("زمان ورود اطلاعات گذشته. پنل رو دوباره باز کن.")
        if not text:
            raise Error("فقط متن بفرست. پنل رو دوباره باز کن.")
        s=self.bot.state
        if field=="clock":
            try:
                clock=datetime.strptime("".join(str(int(c)) if c.isdecimal() else c for c in text),"%H:%M").strftime("%H:%M")
            except ValueError:
                raise Error("ساعت رو مثل 09:30 وارد کن.") from None
            self.bot.meter.set("brief_clock",clock)
            return self.page("brief",p)
        if field=="task":
            if len(text)>240 or len(s.get("tasks",{}))>=30:
                raise Error("حداکثر ۳۰ کار باز و ۲۴۰ نویسه برای هر عنوان.")
            s["counter"]=s.get("counter",0)+1
            s.setdefault("tasks",{})[str(s["counter"])]=text
            self.bot.save()
            return self.page("tasks",p)
        if field=="note":
            if len(text)>240 or len(s.get("notes",[]))>=20:
                raise Error("حداکثر ۲۰ یادداشت و ۲۴۰ نویسه برای هر مورد.")
            s.setdefault("notes",[]).append(text)
            self.bot.save()
            return self.page("memory",p)
        if field=="watch":
            parts=text.split()
            if len(parts) not in (1,2) or not parts[0].startswith("-") or not parts[0][1:].isdecimal() or (len(parts)==2 and not parts[1].isdecimal()):
                raise Error("شناسه گروه منفی و تاپیک عددی لازم است.")
            chat=int(parts[0])
            topic=int(parts[1]) if len(parts)==2 else -1
            return self.show(f"گروه {chat} • تاپیک {topic if topic>=0 else 'همه'}\nبا اطلاع و رضایت اعضا، متن پیام‌های مالی و شناسه همه عکس‌ها برای بررسی خصوصی ذخیره می‌شه. عکس فقط با انتخاب تو به مدل ارسال می‌شه.",
                             [[("تأیید و فعال‌سازی",("watch",chat,topic))]],"groups")
        if field=="guest":
            if not text.isdecimal() or not 0<int(text)<2**52 or int(text)==self.bot.admin:
                raise Error("شناسه عددی یک کاربر دیگر لازم است.")
            return self.show(f"کاربر {int(text)} می‌تونه در خصوصی با مدل {s['model']} از اعتبار سرویس {s['name']} استفاده کنه. تاریخچه، ابزارها، فایل‌ها و پنل در اختیارش نیست.",
                [[("تأیید دسترسی تا زمان لغو",("grant",int(text),s["uid"],s["model"]))]],"access")
        if isinstance(field,tuple) and field[0]=="amount":
            digits=text.replace(",","").replace("٬","")
            if not digits.isdecimal() or len(digits)>15:
                raise Error("فقط عدد صحیح به تومان وارد کن.")
            self.box.set_value(field[1],int(digits))
            return self.page(("item",field[1]),p)

    def page(self,action,p):
        import bot as api
        b=self.bot
        s=b.state
        meter=b.meter
        show=self.show
        op,*args=action if isinstance(action,tuple) else (action,)
        if op=="open":
            self.mid=None
            return b.handle({"chat":{"type":"private","id":b.admin},"from":{"id":b.admin},"text":args[0],"_local":True})
        if op=="home":
            count=self.box.query("SELECT count(*) FROM receipts WHERE status='pending'")[0][0]
            text=(f"💠  Viper AI    •    دستیار شخصی\n\n{s.get('project','اصلی')}   /   {s['model']}\n"
                  f"{len(s.get('tasks',{}))} کار باز    ·    {count} مورد در انتظار بررسی\n\nدرخواستت رو بنویس یا یکی از گزینه‌ها رو انتخاب کن.")
            return show(text,[
                [("📋 مدیریت کارها","tasks"),("⏰ یادآوری‌ها",("open",panel.ALARM))],
                [("🧠 حافظه","memory"),("⚡ مهارت‌ها",("open",panel.SKILL))],
                [("📂 پروژه‌ها",("open",panel.PROJECT)),("📎 فایل و رسانه","files")],
                [("👥 گروه‌ها و تاپیک‌ها","groups"),("🧾 صندوق رسیدها","inbox")],
                [("🤖 مدل و اتصالات","models"),("🔄 اتوماسیون","auto")],
                [("📊 مصرف و هزینه",("open",panel.USE)),("📈 وضعیت و عملکرد","health")],
                [("💾 نسخه پشتیبان","backup"),("⚙️ تنظیمات","settings")],
                [("🔐 مالک و دسترسی‌ها","access")]],None)
        if op=="models":
            source={"customer":"API شخصی مشتری","viper":"حساب تهیه‌شده از وایپر"}.get(p.get("source"),"سرویس از قبل تنظیم‌شده")
            probe=meter.get("probe:"+p.get("revision",p["uid"])+":"+s["model"])
            status="هنوز تست نشده"
            if probe:
                ok,stamp,secs=probe
                status=("موفق" if ok else "ناموفق")+f" • {stamp} • {secs} ثانیه"
            info=(f"🤖 مدل و اتصالات\n\n{source}\n{s['name']}  /  {s['model']}\n"
                  f"آخرین تست اتصال  •  {status}\n\n"
                  "اعتبار از حساب متصل مصرف می‌شه. تست اتصال یک درخواست واقعی می‌فرسته.")
            return show(info,[[(api.MODEL,("open",api.MODEL)),(api.SERVICE,("open",api.SERVICE))],
                              [(panel.MODE,("open",panel.MODE)),(api.TEST,("open",api.TEST))],
                              [("راهنمای اتصال API","connect")]])
        if op=="connect":
            return show("🔑 اتصال حساب\n\nمی‌تونی API شخصی یا حساب تهیه‌شده از وایپر رو وصل کنی. "
                        "مدیر سرور برای همین نمونه از گزینه ۱۲ تنظیمات ربات، سرویس و کلید رو ثبت می‌کنه. "
                        "برای تمدید کلید همون حساب، گزینه ۳ رو بعد از انتخاب نام سرویس بزنه.\n\n"
                        "کلید یا رمز رو داخل تلگرام نفرست. بعد از ثبت، سرویس رو انتخاب و تست کن.",
                        [[(api.SERVICE,("open",api.SERVICE))]],"models")
        if op in ("brief","clock","previewbrief"):
            if op=="clock":
                meter.set("brief_clock",args[0])
            if op=="previewbrief":
                return show(brief.summary(b,self.box,now()),[],"brief")
            clock=meter.get("brief_clock") or "خاموش"
            return show(f"☀️ گزارش روزانه  •  {clock}\n\nخلاصه کارهای پروژه فعال، یادآوری بعدی، تعداد رسیدهای باز و مصرف امروز. فقط در خصوصی و بدون مصرف API. ساعت تهران است. اگر زمان گذشته باشه، اولین گزارش امروز به‌زودی می‌رسه.",
                        [[("صبح ۹",("clock","09:00")),("شب ۲۱",("clock","21:00"))],
                         [("ساعت دلخواه","customclock"),("خاموش",("clock",None))],
                         [("مشاهده گزارش فعلی","previewbrief")]],"auto")
        if op=="customclock":
            return self.ask("clock","ساعت تهران رو مثل 08:30 بنویس.","brief")
        menus={
          "settings":[api.PROMPT,panel.STYLE,panel.HISTORY,panel.APP,api.HELP],
          "files":[panel.ARCHIVE,panel.MEDIA,api.DROP],
          "auto":[panel.ALARM,panel.NEW_SKILL,panel.SKILL]}
        if op in menus:
            titles={"files":"فایل یا عکس رو در چت بفرست.",
                    "settings":"تنظیمات دستیار","auto":"اجرای زمان‌بندی‌شده از یادآوری‌ها و قواعد «وقتی …» از مهارت‌ها قابل تنظیم‌اند."}
            rows=[[(item,("open",item))] for item in menus[op]]
            if op=="auto":
                rows.insert(0,[("☀️ گزارش روزانه","brief")])
            return show(titles[op],rows)
        if op=="tasks":
            rows=[[(f"○  {v[:45]}",("task",k,v))] for k,v in s.get("tasks",{}).items()]
            return show("📋 کارهای باز  •  "+s.get("project","اصلی")+"\nبرای تکمیل، یک کار رو انتخاب کن.",[[("＋ کار جدید","addtask")]]+rows)
        if op=="addtask":
            return self.ask("task","عنوان کار رو بفرست.","tasks")
        if op in ("task","done"):
            key,title=args
            if s.get("tasks",{}).get(key)!=title:
                return self.page("tasks",p)
            if op=="task":
                return show(title,[[("✅ انجام شد",("done",key,title))]],"tasks")
            del s["tasks"][key]
            b.save()
            return self.page("tasks",p)
        if op=="memory":
            notes=s.get("notes",[])
            return show("🧠 حافظه پروژه\nبرای مشاهده و حذف، روی یادداشت بزن.",
                [[("＋ یادداشت","addnote"),("پیشنهادها",("open",api.MEMORY))]]+
                [[(n[:45],("note",i,n))] for i,n in enumerate(notes)])
        if op=="addnote":
            return self.ask("note","ترجیح ثابت رو بفرست. این متن ممکنه به مدل ارسال بشه.","memory")
        if op in ("note","forget"):
            i,n=args
            if op=="note":
                return show(n,[[("حذف همین یادداشت",("forget",i,n))]],"memory")
            if s.get("notes",[])[i:i+1]==[n]:
                s["notes"].pop(i)
                b.save()
            return self.page("memory",p)
        if op=="health":
            with meter.db() as db:
                calls,secs,est=db.execute("SELECT count(*),avg(secs),sum(estimated) FROM calls WHERE day=?",(now().date().isoformat(),)).fetchone()
            free=shutil.disk_usage(b.path.parent).free/2**30
            return show(f"📈 امروز به وقت تهران\n\n{calls} درخواست مدل  •  میانگین {secs or 0:.1f} ثانیه\n{est or 0} مورد با مصرف تخمینی\n{len(meter.get('alarms',{}))} زمان‌بندی\n\nزمان فعالیت {int(time.monotonic()-START)//60} دقیقه\nفضای آزاد {free:.1f} گیگابایت",[[("تازه‌سازی","health")]])
        if op=="backup":
            rows=[[(f"بازیابی • {f.stem.split('_')[-1]}",("restore",f))] for f in self.copies()]
            return show("💾 نسخه محلی فضای کار مالک\nپروژه‌ها، حافظه، فایل‌های فعال و گفتگوها روی همین سرور ذخیره می‌شن. پنج نسخه آخر نگه داشته می‌شه. شامل کلیدها، دسترسی‌ها، گروه‌ها، زمان‌بندی و دفتر رسیدها نیست.",
                [[("ساخت نسخه","savecopy")]]+rows)
        if op=="savecopy":
            self.snapshot()
            return self.page("backup",p)
        if op=="restore":
            return show("فضای کار فعلی با نسخه انتخابی جایگزین می‌شه. قبلش یک نسخه از وضعیت فعلی ذخیره می‌کنم.",
                        [[("تأیید بازیابی",("apply",args[0]))]],"backup")
        if op=="apply":
            f=args[0]
            if f not in self.copies():
                raise Error("نسخه در دسترس نیست.")
            data=json.loads(f.read_text())
            if data.get("uid")!=s["uid"]:
                raise Error("اول سرویس مربوط به همین نسخه رو انتخاب کن.")
            self.snapshot()
            b.state=data
            b.save()
            return self.page("home",p)
        if op=="spend":
            rows=meter.guest_usage()
            lines=["مصرف مهمان‌ها • ماه جاری به وقت تهران"]
            for uid,calls,tokens,cost,missing,estimated in rows:
                price="تعرفه ناقص" if missing else f"${cost:.5f}"
                lines.append(f"{uid} • {calls} درخواست • {tokens:,} توکن • {price}"+(" • تخمینی" if estimated else ""))
            if not rows:
                lines.append("درخواستی ثبت نشده.")
            page=args[0] if args else 0
            nav=[]
            if page:
                nav.append(("قبلی",("spend",page-1)))
            if len(rows)>(page+1)*20:
                nav.append(("بعدی",("spend",page+1)))
            return show("\n".join(lines[:1]+lines[1+20*page:21+20*page]),[nav] if nav else [],"access")
        if op in ("access","grant","revoke","members"):
            guests=meter.get("guests",{})
            if op=="grant":
                guests[str(args[0])]=[args[1],args[2],0]
            if op=="revoke":
                guests.pop(str(args[0]),None)
            if op in ("grant","revoke"):
                meter.set("guests",guests)
            page=args[0] if op=="members" else 0
            visible=list(guests.items())[page*12:(page+1)*12]
            nav=[]
            if page:
                nav.append(("قبلی",("members",page-1)))
            if len(guests)>(page+1)*12:
                nav.append(("بعدی",("members",page+1)))
            return show(f"🔐 مالک {b.admin}\nفقط مالک به پنل و ابزارها دسترسی داره. مهمان فقط چت متنی مستقل داره. برای لغو روی شناسه بزن.",
                        [[("＋ مهمان","addguest"),("مصرف مهمان‌ها","spend")]]+[[("لغو "+uid+" • "+self.expiry(g),("revoke",uid))] for uid,g in visible]+([nav] if nav else []))
        if op=="addguest":
            return self.ask("guest","شناسه عددی تلگرام کاربر رو بفرست.","access")
        return self.receipts(op,args,p)

    @staticmethod
    def expiry(grant):
        if not active(grant):
            return "منقضی"
        return datetime.fromtimestamp(grant[2],TZ).strftime("%Y-%m-%d") if grant[2] else "دائمی"

    def copies(self):
        return sorted(self.bot.path.parent.glob(f"{self.bot.admin}_workspace_*.json"),reverse=True)

    def snapshot(self):
        b=self.bot
        path=b.path.with_name(f"{b.admin}_workspace_{now():%Y-%m-%d-%H%M%S-%f}.json")
        tmp=path.with_suffix(".tmp")
        tmp.write_text(json.dumps(b.state,ensure_ascii=False))
        tmp.chmod(0o600)
        tmp.replace(path)
        for old in self.copies()[5:]:
            old.unlink()

    def receipts(self,op,args,p):
        b=self.bot
        box=self.box
        show=self.show
        if op in ("groups","watch","unwatch"):
            if args:
                box.watch(*args,enabled=op=="watch")
            watches=box.query("SELECT chat,topic FROM watches ORDER BY chat,topic")
            rows=[[(f"قطع • {c} / {t if t>=0 else 'همه'}",("unwatch",c,t))] for c,t in watches]
            return show("👥 گروه‌ها و تاپیک‌ها\nنظارت رسید مستقل از چت گروه است. برای قطع، روی محدوده بزن. حالت «همه» کل گروه را پوشش می‌دهد.",
                        [[("＋ نظارت رسید","addwatch"),("تنظیم چت گروه",("open",panel.GROUP))]]+rows)
        if op=="addwatch":
            return self.ask("watch","شناسه گروه و در صورت نیاز شماره تاپیک رو بفرست. نمونه\n-1001234567890 7\nبدون شماره تاپیک کل گروه فعال می‌شه.","groups")
        if op=="export":
            upload(b.api,b.admin,"receipts.csv",box.export())
            return self.page("inbox",p)
        if op=="inbox":
            pending,accepted,total=box.summary()
            offset=max(0,min(args[0] if args else 0,((pending-1)//8)*8))
            items=box.query("SELECT id,value,photo IS NOT NULL FROM receipts WHERE status='pending' ORDER BY id LIMIT 8 OFFSET ?",(offset,))
            rows=[]
            for rid,value,photo in items:
                title=f"{value:,} تومان" if value else "مبلغ نامشخص"
                rows.append([(("📷" if photo else "📄")+f"  {rid}  •  {title}",("item",rid))])
            nav=[]
            if offset:
                nav.append(("قبلی",("inbox",offset-8)))
            if offset+8<pending:
                nav.append(("بعدی",("inbox",offset+8)))
            if nav:
                rows.append(nav)
            return show(f"🧾 صندوق رسیدها\n\n{pending} در انتظار   •   {accepted} ثبت دستی\nجمع موارد ثبت‌شده {total:,} تومان\n\nثبت دستی به معنی تأیید واریز توسط بانک نیست.",
                        rows+[[("به‌روزرسانی","inbox"),("گزارش CSV","export")],[("تنظیم نظارت","groups")]])
        rid=args[0]
        row=box.pending(rid)
        back=("item",rid)
        if op=="edit":
            return self.ask(("amount",rid),"مبلغ صحیح به تومان رو بفرست.",back)
        if op=="scan":
            return show("یک نسخه از عکس رسید برای استخراج مبلغ به سرویس "+b.state["name"]+" فرستاده می‌شه. فقط در صورت مجوز ارسال اطلاعات بانکی ادامه بده.",
                        [[("ارسال و تحلیل",("read",rid))]],back)
        if op=="read":
            value=box.analyze(b,p,rid)
            return show(f"پیشنهاد مدل {value:,} تومان\nقبل از ثبت، مبلغ رو با تصویر مقایسه کن.",[[("استفاده از مبلغ",("use",rid,value))]],back)
        if op=="use":
            box.set_value(rid,args[1])
            return self.page(back,p)
        if op=="preview":
            b.transport(b.api+"copyMessage",{"chat_id":b.admin,"from_chat_id":row["chat"],"message_id":row["mid"],"caption":"","protect_content":True})
            self.mid=None
            return self.page(back,p)
        if op in ("accept","reject"):
            if op=="accept" and args[1]!=row["value"]:
                return self.page(back,p)
            box.decide(rid,op=="accept")
            return self.page("inbox",p)
        value=row["value"]
        total=f"{value:,} تومان" if value else "نیاز به ورود دستی"
        stamp=datetime.fromtimestamp(row['stamp'],TZ).strftime("%Y-%m-%d %H:%M")
        text=f"رسید #{rid}    •    {stamp}\nگروه {row['chat']} / {row['topic']}\nفرستنده {row['sender']}\n\nمبلغ پیشنهادی {total}"
        if value and value>=500000:
            text+="\n⚠️ مبلغ ۵۰۰ هزار تومان یا بیشتر"
        if row["fingerprint"] and box.query("SELECT id FROM receipts WHERE fingerprint=? AND id!=? LIMIT 1",(row["fingerprint"],rid)):
            text+="\n⚠️ تصویر تکراری"
        text+="\n\nمتن دریافتی از گروه\n"+(row["text"] or "بدون توضیح")
        rows=[]
        if row["photo"]:
            rows.append([("مشاهده تصویر",("preview",rid)),("تحلیل با مدل",("scan",rid))])
        rows.append([("اصلاح مبلغ",("edit",rid)),("رد مورد",("reject",rid))])
        if value:
            rows.append([(f"ثبت دستی {value:,} تومان",("accept",rid,value))])
        return show(text,rows,"inbox")
