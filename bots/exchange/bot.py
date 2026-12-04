import asyncio, hashlib, html, logging, os, sqlite3, time, json, secrets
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
text_edit={}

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
        '🎁 <b>گیفت و NFT:</b> هنوز در دسترس نیست.</blockquote>\n\n'
        '<b>چرا ما؟ چون...</b> 🤔\n\n'
        '<blockquote>⚡️ <b>سرعت!</b> استعلام آسان و سریع.\n'
        '🎯 <b>نرخ‌های به‌روز!</b> همراه با منبع و زمان دریافت.\n'
        '📈 <b>نمودار قیمت!</b> روند بازار را بررسی کن.</blockquote>\n\n'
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
    me=await bot.get_me()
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
    if m.chat.type=='private' and m.from_user and m.from_user.id==ADMIN: text_edit.clear()
    await send_welcome(m,bot)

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
