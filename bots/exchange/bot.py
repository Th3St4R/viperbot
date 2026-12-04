import asyncio, hashlib, html, logging, os, sqlite3, time, json, secrets, re
import httpx
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import OrderedDict
from dotenv import load_dotenv
load_dotenv()
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (Message, CallbackQuery, InlineQuery, InlineQueryResultArticle,
    InputTextMessageContent, InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile,
    InputMediaPhoto, MessageEntity)
from aiogram.exceptions import TelegramBadRequest
import jdatetime
from engine import Market, parse, fmt, Request, ASSETS, COINS, STARS_CODE, History, with_chart_range
from renderer import render

TOKEN=os.environ['BOT_TOKEN']; ADMIN=int(os.environ['ADMIN_ID'])
BRAND=os.getenv('BRAND','Viper Exchange')
DATA=os.getenv('DATA_DIR','data'); os.makedirs(DATA,exist_ok=True)
db=sqlite3.connect(os.path.join(DATA,'bot.sqlite3'))
db.execute('PRAGMA journal_mode=WAL')
db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
db.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, last_seen REAL)')
db.execute('CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, ts REAL)')
db.commit()
market=Market(); dp=Dispatcher()
recent=OrderedDict(); limits=OrderedDict(); work=asyncio.Semaphore(4)
text_edit={}
gift_cache=(0,[])

def setting(k,default=''):
    row=db.execute('SELECT value FROM settings WHERE key=?',(k,)).fetchone()
    return row[0] if row else default
def save(k,v):
    db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(k,v)); db.commit()
def esc(v): return html.escape(str(v))
def emoji(key, fallback, premium=True):
    eid=setting('emoji_'+key)
    return f'<tg-emoji emoji-id="{eid}">{fallback}</tg-emoji>' if premium and eid.isdigit() else fallback
def allowed(uid):
    now=time.monotonic()
    if now-limits.get(uid,0)<2: return False
    limits[uid]=now; limits.move_to_end(uid)
    while len(limits)>10000: limits.popitem(last=False)
    return True
def track(uid):
    db.execute('INSERT OR REPLACE INTO users VALUES (?,?)',(uid,time.time()))
    db.execute('INSERT INTO requests(ts) VALUES (?)',(time.time(),)); db.commit()

def styled_button(text, fallback, *, style=None, icon=None, premium=True, **action):
    eid=setting('emoji_'+icon) if icon and premium else ''
    attrs=dict(action)
    if style: attrs['style']=style
    if eid.isdigit():
        attrs['icon_custom_emoji_id']=eid
    elif fallback:
        text=fallback+' '+text
    return InlineKeyboardButton(text=text,**attrs)

def welcome_text(premium=True):
    return (
        f'{emoji("brand","🐍",premium)} <b>{esc(setting("brand",BRAND))}</b>\n\n'
        '<b>با ما قیمت همه چیز کف دستته. 😎</b>\n\n'
        '<blockquote>💰 <b>ارزهای دیجیتال:</b> از بیت‌کوین و اتریوم...\n'
        '💵 <b>ارز کشورها:</b> دلار، یورو، پوند و...\n'
        '🪙 <b>طلا و سکه:</b> طلا ۱۸ و ۲۴ عیار، سکه، نیم‌سکه و ربع‌سکه.\n'
        '🥈 <b>فلزات گران‌بها:</b> نقره، اونس طلا و نقره، پلاتین و پالادیوم.\n'
        '🎁 <b>Telegram:</b> فهرست گیفت‌ها، اطلاعات NFT و نرخ مرجع Stars در صورت دسترسی.</blockquote>\n\n'
        '<b>چرا ما؟ چون...</b> 🤔\n\n'
        '<blockquote>⚡️ <b>سرعت!</b> استعلام آسان و سریع.\n'
        '🎯 <b>نرخ‌های به‌روز!</b> همراه با منبع و زمان دریافت.\n'
        '📈 <b>نمودار کندلی!</b> با داده واقعی بازار، هر جا تاریخچه معتبر موجود باشد.</blockquote>\n\n'
        '<b>مثلاً بنویس:</b> ۲ گرم طلا، ۱ سکه امامی، ۱۰ تتر، ۱۰۰ استارز\n\n'
        'می‌تونی ربات رو به گروهت اضافه کنی یا توی پیوی ازش استفاده کنی!\n\n'
        'اسپانسر: @viperping'
    )

def text_payload(key,premium=True):
    raw=setting('text_'+key)
    if not raw:
        if key=='welcome': return {'text':welcome_text(premium),'parse_mode':'HTML'}
        return {'text':'Sponsored by Viper Ping'}
    data=json.loads(raw)
    ents=[MessageEntity.model_validate(e) for e in data['entities'] if premium or e['type']!='custom_emoji']
    return {'text':data['text'],'entities':ents}

def text_menu():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text='✏️ ویرایش خوش‌آمدگویی',callback_data='txt:edit:welcome')],
        [InlineKeyboardButton(text='نمایش متن فعلی',callback_data='txt:view:welcome')],
        [InlineKeyboardButton(text='بازگردانی متن پیش‌فرض',callback_data='txt:reset:welcome')],
        [InlineKeyboardButton(text='لغو',callback_data='txt:cancel')]
    ])

def is_admin_private(m):
    return isinstance(m,Message) and m.chat.type=='private' and m.chat.id==ADMIN

async def send_welcome(m,bot,preview=None):
    me=await bot.me()
    try:
        payload=text_payload('welcome') if preview is None else preview
        await m.answer(**payload,reply_markup=welcome_keyboard(me.username))
    except TelegramBadRequest:
        if preview is not None: raise
        await m.answer(**text_payload('welcome',False),reply_markup=welcome_keyboard(me.username,False))

def welcome_keyboard(username,premium=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [styled_button('نرخ دلار','💵',style='primary',icon='money',premium=premium,callback_data='w:usd'),
         styled_button('نرخ بیتکوین','₿',style='success',icon='coin',premium=premium,callback_data='w:btc')],
        [styled_button('طلا ۱۸ عیار','🪙',callback_data='w:gold'),styled_button('سکه امامی','🟡',callback_data='w:coin')],
        [styled_button('گیفت‌های تلگرام','🎁',callback_data='w:gifts'),styled_button('Telegram Stars','⭐',callback_data='w:stars')],
        [styled_button('افزودن به گروه','➕',url='https://t.me/'+username+'?startgroup=true')],
        [styled_button('Viper Ping','🐍',icon='brand',premium=premium,url=setting('sponsor',os.getenv('SPONSOR','https://t.me/viperping')))]
    ])

def keyboard(key,username,premium=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [styled_button(setting('sponsor_text','Viper Ping | سرویس پرسرعت و پایدار'),'🐍',style='success',icon='brand',premium=premium,url=setting('sponsor',os.getenv('SPONSOR','https://t.me/viperping')))],
        [styled_button('به‌روزرسانی','🔄',style='primary',icon='time',premium=premium,callback_data='r:'+key)],
        [InlineKeyboardButton(text='➕ افزودن به گروه',url='https://t.me/'+username+'?startgroup=true')]
    ])
def unit_name(code):
    return {'IRT':'تومان','IRR':'ریال','USD':'دلار','XTR':'Stars'}.get(code,code)

def asset_name(code):
    if code in ASSETS:
        return ASSETS[code][2].split('|')[0]
    return 'Telegram Stars' if code==STARS_CODE else code

async def optional_market(awaitable, timeout, fallback=None):
    try:
        return await asyncio.wait_for(awaitable,timeout)
    except Exception:
        return fallback

async def snapshot(req):
    # USD-native commodities must remain available even if local FX is down.
    target=req.target or ('USD' if req.base in ASSETS and ASSETS[req.base][3]=='USD' else 'IRT')
    secondary='IRT' if target=='USD' else 'USD'
    if not req.target and req.base!='USD':
        q,other=await asyncio.gather(asyncio.wait_for(market.rate(req.base,target),10),
            optional_market(market.rate(req.base,secondary),2.5))
        return target,q,[(secondary,other)] if other is not None else []
    return target,await asyncio.wait_for(market.rate(req.base,target),10),[]

def caption(req,target,q,extra,premium=True):
    stamp=jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(q.ts,ZoneInfo('Asia/Tehran'))).strftime('%Y/%m/%d | %H:%M:%S')
    unit=''
    if req.base in ASSETS:
        unit={'gram':' گرم','coin':' عدد','mesghal':' مثقال','troy_ounce':' اونس تروا','barrel':' بشکه'}.get(ASSETS[req.base][4],'')
    lines=[f'{emoji("coin","💎",premium)} <b>{fmt(req.amount)}{unit} {esc(asset_name(req.base))}</b>','',
           f'{emoji("money","💵",premium)} <b>{fmt(req.amount*q.rate)} {esc(unit_name(target))}</b>']
    for code,x in extra:
        lines.append(f'💲 <b>{fmt(req.amount*x.rate)} {esc(unit_name(code))}</b>')
    if q.change is not None:
        period='جلسه بازار' if q.period=='market session' else '۲۴ ساعت'
        lines.append(f'{"🟢" if q.change>=0 else "🔴"} {q.change:+.2f}%  |  {period}')
    ranges=[]
    for code,x in [(target,q),*extra]:
        if x.high is not None and x.low is not None and x.high>=x.low>0:
            label='جلسه بازار' if x.period=='market session' else 'بازه نمودار' if x.period and 'chart' in x.period else '۲۴ ساعت'
            ranges.append(f'<b>{esc(unit_name(code))}</b> · {label}\n🔺 سقف: <b>{fmt(x.high)}</b>\n🔻 کف: <b>{fmt(x.low)}</b>')
    if ranges:
        lines.extend(['','<blockquote>📊 <b>سقف و کف قیمت هر واحد</b>\n\n'+'\n\n'.join(ranges)+'</blockquote>'])
    lines.extend(['',f'{emoji("time","⚡",premium)} \u2066{stamp}\u2069'])
    if any('estimate' in x.source for _,x in [(target,q),*extra]):
        lines.append('<i>قیمت برآوردی بر اساس تبدیل نرخ‌ها</i>')
    if any('dated purchase' in x.source for _,x in [(target,q),*extra]):
        lines.append('<i>بر اساس آخرین قیمت خرید ثبت‌شده، نه قیمت لحظه‌ای</i>')
    lines.extend(['','اسپانسر: \u2066<a href="https://t.me/viperping"><b>@viperping</b></a>\u2069'])
    return '\n'.join(lines)

async def produce(req):
    async with work:
        target,q,extra=await snapshot(req)
        pairs=[(target,q),*extra]
        histories=await asyncio.gather(*(optional_market(market.chart(req.base,code,x),2.5,History()) for code,x in pairs))
        q=with_chart_range(q,histories[0])
        image_target,image_quote,history=target,q,histories[0]
        if extra:
            code,x=extra[0]
            other=histories[1]
            x=with_chart_range(x,other)
            extra[0]=(code,x)
            if other and (req.base in COINS or not history):
                image_target,image_quote,history=code,x,other
        pic=await asyncio.to_thread(render,req.base,image_target,image_quote,history,setting('brand',BRAND))
        return target,q,extra,pic

def remember(req):
    key=hashlib.sha256(str(req).encode()).hexdigest()[:20]
    recent[key]=(req,time.time()); recent.move_to_end(key)
    while len(recent)>2000: recent.popitem(last=False)
    return key

@dp.message(Command('start','help'))
async def start(m:Message,bot:Bot):
    if m.chat.type=='private' and m.from_user and m.from_user.id==ADMIN: text_edit.clear()
    await send_welcome(m,bot)

@dp.callback_query(F.data.in_({'w:usd','w:btc','w:gold','w:coin'}))
async def welcome_quote(c:CallbackQuery,bot:Bot):
    if not isinstance(c.message,Message):
        await c.answer('درخواست خود را در چت ربات بنویسید.',show_alert=True); return
    if not allowed(c.from_user.id):
        await c.answer('کمی صبر کنید'); return
    req=parse({'w:usd':'1 USD','w:btc':'1 BTC','w:gold':'1 GOLD18','w:coin':'1 EMAMI'}[c.data])
    if not req:
        await c.answer('لطفاً ارز را در پیام بنویسید.',show_alert=True); return
    await c.answer('در حال دریافت نرخ')
    track(c.from_user.id)
    await send_quote(c.message,bot,req)

def gift_button_page(page,n):
    rows=[]
    if page: rows.append(InlineKeyboardButton(text='‹ قبلی',callback_data=f'g:p:{page-1}'))
    if (page+1)*8<n: rows.append(InlineKeyboardButton(text='بعدی ›',callback_data=f'g:p:{page+1}'))
    return InlineKeyboardMarkup(inline_keyboard=([rows] if rows else [])+[
        [InlineKeyboardButton(text='⭐ نرخ مرجع Stars',callback_data='w:stars')],
        [InlineKeyboardButton(text='بازار گیفت‌های کلکسیونی',url='https://fragment.com/gifts')]
    ])

async def gift_catalog(bot,page=0):
    global gift_cache
    if time.monotonic()-gift_cache[0]>120 or not gift_cache[1]:
        available=await bot.get_available_gifts()
        gift_cache=(time.monotonic(),list(available.gifts))
    gifts=gift_cache[1]
    page=max(0,min(page,max(0,(len(gifts)-1)//8)))
    lines=['🎁 <b>گیفت‌های تلگرام</b>','',
           'قیمت رسمی گیفت‌های قابل ارسال با ربات، به Stars.',
           f'تعداد: {len(gifts)}  |  صفحه {page+1} از {max(1,(len(gifts)+7)//8)}','']
    for g in gifts[page*8:(page+1)*8]:
        icon=getattr(g.sticker,'emoji',None) or '🎁'
        label=getattr(g,'title',None) or getattr(g,'name',None) or icon
        if label!=icon: label=icon+' '+str(label)
        lines.append(f'{esc(label)}  ·  <b>{g.star_count:,} ⭐</b>')
        remaining=getattr(g,'remaining_count',None)
        upgrade=getattr(g,'upgrade_star_count',None)
        detail=[]
        if remaining is not None: detail.append(f'موجودی: {remaining:,}')
        if upgrade is not None: detail.append(f'ارتقا: {upgrade:,} Stars')
        if detail: lines.append('  |  '.join(detail))
        lines.append('ID: <code>'+esc(g.id)+'</code>')
        lines.append('')
    if not gifts: lines.append('در حال حاضر گیفتی در دسترس نیست.')
    lines.append('قیمت فروش مجدد NFT با قیمت کاتالوگ فرق دارد.')
    return '\n'.join(lines),gift_button_page(page,len(gifts))

async def send_gifts(m,bot,page=0,edit=False):
    try:
        text,kb=await gift_catalog(bot,page)
        if edit:
            try: await m.edit_text(text,parse_mode='HTML',reply_markup=kb); return
            except TelegramBadRequest: pass
        await m.answer(text,parse_mode='HTML',reply_markup=kb)
    except Exception:
        await m.answer('فهرست رسمی گیفت‌ها فعلاً در دسترس نیست.')

@dp.message(Command('gifts'))
async def gifts_command(m:Message,bot:Bot):
    if m.from_user and allowed(m.from_user.id): await send_gifts(m,bot)

@dp.callback_query(F.data=='w:gifts')
async def gifts_shortcut(c:CallbackQuery,bot:Bot):
    await c.answer()
    if isinstance(c.message,Message) and allowed(c.from_user.id): await send_gifts(c.message,bot)

@dp.callback_query(F.data.startswith('g:p:'))
async def gifts_page(c:CallbackQuery,bot:Bot):
    await c.answer()
    if isinstance(c.message,Message) and allowed(c.from_user.id):
        try: page=int(c.data.rsplit(':',1)[1])
        except ValueError: return
        await send_gifts(c.message,bot,page,True)

async def send_stars(m):
    text='⭐ <b>Telegram Stars</b>\n\nقیمت خرید به بسته، کشور و روش پرداخت بستگی دارد.'
    try:
        q=await market.stars_reference()
        stamp=datetime.fromtimestamp(q.ts,ZoneInfo('UTC')).strftime('%Y-%m-%d')
        text+=f'\n\nآخرین نرخ مشاهده‌شده Fragment: <b>{fmt(q.rate)} USD / Star</b>\nتاریخ مشاهده: {stamp} UTC\n<i>داده مرجع، نه قیمت لحظه‌ای یا نرخ فروش مجدد.</i>'
        if time.time()-q.ts>7*86400: text+='\n⚠️ این مشاهده قدیمی است و در تبدیل ارز استفاده نمی‌شود.'
    except Exception: text+='\n\nنرخ مرجع قابل تأیید فعلاً در دسترس نیست.'
    await m.answer(text,parse_mode='HTML',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='مشاهده قیمت خرید در Fragment',url='https://fragment.com/stars/buy')]]))

@dp.message(Command('stars'))
async def stars_command(m:Message):
    if m.from_user and allowed(m.from_user.id): await send_stars(m)

@dp.callback_query(F.data=='w:stars')
async def stars_shortcut(c:CallbackQuery):
    await c.answer()
    if isinstance(c.message,Message) and allowed(c.from_user.id): await send_stars(c.message)

def nft_slug(text):
    m=re.fullmatch(r'(?:https://t\.me/nft/)?([A-Za-z0-9]{2,80}-[0-9]{1,14})',text.strip(),re.I)
    return m.group(1) if m else None

async def nft_info(m,slug):
    if not slug:
        await m.answer('لینک کامل NFT تلگرام را بفرستید؛ مانند https://t.me/nft/PlushPepe-123'); return
    try:
        async with httpx.AsyncClient(timeout=12,trust_env=False) as client:
            response=await client.post('https://api.telegram.org/bot'+TOKEN+'/getUniqueGift',json={'name':slug})
            data=response.json()
        if not data.get('ok'): raise ValueError('gift lookup failed')
        g=data['result']
        lines=['🎁 <b>'+esc(g.get('base_name',slug))+' #'+esc(g.get('number',''))+'</b>','']
        for field,label in [('model','مدل'),('symbol','نماد'),('backdrop','پس‌زمینه')]:
            obj=g.get(field,{})
            if isinstance(obj,dict):
                val=obj.get('name')
                rarity=obj.get('rarity_per_mille')
                if val: lines.append(label+': '+esc(val)+(f' ({rarity/10:g}%)' if isinstance(rarity,int) else ''))
        lines.extend(['','منبع: Telegram Bot API','قیمت بازار فروش مجدد در این API ارائه نمی‌شود.'])
        await m.answer('\n'.join(lines),parse_mode='HTML',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='مشاهده NFT',url='https://t.me/nft/'+slug)]]))
    except Exception:
        await m.answer('اطلاعات NFT از API رسمی دریافت نشد.',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='باز کردن NFT',url='https://t.me/nft/'+slug)]]))

@dp.message(Command('nft'))
async def nft_command(m:Message):
    if m.from_user and allowed(m.from_user.id):
        await nft_info(m,nft_slug((m.text or '').partition(' ')[2]))

async def collection_lookup(m,query):
    try:
        rows=await market.get('gift-collections','https://raw.githubusercontent.com/gift-club/telegram-gifts-dataset/main/data/gift-collections.json',ttl=3600)
        q=re.sub(r'[^a-z0-9]','',query.lower())
        if not q: raise ValueError('empty search')
        matches=[x for x in rows if q in re.sub(r'[^a-z0-9]','',str(x.get('slug','')).lower()) or q in re.sub(r'[^a-z0-9]','',str(x.get('name','')).lower())][:8]
        if not matches: await m.answer('مجموعه‌ای با این نام پیدا نشد. نام انگلیسی را امتحان کنید.'); return
        lines=['🎁 <b>مجموعه‌های کلکسیونی</b>','اطلاعات ثبت‌شده، نه قیمت لحظه‌ای.','']
        buttons=[]
        for x in matches:
            slug=str(x.get('slug',''))
            if not re.fullmatch(r'[a-z0-9]+',slug): continue
            lines.append(f'<b>{esc(x.get("name",slug))}</b>\nتعداد ثبت‌شده: {esc(x.get("issued","—"))} | {esc(x.get("captured","—"))}')
            buttons.append([InlineKeyboardButton(text=str(x.get('name',slug))[:60],url='https://fragment.com/gifts/'+slug)])
        await m.answer('\n\n'.join(lines),parse_mode='HTML',reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    except Exception: await m.answer('فهرست مجموعه‌ها فعلاً در دسترس نیست.')

@dp.message(Command('admin'))
async def admin(m:Message):
    if not m.from_user or m.from_user.id!=ADMIN or m.chat.type!='private': return
    users=db.execute('SELECT count(*) FROM users').fetchone()[0]
    requests=db.execute('SELECT count(*) FROM requests WHERE ts>?',(time.time()-86400,)).fetchone()[0]
    await m.answer(f'Viper Exchange • Admin\nUsers: {users}\n24h requests: {requests}\n\n/setbrand نام\n/setsponsor https://t.me/...\n/setad متن تبلیغ\n/setemoji brand|coin|money|time ID (0 = reset)\n/emojiid (reply to custom emoji)\n/texts مدیریت متن‌ها\n/health',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='✏️ مدیریت متن‌ها',callback_data='txt:menu')]]))
@dp.message(Command('setbrand','setsponsor','setad','setemoji','emojiid','health'))
async def config(m:Message):
    if not m.from_user or m.from_user.id!=ADMIN or m.chat.type!='private': return
    cmd,_,value=(m.text or '').partition(' '); cmd=cmd.split('@')[0]
    if cmd=='/emojiid':
        src=m.reply_to_message or m
        ids=[e.custom_emoji_id for e in (src.entities or src.caption_entities or []) if e.custom_emoji_id]
        await m.answer('\n'.join(ids) or 'ایموجی پرمیوم را ریپلای کنید.'); return
    if cmd=='/health':
        for name,fn in [('Nobitex',lambda:market.nob('USDT')),('CoinGecko/Kraken',lambda:market.usd('BTC')),('Forex',market.fx)]:
            try: await fn(); await m.answer(name+': OK')
            except Exception: await m.answer(name+': unavailable')
        return
    if cmd=='/setemoji':
        k,_,v=value.partition(' ')
        if k not in ('brand','coin','money','time') or not v.isascii() or not v.isdigit(): await m.answer('Invalid key or ID'); return
        save('emoji_'+k,'' if v=='0' else v)
    elif cmd=='/setsponsor':
        if not value.startswith('https://t.me/') or len(value)>200: await m.answer('Invalid URL'); return
        save('sponsor',value)
    elif cmd in ('/setbrand','/setad'):
        if not 1<=len(value)<=60: await m.answer('1–60 characters'); return
        save('brand' if cmd=='/setbrand' else 'sponsor_text',value)
    await m.answer('✅ ذخیره شد')
@dp.message(Command('texts'))
async def texts(m:Message):
    if not is_admin_private(m) or not m.from_user or m.from_user.id!=ADMIN: return
    text_edit.clear()
    await m.answer('مدیریت متن‌ها\n\nمتن را با قالب‌بندی و ایموجی دلخواه خود در تلگرام ارسال کنید.',reply_markup=text_menu())

@dp.callback_query(F.data.startswith('txt:'))
async def text_action(c:CallbackQuery,bot:Bot):
    if c.from_user.id!=ADMIN or not is_admin_private(c.message):
        await c.answer('دسترسی غیرمجاز',show_alert=True); return
    await c.answer()
    m=c.message; action=c.data
    if action=='txt:menu':
        text_edit.clear()
        await m.answer('مدیریت متن‌ها',reply_markup=text_menu()); return
    if action=='txt:cancel':
        text_edit.clear()
        await m.answer('ویرایش لغو شد.',reply_markup=text_menu()); return
    if action=='txt:view:welcome':
        await send_welcome(m,bot); return
    if action in ('txt:edit:welcome','txt:reset:welcome'):
        nonce=secrets.token_urlsafe(10)
        text_edit.clear()
        text_edit.update({'expires':time.monotonic()+900,'nonce':nonce,'stage':'input' if action.startswith('txt:edit') else 'reset'})
        if text_edit['stage']=='input':
            await m.answer('متن جدید خوش‌آمدگویی را به‌صورت یک پیام بفرستید.\n\nBold، نقل‌قول، لینک و ایموجی پرمیوم را مستقیماً در تلگرام انتخاب کنید.',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='لغو',callback_data='txt:cancel')]]))
        else:
            await m.answer('متن سفارشی حذف و متن پیش‌فرض فعال شود؟',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='تأیید بازگردانی',callback_data='txt:save:'+nonce),InlineKeyboardButton(text='لغو',callback_data='txt:cancel')]]))
        return
    if action.startswith('txt:save:'):
        if (time.monotonic()>text_edit.get('expires',0) or action.split(':')[-1]!=text_edit.get('nonce') or text_edit.get('stage') not in ('preview','reset')):
            await m.answer('این تأیید منقضی شده است. /texts را بزنید.'); return
        value='' if text_edit['stage']=='reset' else json.dumps(text_edit['draft'],ensure_ascii=False)
        save('text_welcome',value)
        text_edit.clear()
        await m.answer('✅ متن ذخیره شد. از این پس در /start نمایش داده می‌شود.',reply_markup=text_menu())

async def capture_text(m,bot):
    if not is_admin_private(m) or not m.from_user or m.from_user.id!=ADMIN or text_edit.get('stage')!='input': return False
    if time.monotonic()>text_edit.get('expires',0):
        text_edit.clear(); await m.answer('زمان ویرایش پایان یافت. /texts را بزنید.'); return True
    if not m.text or not m.text.strip() or len(m.text.encode('utf-16-le'))//2>3500:
        await m.answer('یک پیام متنی حداکثر ۳۵۰۰ کاراکتری بفرستید.'); return True
    # Retain exact offsets (Telegram counts UTF-16), including custom emojis.
    data={'text':m.text,'entities':[e.model_dump(mode='json',exclude_none=True) for e in (m.entities or [])]}
    payload={'text':data['text'],'entities':m.entities or []}
    try:
        await send_welcome(m,bot,preview=payload)
    except TelegramBadRequest:
        await m.answer('تلگرام پیش‌نمایش را نپذیرفت. مجوز ایموجی پرمیوم یا قالب‌بندی را بررسی کنید و متن را دوباره بفرستید.'); return True
    text_edit.update({'draft':data,'stage':'preview'})
    await m.answer('پیش‌نمایش بالا را ذخیره می‌کنید؟',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='✅ ذخیره',callback_data='txt:save:'+text_edit['nonce']),InlineKeyboardButton(text='لغو',callback_data='txt:cancel')]]))
    return True

@dp.message(F.text)
async def quote_message(m:Message,bot:Bot):
    if await capture_text(m,bot): return
    if not m.from_user or m.from_user.is_bot: return
    text=m.text.strip()
    if text in ('گیفت','گیفت های تلگرام','گیفت‌های تلگرام','gifts'):
        if allowed(m.from_user.id): await send_gifts(m,bot)
        return
    if text.lower().startswith('https://t.me/nft/'):
        if allowed(m.from_user.id): await nft_info(m,nft_slug(text))
        return
    if text.lower().startswith(('gift ','گیفت ')):
        if allowed(m.from_user.id): await collection_lookup(m,text.partition(' ')[2])
        return
    req=parse(text)
    if not req or not allowed(m.from_user.id): return
    track(m.from_user.id)
    await send_quote(m,bot,req)

async def send_quote(m:Message,bot:Bot,req):
    try:
        target,q,extra,pic=await produce(req)
        me=await bot.me(); key=remember(req); kb=keyboard(key,me.username)
        try:
            await m.reply_photo(BufferedInputFile(pic,'viper-rate.jpg'),caption=caption(req,target,q,extra),parse_mode='HTML',reply_markup=kb)
        except TelegramBadRequest:
            await m.reply_photo(BufferedInputFile(pic,'viper-rate.jpg'),caption=caption(req,target,q,extra,False),parse_mode='HTML',reply_markup=keyboard(key,me.username,False))
    except Exception as e:
        logging.warning('Quote failed: %s',type(e).__name__)
        if req.base==STARS_CODE or req.target==STARS_CODE:
            await send_stars(m)
        else:
            await m.reply('⚠️ نرخ معتبر برای این تبدیل در دسترس نیست. کمی بعد دوباره امتحان کنید.')
@dp.callback_query(F.data.startswith('r:'))
async def refresh(c:CallbackQuery,bot:Bot):
    item=recent.get(c.data[2:])
    if not item or time.time()-item[1]>86400 or not c.message:
        await c.answer('درخواست منقضی شده؛ دوباره ارز را بنویسید.',show_alert=True); return
    if not allowed(c.from_user.id): await c.answer('کمی صبر کنید'); return
    await c.answer('در حال بروزرسانی')
    try:
        req=item[0]; target,q,extra,pic=await produce(req); me=await bot.me()
        await c.message.edit_media(InputMediaPhoto(media=BufferedInputFile(pic,'rate.jpg'),caption=caption(req,target,q,extra,False),parse_mode='HTML'),reply_markup=keyboard(c.data[2:],me.username,False))
    except Exception as e: logging.warning('Refresh failed: %s',type(e).__name__)
@dp.inline_query()
async def inline(i:InlineQuery):
    req=parse(i.query)
    if not req or not allowed(i.from_user.id): await i.answer([],cache_time=1,is_personal=True); return
    try:
        target,q,extra=await snapshot(req)
        await i.answer([InlineQueryResultArticle(id=hashlib.sha256(i.query.encode()).hexdigest()[:32],title=f'{fmt(req.amount)} {req.base} = {fmt(req.amount*q.rate)} {target}',input_message_content=InputTextMessageContent(message_text=caption(req,target,q,extra,False),parse_mode='HTML'))],cache_time=10,is_personal=True)
    except Exception: await i.answer([],cache_time=1,is_personal=True)
async def catalog_loop():
    while True:
        try: await market.catalog()
        except Exception as e: logging.warning('Catalog unavailable: %s',type(e).__name__)
        await asyncio.sleep(3600)
async def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    bot=Bot(TOKEN); task=asyncio.create_task(catalog_loop())
    try: await dp.start_polling(bot,allowed_updates=dp.resolve_used_update_types())
    finally:
        task.cancel(); await asyncio.gather(task,return_exceptions=True); await market.close(); db.close()
if __name__=='__main__': asyncio.run(main())
