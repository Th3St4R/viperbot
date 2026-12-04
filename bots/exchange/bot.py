import asyncio, hashlib, html, logging, os, sqlite3, time
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import OrderedDict
from dotenv import load_dotenv
load_dotenv()
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (Message, CallbackQuery, InlineQuery, InlineQueryResultArticle,
    InputTextMessageContent, InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile,
    InputMediaPhoto)
from aiogram.exceptions import TelegramBadRequest
import jdatetime
from engine import Market, parse, fmt, Request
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
        f'{emoji("brand","🐍",premium)} <b>{esc(setting("brand",BRAND))}</b>\n'
        '<i>SMART CURRENCY CONVERTER</i>\n\n'
        '<b>به وایپر اکسچنج خوش آمدید!</b>\n\n'
        'دستیار شما برای مشاهده نرخ و تبدیل ارزهای جهانی و دیجیتال.\n\n'
        f'{emoji("money","💱",premium)} <b>چطور استفاده کنیم؟</b>\n'
        'درخواست خود را به فارسی یا انگلیسی بنویسید:\n\n'
        '<blockquote>۱۲ تتر\n۱ دلار بیتکوین\n۱ بیتکوین ریال عربستان\n'
        '۱ میلیون تومان تتر\n100 USD to BTC</blockquote>\n\n'
        f'{emoji("time","⚡",premium)} ساده، سریع و بدون منوهای پیچیده.\n\n'
        '<b>اسپانسر:</b> @viperping'
    )

def welcome_keyboard(username,premium=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [styled_button('نرخ دلار','💵',style='primary',icon='money',premium=premium,callback_data='w:usd'),
         styled_button('نرخ بیتکوین','₿',style='success',icon='coin',premium=premium,callback_data='w:btc')],
        [styled_button('افزودن به گروه','➕',url='https://t.me/'+username+'?startgroup=true')],
        [styled_button('Viper Ping','🐍',icon='brand',premium=premium,url=setting('sponsor',os.getenv('SPONSOR','https://t.me/viperping')))]
    ])

def keyboard(key,username,premium=True):
    return InlineKeyboardMarkup(inline_keyboard=[
        [styled_button(setting('sponsor_text','Viper Ping | سرویس پرسرعت و پایدار'),'🐍',style='success',icon='brand',premium=premium,url=setting('sponsor',os.getenv('SPONSOR','https://t.me/viperping')))],
        [styled_button('به‌روزرسانی','🔄',style='primary',icon='time',premium=premium,callback_data='r:'+key),InlineKeyboardButton(text='پشتیبانی',url=os.getenv('SUPPORT','https://t.me/vipersupp'))],
        [InlineKeyboardButton(text='➕ افزودن به گروه',url='https://t.me/'+username+'?startgroup=true')]
    ])
async def snapshot(req):
    target=req.target or 'IRT'
    q=await market.rate(req.base,target)
    extra=[]
    if not req.target and req.base!='USD':
        try: extra.append(('USD',await market.rate(req.base,'USD')))
        except Exception: pass
    return target,q,extra
def caption(req,target,q,extra,premium=True):
    stamp=jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(q.ts,ZoneInfo('Asia/Tehran'))).strftime('%Y/%m/%d | %H:%M:%S')
    lines=[f'{emoji("coin","💎",premium)} <b>{fmt(req.amount)} {esc(req.base)}</b>',
           f'{emoji("money","💵",premium)} <b>{fmt(req.amount*q.rate)} {esc("تومان" if target=="IRT" else target)}</b>']
    for code,x in extra:
        lines.append(f'💲 {fmt(req.amount*x.rate)} {code}')
    if q.change is not None: lines.append(f'📊 {q.change:+.2f}% | 24h')
    lines.extend([f'{emoji("time","⚡",premium)} {stamp} (زمان نرخ/دریافت)',
                  f'منبع: {esc(q.source)}',
                  'نرخ مرجع یا محاسباتی؛ نه تضمین معامله.' if 'reference' in q.source or 'estimate' in q.source or ' / ' in q.source else '',
                  'Sponsored by Viper Ping'])
    return '\n\n'.join(x for x in lines if x)

async def produce(req):
    async with work:
        target,q,extra=await snapshot(req)
        points=await market.chart(req.base,target)
        pic=await asyncio.to_thread(render,req.base,target,q,points,setting('brand',BRAND))
        return target,q,extra,pic
def remember(req):
    key=hashlib.sha256(str(req).encode()).hexdigest()[:20]
    recent[key]=(req,time.time()); recent.move_to_end(key)
    while len(recent)>2000: recent.popitem(last=False)
    return key

@dp.message(Command('start','help'))
async def start(m:Message,bot:Bot):
    me=await bot.get_me()
    try:
        await m.answer(welcome_text(),parse_mode='HTML',reply_markup=welcome_keyboard(me.username))
    except TelegramBadRequest:
        await m.answer(welcome_text(False),parse_mode='HTML',reply_markup=welcome_keyboard(me.username,False))

@dp.callback_query(F.data.in_({'w:usd','w:btc'}))
async def welcome_quote(c:CallbackQuery,bot:Bot):
    if not isinstance(c.message,Message):
        await c.answer('درخواست خود را در چت ربات بنویسید.',show_alert=True); return
    if not allowed(c.from_user.id):
        await c.answer('کمی صبر کنید'); return
    req=parse('1 USD' if c.data=='w:usd' else '1 BTC')
    if not req:
        await c.answer('لطفاً ارز را در پیام بنویسید.',show_alert=True); return
    await c.answer('در حال دریافت نرخ')
    track(c.from_user.id)
    await send_quote(c.message,bot,req)

@dp.message(Command('admin'))
async def admin(m:Message):
    if not m.from_user or m.from_user.id!=ADMIN or m.chat.type!='private': return
    users=db.execute('SELECT count(*) FROM users').fetchone()[0]
    requests=db.execute('SELECT count(*) FROM requests WHERE ts>?',(time.time()-86400,)).fetchone()[0]
    await m.answer(f'Viper Exchange • Admin\nUsers: {users}\n24h requests: {requests}\n\n/setbrand نام\n/setsponsor https://t.me/...\n/setad متن تبلیغ\n/setemoji brand|coin|money|time ID (0 = reset)\n/emojiid (reply to custom emoji)\n/health')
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
@dp.message(F.text)
async def quote_message(m:Message,bot:Bot):
    req=parse(m.text)
    if not req or not m.from_user or m.from_user.is_bot or not allowed(m.from_user.id): return
    track(m.from_user.id)
    await send_quote(m,bot,req)

async def send_quote(m:Message,bot:Bot,req):
    try:
        target,q,extra,pic=await produce(req)
        me=await bot.get_me(); key=remember(req); kb=keyboard(key,me.username)
        try:
            await m.reply_photo(BufferedInputFile(pic,'viper-rate.png'),caption=caption(req,target,q,extra),parse_mode='HTML',reply_markup=kb)
        except TelegramBadRequest:
            await m.reply_photo(BufferedInputFile(pic,'viper-rate.png'),caption=caption(req,target,q,extra,False),parse_mode='HTML',reply_markup=keyboard(key,me.username,False))
    except Exception as e:
        logging.warning('Quote failed: %s',type(e).__name__)
        await m.reply('⚠️ نرخ معتبر برای این تبدیل در دسترس نیست. کمی بعد دوباره امتحان کنید.')
@dp.callback_query(F.data.startswith('r:'))
async def refresh(c:CallbackQuery,bot:Bot):
    item=recent.get(c.data[2:])
    if not item or time.time()-item[1]>86400 or not c.message:
        await c.answer('درخواست منقضی شده؛ دوباره ارز را بنویسید.',show_alert=True); return
    if not allowed(c.from_user.id): await c.answer('کمی صبر کنید'); return
    await c.answer('در حال بروزرسانی')
    try:
        req=item[0]; target,q,extra,pic=await produce(req); me=await bot.get_me()
        await c.message.edit_media(InputMediaPhoto(media=BufferedInputFile(pic,'rate.png'),caption=caption(req,target,q,extra,False),parse_mode='HTML'),reply_markup=keyboard(c.data[2:],me.username,False))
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
