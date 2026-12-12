"""Local buttons. Nothing in this module needs a model call for navigation."""
import json
import re
from datetime import datetime
from suite.usage import now, TZ
from suite.files import fetch, jpeg, upload
from suite.media import convert
from providers import Error, request, model_id

PROJECT, HISTORY, SKILL, ARCHIVE, MORE, USE = "📂 پروژه‌ها","🕘 تاریخچه","⚡ مهارت‌ها","📁 فایل‌ها","⚙️ امکانات","📊 مصرف"
BACK="🏠 بازگشت"
RETRY, SHORT, LONG, NEXT="🔄 دوباره","کوتاه‌تر","کامل‌تر","ادامه بده"
ALARM, MEDIA, MODE, STYLE, GROUP="⏰ یادآوری","🎙 رسانه","🧩 تنظیم مدل","🎨 ظاهر","👥 گروه‌ها"
NEW_PROJECT, NEW_SKILL, PRICE="＋ پروژه","＋ مهارت","تعرفه مدل"
VOICE, DRAW, EDIT, PHOTO, ANALYZE="🔊 بخوان","ساخت عکس","ویرایش عکس","افزودن عکس","تحلیل عکس‌ها"
STREAM, FALLBACK, AUTO, RESET="پخش زنده","سرویس جایگزین","انتخاب خودکار","بازنشانی ظاهر"
OWNER="🔒 مالک"
STOP="⏹ توقف"
APP="مینی‌اپ"
MEDIA_ROWS=[[PHOTO,ANALYZE],[DRAW,EDIT],[VOICE,"انتخاب صدا"],["مدل تصویر","مدل گفتار","مدل شنیدار"],[BACK]]
OPTIONS=[[HISTORY,ARCHIVE],[SKILL,ALARM],[MEDIA,MODE],[GROUP,STYLE],[OWNER,APP],[BACK]]
MODES=[[AUTO,STREAM],[FALLBACK,"لغو جایگزین"],["مدل بینایی","مدل کدنویسی"],["حفظ گفتگو","پاکسازی هنگام تغییر"],[BACK]]
THREAD=("history","summary","doc","pending")
WORKSPACE=THREAD+("notes","tasks","counter","skills","archive","chats","prompt","skill")
PRIVATE_ONLY={PROJECT,HISTORY,SKILL,ARCHIVE,MORE,USE,ALARM,MEDIA,MODE,STYLE,GROUP,OWNER,APP}
MEDIA_KEYS={"مدل تصویر":"image","مدل گفتار":"tts","مدل شنیدار":"stt","مدل بینایی":"vision","مدل کدنویسی":"code"}


def snapshot(s):
    return {k:s[k] for k in WORKSPACE if k in s}


def open_project(s, name):
    current=s.get("project","اصلی")
    if name==current:
        return
    projects=s.setdefault("projects",{})
    projects[current]=snapshot(s)
    for k in WORKSPACE:
        s.pop(k,None)
    s.update(history=[],prompt="",project=name)
    s.update(projects.pop(name,{}))


def archive_chat(s):
    if s["history"]:
        items=s.setdefault("chats",[])
        items.insert(0,{k:s[k] for k in ("history","summary") if k in s})
        del items[12:]
    for k in THREAD:
        s.pop(k,None)
    s["history"]=[]


def trim(s, messages):
    hist=list(messages)
    while len(hist)>2 and (len(hist)>8 or sum(len(m["content"]) for m in hist)>3600):
        removed=hist[:2]
        del hist[:2]
        excerpt=" / ".join(" ".join(m["content"].split())[:110] for m in removed)
        s["summary"]=(s.get("summary","")+" | "+excerpt)[-480:]
    # Keep follow-up buttons usable even after a very long answer.
    if len(hist)==2 and sum(len(m["content"]) for m in hist)>3600:
        question, answer = hist
        def excerpt(m, size):
            text=m["content"]
            if len(text)<=size:
                return m
            return dict(m,content=text[:size//2-3]+" […] "+text[-(size//2-2):])
        qsize=min(3000,max(1200,3600-len(answer["content"])))
        question=excerpt(question,qsize)
        hist=[question,excerpt(answer,3600-len(question["content"]))]
    return hist


class Panel:
    def prompt_input(self,mode,hint,rows=None):
        self.mode="ui:"+mode
        self.send(hint,(rows or [])+[[BACK]])

    def finish(self,text="ثبت شد."):
        self.mode=""
        self.save()
        self.send(text)

    def store_file(self,name,fid,field="document"):
        if isinstance(fid,str):
            self.state["archive"]= [[name,fid,field]]+self.state.get("archive",[])[:19]
            self.save()

    def panel(self,text,p,profiles,msg):
        s=self.state
        mode=self.mode.removeprefix("ui:") if self.mode.startswith("ui:") else ""
        if text in (BACK,"/start"):
            self.pictures=[]
            return False
        if text in (RETRY,SHORT,LONG,NEXT):
            return False
        if text==OWNER:
            self.finish(f"مدیریت فقط با مالک {self.admin} است. مهمان‌ها فقط چت خصوصی دارند. تغییر مالک از گزینه ۸ سرور.")
        elif text==MORE:
            self.mode=""
            self.send("امکانات",OPTIONS)
        elif text==PROJECT:
            names=list(s.get("projects",{}))
            self.prompt_input("projects","پروژه فعال • "+s.get("project","اصلی"),[[NEW_PROJECT]]+[["📂 "+k] for k in names])
        elif text==NEW_PROJECT:
            self.prompt_input("project","نام پروژه جدید رو بفرست.")
        elif mode=="project" or (mode=="projects" and text.startswith("📂 ")):
            name=text if mode=="project" else text[2:]
            if not name or len(name)>32 or (mode=="project" and len(s.get("projects",{}))>=15):
                raise Error("نام حداکثر ۳۲ حرف و سقف ۱۶ پروژه است.")
            open_project(s,name)
            self.pictures=[]
            self.finish("پروژه • "+name)
        elif text==HISTORY:
            self.prompt_input("history","گفتگوهای قبلی",[[f"#{i+1} {x['history'][0]['content'][:32]}"] for i,x in enumerate(s.get("chats",[]))]+[["حذف تاریخچه"]])
        elif mode=="history" and text=="حذف تاریخچه":
            self.prompt_input("purge","تاریخچه این پروژه حذف بشه؟",[["بله، حذف کن"]])
        elif mode=="purge" and text=="بله، حذف کن":
            s.pop("chats",None)
            self.finish("حذف شد.")
        elif mode=="history" and text.startswith("#"):
            item=s["chats"].pop(int(text.split()[0][1:])-1)
            archive_chat(s)
            s.update(item)
            self.pictures=[]
            self.finish("گفتگو بازیابی شد.\n"+s["history"][-1]["content"][-900:])
        elif text==SKILL:
            self.prompt_input("skills","مهارتی رو فعال کن یا یک دستور با زبان خودت بساز.",[[NEW_SKILL,"غیرفعال"]]+[["⚡ "+k,"حذف "+k] for k in s.get("skills",{})])
        elif text==NEW_SKILL:
            self.prompt_input("skill","خط اول اسم مهارت، خط بعد روش انجام کار. برای اجرای خودکار، اسم را با «وقتی » و عبارت محرک بنویس.")
        elif mode=="skill":
            name,_,rule=text.partition("\n")
            if not rule or not 1<=len(name)<=35 or len(rule)>800 or len(s.get("skills",{}))>=20:
                raise Error("نام کوتاه و دستور تا ۸۰۰ نویسه در دو خط بفرست. سقف ۲۰ مهارت است.")
            s.setdefault("skills",{})[name]=rule
            self.finish("مهارت ذخیره شد.")
        elif mode=="skills":
            s.pop("skill",None)
            if text.startswith("حذف "):
                s["skills"].pop(text[4:],None)
            elif text.startswith("⚡ "):
                s["skill"]=s["skills"][text[2:]]
            self.finish("مهارت فعال شد." if s.get("skill") else "مهارت غیرفعال شد.")
        elif text==ARCHIVE:
            self.prompt_input("files","آخرین فایل‌های خروجی",[[f"#{i+1} {v[0]}"] for i,v in enumerate(s.get("archive",[]))])
        elif mode=="files" and text.startswith("#"):
            name,fid,field=s["archive"][int(text.split()[0][1:])-1]
            request(self.api+"send"+field.capitalize(),{"chat_id":self.admin,field:fid})
            self.finish(name)
        elif text==USE:
            self.send(self.meter.report()+"\nهزینه تصویر و صوت جداست.",[[PRICE],["سقف رسانه"],[BACK]])
        elif text=="سقف رسانه":
            self.prompt_input("medialimit","حد فعلی "+str(self.meter.get("media_max",8))+" درخواست صوت و تولید یا ویرایش عکس در روز. عدد جدید را بفرست.")
        elif mode=="medialimit":
            if not 0<=int(text)<=500:
                raise Error("عددی بین ۰ و ۵۰۰ بفرست.")
            self.meter.set("media_max",int(text))
            self.finish()
        elif text==PRICE:
            self.prompt_input("price","قیمت ورودی و خروجی دلار در یک میلیون توکن برای مدل فعلی مثل 1 4")
        elif mode=="price":
            a,b=map(float,text.split())
            if not 0<=a<=1e9 or not 0<=b<=1e9:
                raise Error("مقدار معتبر نیست.")
            rates=self.meter.get("rates",{})
            rates[p["uid"][:5]+"/"+s["model"]]=[a,b]
            self.meter.set("rates",rates)
            self.finish()
        elif text==MODE:
            cap=self.meter.get("cap:"+p["uid"]+":"+s["model"],[])
            features="، ".join(cap) or "در انتظار اولین پاسخ"
            self.send(f"{s['name']} • {s['model']}\nقابلیت‌های تأییدشده • {features}\nپخش زنده مخصوص Chat Completions است. مسیر عکس و کد را با شناسه مدل تنظیم کن.",MODES)
        elif text in (STREAM,AUTO):
            key="stream" if text==STREAM else "auto"
            s[key]=not s.get(key)
            self.finish("فعال شد." if s[key] else "غیرفعال شد.")
        elif text in ("حفظ گفتگو","پاکسازی هنگام تغییر"):
            s["keep"]=text=="حفظ گفتگو"
            self.finish("تغییر مدل در همین سرویس "+("با انتقال گفتگو" if s["keep"] else "با شروع مجدد"))
        elif text==FALLBACK:
            self.prompt_input("fallback","با انتخاب، در خطای موقت، همین درخواست، حافظه و پیوست‌ها به سرویس دوم هم فرستاده می‌شود.",[["تأیید • "+k] for k in profiles if k!=s["name"]])
        elif mode=="fallback" and text.startswith("تأیید • "):
            name=text.split(" • ",1)[1]
            s["fallback"]=[name,profiles[name]["uid"]]
            self.finish()
        elif text=="لغو جایگزین":
            s.pop("fallback",None)
            self.finish()
        elif text in MEDIA_KEYS:
            self.prompt_input("set:"+MEDIA_KEYS[text],"شناسه دقیق مدل سازگار در همین سرویس را بفرست.")
        elif mode.startswith("set:"):
            s[mode[4:]]=model_id(p["kind"],text)
            self.finish()
        elif text==ALARM:
            alarms=self.meter.get("alarms",{})
            self.prompt_input("alarms","زمان تهران • برای حذف، خود یادآوری رو بزن.\n"+"\n".join(k+" • "+str(datetime.fromtimestamp(v[0],TZ))[:16]+" • "+("مدل " if len(v)>3 else "")+v[1][:32] for k,v in alarms.items()),[["یک‌بار","هر روز","هر هفته"],["اجرای مدل یک‌بار","اجرای مدل هر روز","اجرای مدل هر هفته"]]+[["حذف "+k+" "+v[1][:20]] for k,v in alarms.items()])
        elif mode=="alarms" and text.removeprefix("اجرای مدل ") in ("یک‌بار","هر روز","هر هفته"):
            info="این کار با مدل فعلی و هزینه توکن، بدون تاریخچه اجرا می‌شه. " if text.startswith("اجرای مدل ") else ""
            self.prompt_input("alarm:"+text,info+"تاریخ میلادی، ساعت و متن رو بفرست. نمونه\n2027-01-20 18:30 بررسی سفارش‌ها")
        elif mode=="alarms" and text.startswith("حذف "):
            alarms=self.meter.get("alarms",{})
            alarms.pop(text.split()[1],None)
            self.meter.set("alarms",alarms)
            self.finish("حذف شد.")
        elif mode.startswith("alarm:"):
            date,clock,body=text.split(maxsplit=2)
            dt=datetime.strptime(date+" "+clock,"%Y-%m-%d %H:%M").replace(tzinfo=TZ)
            alarms=self.meter.get("alarms",{})
            if dt<=now() or len(alarms)>=30:
                raise Error("زمان باید در آینده باشه. سقف ۳۰ یادآوریه.")
            from secrets import token_hex
            task=mode[6:]
            interval={"یک‌بار":0,"هر روز":1,"هر هفته":7}[task.removeprefix("اجرای مدل ")]
            service=[s["name"],s["uid"],s["model"]] if task.startswith("اجرای مدل ") else []
            alarms[token_hex(3)]=[int(dt.timestamp()),body[:600],interval,*service]
            self.meter.set("alarms",alarms)
            self.finish("⏰ "+str(dt)[:16])
        elif text==GROUP:
            self.prompt_input("group","شناسه عددی گروه و حالت را بفرست. ۰ خاموش، ۱ فقط منشن یا ریپلای مالک، ۲ همه پیام‌های مالک، ۳ ثبت محلی پیام‌های دریافتی گروه برای خلاصه با درخواست مالک. فقط با رضایت اعضا. بعد از عدد می‌تونی دستور مخصوص گروه بنویسی.\n-1001234567890 1")
        elif mode=="group":
            key,level,*rule=text.split(maxsplit=2)
            if int(key)>=0 or level not in ("0","1","2","3"):
                raise Error("شناسه گروه و حالت معتبر نیست.")
            self.meter.set("group:"+str(int(key)),[int(level),rule[0][:400] if rule else ""])
            if level!="3":
                with self.meter.db() as db:
                    db.execute("DELETE FROM settings WHERE k LIKE ?",(f"log:{int(key)}:%",))
            self.finish()
        elif text==MEDIA:
            self.send("عکس با مدل بینایی تحلیل می‌شه. صوت و تولید تصویر به API سازگار نیاز دارن و هزینه جدا دارن. صدا مصنوعیه.",MEDIA_ROWS)
        elif text==PHOTO:
            self.prompt_input("photos","تا چهار عکس بفرست و بعد «تحلیل عکس‌ها» رو بزن.",[[ANALYZE]])
        elif text in (DRAW,EDIT):
            self.prompt_input("draw" if text==DRAW else "edit","شرح عکس رو بفرست." if text==DRAW else "یک عکس همراه توضیح ویرایش بفرست.")
        elif text=="انتخاب صدا":
            self.prompt_input("voice","انتخاب صدای مصنوعی",[["alloy","nova","onyx"],["echo","shimmer","fable"]])
        elif mode=="voice" and text in ("alloy","nova","onyx","echo","shimmer","fable"):
            s["voice"]=text
            self.finish()
        elif text==VOICE or mode in ("draw","edit"):
            if text==VOICE and not s["history"]:
                raise Error("هنوز پاسخی برای خواندن نیست.")
            if mode=="edit" and (not msg.get("photo") or not msg.get("caption")):
                raise Error("عکس باید توضیح ویرایش داشته باشه.")
            if p["kind"] not in ("chat","responses"):
                raise Error("برای این کار سرویس سازگار با OpenAI انتخاب کن.")
            self.media_budget()
            if text==VOICE:
                result=convert(p,"speak",s,s["history"][-1]["content"])
                name,field="voice.mp3","audio"
            else:
                data=fetch(self.api,msg["photo"][-1]) if mode=="edit" else None
                result=convert(p,"image",s,msg.get("caption") or text,data)
                name,field="image.png","photo"
            self.check()
            fid=upload(self.api,self.admin,name,result,field)
            self.store_file(name,fid,field)
            self.finish("صدای مصنوعی" if field=="audio" else "تصویر آماده شد.")
        elif text==STYLE:
            self.prompt_input("style","عنوان فعلی دکمه یا متن ثابت، سپس عنوان جدید را در خط بعد بفرست. برای آیکون پرمیوم، ایموجی سفارشی را در خط سوم بفرست.",[[RESET]])
        elif text==RESET:
            self.meter.set("labels",{})
            self.finish()
        elif mode=="style":
            original,label,*rest=text.splitlines()
            labels=self.meter.get("labels",{})
            key=next((k for k,v in labels.items() if v[0]==original),original)
            icon=next((e["custom_emoji_id"] for e in msg.get("entities",[]) if e["type"]=="custom_emoji"),None)
            if not label.strip() or len(label)>100 or any(v[0]==label and k!=key for k,v in labels.items()):
                raise Error("عنوان کوتاه و یکتا بفرست.")
            reserved={item for row in OPTIONS+MODES+MEDIA_ROWS for item in row}
            if label!=key and label in reserved:
                raise Error("این عنوان قبلاً استفاده شده.")
            labels[key]=[label,icon]
            self.meter.set("labels",labels)
            self.finish()
        elif text==APP:
            import os
            url=os.environ.get("AI_APP_URL")
            if not url:
                raise Error("ابتدا آدرس HTTPS مینی‌اپ را در گزینه ۸ سرور وارد کن.")
            self.send("مدیریت دستیار",[[{"text":"باز کردن Viper AI","web_app":{"url":url}}],[BACK]])
        elif mode and mode!="photos" and text not in (SKILL,ARCHIVE,HISTORY,PROJECT):
            self.send("از گزینه‌های منو انتخاب کن.",[[BACK]])
        else:
            return False
        return True
