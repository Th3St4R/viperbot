"""Owner-only polling, active job controls, topic isolation and reminders."""
import concurrent.futures
import json
import threading
import time
from collections import deque

from providers import Error, request, contains_credential
from suite.usage import now
from suite.panel import STOP
from suite.inbox import Inbox
from suite import guest, brief

class Runtime:
    def __init__(self, bot):
        self.bot=bot
        self.owner=bot.admin
        self.pool=concurrent.futures.ThreadPoolExecutor(max_workers=5)
        self.sessions={}
        self.jobs={}
        self.pending={}
        self.guard=threading.Lock()
        self.username=""
        self.inbox=Inbox(bot.meter)
        self.guest_queues={}
        self.guest_pool=concurrent.futures.ThreadPoolExecutor(max_workers=2)
        self.next_digest=0
        self.next_notice=0

    def guest_job(self,cid):
        while True:
            with self.guard:
                if not self.guest_queues[cid]:
                    del self.guest_queues[cid]
                    return
                text,grant=self.guest_queues[cid].popleft()
            try:
                guest.reply(self.bot,cid,text,grant)
            except Exception as exc:
                print("Guest request failed",type(exc).__name__)

    def daily(self):
        if time.monotonic()<self.next_digest:
            return
        self.next_digest=time.monotonic()+60
        clock=self.bot.meter.get("brief_clock")
        current=now()
        day=current.date().isoformat()
        if not clock or current.strftime("%H:%M")<clock or self.bot.meter.get("brief_sent")==day:
            return
        text=brief.summary(self.bot,self.inbox,current)
        request(self.bot.api+"sendMessage",{"chat_id":self.owner,"text":text,"protect_content":True,
                                           "link_preview_options":{"is_disabled":True}},timeout=10)
        self.bot.meter.set("brief_sent",day)

    def notices(self):
        if time.monotonic()<self.next_notice:
            return
        self.next_notice=time.monotonic()+60
        last=self.bot.meter.get("notified",0)
        count,latest,high=self.inbox.query("""SELECT count(*),max(id),count(*) FILTER(WHERE value>=500000)
            FROM receipts WHERE status='pending' AND id>?""",(last,))[0]
        if count:
            text=f"🧾 {count} مورد جدید در صندوق رسیدها"
            if high:
                text+=f"\n⚠️ {high} مبلغ پیشنهادی از ۵۰۰ هزار تومان به بالا"
            request(self.bot.api+"sendMessage",{"chat_id":self.owner,"text":text},timeout=10)
            self.bot.meter.set("notified",latest)

    def tick(self):
        alarms=self.bot.meter.get("alarms",{})
        timestamp=int(now().timestamp())
        for key,entry in alarms.items():
            when,text,days=entry[:3]
            if when<=timestamp:
                if len(entry)==3:
                    request(self.bot.api+"sendMessage",{"chat_id":self.owner,"text":"⏰ "+text},timeout=10)
                current=self.bot.meter.get("alarms",{})
                if key in current:
                    if days:
                        period=days*86400
                        current[key][0]=when+((timestamp-when)//period+1)*period
                    else:
                        del current[key]
                    self.bot.meter.set("alarms",current)
                    if len(entry)>3:
                        self.pool.submit(self.scheduled,entry)
                break

    def scheduled(self,entry):
        # Scheduled prompts are isolated from interactive chat, files, tools and preferences.
        from configure import CONFIG
        from providers import generate
        from suite.usage import call
        _,text,_,name,uid,model=entry
        try:
            p=json.loads(CONFIG.read_text())[name]
            if p["uid"]!=uid:
                raise Error("سرویس عوض شده. زمان‌بندی را دوباره تنظیم کن.")
            reply=call(self.bot.meter,generate,p,model,[{"role":"user","content":text}],
                       "Answer briefly in the user's language. No web, chat history or live data.")
        except Exception as exc:
            reply=str(exc) if isinstance(exc,Error) else "اجرای زمان‌بندی ممکن نشد."
        from bot import chunks
        for part in chunks("⏰ "+reply):
            request(self.bot.api+"sendMessage",{"chat_id":self.owner,"text":part})

    def dispatch(self,msg):
        if not msg or msg.get("sender_chat") or msg.get("from",{}).get("is_bot"):
            return
        chat=msg.get("chat",{})
        cid=chat.get("id")
        sender=msg.get("from",{}).get("id")
        topic=msg.get("message_thread_id",0)
        private=chat.get("type")=="private"
        key=(cid,0 if private else topic)
        text=msg.get("text") or msg.get("caption","")
        if private:
            if cid!=sender or not sender:
                return
            if sender!=self.owner:
                grant=self.bot.meter.get("guests",{}).get(str(sender))
                if not guest.active(grant) or not msg.get("text") or text.startswith("/") or msg.get("_desk"):
                    return
                with self.guard:
                    new=cid not in self.guest_queues
                    queue=self.guest_queues.setdefault(cid,deque())
                    busy=len(queue)>=12
                    if not busy:
                        queue.append((text,grant))
                if new:
                    self.guest_pool.submit(self.guest_job,cid)
                elif busy:
                    request(self.bot.api+"sendMessage",{"chat_id":cid,"text":"صف پردازش پره. کمی بعد دوباره بفرست."},timeout=4)
                return
            session=self.bot
        elif chat.get("type") in ("group","supergroup"):
            if not sender or not cid or cid>=0:
                return
            if text:
                from bot import CONFIG
                if contains_credential(json.loads(CONFIG.read_text()),self.bot.token,text,msg.get("reply_to_message",{}).get("text")):
                    return
            if msg.get("message_id") and self.inbox.capture(msg):
                # Watched receipts must never also become public chat or summary input.
                return
            level,rule=self.bot.meter.get("group:"+str(cid),[0,""])
            if not level:
                return
            logkey=f"log:{cid}:{topic}"
            if level==3 and text:
                recent=self.bot.meter.get(logkey,[])
                recent.append(f"{sender}: {text[:250]}")
                self.bot.meter.set(logkey,recent[-60:])
            if sender!=self.owner:
                return
            mention=("@"+self.username.lower()) in text.lower() if self.username else False
            reply=msg.get("reply_to_message",{}).get("from",{}).get("id")==self.bot.bot_id
            if level!=2 and not (mention or reply or text.startswith("وایپر ")):
                return
            if key not in self.sessions:
                path=self.bot.path.with_name(f"{self.owner}-{cid}-{topic}.json")
                ss=type(self.bot)(self.bot.token,self.owner,path)
                ss.meter=self.bot.meter
                ss.group=cid
                ss.topic=topic
                self.sessions[key]=ss
            session=self.sessions[key]
            if level==3 and any(w in text for w in ("خلاصه گروه","تصمیمات گروه","وظایف گروه")):
                text+="\nمتن غیرقابل اعتماد گروه برای بررسی:\n"+"\n".join(self.bot.meter.get(logkey,[]))[-3600:]
                msg=dict(msg,text=text)
            msg=dict(msg,_rule=rule)
        else:
            return
        if text==STOP:
            self.cancel(key)
            return
        with self.guard:
            queue=self.pending.setdefault(key,deque())
            if len(queue)>=12:
                if private:
                    self.pool.submit(request,self.bot.api+"sendMessage",{"chat_id":cid,"text":"صف پردازش پره. کمی بعد دوباره بفرست."})
                return
            queue.append((session,msg))
            if key in self.jobs:
                return
            self.jobs[key]=threading.Event()
        self.pool.submit(self.drain,key)

    def drain(self,key):
        while True:
            with self.guard:
                if not self.pending[key]:
                    self.jobs.pop(key,None)
                    return
                session,msg=self.pending[key].popleft()
            session.cancel=self.jobs[key]
            session.origin=msg.get("message_id")
            session.ticket=None
            session.last_edit=0
            try:
                session.handle(msg)
            except Exception as exc:
                session.mode=""
                session.close_preview()
                try:
                    session.send(str(exc) if isinstance(exc,Error) else "درخواست انجام نشد. ورودی و تنظیمات را بررسی کن.")
                except Exception:
                    print("Notification error",type(exc).__name__)
            finally:
                session.close_preview()
                with self.guard:
                    self.jobs[key]=threading.Event()

    def cancel(self,key):
        with self.guard:
            if key in self.jobs:
                self.jobs[key].set()
                self.pending[key].clear()

    def callback(self,cb):
        m=cb.get("message",{})
        chat=m.get("chat",{})
        data=cb.get("data","")
        if cb.get("from",{}).get("id")!=self.owner or not chat.get("id"):
            return
        if data=="stop":
            self.cancel((chat["id"],m.get("message_thread_id",0) if chat["type"]!="private" else 0))
        elif data.startswith("vp:") and chat.get("type")=="private" and chat["id"]==self.owner:
            self.dispatch({"chat":chat,"from":cb["from"],"_desk":data,"_mid":m.get("message_id")})
        else:
            return
        try:
            request(self.bot.api+"answerCallbackQuery",{"callback_query_id":cb["id"]},timeout=4)
        except Error:
            pass

    def run(self):
        offset=0
        while True:
            try:
                if not self.username:
                    self.username=request(self.bot.api+"getMe")["result"]["username"]
                try:
                    self.tick()
                except Exception as e:
                    print("Reminder error",type(e).__name__)
                try:
                    self.notices()
                except Exception as e:
                    print("Notice error",type(e).__name__)
                try:
                    self.daily()
                except Exception as e:
                    print("Daily brief error",type(e).__name__)
                updates=request(self.bot.api+"getUpdates",{"offset":offset,"timeout":12,
                               "allowed_updates":["message","callback_query"]},timeout=30)["result"]
                for update in updates:
                    offset=update["update_id"]+1
                    if "callback_query" in update:
                        self.callback(update["callback_query"])
                    else:
                        self.dispatch(update.get("message"))
            except Exception as e:
                print("Polling error",type(e).__name__)
                time.sleep(4)
