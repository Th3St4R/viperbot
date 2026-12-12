import os
import re
import time
from providers import Error,request
from suite.usage import call,now
from suite.panel import STOP
from suite.files import fetch,jpeg
from suite.media import convert


class Session:
    group=None
    topic=0
    origin=None
    ticket=None
    cancel=None
    last_edit=0

    @property
    def target(self):
        return self.group or self.admin

    def routing(self):
        extra={}
        if self.topic:
            extra["message_thread_id"]=self.topic
        if self.origin:
            extra["reply_parameters"]={"message_id":self.origin,"allow_sending_without_reply":True}
        return extra

    def check(self):
        if self.cancel and self.cancel.is_set():
            raise Error("متوقف شد. درخواست ارسال‌شده ممکنه مصرف داشته باشه.")

    def notify(self,text):
        request(self.api+"sendMessage",{"chat_id":self.target,"text":text,**self.routing()},timeout=12)

    def preview(self,text="در حال بررسی…"):
        self.check()
        if not self.cancel or time.monotonic()-self.last_edit<1.6:
            return
        self.last_edit=time.monotonic()
        payload={"chat_id":self.target,"text":text[-3000:],
                 "reply_markup":{"inline_keyboard":[[{"text":STOP,"callback_data":"stop"}]]}}
        try:
            if self.ticket:
                request(self.api+"editMessageText",dict(payload,message_id=self.ticket),timeout=4)
            else:
                r=request(self.api+"sendMessage",dict(payload,**self.routing()),timeout=5)
                self.ticket=r["result"]["message_id"]
        except Exception:
            pass

    def close_preview(self):
        if self.ticket:
            try:
                request(self.api+"deleteMessage",{"chat_id":self.target,"message_id":self.ticket},timeout=4)
            except Exception:
                pass
            self.ticket=None

    def media_budget(self):
        key="media:"+now().date().isoformat()
        count=self.meter.get(key,0)
        if count>=self.meter.get("media_max",8):
            raise Error("سقف روزانه رسانه پر شده.")
        self.meter.set(key,count+1)
        self.preview("در حال پردازش رسانه…")

    def inference(self,generate,p,profiles,question,images,detail=False,test=False):
        s=self.state
        model=s["model"]
        if s.get("auto"):
            if images:
                model=s.get("vision",model)
            elif re.search("برنامه|کدنویسی|سورس|python|code|function",question,re.I):
                model=s.get("code",model)
        large=bool(re.search(r"فایل|گزارش|برنامه‌نویسی|سورس|\bکد\b|اکسل|\bورد\b|پاورپوینت|zip|pdf|csv|docx|xlsx|pptx|code|file",question,re.I))
        cap=32 if test else (1800 if large else 800 if detail else 240)
        state={"active":p,"model":model,"retried":False,"step":0}
        def invoke(_,unused,messages,instruction=""):
            self.check()
            state["step"]+=1
            if not test:
                self.preview("در حال بررسی…" if state["step"]==1 else f"مرحله {state['step']} • بررسی نتیجه")
            while True:
                active=state["active"]
                try:
                    reply=call(self.meter,generate,active,state["model"],messages,instruction,cap,
                               images if state["step"]==1 else (),
                               self.preview if s.get("stream") and not test else None)
                    self.check()
                    key="cap:"+active["uid"]+":"+state["model"]
                    caps=set(self.meter.get(key,[]))
                    caps.add("متن")
                    if images and state["step"]==1:
                        caps.add("بینایی")
                    if s.get("stream") and active["kind"]=="chat" and not test:
                        caps.add("پخش زنده")
                    self.meter.set(key,sorted(caps))
                    return reply
                except Error as e:
                    if state["retried"] or not getattr(e,"retry",False) or test:
                        raise
                    state["retried"]=True
                    name,uid=s.get("fallback",[None,None])
                    if name in profiles and profiles[name]["uid"]==uid:
                        state.update(active=profiles[name],model=profiles[name]["model"])
                        self.notify("سرویس جایگزین • "+name)
                    else:
                        time.sleep(1)
                    self.check()
        return invoke
