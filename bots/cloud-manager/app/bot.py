import asyncio, collections, html, json, os, time, secrets, logging
import httpx
from .core import *

log=logging.getLogger('viper')
def esc(x): return html.escape(str(x))
def ltr(x): return '\u2066'+esc(x)+'\u2069'
HOME_TITLE='مرکز مدیریت زیرساخت'
def head(title,body=''):
    header='<b>VIPER CLOUD</b>\n'+esc(title) if title==HOME_TITLE else '<b>'+esc(title)+'</b>'
    return header+('\n\n'+body.strip() if body.strip() else '')

STATE={'draft':'در انتظار تأیید','running':'در حال اجرا','completed':'موفق','partial':'نیازمند بررسی','cancelled':'متوقف','interrupted':'قطع‌شده','pending':'در انتظار','ok':'موفق','unchanged':'بدون تغییر','conflict':'تداخل','uncertain':'نامشخص'}
def status(s): return STATE.get(s,s)
def rec_line(r): return f"<b>{ltr(r['name'])}</b> · {esc(r['type'])}\n<code>{esc(str(r.get('content',r.get('data','')))[:140])}</code> {'🟠' if r.get('proxied') else '⚪' if r.get('proxiable') else ''}"

class Telegram:
    def __init__(self,token): self.http=httpx.AsyncClient(base_url=f'https://api.telegram.org/bot{token}/',timeout=40)
    async def call(self,method,**payload):
        try:
            r=await self.http.post(method,json=payload); j=r.json()
            if not j.get('ok'): raise RuntimeError(f'Telegram {j.get("error_code")}')
            return j['result']
        except (httpx.RequestError,ValueError): raise RuntimeError('Telegram network error') from None
    async def file(self,chat,name,data):
        r=await self.http.post('sendDocument',data={'chat_id':str(chat)},files={'document':(name,data,'application/json')})
        if not r.json().get('ok'): raise RuntimeError('Telegram document error')

class Session:
    def __init__(self): self.actions={}; self.message=None; self.input=None; self.data={}; self.expiry=0

class Bot:
    def __init__(self,tg,cf,store,admins,read_only=(),monitor=0,backup_interval=0):
        self.backup_interval=backup_interval; self.tg=tg; self.cf=cf; self.store=store; self.engine=Engine(cf,store); self.admins=set(admins); self.read_only=set(read_only); self.sessions={}; self.locks=collections.defaultdict(asyncio.Lock); self.tasks=set(); self.monitor=monitor; self.cache=None; self.cache_time=0
    def session(self,u): return self.sessions.setdefault(u,Session())
    async def screen(self,u,title,body,rows=(),back=None,custom=None):
        s=self.session(u); s.data.pop('watch',None); s.data.pop('rich_input',None); s.actions={}; s.input=None; s.expiry=time.time()+900; keyboard=[]
        rows=list(rows)
        nav=[]
        if back: nav.append(('‹ بازگشت',back))
        if title!=HOME_TITLE: nav.append(('⌂ منوی اصلی',lambda:self.home(u)))
        if nav: rows.append(nav)
        for row in rows:
            buttons=[]
            for label,fn in row:
                key=secrets.token_urlsafe(12); s.actions[key]=fn; buttons.append({'text':str(label)[:60],'callback_data':key})
            keyboard.append(buttons)
        payload={'chat_id':u,'text':head(title,body),'parse_mode':'HTML','link_preview_options':{'is_disabled':True},'reply_markup':{'inline_keyboard':keyboard}}
        if custom:
            payload.pop('parse_mode',None)
            payload.update(text=custom['text'],entities=custom['entities'])
        if s.message:
            try: await self.tg.call('editMessageText',message_id=s.message,**payload); return
            except RuntimeError: pass
        try:
            s.message=(await self.tg.call('sendMessage',**payload))['message_id']
        except RuntimeError:
            if not custom or not any(e.get('type')=='custom_emoji' for e in custom['entities']): raise
            payload['entities']=[e for e in custom['entities'] if e.get('type')!='custom_emoji']
            s.message=(await self.tg.call('sendMessage',**payload))['message_id']
    async def ask(self,u,title,body,handler,back):
        await self.screen(u,title,body,back=back); self.session(u).input=handler
    async def inventory(self,force=False):
        if not force and self.cache and time.time()-self.cache_time<60: return self.cache
        zones=await self.cf.zones(); records=await self.cf.inventory(zones); self.cache=(zones,records); self.cache_time=time.time(); return self.cache
    async def home(self,u):
        body='مدیریت متمرکز دامنه‌ها، رکوردهای DNS و آدرس سرورها.\n\n'
        if self.cache and time.time()-self.cache_time<60:
            zones,records=self.cache
            body+=f'<b>{len(zones)}</b> دامنه  ·  <b>{len(records)}</b> رکورد DNS\n\n'
        body+='بخش موردنظر را انتخاب کنید.'
        await self.screen(u,HOME_TITLE,body,[
            [('🌐 دامنه‌ها و DNS',lambda:self.dns_menu(u))],
            [('⚡ مدیریت IP سرورها',lambda:self.quick(u))],
            [('🛠 عملیات گروهی',lambda:self.bulk(u))],
            [('📁 گزارش‌ها و پشتیبان',lambda:self.storage_menu(u)),('⚙️ تنظیمات',lambda:self.settings(u))]
        ],custom=self.store.kv_get('ui_welcome'))
    async def dns_menu(self,u):
        await self.screen(u,'دامنه‌ها و DNS','مشاهده دامنه‌ها و مدیریت رکوردهای هر دامنه.',[
            [('🌐 فهرست دامنه‌ها',lambda:self.zones(u))],
            [('➕ ساخت رکورد جدید',lambda:self.zones(u,mode='create'))],
            [('🔍 جست‌وجوی سراسری',lambda:self.search(u))]
        ])
    async def storage_menu(self,u):
        await self.screen(u,'گزارش‌ها و پشتیبان','آمار زیرساخت، سوابق عملیات و نسخه‌های پشتیبان DNS.',[
            [('📊 آمار زیرساخت',lambda:self.stats(u))],
            [('📜 تاریخچه عملیات',lambda:self.history(u))],
            [('💾 پشتیبان‌گیری و بازیابی',lambda:self.backups(u))]
        ])
    async def refresh(self,u): await self.stats(u)
    async def stats(self,u):
        z,r=await self.inventory(True); counts=collections.Counter(x['type'] for x in r)
        body=(f'<b>دامنه‌ها</b>\nکل: {len(z)}  ·  فعال: {sum(x.get("status")=="active" for x in z)}\n\n'
              f'<b>رکوردهای DNS</b>\nکل: {len(r)}  ·  پروکسی فعال: {sum(bool(x.get("proxied")) for x in r)}\n\n'
              + '\n'.join(f'{esc(k)}: {v}' for k,v in sorted(counts.items()))
              + '\n\n<i>داده‌ها مستقیماً از Cloudflare دریافت شده‌اند.</i>')
        await self.screen(u,'آمار زیرساخت',body,[[('↻ به‌روزرسانی',lambda:self.stats(u))]],back=lambda:self.storage_menu(u))
    async def settings(self,u):
        try:
            v=await self.cf.verify(); conn='فعال و معتبر' if v.get('status')=='active' else esc(v.get('status','نامشخص'))
        except CFError: conn='تأیید نشد'
        access='فقط خواندن' if u in self.read_only else 'مدیر'
        monitoring=f'هر {self.monitor} ثانیه' if self.monitor else 'غیرفعال'
        backup=f'هر {self.backup_interval} ثانیه' if self.backup_interval else 'غیرفعال'
        body=(f'<b>اتصال Cloudflare</b>\nوضعیت توکن: {conn}\nسطح دسترسی: {access}\n\n'
              f'<b>خدمات خودکار</b>\nپایش DNS: {monitoring}\nپشتیبان‌گیری: {backup}\n\n'
              '<i>تغییر توکن، مدیران و زمان‌بندی‌ها از منوی مدیریت روی سرور انجام می‌شود.</i>')
        rows=[[('↻ بررسی اتصال',lambda:self.settings(u))]]
        if u not in self.read_only: rows.append([('✏️ مدیریت متن‌ها',lambda:self.text_menu(u))])
        await self.screen(u,'تنظیمات',body,rows)
    async def text_menu(self,u):
        if u in self.read_only: raise ValueError('دسترسی فقط خواندن است.')
        await self.screen(u,'مدیریت متن‌ها','متن منوی اصلی را همراه با قالب‌بندی تلگرام و ایموجی دلخواه تغییر دهید.',[
            [('ویرایش متن خوش‌آمدگویی',lambda:self.edit_welcome(u))],
            [('نمایش متن فعلی',lambda:self.home(u))],
            [('بازگردانی متن پیش‌فرض',lambda:self.reset_welcome(u))]
        ],back=lambda:self.settings(u))
    async def edit_welcome(self,u):
        if u in self.read_only: raise ValueError('دسترسی فقط خواندن است.')
        await self.screen(u,'ویرایش متن','متن جدید را به صورت یک پیام ارسال کنید.\n\nقالب‌بندی و ایموجی پرمیوم را مستقیماً در تلگرام انتخاب کنید.',back=lambda:self.text_menu(u))
        self.session(u).data['rich_input']=True
    async def preview_welcome(self,u,m):
        if u in self.read_only: raise ValueError('دسترسی فقط خواندن است.')
        text=m.get('text','')
        if not text.strip() or len(text.encode('utf-16-le'))//2>3500:
            await self.tg.call('sendMessage',chat_id=u,text='یک پیام متنی حداکثر ۳۵۰۰ کاراکتری بفرستید.'); return
        draft={'text':text,'entities':m.get('entities',[])}
        try:
            await self.tg.call('sendMessage',chat_id=u,**draft,link_preview_options={'is_disabled':True})
        except RuntimeError:
            await self.tg.call('sendMessage',chat_id=u,text='تلگرام پیش‌نمایش را نپذیرفت. مجوز ایموجی یا قالب‌بندی را بررسی کنید.'); return
        async def confirm():
            if u not in self.admins or u in self.read_only: raise ValueError('دسترسی غیرمجاز')
            self.store.kv_set('ui_welcome',draft)
            await self.home(u)
        await self.screen(u,'ذخیره متن','پیش‌نمایش در پیام جدید نمایش داده شد. متن جدید ذخیره شود؟',[
            [('✅ ذخیره',confirm),('لغو',lambda:self.text_menu(u))]
        ],back=lambda:self.edit_welcome(u))
    async def reset_welcome(self,u):
        if u in self.read_only: raise ValueError('دسترسی فقط خواندن است.')
        async def confirm():
            if u not in self.admins or u in self.read_only: raise ValueError('دسترسی غیرمجاز')
            self.store.kv_set('ui_welcome',None)
            await self.home(u)
        await self.screen(u,'بازگردانی متن','متن سفارشی با متن پیش‌فرض جایگزین شود؟',[
            [('تأیید بازگردانی',confirm),('لغو',lambda:self.text_menu(u))]
        ],back=lambda:self.text_menu(u))

    def page(self,items,p,fn,nav,size=6):
        n=max(1,(len(items)+size-1)//size); p=max(0,min(p,n-1)); rows=[[fn(x)] for x in items[p*size:(p+1)*size]]
        buttons=[]
        if p: buttons.append(('◀️',lambda:nav(p-1)))
        if p+1<n: buttons.append(('▶️',lambda:nav(p+1)))
        if buttons: rows.append(buttons)
        return rows, f'<b>{len(items)} مورد</b>  ·  صفحه {p+1} از {n}' if items else 'موردی پیدا نشد.'
    async def zones(self,u,p=0,mode='view',zones=None):
        if zones is None: zones=sorted(await self.cf.zones(),key=lambda z:z['name'])
        def pick(z): return self.create(u,z) if mode=='create' else self.domain(u,z)
        rows,info=self.page(zones,p,lambda z:(('🟢 ' if z.get('status')=='active' else '🟡 ')+z['name'],lambda:pick(z)),lambda q:self.zones(u,q,mode,zones))
        async def find(t): await self.zones(u,0,mode,[z for z in await self.cf.zones() if t.lower() in z['name'].lower()])
        rows.append([('🔍 جست‌وجوی دامنه',lambda:self.ask(u,'جست‌وجوی دامنه','نام دامنه را وارد کنید.',find,lambda:self.zones(u,mode=mode)))])
        await self.screen(u,'انتخاب دامنه برای ساخت رکورد' if mode=='create' else 'فهرست دامنه‌ها',info,rows,back=lambda:self.dns_menu(u))
    async def domain(self,u,z):
        records=await self.cf.records(z['id']); rr=[dict(r,zone_id=z['id'],zone_name=z['name']) for r in records]
        zone_status={'active':'فعال','pending':'در انتظار فعال‌سازی','moved':'منتقل‌شده','deactivated':'غیرفعال'}.get(z.get('status'),'نامشخص')
        body=(f'<b>{ltr(z["name"])}</b>\nوضعیت: {zone_status}\n\n'
              f'رکوردهای DNS: <b>{len(rr)}</b>\nپروکسی فعال: <b>{sum(bool(x.get("proxied")) for x in rr)}</b>')
        await self.screen(u,'مدیریت دامنه',body,[
            [('📋 رکوردهای DNS',lambda:self.record_list(u,rr,back=lambda:self.domain(u,z))),('➕ ساخت رکورد',lambda:self.create(u,z))],
            [('⚡ تغییر IP این دامنه',lambda:self.select(u,[r for r in rr if r['type'] in ('A','AAAA')],'ip',back=lambda:self.domain(u,z)))],
            [('💾 پشتیبان دامنه',lambda:self.save_backup(u,[z])),('↻ به‌روزرسانی',lambda:self.domain(u,z))]
        ],back=lambda:self.zones(u))
    async def record_list(self,u,rr,p=0,back=None):
        rows,info=self.page(rr,p,lambda r:(f'{r["type"]} · {r["name"]}',lambda:self.record(u,r,lambda:self.record_list(u,rr,p,back))),lambda q:self.record_list(u,rr,q,back))
        async def filt(t): await self.record_list(u,[r for r in rr if t.lower() in (r['name']+' '+str(r.get('content',''))+' '+r['type']).lower()],back=lambda:self.record_list(u,rr,p,back))
        rows.append([('🔍 فیلتر رکوردها',lambda:self.ask(u,'فیلتر','نام، IP یا نوع رکورد را وارد کنید.',filt,lambda:self.record_list(u,rr,p,back)))])
        await self.screen(u,'رکوردهای DNS',info,rows,back=back)
    async def search(self,u):
        async def run(t):
            _,rr=await self.inventory(True); await self.record_list(u,[r for r in rr if t.lower() in (r['name']+' '+str(r.get('content',''))+' '+r['type']).lower()],back=lambda:self.search(u))
        await self.ask(u,'جست‌وجوی سراسری','نام، IP، مقصد یا نوع رکورد را وارد کنید.',run,lambda:self.dns_menu(u))
    async def record(self,u,r,back):
        cur=dict(await self.cf.get(r['zone_id'],r['id']),zone_id=r['zone_id'],zone_name=r['zone_name']); rows=[]
        if cur['type'] in TYPES: rows.append([('✏️ ویرایش رکورد',lambda:self.edit(u,cur,back))])
        if cur.get('proxiable'): rows.append([('🔄 تغییر پروکسی',lambda:self.preview(u,'تغییر پروکسی',[operation_item(cur,{'proxied':not cur.get('proxied')})],lambda:self.record(u,cur,back)))])
        rows.append([('🗑 حذف رکورد',lambda:self.preview(u,'حذف رکورد',[operation_item(cur,action='delete')],lambda:self.record(u,cur,back)))])
        await self.screen(u,'جزئیات رکورد',rec_line(cur)+f'\nTTL: {esc(cur.get("ttl"))}\nدامنه: {ltr(cur["zone_name"])}\nتوضیح: {esc(str(cur.get("comment") or "—")[:300])}',rows,back=back)
    async def edit(self,u,r,back,patch=None):
        patch=patch or {}; labels={'name':'نام رکورد','content':'مقدار یا مقصد','comment':'توضیحات','ttl':'TTL','priority':'اولویت'}; fields=['name','content','comment']+([] if r.get('proxied') else ['ttl'])+(['priority'] if r['type']=='MX' else [])
        rows=[]
        for field in fields:
            async def askfield(f=field):
                async def setfield(t):
                    if f=='name': v=hostname(t,r['zone_name'])
                    elif f=='content': v=content(t,r['type'])
                    elif f=='ttl':
                        v=int(t); assert v==1 or 60<=v<=86400,'TTL نامعتبر'
                    elif f=='priority':
                        v=int(t); assert 0<=v<=65535,'اولویت نامعتبر'
                    else: v=t[:100]
                    await self.edit(u,r,back,{**patch,f:v})
                await self.ask(u,'ویرایش '+labels[f],'مقدار جدید را وارد کنید.',setfield,lambda:self.edit(u,r,back,patch))
            rows.append([(labels[field],askfield)])
        if patch: rows.append([('✅ پیش‌نمایش',lambda:self.preview(u,'ویرایش رکورد',[operation_item(r,patch)],lambda:self.edit(u,r,back,patch)))])
        await self.screen(u,'ویرایش رکورد',rec_line(r)+'\n\n<b>تغییرات پیشنهادی</b>\n'+('\n'.join(esc(labels.get(k,k))+': '+esc(str(v)[:120]) for k,v in patch.items()) if patch else 'هنوز تغییری انتخاب نشده است.'),rows,back=lambda:self.record(u,r,back))
    async def create(self,u,z,typ=None):
        if typ is None:
            await self.screen(u,'ساخت رکورد',ltr(z['name'])+'\nنوع رکورد را انتخاب کنید.',[[(t,lambda t=t:self.create(u,z,t)) for t in TYPES[i:i+3]] for i in range(0,len(TYPES),3)],back=lambda:self.zones(u,mode='create')); return
        async def name(t):
            n=hostname(t,z['name'])
            async def val(t):
                p={'name':n,'type':typ,'content':content(t,typ),'ttl':1}
                async def finish(p):
                    if typ in PROXY: await self.screen(u,'وضعیت پروکسی',ltr(n),[[('🟠 فعال',lambda:self.preview(u,'ساخت رکورد',[create_item(z,{**p,'proxied':True})],lambda:self.create(u,z,typ))),('⚪ DNS Only',lambda:self.preview(u,'ساخت رکورد',[create_item(z,{**p,'proxied':False})],lambda:self.create(u,z,typ)))]],back=lambda:self.create(u,z,typ))
                    else: await self.preview(u,'ساخت رکورد',[create_item(z,p)],lambda:self.create(u,z,typ))
                if typ=='MX':
                    async def pri(t):
                        v=int(t)
                        if not 0<=v<=65535: raise ValueError('اولویت نامعتبر')
                        await finish({**p,'priority':v})
                    await self.ask(u,'اولویت MX','عدد ۰ تا ۶۵۵۳۵',pri,lambda:self.create(u,z,typ))
                else: await finish(p)
            await self.ask(u,'مقدار رکورد',ltr(n)+'\nIP، مقصد یا محتوای رکورد را وارد کنید.',val,lambda:self.create(u,z,typ))
        await self.ask(u,'نام ساب‌دامین',ltr(z['name'])+'\nنام نسبی یا @ را وارد کنید.',name,lambda:self.create(u,z))
    async def quick(self,u):
        async def old(t):
            addr=ip(t); _,rr=await self.inventory(True); await self.select(u,[r for r in rr if r['type'] in ('A','AAAA') and same_ip(r.get('content',''),addr)],'ip',back=lambda:self.quick(u))
        async def manual():
            _,rr=await self.inventory(True); await self.select(u,[r for r in rr if r['type'] in ('A','AAAA')],'ip',back=lambda:self.quick(u))
        await self.screen(u,'مدیریت IP سرورها','IP رکوردهای A و AAAA را پیدا کنید و به‌صورت گروهی تغییر دهید.\n\n<i>پروکسی، TTL و سایر تنظیمات رکورد حفظ می‌شوند.</i>',[
            [('⚡ جایگزینی IP قدیمی',lambda:self.ask(u,'IP قدیمی','آدرس IP فعلی را وارد کنید.',old,lambda:self.quick(u)))],
            [('☑️ انتخاب دستی رکوردها',manual)],
            [('📋 فهرست IPهای سرورها',lambda:self.ips(u))]
        ])
    async def ips(self,u,p=0,rr=None):
        if rr is None: _,rr=await self.inventory(True)
        groups=collections.defaultdict(list)
        for r in rr:
            if r['type'] in ('A','AAAA'):
                try: groups[ip(r['content'])].append(r)
                except ValueError: pass
        entries=sorted(groups.items(),key=lambda x:(-len(x[1]),x[0]))
        rows,info=self.page(entries,p,lambda x:(f'{x[0]} · {len(x[1])} رکورد',lambda:self.select(u,x[1],'ip',back=lambda:self.ips(u,p,rr))),lambda q:self.ips(u,q,rr))
        await self.screen(u,'آدرس‌های IP سرورها',info+'\n\nآدرس‌های تنظیم‌شده در Cloudflare؛ نه IP عمومی پروکسی.',rows,back=lambda:self.quick(u))
    async def bulk(self,u):
        await self.screen(u,'عملیات گروهی DNS','تغییر چند رکورد در یک عملیات، با پیش‌نمایش و تأیید نهایی.',[
            [('🛡 مدیریت پروکسی',lambda:self.proxy_menu(u))],
            [('⏱ تغییر TTL',lambda:self.bulk_select(u,'ttl'))],
            [('➕ ساخت گروهی',lambda:self.bulk_create_zones(u)),('📋 کپی رکوردها',lambda:self.clone_zones(u))],
            [('🗑 حذف گروهی رکوردها',lambda:self.bulk_select(u,'delete'))]
        ])
    async def bulk_select(self,u,mode):
        _,rr=await self.inventory(True)
        if mode.startswith('proxy'): rr=[r for r in rr if r.get('proxiable')]
        if mode=='ttl': rr=[r for r in rr if not r.get('proxied')]
        back=(lambda:self.proxy_menu(u)) if mode.startswith('proxy') else (lambda:self.bulk(u))
        await self.select(u,rr,mode,back=back)
    async def proxy_menu(self,u):
        await self.screen(u,'مدیریت گروهی پروکسی','وضعیت پروکسی رکوردهای سازگار را تغییر دهید.',[
            [('🟠 فعال‌سازی پروکسی',lambda:self.bulk_select(u,'proxy_on'))],
            [('⚪ غیرفعال‌سازی پروکسی',lambda:self.bulk_select(u,'proxy_off'))]
        ],back=lambda:self.bulk(u))
    async def clone_zones(self,u,source=None,p=0,zones=None):
        if zones is None: zones=await self.cf.zones()
        entries=[z for z in zones if not source or z['id']!=source['id']]
        async def pick(z):
            if not source: await self.clone_zones(u,z,0,zones); return
            rr=await self.cf.records(source['id']); target=await self.cf.records(z['id']); occupied={(r['name'],r['type']) for r in target}; plan=[]; seen=set()
            for r in rr:
                if r['type'] not in TYPES: continue
                n=r['name']; old=source['name']
                if n==old: n=z['name']
                elif n.endswith('.'+old): n=n[:-len(old)]+z['name']
                else: continue
                key=(n,r['type'])
                if key in occupied or key in seen: continue
                data={k:r[k] for k in ('type','content','ttl','proxied','priority','comment','tags') if k in r and r[k] is not None}; data['name']=n
                if r['type'] not in PROXY: data.pop('proxied',None)
                plan.append(dict(create_item(z,data),missing_only=True)); seen.add(key)
            await self.preview(u,'کپی رکوردهای غایب (مقصدهای DNS بدون تغییر)',plan,lambda:self.clone_zones(u,source,0,zones))
        rows,info=self.page(entries,p,lambda z:(z['name'],lambda:pick(z)),lambda q:self.clone_zones(u,source,q,zones))
        await self.screen(u,'انتخاب دامنه مقصد' if source else 'انتخاب دامنه مبدا',info+'\nرکوردهای هم‌نام مقصد بازنویسی نمی‌شوند.',rows,back=lambda:self.bulk(u))
    async def bulk_create_zones(self,u,p=0,zones=None):
        if zones is None: zones=await self.cf.zones()
        rows,info=self.page(zones,p,lambda z:(z['name'],lambda:self.bulk_create(u,z)),lambda q:self.bulk_create_zones(u,q,zones))
        await self.screen(u,'ساخت گروهی رکورد A / AAAA',info,rows,back=lambda:self.bulk(u))
    async def bulk_create(self,u,z):
        async def names(t):
            nn=list(dict.fromkeys(hostname(x,z['name']) for x in t.splitlines() if x.strip()))
            if not nn or len(nn)>100: raise ValueError('۱ تا ۱۰۰ نام وارد کنید.')
            async def addr(t):
                a=ip(t); typ='AAAA' if ':' in a else 'A'
                await self.screen(u,'پروکسی رکوردهای جدید',f'{len(nn)} رکورد · {ltr(a)}',[[('🟠 فعال',lambda:self.preview(u,'ساخت گروهی',[create_item(z,dict(name=n,type=typ,content=a,ttl=1,proxied=True)) for n in nn],lambda:self.bulk_create(u,z))),('⚪ DNS Only',lambda:self.preview(u,'ساخت گروهی',[create_item(z,dict(name=n,type=typ,content=a,ttl=1,proxied=False)) for n in nn],lambda:self.bulk_create(u,z)))]],back=lambda:self.bulk_create(u,z))
            await self.ask(u,'IP مقصد','IP جدید را وارد کنید.',addr,lambda:self.bulk_create(u,z))
        await self.ask(u,'ساخت گروهی',ltr(z['name'])+'\nهر نام را در یک خط وارد کنید (حداکثر ۱۰۰).',names,lambda:self.bulk(u))
    async def select(self,u,rr,mode,selected=None,p=0,back=None,query=''):
        if selected is None: selected=set()
        key=lambda r:(r['zone_id'],r['id']); filtered=[r for r in rr if query.lower() in (r['name']+' '+str(r.get('content',''))+' '+r['type']+' '+r['zone_name']).lower()]
        async def toggle(r):
            k=key(r); new=selected^{k}; await self.select(u,rr,mode,new,p,back,query)
        def nav(q): return self.select(u,rr,mode,selected,q,back,query)
        rows,info=self.page(filtered,p,lambda r:(('☑ ' if key(r) in selected else '⬜ ')+r['name']+' · '+str(r.get('content',''))[:35],lambda:toggle(r)),nav)
        async def search(t): await self.select(u,rr,mode,selected,0,back,t)
        async def nextstep():
            chosen=[r for r in rr if key(r) in selected]
            if not chosen: raise ValueError('حداقل یک رکورد انتخاب کنید.')
            if mode=='ip':
                types={r['type'] for r in chosen}
                if len(types)!=1: raise ValueError('A و AAAA را جداگانه انتخاب کنید.')
                async def newip(t):
                    new=ip(t,next(iter(types))); await self.preview(u,'تغییر گروهی IP',[operation_item(r,{'content':new}) for r in chosen],lambda:nav(p))
                await self.ask(u,'IP جدید',f'{len(chosen)} رکورد انتخاب شده. آدرس جدید را وارد کنید.',newip,lambda:nav(p)); return
            if mode=='ttl':
                async def ttl(t):
                    v=int(t)
                    if v!=1 and not 60<=v<=86400: raise ValueError('TTL باید ۱ یا ۶۰ تا ۸۶۴۰۰ باشد.')
                    await self.preview(u,'تغییر گروهی TTL',[operation_item(r,{'ttl':v}) for r in chosen],lambda:nav(p))
                await self.ask(u,'TTL جدید','۱ برای Auto یا تعداد ثانیه',ttl,lambda:nav(p)); return
            plan=[operation_item(r,{'proxied':mode=='proxy_on'} if mode!='delete' else {},'delete' if mode=='delete' else 'patch') for r in chosen]
            await self.preview(u,'عملیات گروهی',plan,lambda:nav(p))
        rows.extend([[('☑ همه نتایج',lambda:self.select(u,rr,mode,selected|{key(r) for r in filtered},p,back,query)),('⬜ پاک کردن انتخاب',lambda:self.select(u,rr,mode,set(),p,back,query))],[('🔍 فیلتر دامنه / نام / IP / نوع',lambda:self.ask(u,'فیلتر انتخاب','عبارت را وارد کنید.',search,lambda:nav(p))),('✖ حذف فیلتر',lambda:self.select(u,rr,mode,selected,0,back))],[('➡️ ادامه',nextstep)]])
        await self.screen(u,'انتخاب رکوردها',f'{info}\n\nانتخاب‌شده: <b>{len(selected)}</b>\nفیلتر: {esc(query or "همه")}',rows,back=back)
    async def preview(self,u,label,plan,back):
        if u in self.read_only: raise ValueError('دسترسی شما فقط خواندنی است.')
        if not plan: raise ValueError('هیچ رکورد قابل تغییر نیست.')
        jid=self.store.create_job(u,label,plan)
        domains=len({x['zone_id'] for x in plan}); body=f'عملیات: <b>{esc(label)}</b>\nرکوردها: <b>{len(plan)}</b>\nدامنه‌ها: {domains}\n💾 وضعیت قبلی ذخیره شد.\n\n'
        for item in plan[:4]: body+=self.item_text(item)+'\n\n'
        if len(plan)>4: body+=f'… و {len(plan)-4} رکورد دیگر\n'
        async def confirm():
            if any(x['action']=='delete' for x in plan) and len(plan)>1:
                await self.screen(u,'تایید نهایی حذف',f'⚠️ حذف {len(plan)} رکورد قابل بازگشت خودکار نیست.',[[('🗑 تایید قطعی حذف',lambda:self.execute(u,jid))]],back=lambda:self.history(u)); return
            await self.execute(u,jid)
        await self.screen(u,'پیش‌نمایش عملیات',body,[[('📋 مشاهده همه جزئیات',lambda:self.plan_details(u,jid,0,lambda:self.preview_existing(u,jid,confirm,back)))],[('✅ تایید و اجرا',confirm)],[('❌ لغو',back)]],back=back)
    def item_text(self,x):
        b=x['before']; p=x['patch']; name=b.get('name',p.get('name','?')); old=str(b.get('content',''))[:100]
        if x['action']=='delete': detail='حذف · '+old
        elif x['action']=='create': detail='ساخت · '+str(p.get('content',''))[:100]
        else: detail=' · '.join(f'{k}: {str(b.get(k,"—"))[:60]} → {str(v)[:80]}' for k,v in p.items())
        return f'<b>{ltr(str(name)[:160])}</b>\n{esc(detail[:300])}'
    async def preview_existing(self,u,jid,confirm,back):
        j=self.store.get(jid); await self.screen(u,'پیش‌نمایش عملیات',f'{esc(j["label"])} · {len(j["plan"])} رکورد',[[('📋 جزئیات',lambda:self.plan_details(u,jid,0,lambda:self.preview_existing(u,jid,confirm,back)))],[('✅ تایید و اجرا',confirm)]],back=back)
    async def plan_details(self,u,jid,p,back):
        j=self.store.get(jid); plan=j['plan']; n=max(1,(len(plan)+4)//5); p=max(0,min(p,n-1)); rows=[]
        if p: rows.append([('◀️',lambda:self.plan_details(u,jid,p-1,back))])
        if p+1<n: rows.append([('▶️',lambda:self.plan_details(u,jid,p+1,back))])
        await self.screen(u,'جزئیات عملیات',f'صفحه {p+1}/{n}\n\n'+'\n\n'.join(self.item_text(x) for x in plan[p*5:(p+1)*5]),rows,back=back)
    async def execute(self,u,jid):
        if u not in self.admins or u in self.read_only: raise ValueError('دسترسی غیرمجاز')
        if not self.store.claim(jid,u): raise ValueError('عملیات منقضی یا اجرا شده است، یا عملیات دیگری در جریان است.')
        try: await self.progress(u,jid)
        finally:
            task=asyncio.create_task(self.run_job(u,jid)); self.tasks.add(task); task.add_done_callback(self.tasks.discard)
    async def progress(self,u,jid):
        j=self.store.get(jid); rr=self.store.results(jid); c=collections.Counter(r['state'] for r in rr); done=len(rr)-c['pending']-c['running']; pct=int(100*done/max(1,len(rr))); blocks=pct//10
        body=f'⚡ {esc(j["label"])}\n\n'+('█'*blocks+'░'*(10-blocks))+f' {pct}%\n\nانجام‌شده: {done}/{len(rr)}\n✅ موفق: {c["ok"]}\n⚠️ نیازمند بررسی: {c["conflict"]+c["uncertain"]}\nبدون تغییر: {c["unchanged"]}\nوضعیت: {status(j["state"])}'
        async def stop():
            if self.store.get(jid)['state']=='running': self.engine.stop.add(jid)
            await self.progress(u,jid)
        rows=[[('🔄 وضعیت',lambda:self.progress(u,jid))],[('⏹ توقف',stop)]] if j['state']=='running' and j['owner']==u else [[('📋 گزارش کامل',lambda:self.job_detail(u,jid))]]
        await self.screen(u,'پیشرفت عملیات',body,rows)
        self.session(u).data['watch']=jid
    async def run_job(self,u,jid):
        last=0; msg=self.session(u).message
        async def update(i,n):
            nonlocal last
            if time.monotonic()-last<3 and i<n: return
            last=time.monotonic()
            async with self.locks[u]:
                # Update only while the user is still on the same message AND viewing job.
                if self.session(u).data.get('watch')==jid and self.session(u).message==msg:
                    try: await self.progress(u,jid)
                    except Exception: pass
        try: await self.engine.run(jid,update)
        finally:
            self.cache=None
            async with self.locks[u]:
                try:
                    if self.session(u).data.get('watch')==jid: await self.job_detail(u,jid)
                    else: await self.tg.call('sendMessage',chat_id=u,text=f'عملیات {jid} پایان یافت. گزارش را از منوی تاریخچه ببینید.')
                except Exception: pass
    async def history(self,u,p=0):
        jobs=self.store.jobs(); rows,info=self.page(jobs,p,lambda j:(f'{status(j["state"])} · {j["label"]} · {j["id"][:6]}',lambda:self.job_detail(u,j['id'])),lambda q:self.history(u,q))
        await self.screen(u,'تاریخچه عملیات',info,rows,back=lambda:self.storage_menu(u))
    async def job_detail(self,u,jid):
        j=self.store.get(jid); rr=self.store.results(jid); c=collections.Counter(r['state'] for r in rr)
        if j['state']=='running': await self.progress(u,jid); return
        body=f'<b>{esc(j["label"])}</b>\nشناسه: <code>{jid}</code>\nوضعیت: {status(j["state"])}\nکل: {len(rr)}\n✅ موفق: {c["ok"]}\nبدون تغییر: {c["unchanged"]}\n⚠️ تداخل: {c["conflict"]}\n❔ نامشخص: {c["uncertain"]}\nاجرا نشده: {c["pending"]}'
        async def export():
            await self.tg.file(u,f'job-{jid}.json',json.dumps({'job':j,'results':rr},ensure_ascii=False,indent=2).encode())
        async def rollback():
            plan,skipped=await self.engine.rollback_plan(jid)
            if not plan: raise ValueError(f'رکورد قابل بازگردانی نیست؛ {skipped} مورد دارای تداخل یا غیرقابل دسترس.')
            await self.preview(u,f'بازگردانی IP ({skipped} مورد رد شده)',plan,lambda:self.job_detail(u,jid))
        async def retry():
            plan=[]
            for row in rr:
                x=j['plan'][row['idx']]
                # Only unsent items, or records that still match original snapshot.
                if row['state']=='pending': plan.append(x)
                elif row['state'] in ('uncertain','conflict') and x['action']=='patch':
                    try: cur=await self.cf.get(x['zone_id'],x['record_id'])
                    except CFError: continue
                    if matches(cur,x['before']): plan.append(x)
            await self.preview(u,'تلاش مجدد موارد قابل اجرا',plan,lambda:self.job_detail(u,jid))
        rows=[[('📋 جزئیات',lambda:self.plan_details(u,jid,0,lambda:self.job_detail(u,jid)))],[('📄 دریافت گزارش JSON',export)]]
        if u not in self.read_only and j['state']!='draft': rows.extend([[('↩️ بازگردانی IP',rollback)],[('🔄 بررسی و تلاش مجدد',retry)]])
        await self.screen(u,'گزارش عملیات',body,rows,back=lambda:self.history(u))
    async def backups(self,u,p=0):
        entries=self.store.backups(); rows,info=self.page(entries,p,lambda b:(time.strftime('%Y-%m-%d %H:%M',time.gmtime(b['created']))+' · '+b['id'],lambda:self.backup_detail(u,b['id'])),lambda q:self.backups(u,q))
        rows.insert(0,[('💾 بکاپ همه دامنه‌ها',lambda:self.save_backup(u))]); await self.screen(u,'پشتیبان‌گیری و بازیابی',info,rows,back=lambda:self.storage_menu(u))
    async def save_backup(self,u,zones=None):
        if u in self.read_only: raise ValueError('دسترسی فقط خواندنی است.')
        if zones is None: zones=await self.cf.zones()
        rr=await self.cf.inventory(zones); bid=self.store.save_backup({'zones':[{'id':z['id'],'name':z['name']} for z in zones],'records':rr,'version':1})
        await self.backup_detail(u,bid)
    async def backup_detail(self,u,bid):
        data=self.store.backup(bid)
        async def export(): await self.tg.file(u,f'backup-{bid}.json',json.dumps(data,ensure_ascii=False,indent=2).encode())
        async def restore():
            zones=await self.cf.zones(); byname={z['name']:z for z in zones}; now=await self.cf.inventory(zones); existing={(r['zone_name'],r['name'],r['type']) for r in now}; plan=[]; seen=set()
            for r in data['records']:
                key=(r['zone_name'],r['name'],r['type'])
                if key in existing or key in seen or r['zone_name'] not in byname or r['type'] not in TYPES: continue
                # Conservative missing-name restore, one record per name/type; never overwrite.
                p={k:r[k] for k in ('name','type','content','ttl','proxied','priority','comment','tags') if k in r and r[k] is not None}
                if r['type'] not in PROXY: p.pop('proxied',None)
                plan.append(dict(create_item(byname[r['zone_name']],p),missing_only=True)); seen.add(key)
            await self.preview(u,'بازیابی رکوردهای کاملاً غایب',plan,lambda:self.backup_detail(u,bid))
        await self.screen(u,'جزئیات بکاپ',f'شناسه: {bid}\nدامنه‌ها: {len(data["zones"])}\nرکوردها: {len(data["records"])}\n⚠️ فایل شامل اطلاعات زیرساخت است.',[[('📥 دریافت JSON',export)],[('♻️ بازیابی موارد غایب',restore)]],back=lambda:self.backups(u))
    async def handle(self,update):
        cb=update.get('callback_query'); m=(cb or {}).get('message') if cb else update.get('message'); sender=(cb or {}).get('from') if cb else (m or {}).get('from'); u=(sender or {}).get('id')
        if u not in self.admins or not m or m.get('chat',{}).get('type')!='private' or m['chat']['id']!=u:
            if cb:
                try: await self.tg.call('answerCallbackQuery',callback_query_id=cb['id'],text='دسترسی غیرمجاز')
                except Exception: pass
            return
        if cb:
            try: await self.tg.call('answerCallbackQuery',callback_query_id=cb['id'])
            except Exception: pass
        async with self.locks[u]:
            s=self.session(u)
            try:
                if cb:
                    fn=s.actions.get(cb.get('data'))
                    if not fn or m['message_id']!=s.message or time.time()>s.expiry:
                        await self.tg.call('sendMessage',chat_id=u,text='این منو منقضی شده. /start را بزنید.'); return
                    s.data.pop('watch',None); await fn()
                else:
                    text=m.get('text','').strip()
                    if text in ('/start','/cancel','/menu'):
                        s.data.pop('watch',None); await self.home(u)
                    elif s.data.get('rich_input') and time.time()<s.expiry:
                        await self.preview_welcome(u,m)
                    elif s.input and time.time()<s.expiry and text:
                        await s.input(text)
                    else: await self.home(u)
            except (ValueError,AssertionError,CFError) as e:
                await self.tg.call('sendMessage',chat_id=u,text='⚠️ '+(str(e)[:500] if isinstance(e,CFError) or not any(c.isascii() and c.isalpha() for c in str(e)) else 'ورودی نامعتبر یا عملیات غیرقابل اجرا')+'\nبرای ادامه مقدار را اصلاح کنید یا از منو استفاده کنید.')
            except Exception:
                log.warning('Handler failed (details omitted)'); await self.tg.call('sendMessage',chat_id=u,text='⚠️ خطای ارتباط یا پردازش. /start را بزنید.')
    async def monitor_loop(self):
        while True:
            try:
                z=await self.cf.zones(); rr=await self.cf.inventory(z); now={r['zone_id']+':'+r['id']:{'name':r['name'],'type':r['type'],'content':r.get('content'),'ttl':r.get('ttl'),'proxied':r.get('proxied')} for r in rr}; prev=self.store.kv_get('monitor')
                self.store.kv_set('monitor',now)
                if prev is not None:
                    keys=set(now)|set(prev); changes=[k for k in keys if now.get(k)!=prev.get(k)]
                    if changes:
                        body=f'🔔 تغییر DNS شناسایی شد: {len(changes)} رکورد\nمنبع تغییر مشخص نیست.\n'+'\n'.join(str((now.get(k) or prev[k])['name'])[:120] for k in changes[:12]);
                        for u in self.admins:
                            try: await self.tg.call('sendMessage',chat_id=u,text=body)
                            except Exception: pass
            except Exception: log.warning('Monitoring failed')
            await asyncio.sleep(self.monitor)
    async def backup_loop(self):
        while True:
            try:
                last=self.store.kv_get('last_auto_backup',0)
                if time.time()-last>=self.backup_interval:
                    zones=await self.cf.zones(); rr=await self.cf.inventory(zones)
                    self.store.save_backup({'zones':[{'id':z['id'],'name':z['name']} for z in zones],'records':rr,'version':1})
                    self.store.kv_set('last_auto_backup',time.time())
            except Exception: log.warning('Automatic backup failed')
            await asyncio.sleep(min(300,self.backup_interval))
    async def poll(self):
        offset=None
        if self.monitor: asyncio.create_task(self.monitor_loop())
        if self.backup_interval: asyncio.create_task(self.backup_loop())
        # Single polling instance only; webhook is intentionally not removed automatically.
        while True:
            try:
                updates=await self.tg.call('getUpdates',offset=offset,timeout=25,allowed_updates=['message','callback_query'])
                for update in updates:
                    offset=update['update_id']+1
                    task=asyncio.create_task(self.handle(update)); self.tasks.add(task); task.add_done_callback(self.tasks.discard)
                while len(self.tasks)>100: await asyncio.sleep(1)
            except Exception: log.warning('Polling retry'); await asyncio.sleep(3)
