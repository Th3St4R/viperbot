"""Owner-only polling, active job controls, topic isolation and reminders."""
import concurrent.futures
import json
import threading
import time
from collections import deque

from providers import Error, request
from suite.usage import now
from suite.panel import STOP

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
            if cid!=self.owner or sender!=self.owner:
                return
            session=self.bot
        elif chat.get("type") in ("group","supergroup"):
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
                updates=request(self.bot.api+"getUpdates",{"offset":offset,"timeout":12,
                               "allowed_updates":["message","callback_query"]},timeout=30)["result"]
                for update in updates:
                    offset=update["update_id"]+1
                    if "callback_query" in update:
                        cb=update["callback_query"]
                        m=cb.get("message",{})
                        if cb["from"]["id"]==self.owner and cb.get("data")=="stop":
                            key=(m["chat"]["id"],m.get("message_thread_id",0) if m["chat"]["type"]!="private" else 0)
                            self.cancel(key)
                            request(self.bot.api+"answerCallbackQuery",{"callback_query_id":cb["id"]})
                    else:
                        self.dispatch(update.get("message"))
            except Exception as e:
                print("Polling error",type(e).__name__)
                time.sleep(4)
