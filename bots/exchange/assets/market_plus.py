"""Fast market snapshots, safe arithmetic, live dashboard and Telegram Mini App."""
import asyncio, time, re, json, hmac, hashlib, os
from collections import OrderedDict
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl
from pathlib import Path
from functools import lru_cache
from io import BytesIO
from datetime import datetime, timezone
from PIL import Image, ImageDraw, ImageFilter, features
from aiohttp import web
from engine import parse, norm, fmt, fmt_rate, ASSETS, COINS, FIAT, STARS_CODE, History, Request, with_chart_range, with_verified_change, COUNTRY_ALIASES, recent_history, card_range_24h
from babel.numbers import get_currency_name
from renderer import render, render_conversion, font, fit, blank_card, card_key

D=Decimal
BUNDLED_DASHBOARD=Path(__file__).with_name('dashboard-template.webp')
DASH_PAIRS=(('BTC','USD'),('USDT','IRT'),('USD','IRT'),('GOLD18','IRT'),('EMAMI','IRT'),('BRENT','USD'))
CRYPTO_GRID=tuple((a,'USD') for a in ('BTC','ETH','SOL','TON','LTC','XMR','XRP','BNB','TRX'))
IRAN_GRID=tuple((a,'USD' if a=='BRENT' else 'IRT') for a in ('USD','EUR','TRY','GOLD18','GOLD24','MELTED','EMAMI','HALF','QUARTER','SILVER999','AED','BRENT'))
GRID_PAIRS={'crypto':CRYPTO_GRID,'iran':IRAN_GRID}
GRID_LABELS={
    'BTC':('Bitcoin','بیت‌کوین','₿'),'ETH':('Ethereum','اتریوم','Ξ'),
    'SOL':('Solana','سولانا','SOL'),'TON':('Toncoin','تون‌کوین','TON'),
    'LTC':('Litecoin','لایت‌کوین','Ł'),'XMR':('Monero','مونرو','XMR'),
    'XRP':('XRP','ریپل','XRP'),'BNB':('BNB','بایننس‌کوین','BNB'),
    'TRX':('Tron','ترون','TRX'),'USD':('US Dollar','دلار آمریکا','$'),
    'EUR':('Euro','یورو','€'),'TRY':('Turkish Lira','لیر ترکیه','₺'),
    'GOLD18':('18K Gold / g','طلای ۱۸ عیار / گرم','18K'),
    'GOLD24':('24K Gold / g','طلای ۲۴ عیار / گرم','24K'),
    'MELTED':('Melted Gold / mesghal','آب‌شده نقدی / مثقال','Au'),
    'EMAMI':('Emami Coin','سکه امامی','Au'),'HALF':('Half Coin','نیم سکه','½'),
    'QUARTER':('Quarter Coin','ربع سکه','¼'),'SILVER999':('Silver 999 / g','نقره ۹۹۹ / گرم','Ag'),
    'AED':('UAE Dirham','درهم امارات','AED'),'BRENT':('Brent / barrel','نفت برنت / بشکه','OIL')
}
HOT=('BTC','USDT','USD','EUR','ETH','TON','SOL','DOGE','TRX','TRY','AED','GOLD18','GOLD24','MELTED','EMAMI','BRENT')
def native(base): return 'USD' if base in ('IRT','IRR') or (base in ASSETS and ASSETS[base][3]=='USD') else 'IRT'
def smart_parse(value):
    s=norm(value)
    if len(s)>240: return None
    s=re.sub(r'\s*(?:چند\s*(?:گرم|عدد|بشکه)?\s+)(.+?)(?:\s+میشه|\s+می شود|\s+است)?[؟?]*$',r' به \1',s)
    s=s.strip(' ؟?')
    s=re.sub(r'\s+(?:به علاوه|بعلاوه|جمع با)\s+',' + ',s)
    s=re.sub(r'\s+(?:منهای|منها)\s+',' - ',s)
    # Minus inside a hyphenated coin name is not an operator.
    s=re.sub(r'[−–]','-',s)
    s=re.sub(r'(?<=[a-z\u0600-\u06ff])\s*-\s*(?=\d+(?:\.\d+)?\s*[a-z\u0600-\u06ff])',' - ',s)
    target=None
    m=re.search(r'\s+(?:به|to|معادل|→)\s+(.+)$',s)
    if m:
        req=parse(m[1])
        if req and req.amount==1 and not req.target:
            target=req.base; s=s[:m.start()]
    if target is None:
        # "100 USD + 20 USDT IRT" is also accepted.
        tail=re.split(r'\+|\s+-\s+',s)[-1].strip()
        req=parse(tail)
        if req and req.target:
            target=req.target
    parts=re.split(r'(\+|\s+-\s+)',s)
    if len(parts)==1:
        if target is None: return None
        r=parse(parts[0])
        if r and not r.target: return [(1,r.amount,r.base)],target
        return None
    if len(parts)>15: raise ValueError('maximum eight terms')
    items=[]
    for i in range(0,len(parts),2):
        r=parse(parts[i].strip())
        if not r or (r.target and (i!=len(parts)-1 or r.target!=target)): raise ValueError('invalid term')
        items.append((-1 if i and parts[i-1].strip()=='-' else 1,r.amount,r.base))
    return items,target or (items[0][2] if all(a==items[0][2] for _,_,a in items) else 'IRT')

async def calculate(market,expression,include_local=True):
    spec=smart_parse(expression)
    if spec is None:
        r=parse(expression)
        if not r: raise ValueError('invalid conversion')
        spec=([(1,r.amount,r.base)],r.target or native(r.base))
    items,target=spec
    same=all(a==target for _,_,a in items)
    unique=list(dict.fromkeys(a for _,_,a in items if a!=target))
    quotes=await asyncio.gather(*(asyncio.wait_for(market.cached_rate(a,target),7) for a in unique))
    rates=dict(zip(unique,quotes))
    values=[(sign,amount,a,amount*rates[a].rate if a in rates else amount) for sign,amount,a in items]
    total=sum((sign*v for sign,_,_,v in values),D(0))
    def precise(x):
        val=format(x,',f')
        return val.rstrip('0').rstrip('.') if '.' in val else val
    output=precise if same else fmt
    approximate=any(any(x in q.source.lower() for x in ('estimate','reference','dated purchase')) for q in quotes)
    recorded=[q.ts for q in quotes if 'last recorded; not live' in q.source]
    local=None
    if include_local and target!='IRT':
        if target=='IRR':
            local=dict(total=fmt(total/D(10)),target='IRT',approx=approximate,ts=None)
        elif total==0:
            local=dict(total='0',target='IRT',approx=approximate,ts=None)
        else:
            try:
                local_quote=await asyncio.wait_for(market.cached_rate(target,'IRT'),1.8)
                if local_quote.rate>0 and local_quote.rate.is_finite():
                    if 'last recorded; not live' in local_quote.source:recorded.append(local_quote.ts)
                    local=dict(total=fmt(total*local_quote.rate),target='IRT',approx=approximate or any(x in local_quote.source.lower() for x in ('estimate','reference','dated purchase')),ts=local_quote.ts)
            except Exception:
                pass
    return {'total':output(total),'target':target,'terms':[{'sign':sign,'amount':precise(n),'asset':a,'value':output(v),'source':rates[a].source if a in rates else 'identity','ts':rates[a].ts if a in rates else None} for sign,n,a,v in values],
            'approx':approximate,'local':local,'local_requested':include_local and target!='IRT','last_recorded_ts':min(recorded) if recorded else None}

class FastMarket:
    def __init__(self,market,brand,art):
        self.market=market; self.brand=brand; self.art=Path(art)
        self.crypto_art=self.art.with_name('crypto-luxury-template.jpg')
        self.iran_art=self.art.with_name('iran-luxury-template.jpg')
        self.ready=OrderedDict(); self.pending={}; self.hist=OrderedDict(); self.hist_tasks={}; self.files=OrderedDict()
        self.render_sem=asyncio.Semaphore(2); self.dashboard=None; self.dash_lock=asyncio.Lock()
        self.grids={};self.grid_locks={k:asyncio.Lock() for k in GRID_PAIRS}
        self.metrics={'hit':0,'miss':0,'file_hit':0}; self.secondary=set(); self.generation=0; self.rendered=OrderedDict()
    def ttl(self): return max(5,min(60,self.market.quote_ttl))
    def fresh(self,k):
        hit=self.ready.get(k)
        if hit and time.monotonic()-hit[0]<self.ttl() and hit[2]==self.brand():
            target,q,extra,_=hit[1]
            if self.market.quote_is_current(k[0],target,q) and all(self.market.quote_is_current(k[0],c,x) for c,x in extra):
                self.ready.move_to_end(k);return hit[1]
    def clear(self):
        self.generation+=1
        self.ready.clear(); self.hist.clear(); self.files.clear(); self.rendered.clear(); self.dashboard=None;self.grids.clear()
        for task in list(self.pending.values())+list(self.hist_tasks.values())+list(self.secondary): task.cancel()
        self.pending.clear(); self.hist_tasks.clear(); self.secondary.clear()
    def photo(self,pic):
        key=hashlib.sha256(pic).digest()
        if key in self.files:
            self.metrics['file_hit']+=1; return self.files[key]
        return None
    def remember_photo(self,pic,file_id):
        k=hashlib.sha256(pic).digest(); self.files[k]=file_id; self.files.move_to_end(k)
        while len(self.files)>256: self.files.popitem(last=False)
    async def history(self,a,b,q,interval='24H'):
        k=(a,b,q.source,interval)
        old=self.hist.get(k)
        if old and time.monotonic()-old[0]<(120 if old[1] else 20):
            self.hist.move_to_end(k); return recent_history(old[1]) if interval=='24H' else old[1]
        if k not in self.hist_tasks and len(self.hist_tasks)<24:
            async def fetch():
                try:
                    h=await asyncio.wait_for(self.market.chart(a,b,q,interval=interval),10)
                    if interval=='24H':h=recent_history(h)
                except Exception: h=History()
                self.hist[k]=(time.monotonic(),h)
                if h:
                    for key in list(self.ready):
                        if key[0]==a and (key[1] or native(a))==b:self.ready.pop(key,None)
                    if (a,b) in DASH_PAIRS:self.dashboard=None
                    for mode,pairs in GRID_PAIRS.items():
                        if (a,b) in pairs:self.grids.pop(mode,None)
                while len(self.hist)>128: self.hist.popitem(last=False)
            task=asyncio.create_task(fetch()); self.hist_tasks[k]=task
            task.add_done_callback(lambda _:self.hist_tasks.pop(k,None))
        # Allow a small bounded wait on a cold important pair; warm hits stay immediate.
        task=self.hist_tasks.get(k)
        if (a in COINS or a in ('USD','USDT','TRY','EUR','AED') or (a,b) in DASH_PAIRS) and task:
            try:
                # A cold history request needs more than a network RTT.
                # Price responses remain bounded; warm charts are immediate.
                await asyncio.wait_for(asyncio.shield(task),2.0 if interval=='24H' and a in COINS else .65)
                h=self.hist.get(k,(0,History()))[1]
                return recent_history(h) if interval=='24H' else h
            except asyncio.TimeoutError:pass
        return History()
    def flight(self,k):
        if k not in self.pending:
            if len(self.pending)>=48: raise ValueError('market busy')
            task=asyncio.create_task(self.build(k));self.pending[k]=task
            def done(t):
                if self.pending.get(k) is t:self.pending.pop(k,None)
                if not t.cancelled():t.exception()
            task.add_done_callback(done)
        return self.pending[k]
    async def get(self,req):
        k=(req.base,req.target)
        hit=self.fresh(k)
        if hit:self.metrics['hit']+=1
        else:
            self.metrics['miss']+=1;hit=await asyncio.shield(self.flight(k))
        if req.amount==1:return hit
        target,q,extra,_=hit
        brand=self.brand();generation=self.generation
        key=('conversion',req.base,target,req.amount,q.rate,q.source,q.ts,tuple((c,x.rate,x.source,x.ts) for c,x in extra),brand)
        pic=self.rendered.get(key)
        if pic is None:
            async with self.render_sem:
                pic=self.rendered.get(key)
                if pic is None:
                    pic=await asyncio.to_thread(render_conversion,req.base,target,q,req.amount,brand,extra)
                    if generation==self.generation:
                        self.rendered[key]=pic
                        while len(self.rendered)>64:self.rendered.popitem(last=False)
        else:self.rendered.move_to_end(key)
        return target,q,extra,pic
    async def prime(self,k):
        old=self.ready.get(k)
        if old and time.monotonic()-old[0]<self.ttl()*.65 and self.fresh(k):return
        await asyncio.shield(self.flight(k))
    async def build(self,k):
        generation=self.generation
        a,b=k; target=b or native(a); extra=[]
        other='IRT' if target=='USD' else 'USD'
        # Keep a slow secondary lookup running to warm its own rate cache.
        second=None
        if b is None and a!='USD' and len(self.secondary)<32:
            second=asyncio.create_task(asyncio.wait_for(self.market.cached_rate(a,other),7));self.secondary.add(second)
            def done(t):
                self.secondary.discard(t)
                if not t.cancelled():t.exception()
            second.add_done_callback(done)
        q=await asyncio.wait_for(self.market.cached_rate(a,target),8)
        if second:
            try:extra=[(other,await asyncio.wait_for(asyncio.shield(second),.30))]
            except Exception:pass
        h=recent_history(await self.history(a,target,q)); q=card_range_24h(q,h)
        it,iq,ih=target,q,h
        if extra:
            c,x=extra[0]; hh=recent_history(await self.history(a,c,x)); x=card_range_24h(x,hh); extra=[(c,x)]
            # Use the requested/native currency whenever its history exists.
            # Keep the image pair identical to the requested quote.
        brand=self.brand()
        def quote_key(q):
            return (q.rate,q.source,int(q.ts)//60,q.change,q.high,q.low,q.period,q.change_period,q.change_reference)
        signature=(a,it,quote_key(iq),tuple((code,quote_key(q)) for code,q in extra),ih,brand)
        pic=self.rendered.get(signature)
        if pic is None:
            async with self.render_sem:
                pic=self.rendered.get(signature)
                if pic is None:
                    pic=await asyncio.to_thread(render,a,it,iq,ih,brand,extra=tuple(extra))
                    if generation==self.generation:
                        self.rendered[signature]=pic
                        while len(self.rendered)>64:self.rendered.popitem(last=False)
        elif signature in self.rendered:self.rendered.move_to_end(signature)
        data=(target,q,tuple(extra),pic)
        if generation!=self.generation:raise ValueError('settings changed')
        # History may complete during rendering. Do not republish a chartless
        # cached card after the history task has already invalidated it.
        cached_h=self.hist.get((a,target,q.source,'24H'),(0,History()))[1]
        if h or not recent_history(cached_h):
            self.ready[k]=(time.monotonic(),data,brand); self.ready.move_to_end(k)
            while len(self.ready)>96: self.ready.popitem(last=False)
        return data
    async def warm(self,enabled):
        try:await asyncio.to_thread(lambda:[blank_card(card_key(a)) for a in HOT])
        except Exception:pass
        async def loop(key=None):
            while True:
                if enabled():
                    try:
                        if key is None:await self.dashboard_data()
                        elif isinstance(key,str):await self.grid_data(key)
                        else:await self.prime(key)
                    except Exception:pass
                await asyncio.sleep(2)
        keys=list(dict.fromkeys([(a,None) for a in HOT]+list(DASH_PAIRS)))
        tasks=[asyncio.create_task(loop(k)) for k in keys]+[asyncio.create_task(loop())]+[asyncio.create_task(loop(mode)) for mode in GRID_PAIRS]
        try:await asyncio.gather(*tasks)
        finally:
            for task in tasks:task.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)
    async def dashboard_data(self):
        def current(old):
            return old and time.monotonic()-old[0]<(self.ttl() if all(q is not None for _,q in old[1]) else 5) and all(q is None or self.market.quote_is_current(a,b,q) for (a,b),q in old[1])
        old=self.dashboard
        if current(old):return old[1:]
        async with self.dash_lock:
            old=self.dashboard
            if current(old):return old[1:]
            async def one(a,b):
                try: return await asyncio.wait_for(self.market.cached_rate(a,b),8)
                except Exception: return None
            qs=await asyncio.gather(*(one(a,b) for a,b in DASH_PAIRS))
            histories=await asyncio.gather(*(self.history(a,b,q) if q else asyncio.sleep(0,result=History()) for (a,b),q in zip(DASH_PAIRS,qs)))
            history=histories[0]
            qs=[with_verified_change(with_chart_range(q,h),h) if q else None for q,h in zip(qs,histories)]
            rows=list(zip(DASH_PAIRS,qs))
            pic=await asyncio.to_thread(dashboard_image,rows,history,self.art)
            self.dashboard=(time.monotonic(),rows,history,pic)
            return rows,history,pic
    async def grid_data(self,mode):
        pairs=GRID_PAIRS[mode]
        def current(old):
            return old and time.monotonic()-old[0]<(self.ttl() if all(q is not None for _,q in old[1]) else 5) and all(q is None or self.market.quote_is_current(a,b,q) for (a,b),q in old[1])
        old=self.grids.get(mode)
        if current(old):return old[1:]
        async with self.grid_locks[mode]:
            old=self.grids.get(mode)
            if current(old):return old[1:]
            generation=self.generation
            async def one(a,b):
                try:
                    q=await asyncio.wait_for(self.market.cached_rate(a,b),8)
                    # Use genuine daily history only to clarify missing/zero
                    # changes from TGJU. No mixed-provider USD percentage.
                    if mode=='iran' and 'Iran Market Data' in q.source and q.change in (None,0):
                        h=await self.history(a,b,q,interval='1D')
                        q=with_verified_change(q,h)
                    return q
                except Exception:return None
            qs=await asyncio.gather(*(one(a,b) for a,b in pairs))
            rows=list(zip(pairs,qs))
            async with self.render_sem:
                if mode=='crypto' and self.crypto_art.is_file():
                    pic=await asyncio.to_thread(crypto_luxury_image,rows,self.crypto_art)
                elif mode=='iran' and self.iran_art.is_file():
                    pic=await asyncio.to_thread(iran_luxury_image,rows,self.iran_art)
                else:pic=await asyncio.to_thread(grid_image,mode,rows)
            if generation!=self.generation:raise ValueError('settings changed')
            self.grids[mode]=(time.monotonic(),rows,pic)
            return rows,pic
    async def close(self):
        tasks=list(self.pending.values())+list(self.hist_tasks.values())+list(self.secondary)
        for t in tasks:t.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)


@lru_cache(maxsize=32)
def gold_tile(w,h):
    """Native-resolution metallic gold border and subtle black gradient."""
    im=Image.new('RGB',(w,h),'#100e0b');d=ImageDraw.Draw(im)
    d.rounded_rectangle((1,1,w-2,h-2),radius=30,fill='#b38a42')
    d.rounded_rectangle((3,3,w-4,h-4),radius=28,fill='#171513')
    layer=Image.new('RGB',(w-8,h-8));ld=ImageDraw.Draw(layer)
    for y in range(h-8):
        f=y/max(1,h-9)
        ld.line((0,y,w-8,y),fill=(int(39-25*f),int(35-23*f),int(28-17*f)))
    mask=Image.new('L',layer.size);ImageDraw.Draw(mask).rounded_rectangle((0,0,layer.width-1,layer.height-1),radius=26,fill=255)
    im.paste(layer,(4,4),mask)
    d=ImageDraw.Draw(im)
    d.line((32,3,w-32,3),fill='#e8cc8d',width=2)
    return im

def grid_image(mode,rows):
    """The supplied reference's compact three-column card layout, drawn at
    native 1800px resolution. Prices, dates and percentages are never baked in."""
    if mode not in GRID_PAIRS or tuple(pair for pair,_ in rows)!=GRID_PAIRS[mode]:raise ValueError('invalid dashboard pairs')
    w=1800; margin=64; gap=26; tile_w=(w-2*margin-2*gap)//3; tile_h=282
    n=(len(rows)+2)//3; top=158;h=top+n*tile_h+(n-1)*gap+112
    im=Image.new('RGB',(w,h));d=ImageDraw.Draw(im)
    for y in range(h):
        f=y/max(1,h-1);d.line((0,y,w,y),fill=(int(25-13*f),int(21-11*f),int(16-8*f)))
    gold='#ecc981';white='#fff7e7';muted='#a9a092'
    d.rounded_rectangle((18,18,w-19,h-19),radius=40,outline='#73572d',width=2)
    d.text((margin,45),'V',font=font(70,True),fill=gold)
    d.text((margin+74,53),'VIPER EXCHANGE',font=font(37,True),fill=white)
    d.text((margin+77,102),'MARKET SNAPSHOT',font=font(20,True),fill=muted)
    rtl=features.check('raqm')
    title=('بازار رمزارزها' if mode=='crypto' else 'بازار ایران و کالاها') if rtl else ('CRYPTO MARKET' if mode=='crypto' else 'IRAN & COMMODITIES')
    kw={'direction':'rtl','language':'fa'} if rtl else {}
    d.text((w-margin,74),title,font=fit(d,title,800,48),fill=gold,anchor='rm',**kw)
    d.line((margin,137,w-margin,137),fill='#8b6a36',width=2)
    tile=gold_tile(tile_w,tile_h)
    for i,((a,b),q) in enumerate(rows):
        x=margin+(i%3)*(tile_w+gap);y=top+(i//3)*(tile_h+gap)
        im.paste(tile,(x,y));d=ImageDraw.Draw(im)
        cx=x+tile_w/2
        en,fa,symbol=GRID_LABELS[a]
        # Gold medallion instead of a low-resolution embedded screenshot.
        icx=x+78;icy=y+60;rad=36
        d.ellipse((icx-rad,icy-rad,icx+rad,icy+rad),fill='#6b451e',outline='#e8c67d',width=3)
        d.ellipse((icx-rad+5,icy-rad+5,icx+rad-5,icy+rad-5),fill='#bd8d3d',outline='#f4d99b',width=2)
        d.text((icx,icy),symbol,font=fit(d,symbol,57,38),fill='#21160a',anchor='mm')
        label=fa if rtl and mode=='iran' else en
        d.text((x+128,y+60),label,font=fit(d,label,tile_w-155,31),fill=white,anchor='lm',**(kw if rtl and mode=='iran' else {}))
        d.line((x+26,y+108,x+tile_w-26,y+108),fill='#52432c',width=1)
        if q:
            price=('$' if b=='USD' else '')+(fmt_rate(q.rate) if q.rate<10 else fmt(q.rate))
            if any(s in q.source.lower() for s in ('estimate','reference')):price='≈ '+price
        else:price='—'
        d.text((cx,y+151),price,font=fit(d,price,tile_w-44,58),fill=white,anchor='mm')
        if b=='IRT':d.text((cx,y+189),'تومان' if rtl else 'TOMAN',font=font(21),fill=muted,anchor='mm',**kw)
        change=f'{q.change:+.2f}%' if q and q.change is not None else '—'
        color='#68e1aa' if q and q.change is not None and q.change>0 else '#ff797e' if q and q.change is not None and q.change<0 else muted
        period='D CLOSE' if q and q.change_period=='prior daily close' else 'SESSION' if q and q.period=='market session' else '24H'
        if q and q.change is not None:change+='  '+period
        d.text((cx,y+222),change,font=fit(d,change,tile_w-48,28),fill=color,anchor='mm')
        if q:
            stamp=datetime.fromtimestamp(q.ts,timezone.utc).strftime('%d %b %H:%M UTC')
            if 'last recorded; not live' in q.source:stamp='LAST: '+stamp
        else:stamp='NO VERIFIED QUOTE'
        d.text((cx,y+259),stamp,font=fit(d,stamp,tile_w-48,17,False),fill=muted,anchor='mm')
    d.text((w/2,h-57),'@viperping',font=font(37,True),fill=gold,anchor='mm')
    out=BytesIO();im.save(out,format='JPEG',quality=97,subsampling=0);return out.getvalue()


CRYPTO_ART_SIZE=(1579,996)

def crypto_luxury_image(rows,art):
    """Render the uploaded three-column Viper artwork; mask all dynamic areas
    before drawing, so neither the original sample prices nor charts survive."""
    if tuple(pair for pair,_ in rows)!=CRYPTO_GRID:raise ValueError('invalid crypto template pairs')
    with Image.open(art) as source:
        if source.size!=CRYPTO_ART_SIZE or source.format!='JPEG':raise ValueError('invalid crypto artwork')
        im=source.convert('RGB')
    w,h=im.size;sx=w/1568;sy=h/989
    def pos(x,y):return round(x*sx),round(y*sy)
    def rect(x,y,X,Y):return (*pos(x,y),*pos(X,Y))
    white='#fff7e7';gold='#ecd198';muted='#c3b9a5'
    for i,((a,b),q) in enumerate(rows):
        x=(194,698,1205)[i%3];X=(511,1013,1520)[i%3]
        y=(202,426,651)[i//3];Y=(375,599,824)[i//3]
        # Replace the entire variable surface, even if an administrator uploads
        # the original sample image instead of the cleared template.
        xx,yy,XX,YY=rect(x,y,X,Y)
        W,H=XX-xx,YY-yy
        layer=Image.new('RGB',(W,H));ld=ImageDraw.Draw(layer)
        for j in range(H):
            f=j/max(1,H-1);ld.line((0,j,W,j),fill=(int(30-15*f),int(28-15*f),int(25-15*f)))
        mask=Image.new('L',(W,H));ImageDraw.Draw(mask).rounded_rectangle((0,0,W-1,H-1),radius=10,fill=255)
        im.paste(layer,(xx,yy),mask)
        d=ImageDraw.Draw(im)
        en,_,_=GRID_LABELS[a];left=x+13;right=X-13
        def put(v,px,py,width,size,col=white,bold=True,anchor='lm'):
            d.text(pos(px,py),v,font=fit(d,v,round(width*sx),size,bold),fill=col,anchor=anchor)
        put(en,left,y+19,right-left-65,25)
        # Gold outlined ticker chip, aligned at the right of each title.
        d.rounded_rectangle(rect(right-61,y+5,right,y+33),radius=7,outline='#b98e4c',fill='#221c12')
        put(a,right-30,y+19,50,17,gold,True,'mm')
        d.line((*pos(left,y+42),*pos(right,y+42)),fill='#59442a',width=1)
        if q:
            price='$'+(fmt_rate(q.rate) if q.rate<10 else fmt(q.rate))
            if any(s in q.source.lower() for s in ('estimate','reference')):price='≈ '+price
        else:price='—'
        put(price,left,y+78,right-left,45)
        if q and q.change is not None:
            v=q.change
            change=('▲ ' if v>0 else '▼ ' if v<0 else '')+f'{v:+.2f}%'
            color='#63e4a5' if v>0 else '#ff8386' if v<0 else muted
            bg='#102d20' if v>0 else '#3a151a' if v<0 else '#26241e'
        else:change='—';color=muted;bg='#26241e'
        d.rounded_rectangle(rect(left,y+112,left+178,y+148),radius=9,fill=bg,outline=color,width=1)
        put(change,left+89,y+130,160,24,color,True,'mm')
        period='24H' if q and q.change is not None else 'NO CHANGE'
        put(period,right,y+130,right-left-190,16,muted,False,'rm')
        if q:
            stamp=datetime.fromtimestamp(q.ts,timezone.utc).strftime('%d %b %H:%M UTC')
            if 'last recorded; not live' in q.source:stamp='LAST: '+stamp
        else:stamp='NO VERIFIED QUOTE'
        put(stamp,left,y+159,right-left,13,muted,False)
    d=ImageDraw.Draw(im)
    d.rounded_rectangle(rect(253,886,480,928),radius=4,fill='#100e0b')
    stamps=[q.ts for _,q in rows if q]
    stamp=datetime.fromtimestamp(min(stamps),timezone.utc).strftime('%d %b %H:%M UTC') if stamps else 'NO DATA'
    d.text(pos(367,907),stamp,font=fit(d,stamp,215,19,False),fill=white,anchor='mm')
    out=BytesIO();im.save(out,format='JPEG',quality=97,subsampling=0);return out.getvalue()


IRAN_ART_SIZE=(1671,941)

def iran_luxury_image(rows,art):
    """Match the supplied 3×4 Iran market artwork exactly. Draw only the
    designated price and change surfaces, preserving the original art."""
    if tuple(pair for pair,_ in rows)!=IRAN_GRID:raise ValueError('invalid Iran template pairs')
    with Image.open(art) as source:
        if source.size!=IRAN_ART_SIZE or source.format!='JPEG':raise ValueError('invalid Iran artwork')
        im=source.convert('RGB')
    # Reference was displayed at 1648×928. Scale the measured slot coordinates
    # to the actual original raster dimensions.
    sx=im.width/1648;sy=im.height/928
    def pos(x,y):return round(x*sx),round(y*sy)
    def rect(x,y,X,Y):return (*pos(x,y),*pos(X,Y))
    d=ImageDraw.Draw(im);white='#fff7e7';gold='#ecd198';muted='#c3b9a5'
    rtl=features.check('raqm')
    kw={'direction':'rtl','language':'fa'} if rtl else {}
    units={'GOLD18':' / گرم','GOLD24':' / گرم','MELTED':' / مثقال','SILVER999':' / گرم','BRENT':' / بشکه'}
    en_units={'GOLD18':' / g','GOLD24':' / g','MELTED':' / mesghal','SILVER999':' / g','BRENT':' / barrel'}
    for i,((a,b),q) in enumerate(rows):
        col=i%3;row=i//3
        px=(285,821,1352)[col];right=(539,1070,1605)[col]
        py=(161,337,507,678)[row];bottom=(254,427,598,768)[row]
        lx=(162,700,1230)[col]
        ly=(260,433,603,772)[row];ly2=(297,469,639,809)[row]
        # Clear just the two dynamic boxes even on a previously filled template.
        d.rounded_rectangle(rect(px+2,py+2,right-2,bottom-2),radius=12,fill='#131210')
        d.rounded_rectangle(rect(lx+2,ly+2,right-2,ly2-2),radius=11,fill='#131210')
        cx=(px+right)/2
        if q:
            price=('$' if b=='USD' else '')+(fmt_rate(q.rate) if q.rate<10 else fmt(q.rate))
            if any(s in q.source.lower() for s in ('estimate','reference')):price='≈ '+price
        else:price='—'
        d.text(pos(cx,py+35),price,font=fit(d,price,int((right-px-20)*sx),42),fill=white,anchor='mm')
        unit=(('دلار' if b=='USD' else 'تومان')+units.get(a,'')) if rtl else (('USD' if b=='USD' else 'TOMAN')+en_units.get(a,''))
        d.text(pos(cx,bottom-18),unit,font=fit(d,unit,int((right-px-18)*sx),17,False),fill=gold,anchor='mm',**kw)
        if q and q.change is not None:
            v=q.change
            change=('▲ ' if v>0 else '▼ ' if v<0 else '')+f'{v:+.2f}%'
            color='#63e4a5' if v>0 else '#ff8386' if v<0 else muted
            period='D CLOSE' if q.change_period=='prior daily close' else 'SESSION' if q.period=='market session' else '24H'
            change+=' '+period
        else:change='—';color=muted
        if q:
            stamp=datetime.fromtimestamp(q.ts,timezone.utc).strftime('%d %b %H:%M UTC')
            if 'last recorded; not live' in q.source:stamp='LAST: '+stamp
        else:stamp='NO DATA'
        cy=(ly+ly2)/2
        width=right-lx-22
        d.text(pos(lx+13,cy),change,font=fit(d,change,int(width*.46*sx),21),fill=color,anchor='lm')
        d.text(pos(right-13,cy),stamp,font=fit(d,stamp,int(width*.52*sx),15,False),fill=muted,anchor='rm')
    out=BytesIO();im.save(out,format='JPEG',quality=97,subsampling=0);return out.getvalue()


def native_dashboard_details(im):
    """Preserve the decorative artwork; replace blurred functional typography
    and data surfaces with native-resolution drawing."""
    im=im.filter(ImageFilter.UnsharpMask(radius=1.5,percent=125,threshold=3))
    d=ImageDraw.Draw(im)
    # The original scenery is not replaced by a synthetic enlargement.
    def patch(box):
        x0,y0,x1,y1=box
        # Feather the edge of each replacement into the existing dark panel.
        w,h=x1-x0,y1-y0
        layer=Image.new('RGB',(w,h))
        ld=ImageDraw.Draw(layer)
        for y in range(h):
            v=16+int(9*(1-y/max(1,h-1)))
            ld.line((0,y,w,y),fill=(v+2,v+1,v))
        mask=Image.new('L',(w,h));md=ImageDraw.Draw(mask)
        md.rounded_rectangle((4,4,w-5,h-5),radius=10,fill=255)
        im.paste(layer,(x0,y0),mask.filter(ImageFilter.GaussianBlur(2)))
    def metallic(txt,x,y,size,rtl=False):
        mask=Image.new('L',im.size);md=ImageDraw.Draw(mask)
        kw={'direction':'rtl','language':'fa'} if rtl and features.check('raqm') else {}
        md.text((x,y),txt,font=font(size,True),anchor='mm',fill=255,**kw)
        shadow=Image.new('L',im.size);shadow.paste(mask,(0,3))
        im.paste('#583811',(0,0,im.width,im.height),shadow)
        bounds=mask.getbbox()
        if bounds:
            x0,y0,x1,y1=bounds;g=Image.new('RGB',(x1-x0,y1-y0));gd=ImageDraw.Draw(g)
            for i in range(y1-y0):
                f=i/max(1,y1-y0-1)
                gd.line((0,i,g.width,i),fill=(int(255-62*f),int(241-97*f),int(199-125*f)))
            im.paste(g,(x0,y0),mask.crop(bounds))
    patch((250,38,535,158))
    d.text((264,45),'Viper',font=font(48,True),fill='#fff5df')
    d.text((264,98),'Exchange',font=font(43,True),fill='#fff5df')
    patch((600,35,1405,160))
    if features.check('raqm'):metallic('داشبورد وضعیت بازار',1003,98,63,True)
    else:metallic('MARKET DASHBOARD',1003,98,55)
    patch((748,178,1237,224))
    d.text((991,202),'V I P E R   E X C H A N G E',font=font(23),fill='#e8d5b3',anchor='mm')
    labels=[('BTC','بیت‌کوین'),('USDT','تتر'),('USD','دلار آمریکا'),('GOLD','طلا ۱۸ عیار'),('COIN','سکه امامی'),('BRENT','نفت برنت')]
    for i,(code,label) in enumerate(labels):
        x=743+(i%3)*297;y=255+(i//3)*245
        # Keep the original coin, flag and commodity art to the left.
        patch((x+122,y+13,x+277,y+103))
        d.text((x+130,y+23),code,font=font(29,True),fill='#fff8eb')
        if features.check('raqm'):
            d.text((x+262,y+76),label,font=font(22),fill='#e2d4bd',anchor='rm',direction='rtl',language='fa')
        d.line((x+130,y+105,x+262,y+105),fill='#8a6c3e',width=1)
        d.rounded_rectangle((x+14,y+110,x+269,y+220),radius=13,fill='#12110f')
    d.rounded_rectangle((347,272,715,319),radius=12,fill='#12110f')
    d.rounded_rectangle((144,326,715,574),radius=12,fill='#12110f')
    d.rounded_rectangle((173,612,715,730),radius=12,fill='#12110f')
    patch((583,789,830,847))
    d.text((705,818),'@viperping',font=font(35,True),fill='#fff6df',anchor='mm')
    return im


@lru_cache(maxsize=1)
def bundled_dashboard():
    with Image.open(BUNDLED_DASHBOARD) as source:
        if source.size==(1648,928):return source.convert('RGB')
        if source.size!=(824,464):raise ValueError('bundled dashboard dimensions')
        return native_dashboard_details(source.convert('RGB').resize((1648,928),Image.Resampling.LANCZOS))

def dashboard_base(art):
    if art.is_file():
        with Image.open(art) as source:
            if source.size!=(1648,928):raise ValueError('dashboard template dimensions')
            return source.convert('RGB')
    if BUNDLED_DASHBOARD.is_file():return bundled_dashboard().copy()
    return None

def dashboard_image(rows,history,art):
    w,h=1648,928
    im=dashboard_base(art)
    if im is None:
        im=Image.new('RGB',(w,h),'#100e0b'); d=ImageDraw.Draw(im)
        for i in range(160):
            v=max(0,40-i//4); d.rounded_rectangle((i,i,w-i,h-i),radius=40,outline=(v+25,v+16,v))
        d.text((70,58),'V  VIPER EXCHANGE',font=font(58,True),fill='#f0ce84')
        d.text((1580,92),'MARKET OVERVIEW',font=font(56,True),fill='#f0ce84',anchor='ra')
        d.rounded_rectangle((128,255,726,585),radius=25,fill='#111111',outline='#bc9550',width=3)
        d.rounded_rectangle((155,600,726,741),radius=25,fill='#111111',outline='#bc9550',width=3)
        names=['BTC / BITCOIN','USDT / TETHER','USD / DOLLAR','18K GOLD / GRAM','EMAMI COIN','BRENT / BARREL']
        for i,name in enumerate(names):
            x=743+(i%3)*297;y=255+(i//3)*245
            d.rounded_rectangle((x,y,x+283,y+231),radius=24,fill='#171513',outline='#d7ad60',width=3)
            d.text((x+141,y+57),name,font=fit(d,name,255,26),fill='#eeddb9',anchor='mm')
            d.line((x+18,y+105,x+265,y+105),fill='#6b522c')
        d.rounded_rectangle((495,781,1150,854),radius=35,fill='#171513',outline='#d7ad60',width=3)
        d.text((667,815),'@viperping',font=font(37,True),fill='#fff4d5',anchor='mm')
    d=ImageDraw.Draw(im)
    white='#f5f2e9'; gold='#eac477'; green='#57e5a1'; red='#ff6b72'
    d.text((530,295),'BTC / USD  •  OHLC',font=font(26,True),fill=gold,anchor='mm')
    for i,((a,b),q) in enumerate(rows):
        x=885+(i%3)*297;y=393+(i//3)*245
        price=('≈' if q and any(s in q.source.lower() for s in ('estimate','reference')) else '')+(('$' if b=='USD' else '')+fmt(q.rate)+(' IRT' if b=='IRT' else '') if q else 'UNAVAILABLE')
        d.text((x,y),price,font=fit(d,price,246,36),fill=white,anchor='mm')
        change=f'{q.change:+.2f}%' if q and q.change is not None else '—'
        color=green if q and q.change is not None and q.change>0 else red if q and q.change is not None and q.change<0 else '#a7a5a0'
        reference='D CLOSE' if q and q.change_period=='prior daily close' else 'SESSION' if q and q.period=='market session' else '24H'
        if q and q.change is not None:change+='  '+reference
        d.rounded_rectangle((x-105,y+33,x+105,y+69),radius=12,outline=color,width=2)
        d.text((x,y+51),change,font=fit(d,change,196,22),fill=color,anchor='mm')
        if q and 'last recorded; not live' in q.source:
            label=datetime.fromtimestamp(q.ts,timezone.utc).strftime('LAST: %d %b %H:%M UTC')
            d.text((x,y+85),label,font=fit(d,label,240,15),fill=gold,anchor='mm')
    if history:
        bars=history.candles[-48:]; lo=min(c.low for c in bars);hi=max(c.high for c in bars);span=hi-lo or max(hi*D('.001'),D('.00001'))
        def yy(v):return 545-float((v-lo)/span)*195
        for j in range(5):
            y=350+j*48.75;d.line((155,y,635,y),fill='#33302b',width=1)
            label=fmt(hi-span*D(j)/4);d.text((709,y),label,font=fit(d,label,70,15,False),fill='#b7b1a6',anchor='rm')
        step=480/len(bars)
        for j,c in enumerate(bars):
            x=155+(j+.5)*step;color=green if c.close>=c.open else red
            d.line((x,yy(c.high),x,yy(c.low)),fill=color,width=2)
            top,bot=sorted((yy(c.open),yy(c.close)));d.rectangle((x-step*.28,top,x+step*.28,max(top+2,bot)),fill=color)
        d.text((179,629),'BTC / USD  •  CLOSE TREND',font=font(20,True),fill=gold)
        points=[(180+j*510/max(1,len(bars)-1),718-float((c.close-lo)/span)*66) for j,c in enumerate(bars)]
        d.line(points,fill=gold,width=3)
        d.text((706,566),history.interval,font=font(16),fill=white,anchor='ra')
    else:
        d.text((430,450),'HISTORY UNAVAILABLE',font=font(27,True),fill='#a7a5a0',anchor='mm')
        d.text((445,670),'NO VERIFIED HISTORY',font=font(20),fill='#a7a5a0',anchor='mm')
    stamps=[q.ts for _,q in rows if q]
    stamp=datetime.fromtimestamp(min(stamps),timezone.utc).strftime('Oldest: %d %b %H:%M UTC') if stamps else 'NO MARKET DATA'
    d.text((985,815),stamp,font=fit(d,stamp,275,21),fill=white,anchor='mm')
    out=BytesIO();im.save(out,format='JPEG',quality=97,subsampling=0);return out.getvalue()

def verify_init_data(raw,token,now=None):
    if not raw or len(raw)>10000: raise ValueError('missing init data')
    pairs=parse_qsl(raw,keep_blank_values=True,strict_parsing=True)
    data=dict(pairs)
    if len(data)!=len(pairs): raise ValueError('duplicate key')
    received=data.pop('hash','')
    check='\n'.join(k+'='+v for k,v in sorted(data.items()))
    key=hmac.new(b'WebAppData',token.encode(),hashlib.sha256).digest()
    expected=hmac.new(key,check.encode(),hashlib.sha256).hexdigest()
    if not hmac.compare_digest(received,expected): raise ValueError('invalid signature')
    age=(time.time() if now is None else now)-int(data['auth_date'])
    if not -60<=age<=86400: raise ValueError('expired')
    uid=json.loads(data['user'])['id']
    if type(uid) is not int or uid<=0: raise ValueError('user')
    return uid

async def start_web(fast,db,token,setting,admin,join_check=None):
    app=web.Application(client_max_size=16*1024)
    limits=OrderedDict()
    async def auth(request,check_membership=True):
        try: uid=verify_init_data(request.headers.get('X-Telegram-Init-Data',''),token)
        except (ValueError,TypeError,KeyError): raise web.HTTPUnauthorized(text='Open the app inside Telegram')
        if uid!=admin and (setting('maintenance')=='1' or db.execute('SELECT 1 FROM blocked WHERE uid=?',(uid,)).fetchone()): raise web.HTTPForbidden()
        now=time.monotonic(); recent=[t for t in limits.get(uid,[]) if now-t<10]
        if len(recent)>=20: raise web.HTTPTooManyRequests()
        limits[uid]=recent+[now];limits.move_to_end(uid)
        while len(limits)>5000: limits.popitem(last=False)
        if check_membership and join_check:
            ok,missing,error=await join_check(uid)
            if not ok:
                raise web.HTTPForbidden(text=json.dumps({'error':'ابتدا عضو کانال‌های اسپانسر شو.' if not error else 'بررسی عضویت موقتاً ممکن نیست.','join_required':True,'channels':[{'title':row['title'],'url':row['url']} for row in missing]},ensure_ascii=False),content_type='application/json')
        return uid
    def response(data):return web.json_response(data,headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff'})
    async def page(request):
        return web.FileResponse(Path(__file__).with_name('miniapp.html'),headers={'Cache-Control':'no-cache','X-Content-Type-Options':'nosniff','Referrer-Policy':'no-referrer'})
    async def dashboard(request):
        await auth(request); rows,history,_=await fast.dashboard_data()
        return response({'rows':[{'asset':a,'target':b,'price':fmt(q.rate) if q else None,'change':q.change if q else None,'ts':q.ts if q else None,'source':q.source if q else None} for (a,b),q in rows],
          'candles':[{'t':c.ts,'o':float(c.open),'h':float(c.high),'l':float(c.low),'c':float(c.close)} for c in history.candles[-48:]],'interval':history.interval,'chartSource':history.source})
    async def health(request):
        return response({'status':'ok','service':'viper-exchange'})
    async def join_status(request):
        uid=await auth(request,check_membership=False)
        ok,missing,error=await join_check(uid,True) if join_check else (True,[],False)
        return response({'ok':ok,'join_required':not ok,'channels':[{'title':row['title'],'url':row['url']} for row in missing],'error':'بررسی عضویت موقتاً ممکن نیست.' if error else 'ابتدا عضو همه کانال‌های اسپانسر شو.' if not ok else ''})
    async def catalog(request):
        await auth(request)
        query=norm(request.query.get('q',''))[:80]
        kind=request.query.get('kind','all')
        rows=[]
        if kind in ('all','crypto'):
            for code,(cid,names) in sorted(COINS.items()):
                label=names.split('|')[0] or cid.replace('-',' ')
                if not query or query in norm(code+' '+cid+' '+names):
                    rows.append({'code':code,'label':label,'kind':'crypto'})
        if kind in ('all','fiat'):
            for code in sorted(FIAT):
                label='تومان' if code=='IRT' else get_currency_name(code,locale='fa')
                if not query or query in norm(code+' '+label+' '+COUNTRY_ALIASES.get(code,'')):
                    rows.append({'code':code,'label':label,'kind':'fiat'})
        if kind in ('all','asset'):
            for code,(_,label,names,_,_) in sorted(ASSETS.items()):
                if not query or query in norm(code+' '+label+' '+names):
                    rows.append({'code':code,'label':names.split('|')[0],'kind':'asset'})
        rows.sort(key=lambda x:(not norm(x['code']).startswith(query),x['code']))
        try: offset=max(0,min(100000,int(request.query.get('offset','0'))))
        except ValueError: offset=0
        return response({'rows':rows[offset:offset+60],'total':len(rows),'next':offset+60 if offset+60<len(rows) else None})
    async def calc(request):
        await auth(request)
        try:
            data=await request.json(); expr=data['expression']
            if not isinstance(expr,str) or len(expr)>240:raise ValueError()
            return response(await calculate(fast.market,expr))
        except Exception:return web.json_response({'error':'عبارت نامعتبر یا نرخ در دسترس نیست.'},status=400)
    def validated_code(v):
        if not isinstance(v,str) or len(v)>80:raise ValueError('asset')
        r=parse(v)
        if not r or r.amount!=1 or r.target:raise ValueError('asset')
        return r.base
    def amount(v,zero=False):
        if not isinstance(v,str) or len(v)>64:raise ValueError('amount')
        x=D(norm(v).replace(',',''))
        if not x.is_finite() or x<0 or (not zero and x==0) or x>D('1e18'):raise ValueError('amount')
        return str(x)
    async def personal(request):
        uid=await auth(request)
        favorites=db.execute('SELECT base,target FROM favorites WHERE uid=? ORDER BY base',(uid,)).fetchall()
        alerts=db.execute('SELECT id,base,target,direction,threshold FROM alerts WHERE uid=? AND active=1',(uid,)).fetchall()
        holdings=db.execute('SELECT base,amount,cost FROM holdings WHERE uid=?',(uid,)).fetchall()
        async def val(row):
            a,n,c=row
            try:
                q=await asyncio.wait_for(fast.market.cached_rate(a,'IRT'),4)
                value=D(n)*q.rate
                return dict(asset=a,amount=n,cost=c,value=fmt(value),profit=fmt(value-D(c)),ts=q.ts,last_recorded='last recorded; not live' in q.source)
            except Exception:return dict(asset=a,amount=n,cost=c,value=None,profit=None,ts=None)
        return response({'favorites':favorites,'alerts':alerts,'holdings':await asyncio.gather(*(val(r) for r in holdings))})
    async def personal_write(request):
        uid=await auth(request)
        try:
            d=await request.json(); action=d['action']
            with db:
                if action=='favadd':
                    a,b=validated_code(d['base']),validated_code(d['target'])
                    if db.execute('SELECT count(*) FROM favorites WHERE uid=?',(uid,)).fetchone()[0]>=20:raise ValueError()
                    db.execute('INSERT OR IGNORE INTO favorites VALUES (?,?,?)',(uid,a,b))
                elif action=='favdel':
                    db.execute('DELETE FROM favorites WHERE uid=? AND base=? AND target=?',(uid,validated_code(d['base']),validated_code(d['target'])))
                elif action=='alertadd':
                    a,b=validated_code(d['base']),validated_code(d['target'])
                    direction=d['direction'];threshold=amount(d['threshold'])
                    if direction not in ('>','<') or STARS_CODE in (a,b):raise ValueError()
                    if db.execute('SELECT count(*) FROM alerts WHERE uid=? AND active=1',(uid,)).fetchone()[0]>=20 or db.execute('SELECT count(*) FROM alerts WHERE active=1').fetchone()[0]>=500:raise ValueError()
                    db.execute('INSERT INTO alerts(uid,base,target,direction,threshold) VALUES (?,?,?,?,?)',(uid,a,b,direction,threshold))
                elif action=='alertdel':
                    if type(d['id']) is not int:raise ValueError()
                    db.execute('DELETE FROM alerts WHERE uid=? AND id=?',(uid,d['id']))
                elif action=='holding':
                    a=validated_code(d['base']);n=amount(d['amount']);cost=amount(d['cost'],True)
                    if db.execute('SELECT count(*) FROM holdings WHERE uid=?',(uid,)).fetchone()[0]>=30 and not db.execute('SELECT 1 FROM holdings WHERE uid=? AND base=?',(uid,a)).fetchone():raise ValueError()
                    db.execute('INSERT OR REPLACE INTO holdings VALUES (?,?,?,?)',(uid,a,n,cost))
                elif action=='holdingdel':
                    db.execute('DELETE FROM holdings WHERE uid=? AND base=?',(uid,validated_code(d['base'])))
                else:raise ValueError()
            return response({'ok':True})
        except (ValueError,TypeError,KeyError,InvalidOperation,OverflowError):
            return web.json_response({'error':'ورودی نامعتبر یا سقف ثبت‌ها.'},status=400)
    async def art_icon(request):
        coords={'BTC':(772,274,858,359),'USDT':(1069,274,1158,359),'USD':(1365,274,1455,359),
                'GOLD18':(766,525,862,604),'EMAMI':(1069,517,1159,607),'BRENT':(1369,516,1458,605),'brand':(72,40,520,155)}
        box=coords.get(request.match_info['name'])
        if not box:raise web.HTTPNotFound()
        def crop():
            source=dashboard_base(fast.art)
            if source is None:return None
            im=source.crop(box);out=BytesIO();im.save(out,format='JPEG',quality=92);return out.getvalue()
        data=await asyncio.to_thread(crop)
        if data is None:raise web.HTTPNotFound()
        return web.Response(body=data,content_type='image/jpeg',headers={'Cache-Control':'public,max-age=300'})
    app.router.add_get('/',page);app.router.add_get('/healthz',health);app.router.add_post('/api/join',join_status);app.router.add_get('/api/catalog',catalog);app.router.add_get('/api/market',dashboard);app.router.add_post('/api/calc',calc);app.router.add_get('/api/personal',personal);app.router.add_post('/api/personal',personal_write);app.router.add_get('/art/{name}',art_icon)
    runner=web.AppRunner(app,access_log=None);await runner.setup()
    try: await web.TCPSite(runner,'127.0.0.1',int(os.getenv('MINIAPP_PORT','8765'))).start()
    except Exception:await runner.cleanup();raise
    return runner
