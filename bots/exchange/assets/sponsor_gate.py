"""Opt-in sponsor membership for private chat only; group and inline are exempt."""
import asyncio, json, re, time
from collections import OrderedDict
from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup

MAX_CHANNELS=10
def valid_url(url):
    return isinstance(url,str) and bool(re.fullmatch(r'https://t\.me/(?:[A-Za-z][A-Za-z0-9_]{3,31}|\+[A-Za-z0-9_-]{8,100}|joinchat/[A-Za-z0-9_-]{8,100})/?',url))
def member_ok(member):
    return member.status in ('creator','administrator','member') or (member.status=='restricted' and getattr(member,'is_member',False))
def private_event(event):
    m=event.message if isinstance(event,CallbackQuery) else event
    return isinstance(m,Message) and m.chat.type=='private' and bool(event.from_user) and m.chat.id==event.from_user.id

async def channel_info(bot,value):
    parts=value.split()
    if not 1<=len(parts)<=2:raise ValueError('channel input')
    identifier=parts[0]
    if identifier.startswith('https://t.me/'):
        if not re.fullmatch(r'https://t\.me/[A-Za-z][A-Za-z0-9_]{3,31}/?',identifier):raise ValueError('private channel needs ID')
        identifier='@'+identifier.rstrip('/').split('/')[-1]
    if re.fullmatch(r'-100[0-9]{5,18}',identifier):chat=int(identifier)
    elif re.fullmatch(r'@[A-Za-z][A-Za-z0-9_]{3,31}',identifier):chat=identifier
    else:raise ValueError('channel ID')
    info=await asyncio.wait_for(bot.get_chat(chat),5)
    member=await asyncio.wait_for(bot.get_chat_member(info.id,(await bot.me()).id),5)
    if info.type!='channel' or member.status not in ('creator','administrator'):raise ValueError('bot must be admin')
    if info.username:url='https://t.me/'+info.username
    else:
        url=parts[1] if len(parts)==2 else getattr(info,'invite_link',None)
        if not valid_url(url) or not ('/+' in url or '/joinchat/' in url):raise ValueError('private invite required')
    return dict(id=info.id,title=(info.title or str(info.id))[:80],url=url)

class SponsorGate(BaseMiddleware):
    def __init__(self,setting,save,admin,notice,blocked):
        self.setting=setting;self.save=save;self.admin=admin;self.notice=notice;self.blocked=blocked
        self.cache=OrderedDict();self.notices=OrderedDict();self.generation=0;self.sem=asyncio.Semaphore(12)
    def active(self):return self.setting('required_join','0')=='1'
    def channels(self):
        rows=json.loads(self.setting('required_channels','[]'))
        if not isinstance(rows,list) or len(rows)>MAX_CHANNELS:raise ValueError('invalid channel list')
        for row in rows:
            if not isinstance(row,dict) or type(row.get('id')) is not int or not isinstance(row.get('title'),str) or not valid_url(row.get('url')):raise ValueError('invalid channel')
        return rows
    def clear(self):
        self.generation+=1;self.cache.clear();self.notices.clear()
    def set_channels(self,rows):
        self.save('required_channels',json.dumps(rows,ensure_ascii=False))
        if not rows:self.save('required_join','0')
        self.clear()
    def set_enabled(self,enabled):
        if enabled and not self.channels():raise ValueError('no channels')
        self.save('required_join','1' if enabled else '0');self.clear()
    def invalidate(self,uid,chat):
        self.generation+=1
        for key in list(self.cache):
            if key[0]==uid and chat in key[1]:self.cache.pop(key,None)
    async def check(self,bot,uid,force=False):
        if uid==self.admin or not self.active():return True,[],False
        try:rows=self.channels()
        except (ValueError,TypeError,KeyError):return False,[],True
        if not rows:return False,[],True
        key=(uid,tuple(row['id'] for row in rows));now=time.monotonic();old=self.cache.get(key)
        if not force and old and now-old[0]<(30 if old[1][0] else 5):
            self.cache.move_to_end(key);return old[1]
        generation=self.generation
        async def one(row):
            try:
                async def request():
                    async with self.sem:return await bot.get_chat_member(row['id'],uid)
                member=await asyncio.wait_for(request(),4)
                return member_ok(member),False
            except Exception:return False,True
        states=await asyncio.gather(*(one(row) for row in rows))
        result=(all(ok for ok,_ in states),[row for row,(ok,_) in zip(rows,states) if not ok],any(err for _,err in states))
        if not self.active():return True,[],False
        if generation!=self.generation:return False,self.channels(),True
        self.cache[key]=(time.monotonic(),result);self.cache.move_to_end(key)
        while len(self.cache)>10000:self.cache.popitem(last=False)
        return result
    async def notify(self,m,uid,missing,error,force=False):
        now=time.monotonic()
        if not force and now-self.notices.get(uid,-100)<3:return
        self.notices[uid]=now;self.notices.move_to_end(uid)
        while len(self.notices)>10000:self.notices.popitem(last=False)
        controls=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='📢 '+row['title'][:48],url=row['url'])] for row in missing]+[[InlineKeyboardButton(text='✅ بررسی عضویت',callback_data='join:check')]])
        await self.notice(m,'join_unavailable' if error else 'join_required',controls=controls)
    async def __call__(self,handler,event,data):
        # No checks, prompts, API calls or caching for group/inline updates.
        if not private_event(event):return await handler(event,data)
        user=event.from_user;uid=user.id
        if user.is_bot or uid==self.admin or not self.active():return await handler(event,data)
        if isinstance(event,CallbackQuery) and event.data=='join:check':return await handler(event,data)
        if self.blocked(uid):
            if isinstance(event,CallbackQuery):await event.answer('دسترسی محدود است.',show_alert=True)
            return
        ok,missing,error=await self.check(data['bot'],uid)
        if ok:return await handler(event,data)
        if isinstance(event,CallbackQuery):
            await event.answer('ابتدا عضو کانال‌های اسپانسر شو.',show_alert=True)
            m=event.message
        else:m=event
        await self.notify(m,uid,missing,error)
