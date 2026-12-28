import asyncio, hashlib, html, logging, os, sqlite3, time, json, secrets, re
from pathlib import Path
from io import BytesIO
from decimal import Decimal, InvalidOperation
import httpx
from datetime import datetime
from zoneinfo import ZoneInfo
from collections import OrderedDict
from contextvars import ContextVar
from dotenv import load_dotenv
load_dotenv()
from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (Message, CallbackQuery, InlineQuery, InlineQueryResultArticle, InlineQueryResultCachedPhoto,
    InputTextMessageContent, InlineKeyboardMarkup, InlineKeyboardButton, BufferedInputFile,
    InputMediaPhoto, MessageEntity, WebAppInfo, ChatMemberUpdated, FSInputFile)
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.utils.text_decorations import html_decoration
from urllib.parse import urlsplit
import jdatetime
from babel.numbers import get_currency_name
from engine import Market, parse, norm, fmt, fmt_amount, fmt_rate, readable_unit_rate, Request, ASSETS, COINS, FIAT, STARS_CODE, History, with_chart_range, card_range_24h
from renderer import render
from assets.market_plus import FastMarket, calculate, smart_parse, start_web
from assets.sponsor_gate import SponsorGate, channel_info, MAX_CHANNELS, private_event
from assets.backup import prepare_assets, create_backup, backup_files, SEND_LIMIT

TOKEN=os.environ['BOT_TOKEN']; ADMIN=int(os.environ['ADMIN_ID'])
BRAND=os.getenv('BRAND','Viper Exchange')
DATA=os.getenv('DATA_DIR','data'); os.makedirs(DATA,exist_ok=True)
db=sqlite3.connect(os.path.join(DATA,'bot.sqlite3'))
db.execute('PRAGMA journal_mode=WAL')
db.execute('CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
db.execute('CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, last_seen REAL)')
db.execute('CREATE TABLE IF NOT EXISTS requests (id INTEGER PRIMARY KEY, ts REAL)')
db.execute('CREATE TABLE IF NOT EXISTS favorites (uid INTEGER, base TEXT, target TEXT, PRIMARY KEY(uid,base,target))')
db.execute('CREATE TABLE IF NOT EXISTS alerts (id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER, base TEXT, target TEXT, direction TEXT, threshold TEXT, active INTEGER DEFAULT 1)')
db.execute('CREATE TABLE IF NOT EXISTS holdings (uid INTEGER, base TEXT, amount TEXT, cost TEXT, PRIMARY KEY(uid,base))')
db.execute('CREATE TABLE IF NOT EXISTS channels (chat TEXT PRIMARY KEY, pairs TEXT, minutes INTEGER, next_at REAL)')
db.execute('CREATE TABLE IF NOT EXISTS blocked (uid INTEGER PRIMARY KEY)')
db.execute('CREATE TABLE IF NOT EXISTS market_usage (base TEXT PRIMARY KEY, hits INTEGER NOT NULL)')
db.commit()
market=Market(); dp=Dispatcher()
photo_cache=OrderedDict()
broadcast_task=None
latency=[]
ui_state=OrderedDict()
recent=OrderedDict(); limits=OrderedDict(); work=asyncio.Semaphore(4)
quote_wait_notices=OrderedDict()
text_edit={}
gift_cache=(0,[])

def setting(k,default=''):
    row=db.execute('SELECT value FROM settings WHERE key=?',(k,)).fetchone()
    return row[0] if row else default
def save(k,v):
    db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',(k,v)); db.commit()
def esc(v): return html.escape(str(v))
fast_market=FastMarket(market,lambda:setting('brand',BRAND),prepare_assets(DATA)/'dashboard-template.jpg')
backup_lock=asyncio.Lock()
def emoji(key, fallback, premium=True):
    eid=setting('emoji_'+key)
    return f'<tg-emoji emoji-id="{eid}">{fallback}</tg-emoji>' if premium and eid.isdigit() else fallback
def allowed(uid):
    if uid!=ADMIN and (setting('maintenance')=='1' or db.execute('SELECT 1 FROM blocked WHERE uid=?',(uid,)).fetchone()): return False
    now=time.monotonic()
    if now-limits.get(uid,0)<2: return False
    limits[uid]=now; limits.move_to_end(uid)
    while len(limits)>10000: limits.popitem(last=False)
    return True
def track(uid,req=None):
    db.execute('INSERT OR REPLACE INTO users VALUES (?,?)',(uid,time.time()))
    db.execute('INSERT INTO requests(ts) VALUES (?)',(time.time(),))
    if req: db.execute('INSERT INTO market_usage VALUES (?,1) ON CONFLICT(base) DO UPDATE SET hits=hits+1',(req.base,))
    db.commit()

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
        '✨ <b>دنیای بازار، توی جیبته!</b>\n'
        '⚡️ فقط اسم ارز یا مقدار دلخواهت رو تایپ کن.\n\n'
        '<blockquote>💎 <b>ارزهای دیجیتال</b> | بیت‌کوین، تتر، اتریوم\n'
        '💵 <b>ارزهای جهانی</b> | دلار، یورو، پوند و...\n'
        '🪙 <b>طلا و سکه</b> | ۱۸ و ۲۴ عیار، آب‌شده، امامی، نیم‌سکه\n'
        '🥈 <b>فلزات گران‌بها</b> | نقره، اونس طلا\n'
        '🛢️ <b>انرژی</b> | نفت برنت</blockquote>\n\n'
        '⌨️ <b>مثلاً بنویس:</b>\n'
        '💸 دلار\n'
        '🔄 ۱ بیت‌کوین تومان\n'
        '💰 ۱۰۰۰۰۰۰ تومان تتر\n'
        '🟡 ۲ گرم طلا\n\n'
        '📊 <b>امکانات بازار:</b> علاقه‌مندی‌ها، هشدار قیمت، سبد دارایی و نمودار.\n'
        '⚡ برای بنر وضعیت بازار فقط «بازار» رو بنویس.\n'
        '📚 برای آشنایی با همه امکانات، دکمه راهنما رو بزن.\n'
        '👥 ربات رو به گروهت اضافه کن و با دوستانت استفاده کن!\n\n'
        '🐍 <b>اسپانسر:</b> @viperping'
    )

def text_payload(key,premium=True):
    raw=setting('text_'+key)
    if not raw:
        if key=='welcome': return {'text':welcome_text(premium),'parse_mode':'HTML'}
        return {'text':'Sponsored by Viper Ping'}
    data=json.loads(raw)
    ents=[MessageEntity.model_validate(e) for e in data['entities'] if premium or e['type']!='custom_emoji']
    return {'text':data['text'],'entities':ents}


# Appearance editor: existing settings/database are retained.
FIELDS={
 'welcome':('خوش‌آمدگویی',''),
 'join_required':('متن عضویت اجباری','🔒 <b>عضویت در کانال‌های اسپانسر</b>\n\nبرای استفاده از ربات در پیوی، ابتدا در تمام کانال‌های زیر عضو شو و سپس «بررسی عضویت» را بزن.'),
 'join_verified':('تأیید عضویت','✅ عضویتت تأیید شد! حالا درخواستت رو دوباره بفرست.'),
 'join_unavailable':('خطای بررسی عضویت','⚠️ بررسی عضویت فعلاً ممکن نیست؛ کمی بعد دوباره امتحان کن.'),

 'help':('راهنمای جامع ربات',
    '📚 <b>راهنمای Viper Exchange</b>\n\n'
    '💎 <b>۱. استعلام قیمت</b>\n'
    'فقط نام ارز، فلز یا کالا را بنویس؛ مثلاً:\n'
    '• تتر، دوج، اتر، ترون، بیت‌کوین\n'
    '• دلار، یورو، درهم، لیر، ریال عربستان\n'
    '• طلای ۱۸ و ۲۴ عیار، آب‌شده نقدی، سکه، نقره، نفت\n\n'
    '🔄 <b>۲. تبدیل ارز و مقدار</b>\n'
    '• <code>۱ بیت‌کوین تومان</code>\n'
    '• <code>۱۰۰ دلار تتر</code>\n'
    '• <code>۱۰۰۰۰۰۰ تومان تتر</code>\n'
    '• <code>۲ گرم طلا</code>\n'
    '• <code>۲ گرم طلای ۲۴ عیار</code>\n'
    '• <code>۳ مثقال آب شده</code>\n\n'
    '🧮 <b>۳. ماشین‌حساب هوشمند</b>\n'
    'بدون ورود به منو، مستقیم تایپ کن:\n'
    '• <code>100 تتر + 200 تتر</code>\n'
    '• <code>2 سکه + 3 سکه</code>\n'
    '• <code>100 دلار + 20 تتر به تومان</code>\n'
    '• <code>2 BTC - 500 USD به تومان</code>\n'
    'جمع ارزی و معادل تومان در صورت وجود نرخ نمایش داده می‌شوند.\n\n'
    '📊 <b>۴. داشبورد بازار</b>\n'
    '<code>بازار</code> برای ارزهای بازار ایران، طلا، سکه، نقره و نفت؛ <code>کریپتو</code> برای قیمت دلاری ۹ رمزارز.\n\n'
    '⭐ <b>۵. امکانات بازار</b>\n'
    'از منوی اصلی وارد امکانات بازار شو:\n'
    '• ⭐ ارزهای منتخب: فهرست شخصی قیمت‌ها\n'
    '• 🔔 هشدار قیمت: اعلان رسیدن به قیمت هدف\n'
    '• 💼 سبد دارایی: ارزش دارایی و سود و زیان ثبت‌شده\n'
    '• 📈 نمودار: انتخاب ارز و تایم‌فریم در صورت وجود داده\n\n'
    '📱 <b>۶. Mini App</b>\n'
    'در صورت فعال بودن، از دکمه مینی‌اپ به بازار، جست‌وجوی ارز، ماشین‌حساب، هشدارها و سبد دارایی دسترسی داری.\n\n'
    '👥 <b>۷. استفاده در گروه و Inline</b>\n'
    'ربات را به گروه اضافه کن و در صورت فعال بودن دریافت پیام‌های معمولی، نام ارز یا بازار را تایپ کن. در چت‌های دیگر نیز می‌توانی نام کاربری ربات و عبارت تبدیل را در حالت Inline بنویسی.\n\n'
    '🕒 برای ساعت تهران و تاریخ شمسی و میلادی، «تاریخ» را بنویس.\n\n'
    '🕒 نرخ‌ها و نمودارها به داده معتبر منابع وابسته‌اند؛ علامت ≈ یعنی نرخ برآوردی.\n'
    '🐍 <b>@viperping</b>'),
 'date_message':('ساعت و تاریخ',
    '{emoji} <b>ساعت و تاریخ :</b>\n\n'
    '{clock} <b>ساعت :</b> {local_time}\n\n'
    '🗓 <b>تاریخ :</b> {jalali_date}\n'
    '📅 <b>Date :</b> {gregorian_date}\n\n'
    '⏳ <b>روزهای سپری‌شده :</b> {passed_days} روز ({passed_pct} درصد)\n'
    '⌛ <b>روزهای باقی‌مانده :</b> {remaining_days} روز ({remaining_pct} درصد)'),
 'dashboard_caption':('کپشن بازار ایران','📊 <b>Viper Exchange | بازار ایران</b>'),
 'crypto_caption':('کپشن داشبورد کریپتو','💎 <b>Viper Exchange | بازار رمزارزها</b>'),
 'dashboard_error':('خطای داشبورد','⚠️ داشبورد فعلاً در دسترس نیست.'),

 'favorites':('ارزهای منتخب','⭐ <b>ارزهای منتخب</b>\n{content}'),
 'alerts':('هشدارهای قیمت','🔔 <b>هشدارهای قیمت</b>\n{content}'),
 'alert_hit':('اعلان قیمت','🔔 {base}/{target}\nقیمت: {price}\nآستانه: {threshold}\nزمان داده: {time}\nمنبع: {source}'),
 'portfolio':('سبد دارایی','💼 <b>سبد دارایی (تومان)</b>\n{content}'),
 'channel_post':('گزارش کانال','📊 <b>قیمت بازار</b>\n{content}\n\n@viperping'),
 'maintenance':('حالت تعمیرات','ربات موقتاً در حال به‌روزرسانی است.'),

 'quote':('قالب کامل قیمت','{header}\n\n{prices}\n{change}\n\n{ranges}\n\n{clock}'),
 'header':('عنوان ارز','{emoji} <b>{amount} {asset} :</b>'),
 'price':('قیمت اصلی','{emoji} {approx}<b>{price}</b> {unit}'),
 'extra':('قیمت دوم','{emoji} {approx}<b>{price}</b> {unit}'),
 'change':('درصد تغییر','{direction} <b>{change}</b>'),
 'range':('سقف و کف','{emoji} <b>{high} / {low}</b> {unit}'),
 'ranges':('بخش سقف و کف','<blockquote>{emoji} <b>High &amp; Low</b> {end_emoji}\n\n{content}</blockquote>'),
 'clock':('تاریخ و ساعت','{emoji} \u2066{time}\u2069'),
 'estimate':('توضیح نرخ برآوردی','<i>قیمت برآوردی بر اساس تبدیل نرخ‌ها</i>'),
 'dated':('توضیح نرخ ثبت‌شده','<i>بر اساس آخرین قیمت خرید ثبت‌شده، نه قیمت لحظه‌ای</i>'),
 'sponsor':('اسپانسر','اسپانسر: \u2066<a href="https://t.me/viperping"><b>@viperping</b></a>\u2069'),
 'quote_error':('خطای استعلام','⚠️ نرخ معتبر برای این تبدیل در دسترس نیست. کمی بعد دوباره امتحان کنید.'),
 'expired':('درخواست منقضی','درخواست منقضی شده؛ دوباره ارز را بنویسید.'),
 'wait':('محدودیت درخواست','کمی صبر کنید'),
 'loading':('در حال دریافت','در حال دریافت نرخ'),
 'refreshing':('در حال به‌روزرسانی','در حال بروزرسانی'),
 'invalid_quote':('درخواست نامعتبر','لطفاً ارز را در پیام بنویسید.'),
 'private_quote':('درخواست در چت','درخواست خود را در چت ربات بنویسید.'),
 'gifts':('پیام گیفت‌ها','{content}'),
 'gift_title':('عنوان گیفت‌ها','🎁 <b>گیفت‌های تلگرام</b>'),
 'gift_intro':('توضیح گیفت‌ها','قیمت رسمی گیفت‌های قابل ارسال با ربات، به Stars.'),
 'gift_page':('صفحه گیفت‌ها','تعداد: {count} | صفحه {page} از {pages}'),
 'gift_empty':('گیفت موجود نیست','در حال حاضر گیفتی در دسترس نیست.'),
 'gift_footer':('پاورقی گیفت‌ها','قیمت فروش مجدد NFT با قیمت کاتالوگ فرق دارد.'),
 'gift_item':('قیمت هر گیفت','{name} · <b>{price} ⭐</b>'),
 'gift_remaining':('موجودی گیفت','موجودی: {count}'),
 'gift_upgrade':('ارتقای گیفت','ارتقا: {price} Stars'),
 'gift_id':('شناسه گیفت','ID: <code>{id}</code>'),
 'gifts_error':('خطای گیفت‌ها','فهرست رسمی گیفت‌ها فعلاً در دسترس نیست.'),
 'stars':('پیام استارز','{content}'),
 'nft':('پیام NFT','{content}'),
 'nft_title':('عنوان NFT','🎁 <b>{name} #{number}</b>'),
 'nft_model':('مدل NFT','مدل: {value}{rarity}'),
 'nft_symbol':('نماد NFT','نماد: {value}{rarity}'),
 'nft_backdrop':('پس‌زمینه NFT','پس‌زمینه: {value}{rarity}'),
 'nft_source':('منبع NFT','منبع: Telegram Bot API'),
 'nft_footer':('پاورقی NFT','قیمت بازار فروش مجدد در این API ارائه نمی‌شود.'),
 'nft_help':('راهنمای NFT','لینک کامل NFT تلگرام را بفرستید؛ مانند https://t.me/nft/PlushPepe-123'),
 'nft_error':('خطای NFT','اطلاعات NFT از API رسمی دریافت نشد.'),
 'collections':('پیام مجموعه‌ها','{content}'),
 'collection_title':('عنوان مجموعه‌ها','🎁 <b>مجموعه‌های کلکسیونی</b>'),
 'collection_intro':('توضیح مجموعه‌ها','اطلاعات ثبت‌شده، نه قیمت لحظه‌ای.'),
 'collection_item':('اطلاعات هر مجموعه','<b>{name}</b>\nتعداد ثبت‌شده: {issued} | تعداد گرفته‌شده: {captured}'),
 'inline_title':('عنوان جست‌وجوی Inline','{amount} {asset} = {price} {unit}'),
 'collections_empty':('مجموعه پیدا نشد','مجموعه‌ای با این نام پیدا نشد. نام انگلیسی را امتحان کنید.'),
 'collections_error':('خطای مجموعه‌ها','فهرست مجموعه‌ها فعلاً در دسترس نیست.'),
}
TOKENS=re.compile(r'\{([a-z_]+)\}')
CAPTION_KEYS=('dashboard_caption','crypto_caption','quote','channel_post')

def tmpl(key,values=None,premium=True,draft=None,defaults=False):
    raw=setting('text_'+key) if not defaults else ''
    data=draft if draft is not None else json.loads(raw) if raw else None
    if key in CAPTION_KEYS and data is not None:
        data=clean_dashboard_caption(data)
        if not data['text'].strip():data=None
    if data is not None:
        entities=[MessageEntity.model_validate(e) for e in data['entities'] if premium or e['type']!='custom_emoji']
        text=html_decoration.unparse(data['text'],entities).replace('emoji_id=', 'emoji-id=')
    else: text=FIELDS[key][1]
    values=values or {}
    return ''.join(p if p.startswith('<') else TOKENS.sub(lambda m:values.get(m[1],m[0]),p) for p in re.split(r'(<[^>]*>)',text))
def plain(key):
    raw=setting('text_'+key)
    return (json.loads(raw)['text'] if raw else FIELDS[key][1])[:200]
def custom_data(m):
    for e in m.entities or []:
        if e.custom_emoji_id:
            fallback=m.text.encode('utf-16-le')[e.offset*2:(e.offset+e.length)*2].decode('utf-16-le')
            return {'id':e.custom_emoji_id,'fallback':fallback,'offset':e.offset,'length':e.length}
    return None
def button_icon_data(spec):
    eid=spec.get('emoji_id') or (setting('emoji_'+spec['icon']) if spec.get('icon') else '')
    return eid if isinstance(eid,str) and eid.isdigit() else '',spec.get('fallback','')

def button_label_html(spec,premium=True):
    eid,fallback=button_icon_data(spec)
    icon=f'<tg-emoji emoji-id="{eid}">{esc(fallback or "💎")}</tg-emoji>' if premium and eid else esc(fallback)
    return (icon+' ' if icon else '')+esc(spec['label'])

def relabel_button(spec,message):
    """Only the displayed label/icon change. Telegram buttons support one leading custom icon."""
    raw=message.text or ''
    if '\n' in raw or '\r' in raw:raise ValueError('single line')
    custom=custom_data(message)
    label=raw.strip()
    if custom:
        if not str(custom['id']).isdigit():raise ValueError('invalid emoji')
        encoded=raw.encode('utf-16-le')
        start=custom['offset']*2;end=start+custom['length']*2
        if start<0 or end>len(encoded) or end<=start:raise ValueError('invalid emoji span')
        # Other custom emoji remain as their regular Unicode glyphs in the label.
        label=(encoded[:start]+encoded[end:]).decode('utf-16-le').strip()
    if not label or len(label)>60:raise ValueError('label length')
    # Explicitly drop inherited icon linkage when replacing the label.
    return dict(spec,label=label,icon='',emoji_id=custom['id'] if custom else '',fallback=custom['fallback'] if custom else '')

def label_preview(spec,premium=True):
    eid,fallback=button_icon_data(spec)
    attrs={}
    if spec.get('style'):attrs['style']=spec['style']
    label=spec['label']
    if premium and eid:attrs['icon_custom_emoji_id']=eid
    elif fallback:label=fallback+' '+label
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=label,callback_data='txt:noop',**attrs)]])

async def show_current_text(m,key):
    # A standalone message is easy to copy. Keep live placeholders literal,
    # and preserve actual Telegram entities rather than showing stripped HTML.
    try:
        if key=='welcome':await m.answer(**text_payload('welcome'))
        else:await m.answer(tmpl(key),parse_mode='HTML')
    except TelegramBadRequest:
        if key=='welcome':await m.answer(**text_payload('welcome',False))
        else:await m.answer(tmpl(key,premium=False),parse_mode='HTML')
        await m.answer('ℹ️ پیش‌نمایش با ایموجی معمولی؛ تلگرام نمایش ایموجی پرمیوم را نپذیرفت.')

async def show_current_button(m,spec):
    try:await m.answer(button_label_html(spec),parse_mode='HTML')
    except TelegramBadRequest:await m.answer(button_label_html(spec,False),parse_mode='HTML')

def asset_icon(code,premium=True,defaults=False):
    raw='' if defaults else setting('asset_emoji_'+code)
    if not raw and not defaults and code.endswith('_FREE'): raw=setting('asset_emoji_'+code.split('_')[0])
    if not raw: return emoji('coin',{'BTC':'₿','ETH':'💠','USDT':'💵','XTR':'⭐','USD':'💵','IRT':'💰','EUR':'💶','GBP':'💷','BRENT':'🛢️','GOLD18':'🟡','GOLD24':'🟡','MELTED':'🟡','MESGHAL':'🟡','XAU':'🟡','EMAMI':'🪙'}.get(code,'💎'),premium)
    d=json.loads(raw); fallback=esc(d['fallback'])
    return f'<tg-emoji emoji-id="{d["id"]}">{fallback}</tg-emoji>' if premium else fallback
def known_code(code):
    return bool(re.fullmatch(r'[A-Z0-9_]{1,20}',code)) and (code in FIAT or code in COINS or code in ASSETS or code==STARS_CODE)

ASSET_GROUPS={'crypto':'ارز دیجیتال','fiat':'ارز کشورها','market':'طلا، سکه و کالا','other':'استارز و سایر','saved':'ایموجی‌های تنظیم‌شده'}
ASSET_PAGE_SIZE=12

def asset_groups():
    # Build from the same registries used by parse(), including the dynamic
    # CoinGecko catalog, rather than maintaining a second hard-coded list.
    fiat=set(FIAT)
    crypto=set(COINS)-fiat
    market_codes=set(ASSETS)-fiat-crypto
    other={STARS_CODE}-fiat-crypto-market_codes
    all_codes=fiat|crypto|market_codes|other
    return {'crypto':sorted(c for c in crypto if known_code(c)),
            'fiat':sorted(c for c in fiat if known_code(c)),
            'market':sorted(c for c in market_codes if known_code(c)),
            'other':sorted(c for c in other if known_code(c)),
            'saved':sorted(c for c in all_codes if known_code(c) and setting('asset_emoji_'+c))}

def asset_name(code):
    if code in ('IRT','IRR'):return 'تومان ایران' if code=='IRT' else 'ریال ایران'
    if code==STARS_CODE:return 'Telegram Stars'
    if code in FIAT:return get_currency_name(code,locale='fa')
    if code in ASSETS:
        _,name,aliases,_,_=ASSETS[code]
        return aliases.split('|')[0] or name
    if code in COINS:
        cid,aliases=COINS[code]
        return aliases.split('|')[0] or cid.replace('-',' ').title()
    return code

def asset_category_menu():
    groups=asset_groups()
    return menu([[(label+' ('+str(len(groups[k]))+')','txt:assets:'+k+':0')] for k,label in ASSET_GROUPS.items()]
                +[[('🔎 جستجو با نام یا کد','txt:assetsearch')],[('بازگشت','txt:menu')]])

def asset_page(group,page):
    codes=asset_groups()[group]
    last=max(0,(len(codes)-1)//ASSET_PAGE_SIZE)
    page=max(0,min(page,last))
    buttons=[]
    for code in codes[page*ASSET_PAGE_SIZE:(page+1)*ASSET_PAGE_SIZE]:
        raw=setting('asset_emoji_'+code)
        label=('✅ ' if raw else '')+code+' | '+asset_name(code)
        attrs={}
        if raw:
            try:
                data=json.loads(raw)
                if str(data.get('id','')).isdigit():attrs['icon_custom_emoji_id']=str(data['id'])
            except (ValueError,TypeError,AttributeError):pass
        buttons.append([InlineKeyboardButton(text=label[:64],callback_data=f'txt:assetpick:{code}:{group}:{page}',**attrs)])
    nav=[]
    if page:nav.append(InlineKeyboardButton(text='‹ قبلی',callback_data=f'txt:assets:{group}:{page-1}'))
    if page<last:nav.append(InlineKeyboardButton(text='بعدی ›',callback_data=f'txt:assets:{group}:{page+1}'))
    if nav:buttons.append(nav)
    buttons.append([InlineKeyboardButton(text='🔎 جستجو',callback_data='txt:assetsearch'),
                    InlineKeyboardButton(text='بازگشت',callback_data='txt:asset')])
    return f'💎 {ASSET_GROUPS[group]}\nصفحه {page+1} از {last+1} | {len(codes)} ارز\n✅ = ایموجی اختصاصی تنظیم شده',InlineKeyboardMarkup(inline_keyboard=buttons)

async def show_asset_page(m,group,page):
    text,kb=asset_page(group,page)
    try:await m.answer(text,reply_markup=kb)
    except TelegramBadRequest:
        rows=[[b.model_copy(update={'icon_custom_emoji_id':None}) for b in row] for row in kb.inline_keyboard]
        await m.answer(text,reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))

async def choose_asset_emoji(m,code,group='other',page=0):
    if not known_code(code):return
    begin(stage='asset_input',code=code,asset_group=group,asset_page=page)
    controls=menu([[('🗑 حذف ایموجی اختصاصی','txt:assetclear:'+code)],
                   [('بازگشت','txt:assets:'+group+':'+str(page))]])
    try:
        await m.answer(f'<b>{esc(code)} | {esc(asset_name(code))}</b>\n\nایموجی فعلی: {asset_icon(code)}\n\nایموجی پرمیوم جدید را در یک پیام بفرست.',parse_mode='HTML',reply_markup=controls)
    except TelegramBadRequest:
        await m.answer(f'{code} | {asset_name(code)}\nایموجی پرمیوم جدید را بفرست.',reply_markup=controls)

SCOPES={'global':'اسپانسر و افزودن به گروه (سراسری)','common':'دکمه‌های ثابت منوهای عمومی','date':'پیام ساعت و تاریخ','welcome':'منوی شروع','quote':'پیام قیمت','iran_dashboard':'داشبورد بازار ایران','crypto_dashboard':'داشبورد کریپتو','gifts':'گیفت‌ها','stars':'استارز','nft':'NFT','collections':'مجموعه‌ها'}
COMMON_BUTTONS=(
    ('⭐ ارزهای منتخب','w:favorites'),('🔔 هشدار قیمت','w:alerts'),
    ('💼 سبد دارایی','w:portfolio'),('📈 نمودار','w:charts'),
    ('📊 بازار ایران','plus:dash'),('💎 کریپتو','plus:crypto'),
    ('🧮 ماشین حساب','plus:calc'),('🏠 خانه','u:home'),
    ('۱۵ دقیقه','u:chart:15M'),('۳۰ دقیقه','u:chart:30M'),('۱ ساعت','u:chart:1H'),
    ('۴ ساعت','u:chart:4H'),('روزانه','u:chart:1D'),('هفتگی','u:chart:1W'),
    ('بازگشت','w:market'),('لغو','w:market'),
    ('➕ افزودن ارز','u:add:fav'),('🔄 تازه‌سازی','w:favorites'),
    ('➕ هشدار جدید','u:add:alert'),('➕ ثبت / ویرایش دارایی','u:add:holding'),
    ('🔄 تازه‌سازی','w:portfolio'),('✅ حذف','u:confirmdel'),
    ('📈 بیشتر یا مساوی','u:dir:up'),('📉 کمتر یا مساوی','u:dir:down'),
    ('✅ بررسی عضویت','join:check'),('✨ Viper Mini App','miniapp'),
)
BUTTON_COLORS=(('پیش‌فرض',''),('🔵 آبی','primary'),('🟢 سبز','success'),('🔴 قرمز','danger'))

def default_buttons(scope):
    def item(label,action,row,style='',icon='',fallback=''):
        return dict(label=label,action=action,row=row,style=style,icon=icon,fallback=fallback)
    if scope=='global':
        return [item(setting('sponsor_text','Viper Ping'),'sponsor',1,'primary','brand','🐍'),
                item('افزودن به گروه','group',2,fallback='➕')]
    if scope=='common':
        return [dict(item(label,'cb:'+action,i+1),original_label=label) for i,(label,action) in enumerate(COMMON_BUTTONS)]
    if scope=='welcome':
        return [item('امکانات بازار','market',1,'primary',fallback='📊'),
                item('افزودن به گروه','group',2,fallback='➕'),
                item('Viper Ping','sponsor',2,'success','brand','🐍'),item('راهنما','help',1,fallback='📚')]
    if scope=='date':
        return [item(setting('sponsor_text','Viper Ping | سرویس پرسرعت و پایدار'),'sponsor',1,'primary','brand','🐍'),
                item('افزودن به گروه','group',2,fallback='➕')]
    if scope=='quote':
        return [item(setting('sponsor_text','Viper Ping | سرویس پرسرعت و پایدار'),'sponsor',1,'success','brand','🐍'),
                item('به‌روزرسانی','refresh',2,'primary','time','🔄')]
    if scope in ('iran_dashboard','crypto_dashboard'):
        return [item('تازه‌سازی','dashboard_refresh',1,fallback='🔄'),item('بازگشت','market',1)]
    if scope=='gifts':
        return [item('‹ قبلی','prev',1),item('بعدی ›','next',1),item('تبدیل Stars','stars',2,fallback='⭐'),item('بازار گیفت‌های کلکسیونی','url:https://fragment.com/gifts',3)]
    if scope=='stars': return []
    if scope=='nft': return [item('مشاهده NFT','nft',1)]
    if scope=='collections': return [item('{name}','items',1)]
    return []
def compact_welcome_buttons(specs):
    # The four market tools live in one submenu; direct quotes are typed.
    hidden={'favorites','alerts','portfolio','charts','gifts','stars'}
    kept=[dict(b) for b in specs if not b['action'].startswith('quote:') and b['action'] not in hidden]
    market_button=next((b for b in kept if b['action']=='market'),None)
    group=next((b for b in kept if b['action']=='group'),None)
    sponsor=next((b for b in kept if b['action']=='sponsor'),None)
    defaults={b['action']:b for b in default_buttons('welcome')}
    result=[dict(market_button or defaults['market'],row=1)]
    for item in (group,sponsor):
        if item: result.append(dict(item,row=2))
    # Preserve deliberately configured external links and their premium icons.
    for i,item in enumerate(b for b in kept if b['action'] not in ('market','group','sponsor')):
        result.append(dict(item,row=3+i//2))
    return result

def migrate_compact_welcome():
    if setting('welcome_layout_v2')=='1': return
    with db:
        raw=setting('buttons_welcome')
        if raw:
            db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',('welcome_buttons_v1_backup',raw))
            try:
                specs=json.loads(raw)
                if isinstance(specs,list):
                    db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('buttons_welcome',json.dumps(compact_welcome_buttons(specs),ensure_ascii=False)))
            except (ValueError,TypeError,KeyError): pass
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('welcome_layout_v2','1'))

def compact_quote_buttons(specs):
    # Joining a group belongs on the welcome screen, not every price card.
    result=[];seen=set()
    for b in specs:
        action=b['action']
        if action=='group' or action in seen:continue
        seen.add(action)
        result.append(dict(b,row=len(result)+1))
    return result

def migrate_minimal_quote():
    if setting('quote_buttons_v3')=='1':return
    with db:
        raw=setting('buttons_quote')
        if raw:
            db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',('quote_buttons_v2_backup',raw))
            try:
                specs=json.loads(raw)
                if isinstance(specs,list):
                    db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('buttons_quote',json.dumps(compact_quote_buttons(specs),ensure_ascii=False)))
            except (ValueError,TypeError,KeyError):pass
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('quote_buttons_v3','1'))

def dashboard_controls(mode='iran',premium=True):
    return public_keyboard('crypto_dashboard' if mode=='crypto' else 'iran_dashboard',premium=premium)

def add_help_button(specs):
    if any(b['action']=='help' for b in specs):return specs
    preferred=next((b['row'] for b in specs if b['action']=='market'),1)
    if sum(b['row']==preferred for b in specs)>=8:
        preferred=next(i for i in range(1,25) if sum(b['row']==i for b in specs)<8)
    help_spec=next(b for b in default_buttons('welcome') if b['action']=='help')
    return [*specs,dict(help_spec,row=preferred)]

def clean_dashboard_caption(data):
    """Remove only the obsolete source line, remap surviving UTF-16 entities."""
    old=data['text'];segments=[];start=0;new=''
    obsolete='زمان و تغییرات بر اساس داده موجود هر منبع'
    for line in old.splitlines(keepends=True):
        size=len(line.encode('utf-16-le'))//2
        # Old Telegram captions may carry invisible bidi controls and
        # zero-width characters around the sentence or its premium emoji.
        normalized=norm(re.sub(r'[\u061c\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufe0e\ufe0f]','',line))
        if obsolete not in normalized:
            offset=len(new.encode('utf-16-le'))//2
            segments.append((start,start+size,offset))
            new+=line
        start+=size
    if new==old:return data
    new=new.rstrip('\n');end=len(new.encode('utf-16-le'))//2
    entities=[]
    for e in data.get('entities',[]):
        a=e['offset'];z=a+e['length']
        for s,f,o in segments:
            l=max(a,s);h=min(z,f)
            if h<=l:continue
            if e['type']=='custom_emoji' and (l!=a or h!=z):continue
            no=o+l-s;length=min(h-l,end-no)
            if length>0 and (e['type']!='custom_emoji' or length==e['length']):
                entities.append(dict(e,offset=no,length=length))
    return dict(text=new,entities=entities)

def migrate_dashboard_caption():
    # Keep custom text and formatting; only remove the obsolete sentence.
    # Rendering also cleans restored backups, irrespective of migration flags.
    if setting('caption_cleanup_v5')=='1':return
    with db:
        for key in CAPTION_KEYS:
            raw=setting('text_'+key)
            if not raw:continue
            try:
                data=json.loads(raw);clean=clean_dashboard_caption(data)
                if clean!=data:
                    db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',(key+'_v1_backup',raw))
                    value=json.dumps(clean,ensure_ascii=False) if clean['text'].strip() else ''
                    db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('text_'+key,value))
            except (ValueError,TypeError,KeyError,UnicodeError):pass
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('caption_cleanup_v5','1'))

def migrate_help_button():
    if setting('welcome_help_v1')=='1':return
    with db:
        raw=setting('buttons_welcome')
        if raw:
            try:
                specs=json.loads(raw)
                if isinstance(specs,list):
                    db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',('welcome_help_v1_backup',raw))
                    db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('buttons_welcome',json.dumps(add_help_button(specs),ensure_ascii=False)))
            except (ValueError,TypeError,KeyError):pass
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('welcome_help_v1','1'))

def specs_for(scope):
    raw=setting('buttons_'+scope)
    if scope=='global':
        defaults=default_buttons(scope)
        if raw:
            stored=json.loads(raw)
            return [dict(next((v for v in stored if v.get('action')==d['action']),d),row=i+1) for i,d in enumerate(defaults)]
        # Reuse existing customized labels, styles and premium icons without
        # deleting any old per-screen settings. The global editor owns them now.
        candidates=[]
        for name in ('quote','date','welcome'):
            value=setting('buttons_'+name)
            if value:
                try:candidates.extend(json.loads(value))
                except (ValueError,TypeError):pass
        value=setting('quote_buttons_v2_backup')
        if value:
            try:candidates.extend(json.loads(value))
            except (ValueError,TypeError):pass
        return [dict(next((v for v in candidates if v.get('action')==d['action']),d),row=i+1) for i,d in enumerate(defaults)]
    return json.loads(raw) if raw else default_buttons(scope)
def valid_action(action,scope):
    if action.startswith('url:'):
        try:
            u=urlsplit(action[4:])
            return u.scheme=='https' and bool(u.hostname) and not u.username and not u.password and len(action)<=500
        except ValueError: return False
    if action.startswith('quote:'): return known_code(action[6:])
    return action in ('group','sponsor','gifts','stars','favorites','alerts','portfolio','charts','market','help') or (scope=='quote' and action=='refresh') or (scope in ('iran_dashboard','crypto_dashboard') and action=='dashboard_refresh') or (scope=='gifts' and action in ('prev','next')) or (scope=='nft' and action=='nft') or (scope=='collections' and action=='items')
def public_keyboard(scope,username='',premium=True,key='',page=0,count=0,slug='',items=None,specs=None):
    rows={}
    for b in specs_for(scope) if specs is None else specs:
        action=b['action']
        if action.startswith('cb:') and scope=='common': attrs={'callback_data':'txt:noop'}
        elif action.startswith('url:'): attrs={'url':action[4:]}
        elif action.startswith('quote:'): attrs={'callback_data':'q:'+action[6:]}
        elif action=='group' and username: attrs={'url':'https://t.me/'+username+'?startgroup=true'}
        elif action=='sponsor': attrs={'url':setting('sponsor',os.getenv('SPONSOR','https://t.me/viperping'))}
        elif action=='refresh' and key: attrs={'callback_data':'r:'+key}
        elif action=='dashboard_refresh' and scope in ('iran_dashboard','crypto_dashboard'):attrs={'callback_data':'plus:crypto' if scope=='crypto_dashboard' else 'plus:dash'}
        elif action in ('gifts','stars','favorites','alerts','portfolio','charts','market','help'): attrs={'callback_data':'w:'+action}
        elif action=='prev' and page>0: attrs={'callback_data':f'g:p:{page-1}'}
        elif action=='next' and (page+1)*8<count: attrs={'callback_data':f'g:p:{page+1}'}
        elif action=='nft' and slug: attrs={'url':'https://t.me/nft/'+slug}
        elif action=='items': attrs={}
        else: continue
        if b.get('style'): attrs['style']=b['style']
        eid=b.get('emoji_id') or (setting('emoji_'+b['icon']) if b.get('icon') else '')
        label=b['label']
        if premium and eid and eid.isdigit(): attrs['icon_custom_emoji_id']=eid
        elif b.get('fallback'): label=b['fallback']+' '+label
        if action=='items':
            for j,item in enumerate(items or []):
                rows.setdefault((b['row'],j+1),[]).append(InlineKeyboardButton(text=label.replace('{name}',item.text)[:64],url=item.url,**attrs))
        else: rows.setdefault((b['row'],0),[]).append(InlineKeyboardButton(text=label,**attrs))
    return InlineKeyboardMarkup(inline_keyboard=[rows[k] for k in sorted(rows)]) if rows else None

async def public_send(m,key,content='',scope=None,slug='',page=0,count=0,items=None,edit=False,controls=None,result=False):
    username=(await m.bot.me()).username if scope or result else ''
    for premium in (True,False):
        text=tmpl(key,{'content':content},premium)
        # Dynamic content may contain custom emoji from its own editable sections.
        if not premium: text=re.sub(r'</?tg-emoji\b[^>]*>','',text)
        kb=public_keyboard(scope,username,premium,slug=slug,page=page,count=count,items=items) if scope else None
        if controls is not None: kb=controls
        if scope or result:kb=global_button_markup(kb,username,premium,include_footer=result)
        try:
            if edit: return await m.edit_text(text,parse_mode='HTML',reply_markup=kb)
            return await m.answer(text,parse_mode='HTML',reply_markup=kb)
        except TelegramBadRequest as exc:
            if 'message is not modified' in str(exc).lower(): return
            if not premium: raise

def menu(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t,callback_data=a) for t,a in row] for row in rows])

def global_button_markup(markup,username,premium=True,include_footer=True):
    """Add the two shared rows only to actual feature results."""
    footer=public_keyboard('global',username,premium)
    rows=list(footer.inline_keyboard) if footer and include_footer else []
    urls={b.url for row in footer.inline_keyboard for b in row if b.url} if footer else set()
    if isinstance(markup,InlineKeyboardMarkup):
        for row in markup.inline_keyboard:
            kept=[b for b in row if b.url not in urls and not (b.url and b.url.startswith('https://t.me/'+username+'?startgroup='))]
            if kept:rows.append(kept)
    return customize_public_controls(InlineKeyboardMarkup(inline_keyboard=rows),premium) if rows else None

def customize_public_controls(markup,premium=True):
    """Keep button styling independent of the advertising policy."""
    if not isinstance(markup,InlineKeyboardMarkup):return markup
    rows=[]
    overrides={(b['action'][3:],b['original_label']):b for b in specs_for('common')
               if b.get('action','').startswith('cb:') and b.get('original_label')}
    # Only customized static labels should override native style/icon.
    if isinstance(markup,InlineKeyboardMarkup):
        for row in markup.inline_keyboard:
            kept=[]
            for b in row:
                spec=overrides.get((b.callback_data or ('miniapp' if b.web_app else ''),b.text))
                if spec and any(spec.get(k) for k in ('edited','emoji_id','fallback')):
                    eid,fallback=button_icon_data(spec)
                    label=spec['label'] if premium and eid or not fallback else fallback+' '+spec['label']
                    b=b.model_copy(update=dict(text=label,style=spec.get('style') or None,icon_custom_emoji_id=eid if premium and eid else None))
                if not premium and b.icon_custom_emoji_id:b=b.model_copy(update={'icon_custom_emoji_id':None})
                kept.append(b)
            if kept:rows.append(kept)
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None

public_response_context=ContextVar('public_response_context',default=False)

async def public_update_context(handler,event,data):
    # Restrict mandatory advertising to user responses, not admin previews,
    # operational messages, backups, broadcasts, or the private image cache.
    msg=getattr(event,'message',None)
    cb=getattr(event,'callback_query',None)
    inline=getattr(event,'inline_query',None)
    user=getattr(msg or cb or inline,'from_user',None)
    public=bool(user and not user.is_bot)
    if public and user.id==ADMIN and not inline:
        private=(msg or getattr(cb,'message',None))
        if private and private.chat.type=='private':
            action=cb.data or '' if cb else ''
            command=(getattr(msg,'text',None) or '').split(' ',1)[0].split('@')[0]
            admin_cmds={'/admin','/texts','/design','/buttons','/emojis','/setbrand','/setsponsor','/setad','/setemoji','/emojiid','/health','/marketadmin','/maintenance','/block','/unblock','/cache','/warm','/providers','/provider','/channeladd','/channeldel','/channels','/broadcast','/broadcastcancel'}
            admin_action=action.startswith(('a:','txt:','bc:')) or (action.startswith('plus:') and action not in ('plus:calc','plus:dash','plus:dashhd','plus:crypto'))
            admin_flow=(ui_state.get(ADMIN) or {}).get('stage','').startswith('admin_')
            editing=text_edit.get('stage') in ('text_input','asset_code','icon_input','asset_input','button_input','button_label')
            public=not (admin_action or command in admin_cmds or (not cb and command!='/start' and (admin_flow or editing)))
    token=public_response_context.set(public)
    try:return await handler(event,data)
    finally:public_response_context.reset(token)

async def public_response_markup(make_request,bot,method):
    if not public_response_context.get():return await make_request(bot,method)
    kind=getattr(method,'__api_method__','')
    if kind=='answerInlineQuery':
        username=(await bot.me()).username
        results=[v.model_copy(update={'reply_markup':global_button_markup(getattr(v,'reply_markup',None),username,False)}) for v in method.results]
        return await make_request(bot,method.model_copy(update={'results':results}))
    if kind not in ('sendMessage','sendPhoto','sendVideo','sendAnimation','sendAudio','sendDocument','sendVoice','sendSticker','editMessageText','editMessageCaption','editMessageMedia','editMessageReplyMarkup'):
        return await make_request(bot,method)
    old=getattr(method,'reply_markup',None)
    if old is not None and not isinstance(old,InlineKeyboardMarkup):return await make_request(bot,method)
    # Do not advertise above an administrator-only keyboard.
    if old and any((b.callback_data or '').startswith(('txt:','a:','bc:')) for row in old.inline_keyboard for b in row) and kind=='editMessageReplyMarkup':
        return await make_request(bot,method)
    # Ordinary replies, navigation and errors do not acquire advertising.
    # Result senders opt in explicitly via global_button_markup.
    if old is None:return await make_request(bot,method)
    try:kb=customize_public_controls(old)
    except (sqlite3.Error,ValueError,TypeError,KeyError) as exc:
        logging.warning('Button customization unavailable: %s',type(exc).__name__)
        kb=old
    try:return await make_request(bot,method.model_copy(update={'reply_markup':kb}))
    except TelegramBadRequest as exc:
        if 'message is not modified' in str(exc).lower():raise
        if not kb or not any(b.icon_custom_emoji_id for row in kb.inline_keyboard for b in row):raise
        kb=customize_public_controls(old,False)
        return await make_request(bot,method.model_copy(update={'reply_markup':kb}))
def text_menu():
    return menu([[('📝 متن‌ها و قالب قیمت','txt:list:0')],[('📊 کپشن بازار ایران','txt:field:dashboard_caption'),('💎 کپشن کریپتو','txt:field:crypto_caption')],[('🔄 ایموجی‌های تبدیل ارز','txt:pairicons')],[('🎭 ایموجی‌های خروجی قیمت','txt:icons')],[('💎 ایموجی ارزها','txt:asset')],[('🗓 متن تاریخ','txt:field:date_message')],[('🎛 دکمه‌ها','txt:buttons')],[('بازگشت به مدیریت','a:home')]])
def fields_menu(page):
    keys=list(FIELDS); page=max(0,min(page,(len(keys)-1)//8))
    rows=[[(FIELDS[k][0]+(' ✅' if setting('text_'+k) else ''),'txt:field:'+k)] for k in keys[page*8:(page+1)*8]]
    nav=[]
    if page: nav.append(('‹ قبلی','txt:list:'+str(page-1)))
    if (page+1)*8<len(keys): nav.append(('بعدی ›','txt:list:'+str(page+1)))
    if nav: rows.append(nav)
    return menu(rows+[[('بازگشت','txt:menu')]])
def scope_menu():
    return menu([[(label,'txt:scope:'+k)] for k,label in SCOPES.items()]+[[('بازگشت','txt:menu')]])
def buttons_menu(scope):
    rows=[[(str(i+1)+'. '+b['label'][:40],f'txt:button:{scope}:{i}')] for i,b in enumerate(specs_for(scope)) if scope=='global' or b['action'] not in ('sponsor','group')]
    if scope in ('global','common'):
        return menu(rows+[[('پیش‌نمایش','txt:kbpreview:'+scope),('بازگردانی پیش‌فرض','txt:kbreset:'+scope)],[('بازگشت','txt:buttons')]])
    return menu(rows+[[('➕ افزودن','txt:add:'+scope),('پیش‌نمایش','txt:kbpreview:'+scope)],[('بازگردانی پیش‌فرض','txt:kbreset:'+scope)],[('بازگشت','txt:buttons')]])
def begin(**kwargs):
    text_edit.clear(); text_edit.update(expires=time.monotonic()+900,nonce=secrets.token_urlsafe(10),**kwargs)
def confirm():
    return menu([[('✅ ذخیره','txt:save:'+text_edit['nonce']),('لغو','txt:cancel')]])
def sample():
    return dict(**date_snapshot(),emoji='💎',amount='1',asset='BTC',price='100,000',unit='toman',approx='',end_emoji='📉',direction='🟢',change='+2.00%',period='۲۴ ساعت',high='105,000',low='95,000',time='1405/09/13 | 12:00:00',header='💎 <b>1 BTC</b>',prices='💵 <b>100,000</b> toman',ranges='<blockquote>📊 <b>High &amp; Low</b> 📉\n\n💰 105,000 / 95,000 toman</blockquote>',clock='⚡ 12:00:00',notice='',sponsor='اسپانسر: @viperping',content='نمونه داده‌های واقعی اینجا قرار می‌گیرند.',base='BTC',target='IRT',threshold='100,000',source='Sample',count='10',page='1',pages='2',name='Sample',id='123',number='10',value='Sample',rarity=' (5%)',issued='100',captured='50')


def is_admin_private(m):
    return isinstance(m,Message) and m.chat.type=='private' and m.chat.id==ADMIN

async def send_welcome(m,bot,preview=None):
    me=await bot.me()
    def controls(premium=True):
        kb=welcome_keyboard(me.username,premium)
        rows=list(kb.inline_keyboard) if kb else []
        if m.chat.type=='private':
            url=setting('miniapp_url',os.getenv('MINIAPP_URL',''))
            if url.startswith('https://'):
                rows.insert(0,[InlineKeyboardButton(text='✨ Viper Mini App',web_app=WebAppInfo(url=url),style='primary')])
            if not any(b.callback_data=='w:market' for row in rows for b in row):
                rows.append([InlineKeyboardButton(text='📊 امکانات بازار',callback_data='w:market')])
            if m.chat.id==ADMIN:
                rows.append([InlineKeyboardButton(text='⚙️ پنل مدیریت',callback_data='a:home')])
        return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    try:
        payload=text_payload('welcome') if preview is None else preview
        await m.answer(**payload,reply_markup=controls())
    except TelegramBadRequest:
        if preview is not None: raise
        await m.answer(**text_payload('welcome',False),reply_markup=controls(False))

def welcome_keyboard(username,premium=True):
    return global_button_markup(public_keyboard('welcome',username,premium),username,premium,include_footer=False)

def keyboard(key,username,premium=True):
    return global_button_markup(public_keyboard('quote',username,premium,key=key),username,premium)

def unit_name(code):
    return {'IRT':'toman','IRR':'rial','USD':'dollar','XTR':'Stars'}.get(code,code)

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
    target=req.target or default_target(req.base)
    secondary='IRT' if target=='USD' else 'USD'
    if not req.target and req.base!='USD':
        q,other=await asyncio.gather(optional_market(market.cached_rate(req.base,target),8),
            optional_market(market.cached_rate(req.base,secondary),8))
        if q is None:
            if other is None:raise ValueError('both market quotes unavailable')
            return secondary,other,[]
        return target,q,[(secondary,other)] if other is not None else []
    return target,await asyncio.wait_for(market.cached_rate(req.base,target),10),[]

# Upgrade the existing quote templates once; retain old values for recovery.
QUOTE_CAPTION_KEYS=('quote','header','price','extra','change','range','ranges','clock','estimate','dated','sponsor')
def migrate_compact_caption():
    if setting('caption_layout_v2')=='1': return
    with db:
        old={k:setting('text_'+k) for k in QUOTE_CAPTION_KEYS if setting('text_'+k)}
        if old:
            db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',('caption_layout_v1_backup',json.dumps(old,ensure_ascii=False)))
        # Retain premium icons embedded in the old individual templates.
        for key in ('header','price','extra','change','range','ranges','clock'):
            try:
                data=json.loads(old.get(key,'{}'))
                for e in data.get('entities',[]):
                    if e.get('type')!='custom_emoji' or not str(e.get('custom_emoji_id','')).isdigit(): continue
                    raw=data['text'].encode('utf-16-le')
                    fallback=raw[e['offset']*2:(e['offset']+e['length'])*2].decode('utf-16-le')
                    db.execute('INSERT OR IGNORE INTO settings VALUES (?,?)',('compact_icon_'+key,json.dumps({'id':e['custom_emoji_id'],'fallback':fallback},ensure_ascii=False)))
                    break
            except (ValueError,TypeError,KeyError,UnicodeError): pass
        db.executemany('DELETE FROM settings WHERE key=?',[('text_'+k,) for k in QUOTE_CAPTION_KEYS])
        db.execute('INSERT OR REPLACE INTO settings VALUES (?,?)',('caption_layout_v2','1'))

OUTPUT_ICONS={
    'header':'عنوان همه ارزها','price':'قیمت اصلی','extra':'قیمت دوم',
    'up':'صعود','down':'نزول','ranges':'شروع High & Low',
    'end':'پایان High & Low','main_range':'سقف و کف اصلی',
    'extra_range':'سقف و کف دوم','clock':'تاریخ و ساعت','rate':'نرخ واحد',
    'swap':'فلش تبدیل','worth':'ارزش معادل',
    'global':'نرخ جهانی','cash':'دلار نقدی','recorded':'نرخ ثبت‌شده',
}

PAIR_ICONS={'swap':'فلش تبدیل','worth':'ارزش معادل','pairusd':'دلار','pairirt':'تومان','pairclock':'تاریخ و ساعت'}
ICON_LABELS={**OUTPUT_ICONS,**PAIR_ICONS}

async def show_pair_icons(m):
    items=[(title,'txt:icon:'+key) for key,title in PAIR_ICONS.items()]
    rows=[items[i:i+2] for i in range(0,len(items),2)]
    rows.extend([[('💎 لوگوی ارز مبدأ و مقصد','txt:asset')],[('بازگشت','txt:menu')]])
    def render(premium):
        lines=['<b>ایموجی‌های فعلی تبدیل ارز</b>','']
        lines.extend(sample_icon(k,premium)+'  '+title for k,title in PAIR_ICONS.items())
        lines.append('\nبرای تغییر، بخش موردنظر رو انتخاب کن.')
        return '\n'.join(lines)
    await icon_message(m,render,menu(rows))

def sample_icon(slot,premium=True,reset=False):
    if slot in ('pairusd','pairirt','pairclock'):
        original={'pairusd':'extra','pairirt':'price','pairclock':'clock'}[slot]
        fallback=sample_icon(original,premium)
    elif slot=='header':
        fallback=asset_icon('USDT',premium)
        if not setting('asset_emoji_USDT'): fallback=compact_icon('header',fallback,premium)
    elif slot in ('price','extra','main_range','extra_range'):
        code='IRT' if slot in ('price','main_range') else 'USD'
        fallback=currency_icon(code,'range' if slot.endswith('_range') else slot,premium)
    elif slot=='clock':
        fallback=compact_icon('clock',emoji('time','⚡',premium),premium)
    elif slot=='ranges':
        fallback=compact_icon('ranges','📊',premium)
    else:
        fallback={'swap':'🔄','worth':'💰','up':'🟢','down':'🔴','end':'📉','rate':'↔️','global':'🌐','cash':'💵','recorded':'🕒'}[slot]
    return fallback if reset else compact_icon('output_'+slot,fallback,premium)

async def icon_message(m,render,controls):
    try: await m.answer(render(True),parse_mode='HTML',reply_markup=controls)
    except TelegramBadRequest:
        await m.answer(render(False)+'\nنمایش با ایموجی معمولی',parse_mode='HTML',reply_markup=controls)

async def show_output_icons(m):
    items=[(label,'txt:icon:'+slot) for slot,label in OUTPUT_ICONS.items()]
    rows=[items[i:i+2] for i in range(0,len(items),2)]
    rows.extend([[('💎 ایموجی اختصاصی هر ارز','txt:asset')],[('بازگشت','txt:menu')]])
    def render(premium):
        lines=['<b>ایموجی‌های فعلی خروجی قیمت</b>','نمونه تتر با قیمت اصلی تومان و قیمت دوم دلار','']
        lines.extend(sample_icon(k,premium)+'  '+esc(label) for k,label in OUTPUT_ICONS.items())
        lines.append('\nبرای تغییر، ردیف رو انتخاب کن. تنظیم هر ردیف روی همه ارزها اعمال می‌شه.')
        return '\n'.join(lines)
    await icon_message(m,render,menu(rows))

def compact_icon(slot,fallback,premium=True):
    raw=setting('compact_icon_'+slot)
    if not raw: return fallback
    data=json.loads(raw)
    symbol=esc(data['fallback'])
    return f'<tg-emoji emoji-id="{data["id"]}">{symbol}</tg-emoji>' if premium and data.get('id') else symbol

def currency_icon(code,slot,premium=True,defaults=False):
    if not defaults and setting('asset_emoji_'+code): return asset_icon(code,premium)
    fallback=emoji('money','💰' if code=='IRT' else '💵',premium) if code in ('IRT','IRR') else {'USD':'💵','EUR':'💶','GBP':'💷'}.get(code,'💱')
    return compact_icon(slot,fallback,premium)

def shown_price(value,code):
    return ('$' if code=='USD' else '')+fmt(value)

def approx_mark(q):
    # Keep a compact accuracy indicator rather than a verbose disclaimer.
    source=q.source.lower()
    return '≈' if any(k in source for k in ('estimate','reference','dated purchase')) else ''

def caption(req,target,q,extra,premium=True,defaults=False):
    stamp=jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(q.ts,ZoneInfo('Asia/Tehran'))).strftime('%Y/%m/%d | %H:%M:%S')
    unit=''
    if req.base in ASSETS:
        unit={'gram':' g','coin':'','mesghal':' mesghal','troy_ounce':' oz','barrel':' bbl'}.get(ASSETS[req.base][4],'')
    def part(key,**values): return tmpl(key,values,premium,defaults=defaults)
    asset=esc({'GOLD24':'طلای ۲۴ عیار','MELTED':'آب‌شده نقدی'}.get(req.base,req.base)); amount=esc(fmt_amount(req.amount)+({'GOLD24':' گرم','MELTED':' مثقال'}.get(req.base,unit)))
    em=asset_icon(req.base,premium,defaults)
    if not setting('asset_emoji_'+req.base): em=compact_icon('header',em,premium)
    price=esc(('$' if target=='USD' else '')+(fmt_rate(req.amount*q.rate) if req.amount==1 else fmt(req.amount*q.rate))); currency=esc(unit_name(target))
    def icon(slot,fallback):
        return compact_icon('output_'+slot,fallback,premium)
    em=icon('header',em)
    header=part('header',emoji=em,amount=amount,asset=asset)
    prices=[part('price',emoji=icon('price',currency_icon(target,'price',premium,defaults)),approx=approx_mark(q),price=price,unit=currency)]
    prices.extend(part('extra',emoji=icon('extra',currency_icon(code,'extra',premium,defaults)),approx=approx_mark(x),price=esc(shown_price(req.amount*x.rate,code)),unit=esc(unit_name(code))) for code,x in extra)
    change=''
    if q.change is not None:
        change=part('change',direction=icon('up','🟢') if q.change>=0 else icon('down','🔴'),change=f'{q.change:+.2f}%'+(' (نسبت به آخرین بسته‌شدن روزانه)' if q.change_period=='prior daily close' else ''),period='مرجع روزانه' if q.change_period=='prior daily close' else 'جلسه بازار' if q.period=='market session' else '۲۴ ساعت')
    ranges=[]
    for code,x in [(target,q),*extra]:
        if x.high is not None and x.low is not None and x.high>=x.low>0:
            label='جلسه بازار' if x.period=='market session' else 'بازه نمودار' if x.period and 'chart' in x.period else '۲۴ ساعت'
            ranges.append(part('range',emoji=icon('main_range' if code==target else 'extra_range',currency_icon(code,'range',premium,defaults)),unit=esc(unit_name(code)),period=label,high=esc(shown_price(x.high,code)),low=esc(shown_price(x.low,code))))
    notice=[]
    if any('estimate' in x.source for _,x in [(target,q),*extra]): notice.append(part('estimate'))
    if any('dated purchase' in x.source for _,x in [(target,q),*extra]): notice.append(part('dated'))
    values=dict(header=header,prices='\n'.join(prices),change=change,ranges=part('ranges',emoji=icon('ranges',compact_icon('ranges','📊',premium)),end_emoji=icon('end','📉'),content='\n'.join(ranges)) if ranges else '',
                clock=part('clock',emoji=icon('clock',compact_icon('clock',emoji('time','⚡',premium),premium)),time=stamp),notice='\n'.join(notice),sponsor=part('sponsor'),
                emoji=em,amount=amount,asset=asset,price=price,unit=currency,time=stamp)
    text=part('quote',**values) if not defaults and setting('text_quote') else '\n\n'.join(v for v in [header,'\n'.join(prices+([change] if change else [])),values['ranges'],values['clock']] if v)
    if req.amount!=1:
        a,c,v=readable_unit_rate(req.base,target,q)
        text+='\n\n'+icon('rate','↔️')+' 1 '+esc(unit_name(a))+' = <b>'+esc(('$' if c=='USD' else '')+fmt_rate(v))+'</b> '+esc(unit_name(c))
    if {req.base,target}=={'USD','USDT'} and 'CoinGecko' in q.source:text+='\n'+icon('global','🌐')+' نرخ جهانی دلار / تتر'
    if req.base in ('USD','USD_FREE') and 'Alanchand' in q.source:text+='\n'+icon('cash','💵')+' نرخ فروش دلار نقدی تهران'
    if 'backup' in q.source:
        text+='\nمنبع جایگزین: '+('والکس' if 'Wallex' in q.source else 'TGJU / بازار آزاد' if 'TGJU' in q.source else esc(q.source))
    recorded=[(code,x) for code,x in [(target,q),*extra] if 'last recorded; not live' in x.source]
    if recorded:
        stamps=['آخرین نرخ ثبت‌شده '+esc(unit_name(code))+': '+jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(x.ts,ZoneInfo('Asia/Tehran'))).strftime('%Y/%m/%d | %H:%M') for code,x in recorded]
        text+='\n\n'+icon('recorded','🕒')+' '+'\n'.join(stamps)+' (لحظه‌ای نیست)'
    if not defaults and len(html.unescape(re.sub(r'<[^>]*>','',text)).encode('utf-16-le'))//2>1024:
        return caption(req,target,q,extra,premium,True)
    return text

async def produce(req):
    target,q,extra,pic=await fast_market.get(req)
    return target,q,list(extra),pic


def remember(req):
    key=hashlib.sha256(str(req).encode()).hexdigest()[:20]
    recent[key]=(req,time.time()); recent.move_to_end(key)
    while len(recent)>2000: recent.popitem(last=False)
    return key

@dp.message(Command('start'))
async def start(m:Message,bot:Bot):
    if m.from_user: ui_state.pop(m.from_user.id,None)
    if m.chat.type=='private' and m.from_user and m.from_user.id==ADMIN: text_edit.clear()
    await send_welcome(m,bot)

@dp.callback_query(F.data.in_({'w:usd','w:btc','w:gold','w:coin'}) | F.data.startswith('q:'))
async def welcome_quote(c:CallbackQuery,bot:Bot):
    if not isinstance(c.message,Message):
        await c.answer(plain('private_quote'),show_alert=True); return
    if not allowed(c.from_user.id):
        await c.answer(plain('wait')); return
    req=parse('1 '+c.data[2:]) if c.data.startswith('q:') else parse({'w:usd':'1 USD','w:btc':'1 BTC','w:gold':'1 GOLD18','w:coin':'1 EMAMI'}[c.data])
    if not req:
        await c.answer(plain('invalid_quote'),show_alert=True); return
    await c.answer(plain('loading'))
    track(c.from_user.id,req)
    await send_quote(c.message,bot,req)


async def gift_catalog(bot,page=0):
    global gift_cache
    if time.monotonic()-gift_cache[0]>120 or not gift_cache[1]:
        available=await bot.get_available_gifts()
        gift_cache=(time.monotonic(),list(available.gifts))
    gifts=gift_cache[1]
    page=max(0,min(page,max(0,(len(gifts)-1)//8)))
    lines=[tmpl('gift_title'),'',tmpl('gift_intro'),tmpl('gift_page',dict(count=str(len(gifts)),page=str(page+1),pages=str(max(1,(len(gifts)+7)//8)))),'']
    for g in gifts[page*8:(page+1)*8]:
        icon=getattr(g.sticker,'emoji',None) or '🎁'
        label=getattr(g,'title',None) or getattr(g,'name',None) or icon
        if label!=icon: label=icon+' '+str(label)
        lines.append(tmpl('gift_item',dict(name=esc(label),price=f'{g.star_count:,}')))
        remaining=getattr(g,'remaining_count',None)
        upgrade=getattr(g,'upgrade_star_count',None)
        detail=[]
        if remaining is not None: detail.append(tmpl('gift_remaining',dict(count=f'{remaining:,}')))
        if upgrade is not None: detail.append(tmpl('gift_upgrade',dict(price=f'{upgrade:,}')))
        if detail: lines.append('  |  '.join(detail))
        lines.append(tmpl('gift_id',dict(id=esc(g.id))))
        lines.append('')
    if not gifts: lines.append(tmpl('gift_empty'))
    lines.append(tmpl('gift_footer'))
    return '\n'.join(lines),page,len(gifts)

async def send_gifts(m,bot,page=0,edit=False):
    try:
        text,page,count=await gift_catalog(bot,page)
        await public_send(m,'gifts',text,scope='gifts',page=page,count=count,edit=edit,result=bool(count))
    except Exception:
        await public_send(m,'gifts_error')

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

async def star_values(req):
    """Use one verified Fragment purchase price for both directions."""
    target=req.target or 'USD'
    other=target if req.base==STARS_CODE else req.base
    rows=('USDT','TON','IRT') if req.base==STARS_CODE else ('IRT','USD')
    prices={'USD':Decimal(1)}
    async def lookup(code):
        timeout=8 if code in (other,STARS_CODE) else 6.5
        q=await optional_market(market.cached_rate(code,'USD'),timeout)
        if q and q.rate.is_finite() and q.rate>0 and 'last recorded' not in q.source:
            prices[code]=q.rate
    codes=(set(rows)|{other,STARS_CODE,'USDT'})-{'USD','IRT','IRR'}
    *_,tether=await asyncio.gather(*(lookup(c) for c in codes),
        optional_market(market.cached_rate('USDT','IRT'),6.5))
    if STARS_CODE not in prices:
        raise ValueError('Fragment package price unavailable')
    # Price a toman through the same USDT shown in the message.
    if 'USDT' in prices and tether and tether.rate>0 and 'last recorded' not in tether.source:
        prices['IRT']=prices['USDT']/tether.rate
    else:
        await lookup('IRT')
    if 'IRT' in prices:
        prices['IRR']=prices['IRT']/10
        async def local_price(code):
            q=await optional_market(market.cached_rate(code,'IRT'),2.5)
            if q and q.rate>0 and 'last recorded' not in q.source:
                prices[code]=q.rate*prices['IRT']
        await asyncio.gather(*(local_price(c) for c in codes-prices.keys() if c in COINS))
    if req.base not in prices or target not in prices:
        raise ValueError('missing Stars conversion market')
    total=req.amount*prices[req.base]
    equivalents=[(c,total/prices[c]) for c in rows if c in prices and c!=req.base]
    if req.base==STARS_CODE and target!='USD':
        equivalents.insert(0,('USD',total))
    return target,total/prices[target],equivalents

def star_number(amount,code):
    if code in ('IRT','IRR') and amount>=1:return f'{amount:,.0f}'
    if amount<Decimal('0.01'):return fmt_rate(amount)
    return f'{amount:,.3f}'.rstrip('0').rstrip('.')

def star_caption(req,values,premium=True):
    target,value,rows=values[:3]
    def label(code):return {STARS_CODE:'Stars','TON':'GRAM (TON)'}.get(code,code)
    header=compact_icon('output_header',asset_icon(req.base,premium),premium)
    lines=[f'{header} <b>{fmt_amount(req.amount)} {label(req.base)} ≈ {star_number(value,target)} {label(target)}</b> {asset_icon(target,premium)}']
    names={'IRT':'تومان','USD':'دلار','TON':'گرم (GRAM)','USDT':'تتر (USDT)'}
    if rows:
        lines.extend(['','<b>ارزش معادل</b>'])
        for code,amount in rows:
            slot='price' if code==rows[0][0] else 'extra'
            symbol=asset_icon(code,premium) if code in COINS else currency_icon(code,slot,premium)
            if req.base!=STARS_CODE: symbol=compact_icon('output_'+slot,symbol,premium)
            lines.append(f'{symbol} <b>{star_number(amount,code)}</b> {names[code]}')
    stamp=jdatetime.datetime.fromgregorian(datetime=datetime.now(ZoneInfo('Asia/Tehran'))).strftime('%Y/%m/%d | %H:%M:%S')
    lines.extend(['',
                  f'<blockquote>{sample_icon("clock",premium)} \u2066{stamp}\u2069</blockquote>'])
    return tmpl('stars',{'content':'\n'.join(lines)},premium)

async def conversion_values(req):
    if STARS_CODE in (req.base,req.target):
        return await star_values(req)
    recorded=[]
    async def get(code):
        if code==req.base:return req.amount
        timeout=8 if code==req.target else 6.5
        q=await optional_market(market.cached_rate(req.base,code),timeout)
        if q and q.rate.is_finite() and q.rate>0:
            if 'last recorded' in q.source:recorded.append(q.ts)
            return req.amount*q.rate
        return None
    codes=list(dict.fromkeys((req.target,'USD','IRT')))
    totals=dict(zip(codes,await asyncio.gather(*(get(c) for c in codes))))
    if totals[req.target] is None:raise ValueError('missing conversion rate')
    result=req.target,totals[req.target],[(c,totals[c]) for c in ('USD','IRT') if totals[c] is not None]
    if recorded:
        stamp=jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(min(recorded),ZoneInfo('Asia/Tehran'))).strftime('%Y/%m/%d | %H:%M')
        return (*result,'محاسبه با نرخ ثبت‌شده در '+stamp+' (لحظه‌ای نیست)')
    return result

def conversion_caption(req,values,premium=True):
    if STARS_CODE in (req.base,req.target):
        return star_caption(req,values,premium)
    target,value,rows=values[:3]
    def label(code):
        if code=='TON':return 'GRAM (TON)'
        if code=='GOLD18':return 'گرم طلای ۱۸ عیار'
        if code=='GOLD24':return 'گرم طلای ۲۴ عیار'
        return esc(asset_name(code))
    def number(x,code):
        if code in ('IRR','IRT') and x>=1:return f'{x:,.0f}'
        return fmt_rate(x) if x<1 or (code in COINS and code!='USDT') or (code in ('USD','USDT') and x<100) else fmt(x)
    left=compact_icon('output_header',asset_icon(req.base,premium),premium)
    right=asset_icon(target,premium)
    swap=sample_icon('swap',premium)
    def leg(amount,code,destination=False):
        name=label(code)
        # Keep each number with its unit, even when the other side is Latin.
        if re.search(r'[\u0600-\u06ff]',name):
            unit=name.replace(' ','\u00a0')
            digits=f'<code>{amount}</code>' if destination else f'<b>{amount}</b>'
            return f'\u2067\u200f{digits}\u00a0<b>{unit}</b>\u2069'
        if destination:return f'\u2066<code>{amount}</code>\u00a0<b>{name}</b>\u2069'
        return f'\u2066<b>{amount}\u00a0{name}</b>\u2069'
    source=leg(fmt_amount(req.amount),req.base)
    result=leg(number(value,target),target,True)
    lines=[f'\u200e{left} {source}\u200e {swap} \u200e{result} {right}\u200e']
    if rows:
        block=[f'\u200f{sample_icon("worth",premium)} <b>ارزش معادل</b>']
        for code,total in rows:
            unit,prefix,slot=('دلار','$','pairusd') if code=='USD' else ('تومان','','pairirt')
            icon=sample_icon(slot,premium)
            block.append(f'\u200f{icon}  {unit}   \u2066<code>{prefix}{number(total,code)}</code>\u2069')
        lines.extend(['','<blockquote>'+'\n'.join(block)+'</blockquote>'])
    stamp=jdatetime.datetime.fromgregorian(datetime=datetime.now(ZoneInfo('Asia/Tehran'))).strftime('%H:%M:%S  •  %Y/%m/%d')
    if len(values)>3:lines.append(esc(values[3]))
    lines.extend(['',f'{sample_icon("pairclock",premium)}  <i>\u2066{stamp}\u2069</i>'])
    return '\n'.join(lines)

async def send_conversion(m,req):
    try:
        values=await conversion_values(req)
    except (ValueError,InvalidOperation) as exc:
        logging.warning('Conversion %s/%s: %s',req.base,req.target,type(exc).__name__)
        return await public_send(m,'quote_error')
    for premium in (True,False):
        try:
            username=(await m.bot.me()).username
            controls=public_keyboard('stars',username,premium) if STARS_CODE in (req.base,req.target) else None
            kb=global_button_markup(controls,username,premium)
        except Exception as exc:
            logging.warning('Conversion footer unavailable: %s',type(exc).__name__)
            kb=None
        try:
            text=conversion_caption(req,values,premium)
        except (sqlite3.Error,ValueError,TypeError,KeyError):
            break
        try:
            return await m.reply(text,parse_mode='HTML',reply_markup=kb)
        except TelegramBadRequest:
            continue
    # Keep the original snapshot even when Telegram formatting or settings fail.
    target,value,rows=values[:3]
    lines=[f'{fmt_amount(req.amount)} {req.base} ≈ {fmt_rate(value)} {target}']
    lines.extend(f'{fmt_rate(amount)} {unit_name(code)}' for code,amount in rows if code!=target)
    if len(values)>3:lines.append(values[3])
    return await m.reply('\n'.join(lines))

async def send_stars(m,req=None):
    return await send_conversion(m,req or Request(Decimal(1),STARS_CODE))

@dp.message(Command('stars'))
async def stars_command(m:Message):
    if not m.from_user or not allowed(m.from_user.id):return
    tail=norm(command_tail(m))
    if not tail:return await send_stars(m)
    amount,_,unit=tail.partition(' ')
    req=parse(amount+' stars '+unit) if re.fullmatch(r'[0-9.,]+',amount) else parse('stars '+tail)
    if req and req.base==STARS_CODE:return await send_stars(m,req)
    await m.reply('مثال  /stars 2000 USDT')

@dp.callback_query(F.data=='w:stars')
async def stars_shortcut(c:CallbackQuery):
    await c.answer()
    if isinstance(c.message,Message) and allowed(c.from_user.id): await send_stars(c.message)

def nft_slug(text):
    m=re.fullmatch(r'(?:https://t\.me/nft/)?([A-Za-z0-9]{2,80}-[0-9]{1,14})',text.strip(),re.I)
    return m.group(1) if m else None

async def nft_info(m,slug):
    if not slug:
        await public_send(m,'nft_help'); return
    try:
        async with httpx.AsyncClient(timeout=12,trust_env=False) as client:
            response=await client.post('https://api.telegram.org/bot'+TOKEN+'/getUniqueGift',json={'name':slug})
            data=response.json()
        if not data.get('ok'): raise ValueError('gift lookup failed')
        g=data['result']
        lines=[tmpl('nft_title',dict(name=esc(g.get('base_name',slug)),number=esc(g.get('number','')))),'']
        for field in ('model','symbol','backdrop'):
            obj=g.get(field,{})
            if isinstance(obj,dict):
                val=obj.get('name')
                rarity=obj.get('rarity_per_mille')
                if val: lines.append(tmpl('nft_'+field,dict(value=esc(val),rarity=f' ({rarity/10:g}%)' if isinstance(rarity,int) else '')))
        lines.extend(['',tmpl('nft_source'),tmpl('nft_footer')])
        await public_send(m,'nft','\n'.join(lines),scope='nft',slug=slug,result=True)
    except Exception:
        await public_send(m,'nft_error',scope='nft',slug=slug)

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
        if not matches: await public_send(m,'collections_empty'); return
        lines=[tmpl('collection_title'),tmpl('collection_intro'),'']
        buttons=[]
        for x in matches:
            slug=str(x.get('slug',''))
            if not re.fullmatch(r'[a-z0-9]+',slug): continue
            lines.append(tmpl('collection_item',dict(name=esc(x.get('name',slug)),issued=esc(x.get('issued','—')),captured=esc(x.get('captured','—')))))
            buttons.append([InlineKeyboardButton(text=str(x.get('name',slug))[:60],url='https://fragment.com/gifts/'+slug)])
        await public_send(m,'collections','\n\n'.join(lines),scope='collections',items=buttons,result=True)
    except Exception: await public_send(m,'collections_error')

@dp.message(Command('admin'))
async def admin(m:Message):
    if not m.from_user or m.from_user.id!=ADMIN or m.chat.type!='private': return
    ui_state.pop(ADMIN,None); text_edit.clear()
    await show_admin_home(m)
async def rate_health():
    pairs=[(code,'IRT') for code in ('EUR','USD','GBP','TRY','AED','JPY','GOLD18','GOLD24','EMAMI','SILVER999','USDT','TON','BTC')]
    pairs.extend([('EUR','USD'),('BTC','USD'),('USDT','USD'),('XTR','USD'),('GOLD18','TRY'),('BTC','USDT')])
    async def check(a,b):
        try:
            q=await asyncio.wait_for(market.cached_rate(a,b),8)
            status='🕒' if 'last recorded' in q.source else '≈' if 'estimate' in q.source else '✅'
            return f'{status} {a}/{b}  {fmt_rate(q.rate)}  ·  {q.source[:60]}'
        except Exception as exc:
            detail='HTTP '+str(exc.response.status_code) if isinstance(exc,httpx.HTTPStatusError) else type(exc).__name__
            return f'❌ {a}/{b}  ·  {detail}'
    rows=await asyncio.gather(*(check(a,b) for a,b in pairs))
    hosts=[f'{h}  OK {v["ok"]}  ERR {v["errors"]}  {v["last_ms"]}ms' for h,v in sorted(market.provider_stats.items())]
    return ('بررسی نرخ‌ها  ·  🕒 آخرین ثبت  ·  ≈ محاسباتی\n'+'\n'.join(rows)+'\n\n'+'\n'.join(hosts))[:3900]

@dp.message(Command('setbrand','setsponsor','setad','setemoji','emojiid','health'))
async def config(m:Message):
    if not m.from_user or m.from_user.id!=ADMIN or m.chat.type!='private': return
    cmd,_,value=(m.text or '').partition(' '); cmd=cmd.split('@')[0]
    if cmd=='/emojiid':
        src=m.reply_to_message or m
        ids=[e.custom_emoji_id for e in (src.entities or src.caption_entities or []) if e.custom_emoji_id]
        await m.answer('\n'.join(ids) or 'ایموجی پرمیوم را ریپلای کنید.'); return
    if cmd=='/health':
        await m.answer(await rate_health())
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
@dp.message(Command('texts','design','buttons','emojis'))
async def texts(m:Message):
    if not is_admin_private(m) or not m.from_user or m.from_user.id!=ADMIN: return
    ui_state.pop(ADMIN,None); text_edit.clear()
    cmd=m.text.split('@')[0].split()[0]
    if cmd=='/buttons': await m.answer('مدیریت دکمه‌ها',reply_markup=scope_menu()); return
    if cmd=='/emojis':
        await m.answer('💎 دسته ارز را انتخاب کن.',reply_markup=asset_category_menu()); return
    await m.answer('🎨 پنل طراحی ربات',reply_markup=text_menu())

@dp.callback_query(F.data.startswith('txt:'))
async def text_action(c:CallbackQuery,bot:Bot):
    if c.from_user.id!=ADMIN or not is_admin_private(c.message):
        await c.answer('دسترسی غیرمجاز',show_alert=True); return
    await c.answer()
    m=c.message; p=c.data.split(':'); action=p[1]; key=p[2] if len(p)>2 else ''
    if action=='noop':return
    ui_state.pop(ADMIN,None)
    if action in ('menu','cancel'):
        ui_state.pop(ADMIN,None); text_edit.clear(); await m.answer('🎨 پنل طراحی ربات',reply_markup=text_menu()); return
    if action=='list':
        await m.answer('📝 متن موردنظر را انتخاب کن.',reply_markup=fields_menu(int(key))); return
    if action=='icons':
        text_edit.clear()
        await show_output_icons(m);return
    if action=='pairicons':
        text_edit.clear()
        await show_pair_icons(m);return
    if action=='icon' and key in ICON_LABELS:
        begin(stage='icon_input',slot=key)
        controls=menu([[('بازگشت','txt:pairicons' if key in PAIR_ICONS else 'txt:icons')]])
        mode='انتخاب شما' if setting('compact_icon_output_'+key) else 'خودکار'
        def render(premium):
            return (esc(ICON_LABELS[key])+('' if key in PAIR_ICONS else '\nنمونه تتر با تومان و دلار')+'\nفعلی  '+sample_icon(key,premium)+'  ('+mode+')'
                    +'\nیک ایموجی معمولی یا پرمیوم بفرست. برای برگشت به حالت خودکار عدد 0 رو بفرست.')
        await icon_message(m,render,controls)
        return
    if action=='asset':
        text_edit.clear()
        await m.answer('💎 دسته ارز را انتخاب کن.',reply_markup=asset_category_menu());return
    if action=='assets' and key in ASSET_GROUPS and len(p)==4 and p[3].isdigit():
        text_edit.clear();await show_asset_page(m,key,int(p[3]));return
    if action=='assetsearch':
        begin(stage='asset_code')
        await m.answer('🔎 نام یا کد ارز را بفرست.',reply_markup=menu([[('بازگشت','txt:asset')]]));return
    if action=='assetpick' and len(p)==5 and known_code(key) and p[3] in ASSET_GROUPS and p[4].isdigit():
        await choose_asset_emoji(m,key,p[3],int(p[4]));return
    if action=='assetclear':
        if text_edit.get('stage')!='asset_input' or text_edit.get('code')!=key or time.monotonic()>text_edit.get('expires',0):return
        text_edit.update(stage='preview',setting='asset_emoji_'+key,value='')
        await m.answer('ایموجی اختصاصی حذف شود؟',reply_markup=confirm());return
    if action=='buttons':
        await m.answer('🎛️ بخش دکمه‌ها را انتخاب کن.',reply_markup=scope_menu()); return
    if action=='save':
        if time.monotonic()>text_edit.get('expires',0) or key!=text_edit.get('nonce') or text_edit.get('stage')!='preview':
            await m.answer('تأیید منقضی شده است. /design را بزنید.'); return
        save(text_edit['setting'],text_edit['value']); scope=text_edit.get('scope')
        if text_edit.get('slot') in ICON_LABELS:
            show_icons=show_pair_icons if text_edit['slot'] in PAIR_ICONS else show_output_icons
            text_edit.clear()
            await m.answer('✅ تنظیم برای پیام‌های جدید ذخیره شد.')
            await show_icons(m);return
        group=text_edit.get('asset_group'); page=text_edit.get('asset_page',0)
        text_edit.clear()
        if group in ASSET_GROUPS:
            await m.answer('✅ ایموجی ذخیره شد؛ تغییر برای پیام‌های جدید فعال است.')
            await show_asset_page(m,group,page);return
        await m.answer('✅ ذخیره شد؛ تغییر برای پیام‌های جدید فعال است.',reply_markup=buttons_menu(scope) if scope else text_menu()); return
    if key in FIELDS:
        if action=='field':
            await m.answer('📝 متن فعلی «'+FIELDS[key][0]+'» اینه:')
            await show_current_text(m,key)
            await m.answer('می‌خوای متن رو تغییر بدی؟',reply_markup=menu([[('✏️ ویرایش متن','txt:edit:'+key),('بازگردانی پیش‌فرض','txt:reset:'+key)],[('بازگشت','txt:list:0')]])); return
        if action=='view':
            if key=='welcome': await send_welcome(m,bot)
            else:
                try: await m.answer(tmpl(key,sample()),parse_mode='HTML')
                except TelegramBadRequest: await m.answer(tmpl(key,sample(),False),parse_mode='HTML')
            return
        if action=='edit':
            begin(stage='text_input',key=key)
            tokens=sorted(set(TOKENS.findall(FIELDS[key][1])))
            if key=='quote': tokens+=['asset','amount','price','unit','emoji','time','notice','sponsor']
            guide='\n\n📌 برای نمایش خودکار قیمت و اطلاعات، متغیرهای داخل آکولاد را در متن جدید نگه دار.' if tokens else ''
            await m.answer('📝 متن فعلی «'+FIELDS[key][0]+'» اینه:')
            await show_current_text(m,key)
            await m.answer('✏️ دوست داری به چی تغییرش بدی؟\nمتن بالا رو کپی و ویرایش کن یا متن جدیدت رو بفرست. ایموجی‌های پرمیوم، بولد، لینک و سایر قالب‌بندی‌ها رو خودکار ذخیره می‌کنم.'+guide,reply_markup=menu([[('لغو','txt:cancel')]])); return
        if action=='reset':
            begin(stage='preview',setting='text_'+key,value='')
            await m.answer('متن پیش‌فرض بازگردانده شود؟',reply_markup=confirm()); return
    if key not in SCOPES: return
    scope=key; specs=specs_for(scope)
    if action=='scope':
        await m.answer('دکمه‌های '+SCOPES[scope],reply_markup=buttons_menu(scope)); return
    if action=='kbpreview':
        username=(await bot.me()).username
        kb=public_keyboard(scope,username,key='preview',page=1,count=24,slug='PlushPepe-123',items=[InlineKeyboardButton(text='نمونه',url='https://fragment.com/gifts')])
        if scope not in ('global','common'):kb=global_button_markup(kb,username,include_footer=scope!='welcome')
        try: await m.answer('پیش‌نمایش دکمه‌ها',reply_markup=kb)
        except TelegramBadRequest: await m.answer('تلگرام این دکمه یا ایموجی را نپذیرفت.')
        return
    if action=='kbreset':
        begin(stage='preview',scope=scope,setting='buttons_'+scope,value=json.dumps(default_buttons(scope),ensure_ascii=False) if scope=='global' else '')
        await m.answer('دکمه‌های پیش‌فرض برگردند؟',reply_markup=confirm()); return
    if scope in ('global','common') and action in ('add','bd','bu','bn','ba'):return
    if action=='add':
        if len(specs)>=24: await m.answer('حداکثر ۲۴ دکمه در هر بخش.'); return
        i=len(specs)
    elif action in ('button','be','ba','bd','bu','bn','color','setcolor'):
        if len(p)!=(5 if action=='setcolor' else 4) or not p[3].isdigit() or int(p[3])>=len(specs): return
        i=int(p[3])
    else: return
    if action=='button':
        b=specs[i]; tail=scope+':'+str(i)
        await m.answer('🎛 متن فعلی دکمه اینه:')
        await show_current_button(m,b)
        rows=[[('✏️ ویرایش متن و ایموجی','txt:be:'+tail),('🎨 رنگ دکمه','txt:color:'+tail)]]
        if scope=='global' and b['action']=='sponsor':rows.append([('🔗 لینک اسپانسر','a:input:sponsor')])
        if scope not in ('global','common'):
            rows.extend([[('حذف','txt:bd:'+tail),('تنظیمات پیشرفته','txt:ba:'+tail)],[('⬆️ بالا','txt:bu:'+tail),('⬇️ پایین','txt:bn:'+tail)]])
        await m.answer('چه تغییری می‌خوای بدی؟',reply_markup=menu(rows+[[('بازگشت','txt:scope:'+scope)]])); return
    if action=='color':
        tail=scope+':'+str(i)
        await m.answer('رنگ دکمه را انتخاب کن:',reply_markup=menu([[(label,'txt:setcolor:'+tail+':'+str(j))] for j,(label,_) in enumerate(BUTTON_COLORS)]+[[('بازگشت','txt:button:'+tail)]]));return
    if action=='setcolor':
        if not p[4].isdigit() or int(p[4])>=len(BUTTON_COLORS):return
        item=dict(specs[i],style=BUTTON_COLORS[int(p[4])][1],edited=True)
        specs[i]=item
        begin(stage='preview',scope=scope,setting='buttons_'+scope,value=json.dumps(specs,ensure_ascii=False))
        try:await m.answer('پیش‌نمایش رنگ انتخابی:',reply_markup=label_preview(item))
        except TelegramBadRequest:await m.answer('پیش‌نمایش رنگ انتخابی:',reply_markup=label_preview(item,False))
        await m.answer('ذخیره شود؟',reply_markup=confirm());return
    if action in ('bd','bu','bn'):
        if action=='bd': specs.pop(i)
        else:
            j=i+(-1 if action=='bu' else 1)
            if not 0<=j<len(specs): return
            specs[i]['row'],specs[j]['row']=specs[j]['row'],specs[i]['row']; specs[i],specs[j]=specs[j],specs[i]
        begin(stage='preview',scope=scope,setting='buttons_'+scope,value=json.dumps(specs,ensure_ascii=False))
        await m.answer('تغییر دکمه‌ها ذخیره شود؟',reply_markup=confirm()); return
    if action=='be':
        begin(stage='button_label',scope=scope,index=i,original=dict(specs[i]))
        await m.answer('🎛 متن فعلی دکمه:')
        await show_current_button(m,specs[i])
        await m.answer('✏️ به چی می‌خوای تغییرش بدی؟ فقط متن جدید رو بفرست. ایموجی پرمیوم رو هر جای متن بنویس؛ اولین ایموجی پرمیوم به آیکون ابتدای دکمه تبدیل می‌شه. رنگ، عملکرد و جای دکمه دست‌نخورده می‌مونه.',reply_markup=menu([[('لغو','txt:cancel')]]));return
    begin(stage='button_input',scope=scope,index=i)
    await m.answer('چهار خط بفرستید:\n۱. متن دکمه (ایموجی پرمیوم در همین خط)\n۲. عملکرد: quote:BTC یا url:https://t.me/viperping یا group / sponsor / gifts / stars / favorites / alerts / portfolio / charts / market / help / refresh (قیمت) / prev / next (گیفت) / nft (NFT) / items (مجموعه‌ها، {name} نام مجموعه است)\n۳. رنگ: primary / success / danger / default\n۴. شماره ردیف (۱ تا ۲۴)\n\nمثال:\nنرخ نفت\nquote:BRENT\nsuccess\n2',reply_markup=menu([[('لغو','txt:cancel')]]))

async def capture_text(m,bot):
    if not is_admin_private(m) or not m.from_user or m.from_user.id!=ADMIN: return False
    stage=text_edit.get('stage')
    if stage not in ('text_input','asset_code','icon_input','asset_input','button_input','button_label'): return False
    if time.monotonic()>text_edit.get('expires',0):
        text_edit.clear(); await m.answer('زمان ویرایش پایان یافت. /design را بزنید.'); return True
    if not m.text or not m.text.strip(): return True
    if stage=='asset_code':
        code=m.text.strip().upper()
        if not known_code(code):
            req=parse(m.text.strip()); code=req.base if req and not req.target else ''
        if not known_code(code): await m.answer('ارز پیدا نشد. کد یا نام معتبر بفرستید.'); return True
        groups=asset_groups()
        group=next((k for k in ('crypto','fiat','market','other') if code in groups[k]),'other')
        page=groups[group].index(code)//ASSET_PAGE_SIZE if code in groups[group] else 0
        await choose_asset_emoji(m,code,group,page);return True
    if stage=='icon_input':
        slot=text_edit['slot']
        symbol=m.text.strip()
        data=custom_data(m)
        preview='خودکار'
        value=''
        if symbol not in ('0','۰'):
            base=r'[\U0001F000-\U0001FAFF\u2190-\u21FF\u2300-\u23FF\u25A0-\u27BF\u2B00-\u2BFF©®™‼⁉ℹ〰〽㊗㊙]\ufe0f?[\U0001F3FB-\U0001F3FF]?'
            if data and data['fallback']==symbol and data['id'].isdigit():
                preview=f'<tg-emoji emoji-id="{data["id"]}">{esc(symbol)}</tg-emoji>'
            elif not data and re.fullmatch(fr'(?:{base})(?:\u200d{base})*|[\U0001F1E6-\U0001F1FF]{{2}}|[0-9#*]\ufe0f?\u20e3',symbol):
                data={'fallback':symbol}
                preview=esc(symbol)
            else:
                await m.answer('فقط یک ایموجی یا عدد 0 بفرست.');return True
            value=json.dumps(data,ensure_ascii=False)
        text_edit.update(stage='preview',setting='compact_icon_output_'+slot,value=value)
        if not value: preview=sample_icon(slot,reset=True)+' (خودکار)'
        try: await m.answer(esc(ICON_LABELS[slot])+'\nفعلی  '+sample_icon(slot)+'\nجدید  '+preview+'\nذخیره بشه؟',parse_mode='HTML',reply_markup=confirm())
        except TelegramBadRequest:
            text_edit.update(stage='icon_input')
            await m.answer('تلگرام این ایموجی رو نپذیرفت. یکی دیگه بفرست.')
        return True
    if stage=='asset_input':
        code=text_edit['code']; data=custom_data(m)
        if m.text.strip()=='0': value=''
        elif data:
            value=json.dumps(data,ensure_ascii=False)
            try: await m.answer(f'<tg-emoji emoji-id="{data["id"]}">{esc(data["fallback"])}</tg-emoji> {esc(code)}',parse_mode='HTML')
            except TelegramBadRequest: await m.answer('تلگرام این ایموجی را نپذیرفت؛ مجوز ربات را بررسی کنید.'); return True
        else: await m.answer('یک ایموجی پرمیوم ارسال کنید، نه ایموجی عادی.'); return True
        text_edit.update(stage='preview',setting='asset_emoji_'+code,value=value)
        await m.answer('ایموجی اختصاصی ذخیره شود؟',reply_markup=confirm()); return True
    if stage=='button_label':
        scope=text_edit['scope'];i=text_edit['index'];specs=specs_for(scope)
        if i>=len(specs) or specs[i]!=text_edit['original']:
            text_edit.clear();await m.answer('⚠️ تنظیمات دکمه تغییر کرده. دوباره انتخابش کن.',reply_markup=buttons_menu(scope));return True
        try:item=relabel_button(specs[i],m)
        except (ValueError,UnicodeError):
            await m.answer('⚠️ فقط یک خط متن (حداکثر ۶۰ کاراکتر) همراه ایموجی بفرست.');return True
        try:await m.answer('👀 پیش‌نمایش دکمه جدید:',reply_markup=label_preview(item))
        except TelegramBadRequest:
            await m.answer('⚠️ تلگرام این ایموجی را برای دکمه نپذیرفت. ایموجی دیگری یا متن معمولی بفرست.');return True
        specs[i]=dict(item,edited=True)
        text_edit.update(stage='preview',setting='buttons_'+scope,value=json.dumps(specs,ensure_ascii=False))
        await m.answer('✅ همین تغییر ذخیره بشه؟',reply_markup=confirm());return True
    if stage=='button_input':
        lines=m.text.splitlines()
        if len(lines)!=4: await m.answer('دقیقاً چهار خط طبق نمونه بفرستید.'); return True
        label,action,style,row=(v.strip() for v in lines); scope=text_edit['scope']; custom=custom_data(m)
        if custom:
            if custom['offset']+custom['length']>len(lines[0].encode('utf-16-le'))//2: await m.answer('ایموجی را در خط اول قرار دهید.'); return True
            raw=lines[0].encode('utf-16-le'); label=(raw[:custom['offset']*2]+raw[(custom['offset']+custom['length'])*2:]).decode('utf-16-le').strip()
        if not label or len(label)>60 or not valid_action(action,scope) or style not in ('primary','success','danger','default') or not row.isascii() or not row.isdigit() or not 1<=int(row)<=24:
            await m.answer('متن، عملکرد، رنگ یا شماره ردیف نامعتبر است.'); return True
        specs=specs_for(scope); i=text_edit['index']
        item=dict(label=label,action=action,style='' if style=='default' else style,row=int(row),emoji_id=custom['id'] if custom else '',fallback=custom['fallback'] if custom else '')
        if i<len(specs): specs[i]=item
        else: specs.append(item)
        if sum(b['row']==item['row'] for b in specs)>8: await m.answer('حداکثر ۸ دکمه در یک ردیف.'); return True
        try: await m.answer('پیش‌نمایش دکمه‌ها',reply_markup=public_keyboard(scope,(await bot.me()).username,key='preview',page=1,count=24,slug='PlushPepe-123',items=[InlineKeyboardButton(text='نمونه',url='https://fragment.com/gifts')],specs=specs))
        except TelegramBadRequest: await m.answer('تلگرام دکمه یا ایموجی را نپذیرفت. دوباره امتحان کنید.'); return True
        text_edit.update(stage='preview',setting='buttons_'+scope,value=json.dumps(specs,ensure_ascii=False))
        await m.answer('ذخیره شود؟',reply_markup=confirm()); return True
    key=text_edit['key']; data={'text':m.text,'entities':[e.model_dump(mode='json',exclude_none=True) for e in (m.entities or [])]}
    limit=3500 if key=='welcome' else 900 if key in ('quote','header','price','extra','range','ranges','change','clock','sponsor','estimate','dated','dashboard_caption','crypto_caption') else 2000
    if len(m.text.encode('utf-16-le'))//2>limit: await m.answer(f'حداکثر {limit} کاراکتر.'); return True
    try:
        if key=='welcome': await send_welcome(m,bot,preview={'text':m.text,'entities':m.entities or []})
        else: await m.answer(tmpl(key,sample(),draft=data),parse_mode='HTML')
    except TelegramBadRequest:
        await m.answer('تلگرام قالب یا ایموجی را نپذیرفت. متن را اصلاح کنید.'); return True
    text_edit.update(stage='preview',setting='text_'+key,value=json.dumps(data,ensure_ascii=False))
    await m.answer('پیش‌نمایش بالا ذخیره شود؟',reply_markup=confirm()); return True


# Persistent user market tools; only the owner can read or change their data.
HOT_PAIRS=(('USD','IRT'),('EUR','IRT'),('USDT','IRT'),('BTC','IRT'),('ETH','USD'),('GOLD18','IRT'),('EMAMI','IRT'),('BRENT','USD'))
def default_target(base):
    return 'USD' if base in ('IRT','IRR') or (base in ASSETS and ASSETS[base][3]=='USD') else 'IRT'
def pair_from(text):
    req=parse(text)
    if not req or req.amount!=1: raise ValueError('invalid currency pair')
    return req.base,req.target or default_target(req.base)
def number_arg(value,allow_zero=False):
    from engine import norm
    d=Decimal(norm(value).replace(',',''))
    if not d.is_finite() or d<0 or (not allow_zero and not d) or d>Decimal('1e18'): raise ValueError('invalid amount')
    return d
def alert_met(direction,rate,threshold):
    return rate>=threshold if direction=='>' else rate<=threshold
def user_private(m):
    return isinstance(m,Message) and m.chat.type=='private' and m.from_user and not m.from_user.is_bot and (m.from_user.id==ADMIN or not db.execute('SELECT 1 FROM blocked WHERE uid=?',(m.from_user.id,)).fetchone())
def command_tail(m): return (m.text or '').partition(' ')[2].strip()
def market_stamp(q): return datetime.fromtimestamp(q.ts,ZoneInfo('Asia/Tehran')).strftime('%Y-%m-%d %H:%M')
async def rate_or_none(a,b):
    return await optional_market(market.cached_rate(a,b),6)
async def show_favorites(m,uid):
    pairs=db.execute('SELECT base,target FROM favorites WHERE uid=? ORDER BY base,target',(uid,)).fetchall()
    quotes=await asyncio.gather(*(rate_or_none(a,b) for a,b in pairs))
    lines=[f'{esc(a)}/{esc(b)}: <b>{fmt(q.rate)}</b> · {market_stamp(q)}'+(' · آخرین نرخ ثبت‌شده' if 'last recorded; not live' in q.source else '') if q else f'{esc(a)}/{esc(b)}: —' for (a,b),q in zip(pairs,quotes)]
    await public_send(m,'favorites','\n'.join(lines) or '📭 هنوز ارزی اضافه نکردی.\n➕ اولین ارزت رو ثبت کن!',controls=market_controls('fav',pairs),result=any(q is not None for q in quotes))
async def show_alerts(m,uid):
    rows=db.execute('SELECT id,base,target,direction,threshold FROM alerts WHERE uid=? AND active=1 ORDER BY id',(uid,)).fetchall()
    await public_send(m,'alerts','\n'.join(f'#{i} · {a}/{b} {esc(op)} {fmt(Decimal(v))}' for i,a,b,op,v in rows) or '🔕 هنوز هشداری ثبت نکردی.\n🎯 قیمت هدفت رو تعیین کن!',controls=market_controls('alert',rows))
async def show_portfolio(m,uid):
    rows=db.execute('SELECT base,amount,cost FROM holdings WHERE uid=? ORDER BY base',(uid,)).fetchall()
    quotes=await asyncio.gather(*(rate_or_none(a,'IRT') for a,_,_ in rows))
    total=Decimal(0); cost_total=Decimal(0); missing=0; lines=[]
    for (a,n,cost),q in zip(rows,quotes):
        n=Decimal(n); cost=Decimal(cost)
        if not q: missing+=1; lines.append(f'{a}: {fmt(n)} · نرخ ناموجود'); continue
        value=n*q.rate; total+=value; cost_total+=cost
        lines.append(f'{a}: {fmt(n)} · {fmt(value)} تومان\nسود/زیان: {fmt(value-cost)}'+(' · آخرین نرخ ثبت‌شده '+market_stamp(q) if 'last recorded; not live' in q.source else ''))
    if rows: lines.append(f'\nارزش اقلام دارای نرخ: {fmt(total)} تومان\nسود/زیان همان اقلام: {fmt(total-cost_total)}'+(f'\n{missing} دارایی بدون نرخ' if missing else ''))
    await public_send(m,'portfolio','\n'.join(lines) or '💼 هنوز دارایی ثبت نکردی.\n➕ اولین دارایی‌ات رو اضافه کن!',controls=market_controls('holding',rows),result=any(q is not None for q in quotes))
@dp.message(Command('favorites','favadd','favdel','alerts','alert','alertdel','portfolio','holding','holdingdel','chart'))
async def market_tools(m:Message,bot:Bot):
    if not user_private(m): return
    uid=m.from_user.id; cmd=m.text.split()[0].split('@')[0]; tail=command_tail(m)
    ui_state.pop(uid,None)
    await run_market(m,uid,cmd,tail)

async def run_market(m,uid,cmd,tail,throttle=True):
    if uid!=ADMIN and setting('maintenance')=='1': await public_send(m,'maintenance'); return
    if throttle and not allowed(uid): return
    try:
        if cmd in ('/favadd','/favdel'):
            a,b=pair_from(tail)
            if cmd=='/favadd':
                if db.execute('SELECT count(*) FROM favorites WHERE uid=?',(uid,)).fetchone()[0]>=20: raise ValueError('limit')
                db.execute('INSERT OR IGNORE INTO favorites VALUES (?,?,?)',(uid,a,b))
            else: db.execute('DELETE FROM favorites WHERE uid=? AND base=? AND target=?',(uid,a,b))
            db.commit()
        elif cmd=='/alert':
            match=re.fullmatch(r'(.+?)\s*([<>])\s*([^\s]+)',tail)
            if not match: raise ValueError('format')
            a,b=pair_from(match[1]); threshold=number_arg(match[3])
            if a==STARS_CODE or b==STARS_CODE: raise ValueError('reference only')
            if db.execute('SELECT count(*) FROM alerts WHERE uid=? AND active=1',(uid,)).fetchone()[0]>=20: raise ValueError('limit')
            if db.execute('SELECT count(*) FROM alerts WHERE active=1').fetchone()[0]>=500: raise ValueError('global limit')
            db.execute('INSERT INTO alerts(uid,base,target,direction,threshold) VALUES (?,?,?,?,?)',(uid,a,b,match[2],str(threshold))); db.commit()
        elif cmd=='/alertdel':
            db.execute('DELETE FROM alerts WHERE uid=? AND id=?',(uid,int(tail))); db.commit()
        elif cmd=='/holding':
            symbol,n,cost=tail.split()
            if not known_code(symbol.upper()): raise ValueError('symbol')
            amount=number_arg(n); value=number_arg(cost,True)
            if db.execute('SELECT count(*) FROM holdings WHERE uid=?',(uid,)).fetchone()[0]>=30 and not db.execute('SELECT 1 FROM holdings WHERE uid=? AND base=?',(uid,symbol.upper())).fetchone(): raise ValueError('limit')
            db.execute('INSERT OR REPLACE INTO holdings VALUES (?,?,?,?)',(uid,symbol.upper(),str(amount),str(value))); db.commit()
        elif cmd=='/holdingdel':
            db.execute('DELETE FROM holdings WHERE uid=? AND base=?',(uid,tail.upper())); db.commit()
        elif cmd=='/chart':
            interval,_,pair=tail.partition(' ')
            a,b=pair_from(pair)
            q=await rate_or_none(a,b)
            if not q: raise ValueError('rate')
            h=await optional_market(market.chart(a,b,q,interval=interval.upper()),12,History())
            from engine import aggregate_history
            h=aggregate_history(h,interval.upper())
            if not h:
                await m.answer('داده کافی برای این تایم‌فریم و جفت ارز موجود نیست. برای دلار و ارزهای فیات، بازه روزانه را امتحان کن.',reply_markup=chart_controls()); return
            pic=await asyncio.to_thread(render,a,b,q,h,setting('brand',BRAND))
            await m.answer_photo(BufferedInputFile(pic,'chart.jpg'),caption=f'{a}/{b} • {h.interval} • {h.source}',reply_markup=global_button_markup(chart_controls(),(await m.bot.me()).username,False))
            return
        if cmd.startswith('/fav'): await show_favorites(m,uid)
        elif cmd.startswith('/alert'): await show_alerts(m,uid)
        else: await show_portfolio(m,uid)
    except (ValueError,InvalidOperation,OverflowError):
        await m.answer('ورودی نامعتبر است یا به سقف تعداد ثبت‌ها رسیده‌اید.',reply_markup=market_menu())

def market_menu():
    return menu([[('⭐ ارزهای منتخب','w:favorites'),('🔔 هشدار قیمت','w:alerts')],[('💼 سبد دارایی','w:portfolio'),('📈 نمودار','w:charts')],[('📊 بازار ایران','plus:dash'),('💎 کریپتو','plus:crypto')],[('🧮 ماشین حساب','plus:calc')],[('🏠 خانه','u:home')]])
def chart_controls():
    return menu([[('۱۵ دقیقه','u:chart:15M'),('۳۰ دقیقه','u:chart:30M'),('۱ ساعت','u:chart:1H')],
                 [('۴ ساعت','u:chart:4H'),('روزانه','u:chart:1D'),('هفتگی','u:chart:1W')],[('بازگشت','w:market')]])
def market_controls(kind,rows):
    data=[]
    if kind=='fav':
        data.append([('➕ افزودن ارز','u:add:fav'),('🔄 تازه‌سازی','w:favorites')])
        data.extend([[(f'🗑 {a}/{b}',f'u:del:fav:{a}:{b}')] for a,b in rows])
    elif kind=='alert':
        data.append([('➕ هشدار جدید','u:add:alert')])
        data.extend([[(f'🗑 #{i} {a}/{b}',f'u:del:alert:{i}')] for i,a,b,_,_ in rows])
    else:
        data.append([('➕ ثبت / ویرایش دارایی','u:add:holding'),('🔄 تازه‌سازی','w:portfolio')])
        data.extend([[(f'🗑 {a}',f'u:del:holding:{a}')] for a,_,_ in rows])
    return menu(data+[[('بازگشت','w:market')]])
def set_flow(uid,stage,**data):
    ui_state[uid]=dict(stage=stage,expires=time.monotonic()+600,**data)
    ui_state.move_to_end(uid)
    while len(ui_state)>1000: ui_state.popitem(last=False)
def flow(uid):
    d=ui_state.get(uid)
    if d and d['expires']>time.monotonic(): return d
    ui_state.pop(uid,None); return None
def cancel_controls(admin=False):
    return menu([[('لغو','a:home' if admin else 'w:market')]])
def user_callback(c):
    m=c.message
    return isinstance(m,Message) and m.chat.type=='private' and m.chat.id==c.from_user.id and (c.from_user.id==ADMIN or not db.execute('SELECT 1 FROM blocked WHERE uid=?',(c.from_user.id,)).fetchone())
def asset_code(value):
    code=value.strip().upper()
    if known_code(code): return code
    req=parse(value)
    if req and req.amount==1 and not req.target: return req.base
    raise ValueError('asset')
@dp.callback_query(F.data.in_({'w:favorites','w:alerts','w:portfolio','w:charts','w:market'}) | F.data.startswith('u:'))
async def market_shortcut(c:CallbackQuery,bot:Bot):
    if not user_callback(c): await c.answer('این بخش فقط در پیوی ربات فعال است.',show_alert=True); return
    uid=c.from_user.id; m=c.message; action=c.data
    if uid!=ADMIN and setting('maintenance')=='1': await c.answer(plain('maintenance')[:200],show_alert=True); return
    await c.answer()
    if action=='w:market':
        ui_state.pop(uid,None); await m.answer('📊 امکانات بازار\n\n⭐ ارزهای دلخواهت رو دنبال کن.\n🔔 برای قیمت هدف هشدار بساز.\n💼 دارایی‌هات رو مدیریت کن.\n📈 نمودار بازار رو ببین.\n\n👇 بخش موردنظرت رو انتخاب کن.',reply_markup=market_menu()); return
    if action=='u:home':
        ui_state.pop(uid,None); await send_welcome(m,bot); return
    if action in ('w:favorites','w:alerts','w:portfolio'):
        ui_state.pop(uid,None)
        if not allowed(uid): return
        await {'w:favorites':show_favorites,'w:alerts':show_alerts,'w:portfolio':show_portfolio}[action](m,uid); return
    if action=='w:charts':
        ui_state.pop(uid,None); await m.answer('📈 تایم‌فریم نمودار را انتخاب کن.\n⏱️ بازه‌های زمانی بر اساس داده موجود نمایش داده می‌شن.',reply_markup=chart_controls()); return
    if action.startswith('u:add:'):
        kind=action.split(':')[-1]
        if kind not in ('fav','alert','holding'): return
        set_flow(uid,'asset_'+kind)
        await m.answer('⌨️ نام ارز یا جفت ارز را بفرست.\n💎 مثال: بیت‌کوین، نفت، BTC USD' if kind!='holding' else '💼 نام یا کد دارایی را بفرست.\n🪙 مثال: طلا یا BTC',reply_markup=cancel_controls()); return
    if action.startswith('u:chart:'):
        interval=action.split(':')[-1]
        if interval not in ('15M','30M','1H','4H','1D','1W'): return
        set_flow(uid,'chart_pair',interval=interval)
        await m.answer('⌨️ نام ارز یا جفت ارز را بفرست.\n📈 مثال BTC USD یا دلار.',reply_markup=cancel_controls()); return
    if action in ('u:dir:up','u:dir:down'):
        d=flow(uid)
        if not d or d['stage']!='alert_dir': return
        set_flow(uid,'alert_threshold',pair=d['pair'],direction='>' if action.endswith('up') else '<')
        await m.answer('🎯 قیمت هدف را به '+d['pair'][1]+' وارد کنید.',reply_markup=cancel_controls()); return
    if action.startswith('u:del:'):
        if len(action)>64: return
        set_flow(uid,'delete',payload=action[6:])
        await m.answer('🗑️ این مورد حذف شود؟',reply_markup=menu([[('✅ حذف','u:confirmdel'),('لغو','w:market')]])); return
    if action=='u:confirmdel':
        d=flow(uid)
        if not d or d['stage']!='delete': return
        p=d['payload'].split(':'); ui_state.pop(uid,None)
        if p[0]=='fav' and len(p)==3 and all(known_code(v) for v in p[1:]): await run_market(m,uid,'/favdel',' '.join(p[1:]),False)
        elif p[0]=='alert' and len(p)==2 and p[1].isdigit(): await run_market(m,uid,'/alertdel',p[1],False)
        elif p[0]=='holding' and len(p)==2 and known_code(p[1]): await run_market(m,uid,'/holdingdel',p[1],False)
        return
async def capture_market_ui(m,bot):
    if not m.from_user or m.chat.type!='private' or m.from_user.id!=m.chat.id: return False
    uid=m.from_user.id; d=flow(uid)
    if not d: return False
    if not user_private(m) or (uid!=ADMIN and setting('maintenance')=='1'): ui_state.pop(uid,None); return True
    stage=d['stage']; value=(m.text or '').strip()
    if stage=='smart_calc':
        ui_state.pop(uid,None); await send_calculation(m,value); return True
    if stage.startswith('admin_'):
        if uid!=ADMIN: ui_state.pop(uid,None); return True
        return await capture_admin_ui(m,bot,d)
    if not value: return True
    try:
        if stage=='asset_fav':
            a,b=pair_from(value); ui_state.pop(uid,None); await run_market(m,uid,'/favadd',a+' '+b,False)
        elif stage=='asset_alert':
            a,b=pair_from(value)
            if STARS_CODE in (a,b): raise ValueError('reference')
            set_flow(uid,'alert_dir',pair=(a,b))
            await m.answer('🔔 جهت هشدار را انتخاب کن.\n🎯 وقتی قیمت به حد مشخص رسید خبرت می‌کنیم.',reply_markup=menu([[('📈 بیشتر یا مساوی','u:dir:up'),('📉 کمتر یا مساوی','u:dir:down')],[('لغو','w:market')]]))
        elif stage=='alert_threshold':
            n=number_arg(value); ui_state.pop(uid,None); await run_market(m,uid,'/alert',' '.join(d['pair'])+' '+d['direction']+' '+str(n),False)
        elif stage=='asset_holding':
            a=asset_code(value); set_flow(uid,'holding_amount',asset=a); await m.answer('🔢 تعداد یا مقدار دارایی را وارد کن.',reply_markup=cancel_controls())
        elif stage=='holding_amount':
            n=number_arg(value); set_flow(uid,'holding_cost',asset=d['asset'],amount=str(n)); await m.answer('💰 کل مبلغ خرید این دارایی به تومان را وارد کن.\n🧾 نه قیمت هر واحد.',reply_markup=cancel_controls())
        elif stage=='holding_cost':
            cost=number_arg(value,True); ui_state.pop(uid,None); await run_market(m,uid,'/holding',d['asset']+' '+d['amount']+' '+str(cost),False)
        elif stage=='chart_pair':
            a,b=pair_from(value); ui_state.pop(uid,None); await run_market(m,uid,'/chart',d['interval']+' '+a+' '+b,False)
        else:
            await m.answer('لطفاً یکی از دکمه‌ها را انتخاب کنید.',reply_markup=cancel_controls()); return True
    except (ValueError,InvalidOperation,OverflowError):
        await m.answer('مقدار یا نام ارز معتبر نیست؛ دوباره وارد کنید.',reply_markup=cancel_controls())
    return True

async def warm_loop():
    while True:
        if setting('warm_cache','1')=='1':
            await asyncio.gather(*(rate_or_none(a,b) for a,b in HOT_PAIRS))
        await asyncio.sleep(15)
async def alerts_loop(bot):
    while True:
        try:
            rows=db.execute('SELECT id,uid,base,target,direction,threshold FROM alerts WHERE active=1 ORDER BY id').fetchall()
            pairs=sorted({(a,b) for _,_,a,b,_,_ in rows})
            quotes={}
            for i in range(0,len(pairs),12):
                batch=pairs[i:i+12]
                quotes.update(zip(batch,await asyncio.gather(*(rate_or_none(a,b) for a,b in batch))))
            for aid,uid,a,b,op,t in rows:
                q=quotes.get((a,b))
                if not q or 'last recorded; not live' in q.source or time.time()-q.ts>900 or q.ts>time.time()+300 or not alert_met(op,q.rate,Decimal(t)): continue
                if not db.execute('SELECT 1 FROM alerts WHERE id=? AND active=1',(aid,)).fetchone(): continue
                if db.execute('SELECT 1 FROM blocked WHERE uid=?',(uid,)).fetchone(): continue
                if not (await sponsor_gate.check(bot,uid))[0]:continue
                vals=dict(base=esc(a),target=esc(b),price=fmt(q.rate),threshold=fmt(Decimal(t)),time=market_stamp(q),source=esc(q.source))
                try:
                    await bot.send_message(uid,tmpl('alert_hit',vals,False),parse_mode='HTML',reply_markup=global_button_markup(None,(await bot.me()).username,False))
                except TelegramForbiddenError: pass
                except TelegramRetryAfter as e:
                    await asyncio.sleep(min(e.retry_after,60)); continue
                except Exception: continue
                db.execute('UPDATE alerts SET active=0 WHERE id=?',(aid,)); db.commit()
        except Exception as e: logging.warning('Alert worker: %s',type(e).__name__)
        await asyncio.sleep(30)
async def channels_loop(bot):
    while True:
        try:
            rows=db.execute('SELECT chat,pairs,minutes FROM channels WHERE next_at<=?',(time.time(),)).fetchall()
            for chat,raw,minutes in rows:
                # Reserve the next slot before sending; avoid duplicate posts on restart.
                db.execute('UPDATE channels SET next_at=? WHERE chat=?',(time.time()+minutes*60,chat)); db.commit()
                pairs=json.loads(raw)
                for a,b in pairs:
                    try:
                        req=Request(Decimal(1),a,b)
                        target,q,extra,pic=await produce(req)
                        text=tmpl('channel_post',{'content':caption(req,target,q,extra,False)},False)
                        if len(html.unescape(re.sub(r'<[^>]*>','',text)))>1024: text=caption(req,target,q,extra,False)
                        await bot.send_photo(chat if chat.startswith('@') else int(chat),BufferedInputFile(pic,'market.jpg'),caption=text,parse_mode='HTML',reply_markup=global_button_markup(None,(await bot.me()).username,False))
                    except Exception as e: logging.warning('Channel delivery failed: %s',type(e).__name__)
                    await asyncio.sleep(1)
        except Exception as e: logging.warning('Channel worker: %s',type(e).__name__)
        await asyncio.sleep(20)

def admin_tools_text():
    top=db.execute('SELECT base,hits FROM market_usage ORDER BY hits DESC LIMIT 10').fetchall()
    active=db.execute('SELECT count(*) FROM users WHERE last_seen>?',(time.time()-86400,)).fetchone()[0]
    alerts=db.execute('SELECT count(*) FROM alerts WHERE active=1').fetchone()[0]
    avg=f'{sum(latency)/len(latency):.2f}s' if latency else '—'
    return ('کاربران فعال ۲۴ ساعت: '+str(active)+'\nهشدارهای فعال: '+str(alerts)+'\nمیانگین زمان ارسال: '+avg+
            '\nارزهای محبوب: '+', '.join(f'{a}: {n}' for a,n in top)+
            '\n\n/maintenance on|off\n/block ID\n/unblock ID\n/cache 5..60\n/warm on|off\n/providers\n/provider HOST on|off\n/channeladd @channel 15 BTC,USD,GOLD18\n/channeldel @channel\n/channels\n/broadcast (reply to a message)\n/broadcastcancel')
async def broadcast_run(bot,source,mid):
    delivered=0; failed=0
    try:
        rows=db.execute('SELECT id FROM users WHERE id NOT IN (SELECT uid FROM blocked)').fetchall()
        for (uid,) in rows:
            try: await bot.copy_message(uid,source,mid); delivered+=1
            except TelegramRetryAfter as e:
                await asyncio.sleep(min(e.retry_after,60))
                try: await bot.copy_message(uid,source,mid); delivered+=1
                except Exception: failed+=1
            except Exception: failed+=1
            await asyncio.sleep(.08)
    finally:
        try: await bot.send_message(ADMIN,f'ارسال همگانی: موفق {delivered}، ناموفق {failed}')
        except Exception: pass

@dp.message(Command('marketadmin','maintenance','block','unblock','cache','warm','providers','provider','channeladd','channeldel','channels','broadcast','broadcastcancel'))
async def market_admin(m:Message,bot:Bot):
    global broadcast_task
    if not is_admin_private(m) or not m.from_user or m.from_user.id!=ADMIN: return
    ui_state.pop(ADMIN,None)
    cmd=m.text.split()[0].split('@')[0]; tail=command_tail(m)
    await run_admin(m,bot,cmd,tail)

async def run_admin(m,bot,cmd,tail):
    global broadcast_task
    try:
        if cmd=='/marketadmin': await show_admin_home(m); return
        if cmd in ('/maintenance','/warm'):
            if tail not in ('on','off'): raise ValueError('switch')
            save('maintenance' if cmd=='/maintenance' else 'warm_cache','1' if tail=='on' else '0')
        elif cmd in ('/block','/unblock'):
            uid=int(tail)
            if uid==ADMIN or uid<=0: raise ValueError('id')
            if cmd=='/block': db.execute('INSERT OR IGNORE INTO blocked VALUES (?)',(uid,))
            else: db.execute('DELETE FROM blocked WHERE uid=?',(uid,))
            db.commit()
        elif cmd=='/cache':
            seconds=int(tail)
            if not 5<=seconds<=60: raise ValueError('ttl')
            market.quote_ttl=seconds; save('quote_ttl',str(seconds)); market.quotes.clear(); market.quote_failures.clear(); photo_cache.clear(); fast_market.clear()
        elif cmd=='/providers':
            lines=[f'{host} {"OFF" if host in market.disabled else "ON"} · OK {v["ok"]} · ERR {v["errors"]} · {v["last_ms"]}ms' for host,v in sorted(market.provider_stats.items())]
            await m.answer('\n'.join(lines) or 'هنوز درخواستی ثبت نشده.'); return
        elif cmd=='/provider':
            host,switch=tail.split()
            if host not in market.provider_stats or switch not in ('on','off'): raise ValueError('provider')
            if switch=='on': market.disabled.discard(host)
            else: market.disabled.add(host)
            market.cache.clear(); market.quotes.clear(); market.quote_failures.clear(); market.retry_after.clear(); market.nob_retry_after=0; photo_cache.clear(); fast_market.clear(); save('disabled_providers',json.dumps(sorted(market.disabled)))
        elif cmd=='/channeladd':
            chat,minutes,assets=tail.split(maxsplit=2); minutes=int(minutes)
            if not re.fullmatch(r'@[A-Za-z0-9_]{5,32}|-100[0-9]{5,18}',chat) or not 5<=minutes<=1440: raise ValueError('channel')
            target_chat=chat if chat.startswith('@') else int(chat)
            info=await bot.get_chat(target_chat)
            if info.type!='channel': raise ValueError('not channel')
            me=await bot.get_chat_member(info.id,(await bot.me()).id)
            if me.status!='administrator' or not getattr(me,'can_post_messages',False): raise ValueError('permission')
            pairs=[pair_from(t.strip()) for t in assets.split(',')]
            if not 1<=len(pairs)<=8: raise ValueError('pairs')
            db.execute('INSERT OR REPLACE INTO channels VALUES (?,?,?,?)',(str(info.id),json.dumps(pairs),minutes,time.time()+minutes*60)); db.commit()
            await m.answer(f'کانال {info.id} ثبت شد؛ انتشار از چرخه بعد آغاز می‌شود.',reply_markup=admin_home_controls()); return
        elif cmd=='/channeldel':
            chat=tail
            if chat.startswith('@'): chat=str((await bot.get_chat(chat)).id)
            db.execute('DELETE FROM channels WHERE chat=?',(chat,)); db.commit()
        elif cmd=='/channels':
            rows=db.execute('SELECT chat,pairs,minutes FROM channels').fetchall()
            await m.answer('\n'.join(f'{c}: {p} / {n}min' for c,p,n in rows) or 'کانالی ثبت نشده.'); return
        elif cmd=='/broadcast':
            if not m.reply_to_message: raise ValueError('reply')
            if broadcast_task and not broadcast_task.done(): await m.answer('ارسال در جریان است.'); return
            nonce=secrets.token_urlsafe(10)
            save('broadcast_draft',json.dumps(dict(nonce=nonce,mid=m.reply_to_message.message_id,expires=time.time()+300)))
            await m.answer('پیام ریپلای‌شده برای کاربران ثبت‌شده ارسال شود؟',reply_markup=menu([[('تأیید ارسال','bc:'+nonce),('لغو','bc:cancel')]])); return
        elif cmd=='/broadcastcancel':
            save('broadcast_draft','')
            if broadcast_task and not broadcast_task.done(): broadcast_task.cancel()
        await m.answer('✅ ذخیره شد',reply_markup=admin_home_controls())
    except (ValueError,InvalidOperation,TelegramBadRequest,TelegramForbiddenError):
        await m.answer('ورودی یا دسترسی نامعتبر.',reply_markup=admin_home_controls())
@dp.callback_query(F.data.startswith('bc:'))
async def broadcast_confirm(c:CallbackQuery,bot:Bot):
    global broadcast_task
    if c.from_user.id!=ADMIN or not is_admin_private(c.message): await c.answer(); return
    await c.answer()
    raw=setting('broadcast_draft')
    if not raw: return
    draft=json.loads(raw)
    if c.data=='bc:cancel': save('broadcast_draft',''); await c.message.answer('لغو شد'); return
    if c.data!='bc:'+draft['nonce'] or time.time()>draft['expires']: return
    if broadcast_task and not broadcast_task.done(): return
    save('broadcast_draft','')
    broadcast_task=asyncio.create_task(broadcast_run(bot,ADMIN,draft['mid']))
    await c.message.answer('ارسال همگانی شروع شد.',reply_markup=admin_home_controls())


sponsor_gate=SponsorGate(setting,save,ADMIN,public_send,lambda uid:bool(db.execute('SELECT 1 FROM blocked WHERE uid=?',(uid,)).fetchone()))

@dp.callback_query(F.data=='join:check')
async def verify_sponsor_join(c:CallbackQuery,bot:Bot):
    if not private_event(c):await c.answer('در گروه عضویت اجباری نیست.');return
    uid=c.from_user.id
    if uid!=ADMIN and sponsor_gate.blocked(uid):await c.answer('دسترسی محدود است.',show_alert=True);return
    await c.answer('در حال بررسی عضویت…')
    ok,missing,error=await sponsor_gate.check(bot,uid,force=True)
    if ok:
        await public_send(c.message,'join_verified')
        await send_welcome(c.message,bot)
    else:await sponsor_gate.notify(c.message,uid,missing,error,force=True)

@dp.chat_member()
async def invalidate_membership(update:ChatMemberUpdated):
    if update.chat.type=='channel' and sponsor_gate.active():
        sponsor_gate.invalidate(update.new_chat_member.user.id,update.chat.id)

@dp.my_chat_member()
async def invalidate_bot_membership(update:ChatMemberUpdated):
    if update.chat.type=='channel':sponsor_gate.clear()

async def show_join_admin(m):
    rows=sponsor_gate.channels()
    lines=['🔒 جوین اجباری پیوی: '+('فعال ✅' if sponsor_gate.active() else 'غیرفعال ⛔'),'',
           'گروه‌ها و Inline آزاد هستند. در پیوی و مینی‌اپ شخصی، عضویت در تمام کانال‌های زیر الزامی است.']
    lines.extend(f'{i+1}. {row["title"]} | {row["id"]}' for i,row in enumerate(rows))
    if not rows:lines.append('هنوز کانالی تعریف نشده.')
    controls=[[('خاموش کردن' if sponsor_gate.active() else 'روشن کردن','a:join:off' if sponsor_gate.active() else 'a:join:on')],
              [('➕ افزودن کانال اسپانسر','a:join:add')]]
    controls += [[('🗑 '+row['title'][:32],'a:join:del:'+str(row['id']))] for row in rows]
    controls += [[('بازگشت','a:home')]]
    await m.answer('\n'.join(lines),reply_markup=menu(controls))

def admin_home_controls():
    return menu([[('🎨 طراحی و متن‌ها','txt:menu'),('📊 آمار','a:stats')],
                 [('⚡ سرعت و کش','a:speed'),('🌐 منابع قیمت','a:providers')],
                 [('📢 کانال‌ها','a:channels'),('📣 ارسال همگانی','a:broadcast')],
                 [('👥 کاربران','a:users'),('🛠 تعمیرات','a:maintenance')],
                 [('🏷 برند و اسپانسر','a:brand'),('🔒 جوین اجباری','a:join')],
                 [('🩺 سلامت API','a:health'),('⭐ نرخ استارز','a:star_rate')],
                 [('✨ تنظیم Mini App','plus:miniadmin'),('🗂 فایل‌ها و طرح‌ها','plus:media')],
                 [('🏠 خانه','u:home')]])
def media_controls():
    return menu([[('🎨 طرح کریپتو','plus:cryptoart'),('🖼 طرح بازار ایران','plus:iranart')],[('طرح قدیمی مینی‌اپ','plus:art')],
                 [('📦 ساخت بکاپ','plus:backupnew'),('📥 آخرین بکاپ','plus:backuplatest')],
                 [('بازگشت','a:home')]])

async def show_media(m):
    if not is_admin_private(m):return
    files=[('کریپتو',fast_market.crypto_art),('بازار ایران',fast_market.iran_art),('طرح قدیمی مینی‌اپ',fast_market.art)]
    lines=['🗂 فایل‌ها و طرح‌ها','']
    for label,path in files:
        lines.append(label+' | '+(f'ذخیره شده ({path.stat().st_size/1024:.0f} KB)' if path.is_file() else 'پیش‌فرض'))
    archives=backup_files(DATA)
    lines.extend(['',f'📦 تعداد بکاپ‌های سرور: {len(archives)}','بکاپ شامل دیتابیس و تصاویر اختصاصی است. توکن و فایل محیطی ارسال نمی‌شود.'])
    await m.answer('\n'.join(lines),reply_markup=media_controls())

async def send_data_backup(m,create=True):
    if not is_admin_private(m):return
    if backup_lock.locked():
        await m.answer('⏳ بکاپ دیگری در حال انجام است.');return
    async with backup_lock:
        try:
            if create:
                path=await asyncio.to_thread(create_backup,DATA)
            else:
                files=await asyncio.to_thread(backup_files,DATA)
                if not files:
                    await m.answer('هنوز بکاپی وجود ندارد.',reply_markup=media_controls());return
                path=files[0]
            if path.stat().st_size>SEND_LIMIT:
                await m.answer('✅ بکاپ روی سرور ذخیره شده ولی از حد ارسال تلگرام بزرگ‌تر است.\n'+str(path),reply_markup=media_controls());return
            try:
                await m.answer_document(FSInputFile(path),caption='📦 بکاپ Viper Exchange\nشامل اطلاعات خصوصی کاربران و تنظیمات ربات است. فایل را امن نگه دارید.\nتوکن و کلیدهای محیطی در این بکاپ نیست.',reply_markup=media_controls())
            except Exception:
                logging.exception('Backup delivery failed')
                await m.answer('✅ بکاپ روی سرور ذخیره شد؛ ارسال فایل ناموفق بود. از دکمه آخرین بکاپ دوباره تلاش کنید.',reply_markup=media_controls())
        except Exception:
            logging.exception('Backup creation failed')
            await m.answer('⚠️ ساخت یا خواندن بکاپ ناموفق بود.',reply_markup=media_controls())

async def show_admin_home(m):
    if not is_admin_private(m): return
    await m.answer('⚙️ پنل مدیریت Viper Exchange',reply_markup=admin_home_controls())
def admin_back():
    return menu([[('بازگشت','a:home')]])
def stats_text():
    total=db.execute('SELECT count(*) FROM users').fetchone()[0]
    return 'کل کاربران: '+str(total)+'\n'+admin_tools_text().split('\n\n/maintenance')[0]
def speed_controls():
    return menu([[('کش ۵ ثانیه','a:ttl:5'),('۱۲ ثانیه','a:ttl:12'),('۳۰ ثانیه','a:ttl:30')],
                 [('۶۰ ثانیه','a:ttl:60'),('مدت دلخواه','a:input:cache')],
                 [('فعال‌سازی کش گرم','a:warm:on'),('غیرفعال‌سازی','a:warm:off')],[('⚡ کانال خصوصی کش تصاویر','plus:storage')],[('بازگشت','a:home')]])
async def show_channels_admin(m):
    rows=db.execute('SELECT chat,pairs,minutes FROM channels ORDER BY chat').fetchall()
    text='\n'.join(f'{c}: '+', '.join(a+'/'+b for a,b in json.loads(p))+f' | {n} دقیقه' for c,p,n in rows) or 'کانالی ثبت نشده.'
    kb=[[('➕ افزودن کانال','a:input:channel')]]+[[(f'🗑 {c}','a:channeldelete:'+c)] for c,_,_ in rows[:50]]+[[('بازگشت','a:home')]]
    await m.answer(text,reply_markup=menu(kb))
async def show_providers_admin(m):
    hosts=sorted(set(market.provider_stats)|market.disabled)
    rows=[]; lines=[]
    for i,host in enumerate(hosts[:30]):
        v=market.provider_stats.get(host,dict(ok=0,errors=0,last_ms=0))
        off=host in market.disabled
        lines.append(f'{i+1}. {host} | {"خاموش" if off else "روشن"} | OK {v["ok"]} / ERR {v["errors"]} / {v["last_ms"]}ms')
        rows.append([(f'{i+1}. {"فعال" if off else "غیرفعال"} کردن',f'a:provider:{i}')])
    set_flow(ADMIN,'admin_provider_list',hosts=hosts[:30])
    await m.answer('\n'.join(lines) or 'هنوز درخواستی ثبت نشده.',reply_markup=menu(rows+[[('🔄 تازه‌سازی','a:providers'),('بازگشت','a:home')]]))
@dp.callback_query(F.data.startswith('a:'))
async def admin_ui(c:CallbackQuery,bot:Bot):
    if c.from_user.id!=ADMIN or not is_admin_private(c.message): await c.answer('دسترسی غیرمجاز',show_alert=True); return
    await c.answer(); m=c.message; action=c.data[2:]; p=action.split(':')
    if action=='home':
        ui_state.pop(ADMIN,None); text_edit.clear(); await show_admin_home(m); return
    if action=='star_rate':
        text_edit.clear()
        ui_state.pop(ADMIN,None)
        q=await optional_market(market.stars_reference(),6)
        body='قیمت خرید استارز از Fragment در دسترس نیست.'
        if q:
            stamp=datetime.fromtimestamp(q.ts,ZoneInfo('Asia/Tehran')).strftime('%H:%M:%S')
            body=f'⭐ هر استار {fmt_rate(q.rate)} دلار\nقیمت خرید ۲٬۰۰۰ استارز {fmt_rate(q.rate*2000)} دلار\nدریافت از Fragment در ساعت {stamp}'
        await m.answer(body,reply_markup=admin_back())
        return
    if action=='join' or action.startswith('join:'):
        ui_state.pop(ADMIN,None);text_edit.clear()
        if action=='join:add':
            if len(sponsor_gate.channels())>=MAX_CHANNELS:
                await m.answer('حداکثر ۱۰ کانال.');await show_join_admin(m);return
            set_flow(ADMIN,'admin_join_add')
            await m.answer('ابتدا ربات را ادمین کانال کن. سپس @username یا لینک عمومی کانال را بفرست.\nبرای کانال خصوصی: شناسه عددی -100... و لینک دعوت معتبر را در یک پیام با فاصله بفرست.',reply_markup=cancel_controls(True));return
        if action=='join:on':
            rows=sponsor_gate.channels()
            if not rows:await m.answer('اول حداقل یک کانال اضافه کن.');await show_join_admin(m);return
            try:
                me=await bot.me()
                members=await asyncio.gather(*(asyncio.wait_for(bot.get_chat_member(row['id'],me.id),4) for row in rows))
                if any(member.status not in ('creator','administrator') for member in members):raise ValueError('not admin')
            except Exception:
                await m.answer('⚠️ ربات باید در همه کانال‌ها ادمین باشد. فعال نشد.');await show_join_admin(m);return
            sponsor_gate.set_enabled(True)
        elif action=='join:off':sponsor_gate.set_enabled(False)
        elif action.startswith('join:del:'):
            try:cid=int(action.split(':')[-1])
            except ValueError:return
            sponsor_gate.set_channels([row for row in sponsor_gate.channels() if row['id']!=cid])
        await show_join_admin(m);return
    if action=='stats':
        ui_state.pop(ADMIN,None); await m.answer(stats_text(),reply_markup=admin_back()); return
    if action=='speed':
        ui_state.pop(ADMIN,None); await m.answer(f'کش آماده: {len(fast_market.ready)} | Hit: {fast_market.metrics["hit"]} | File hit: {fast_market.metrics["file_hit"]}\nکش قیمت: {market.quote_ttl} ثانیه\nکش گرم: '+('فعال' if setting('warm_cache','1')=='1' else 'غیرفعال'),reply_markup=speed_controls()); return
    if action=='providers': await show_providers_admin(m); return
    if action=='channels':
        ui_state.pop(ADMIN,None); await show_channels_admin(m); return
    if action=='users':
        ui_state.pop(ADMIN,None)
        rows=db.execute('SELECT uid FROM blocked ORDER BY uid LIMIT 50').fetchall()
        await m.answer('کاربران مسدود: '+str(db.execute('SELECT count(*) FROM blocked').fetchone()[0]),reply_markup=menu([[('🚫 مسدود کردن','a:input:block'),('✅ رفع مسدودی','a:input:unblock')]]+[[(f'رفع مسدودی {uid}','a:unblock:'+str(uid))] for (uid,) in rows]+[[('بازگشت','a:home')]])); return
    if action=='maintenance':
        ui_state.pop(ADMIN,None)
        await m.answer('حالت تعمیرات: '+('فعال' if setting('maintenance')=='1' else 'غیرفعال'),reply_markup=menu([[('فعال','a:maint:on'),('غیرفعال','a:maint:off')],[('بازگشت','a:home')]])); return
    if action=='brand':
        ui_state.pop(ADMIN,None)
        await m.answer('تنظیمات برند و تبلیغات',reply_markup=menu([[('نام برند','a:input:brand'),('لینک اسپانسر','a:input:sponsor')],[('متن تبلیغ','a:input:ad'),('ایموجی عمومی','a:emoji')],[('بازگشت','a:home')]])); return
    if action=='emoji':
        await m.answer('بخش ایموجی را انتخاب کنید.',reply_markup=menu([[('برند','a:em:brand'),('عنوان ارز','a:em:coin')],[('قیمت','a:em:money'),('زمان','a:em:time')],[('بازگشت','a:brand')]])); return
    if action=='health':
        ui_state.pop(ADMIN,None)
        await m.answer(await rate_health(),reply_markup=admin_back());return
    if action=='broadcast':
        ui_state.pop(ADMIN,None)
        await m.answer('ارسال همگانی فقط پس از تأیید شما انجام می‌شود.',reply_markup=menu([[('➕ ارسال جدید','a:input:broadcast'),('توقف ارسال','a:stopbroadcast')],[('بازگشت','a:home')]])); return
    if action=='stopbroadcast': await run_admin(m,bot,'/broadcastcancel',''); return
    if len(p)==2 and p[0]=='ttl' and p[1] in ('5','12','30','60'):
        await run_admin(m,bot,'/cache',p[1]); return
    if len(p)==2 and p[0] in ('warm','maint') and p[1] in ('on','off'):
        await run_admin(m,bot,'/warm' if p[0]=='warm' else '/maintenance',p[1]); return
    if len(p)==2 and p[0]=='unblock' and p[1].isdigit():
        await run_admin(m,bot,'/unblock',p[1]); return
    if len(p)==2 and p[0]=='provider' and p[1].isdigit():
        d=flow(ADMIN); i=int(p[1])
        if not d or d['stage']!='admin_provider_list' or i>=len(d['hosts']): return
        host=d['hosts'][i]; await run_admin(m,bot,'/provider',host+' '+('on' if host in market.disabled else 'off')); return
    if len(p)==2 and p[0]=='channeldelete' and re.fullmatch(r'-100[0-9]{5,18}',p[1]):
        set_flow(ADMIN,'admin_channel_delete',chat=p[1]); await m.answer('انتشار خودکار این کانال حذف شود؟',reply_markup=menu([[('✅ حذف','a:confirmchannel'),('لغو','a:channels')]])); return
    if action=='confirmchannel':
        d=flow(ADMIN)
        if d and d['stage']=='admin_channel_delete':
            ui_state.pop(ADMIN,None); await run_admin(m,bot,'/channeldel',d['chat']); await show_channels_admin(m)
        return
    if len(p)==2 and p[0]=='em' and p[1] in ('brand','coin','money','time'):
        set_flow(ADMIN,'admin_emoji',key=p[1]); text_edit.clear(); await m.answer('ایموجی پرمیوم را بفرستید؛ برای حذف عدد 0 را وارد کنید.',reply_markup=cancel_controls(True)); return
    if len(p)==2 and p[0]=='input':
        prompts={'cache':'مدت کش را بین ۵ تا ۶۰ ثانیه وارد کنید.','block':'شناسه عددی کاربر را وارد کنید.','unblock':'شناسه عددی کاربر را وارد کنید.',
                 'channel':'آیدی کانال یا شناسه عددی آن را وارد کنید. ربات باید ادمین کانال باشد.',
                 'broadcast':'متن، عکس یا پیام موردنظر برای ارسال همگانی را بفرستید.',
                 'brand':'نام برند را وارد کنید.','sponsor':'لینک https://t.me/... را بفرستید.','ad':'متن دکمه تبلیغ را بفرستید.'}
        if p[1] not in prompts: return
        text_edit.clear(); set_flow(ADMIN,'admin_'+p[1]); await m.answer(prompts[p[1]],reply_markup=cancel_controls(True))
async def capture_admin_ui(m,bot,d):
    stage=d['stage']; value=(m.text or '').strip()
    try:
        if stage=='admin_join_add':
            try:row=await channel_info(bot,value)
            except Exception:
                await m.answer('⚠️ کانال یا لینک نامعتبر است، یا ربات ادمین کانال نیست. دوباره بفرست.',reply_markup=cancel_controls(True));return True
            rows=sponsor_gate.channels()
            if len(rows)>=MAX_CHANNELS and not any(x['id']==row['id'] for x in rows):
                await m.answer('حداکثر ۱۰ کانال.');return True
            sponsor_gate.set_channels([x for x in rows if x['id']!=row['id']]+[row])
            ui_state.pop(ADMIN,None);await m.answer('✅ کانال اسپانسر ثبت شد.');await show_join_admin(m);return True
        if stage=='admin_fast_storage':
            if value=='0':chat=''
            else:
                if not re.fullmatch(r'-100[0-9]{5,18}',value):raise ValueError('chat')
                try:
                    info=await bot.get_chat(int(value))
                    member=await bot.get_chat_member(info.id,(await bot.me()).id)
                except (TelegramBadRequest,TelegramForbiddenError):raise ValueError('permission')
                if info.type!='channel' or info.username or member.status!='administrator' or not getattr(member,'can_post_messages',False) or not getattr(member,'can_delete_messages',False):raise ValueError('private channel permission')
                chat=str(info.id)
            save('fast_storage_chat',chat);ui_state.pop(ADMIN,None)
            await m.answer('✅ تنظیم کش تصاویر ذخیره شد.',reply_markup=speed_controls());return True
        if stage=='admin_miniapp':
            if value=='0': url=''
            else:
                u=urlsplit(value)
                if u.scheme!='https' or not u.hostname or u.username or u.password or u.query or u.fragment or u.path not in ('','/'): raise ValueError('url')
                url=value.rstrip('/')+'/'
            save('miniapp_url',url);ui_state.pop(ADMIN,None)
            await m.answer('✅ تنظیم مینی‌اپ ذخیره شد. از منوی شروع بازش کنید.',reply_markup=admin_home_controls());return True
        if stage=='admin_iran_art':
            if value!='0':await m.answer('قالب بازار ایران را به‌صورت فایل JPG بفرستید.');return True
            fast_market.iran_art.unlink(missing_ok=True);fast_market.clear();ui_state.pop(ADMIN,None)
            await m.answer('✅ طرح پیش‌فرض بازار ایران فعال شد.',reply_markup=media_controls());return True
        if stage=='admin_crypto_art':
            if value!='0':await m.answer('قالب کریپتو را به‌صورت فایل JPG بفرستید.');return True
            fast_market.crypto_art.unlink(missing_ok=True);fast_market.clear();ui_state.pop(ADMIN,None)
            await m.answer('✅ طرح پیش‌فرض کریپتو فعال شد.',reply_markup=media_controls());return True
        if stage=='admin_dashboard_art':
            if value!='0':await m.answer('قالب را به‌صورت فایل JPG بفرستید.');return True
            fast_market.art.unlink(missing_ok=True);fast_market.dashboard=None;ui_state.pop(ADMIN,None)
            await m.answer('✅ طرح پیش‌فرض مشکی‌طلایی وایپر فعال شد.',reply_markup=media_controls());return True
        if stage=='admin_broadcast':
            if broadcast_task and not broadcast_task.done(): await m.answer('ارسال دیگری در جریان است.',reply_markup=admin_back()); return True
            nonce=secrets.token_urlsafe(10); save('broadcast_draft',json.dumps(dict(nonce=nonce,mid=m.message_id,expires=time.time()+300)))
            ui_state.pop(ADMIN,None)
            await m.answer('این پیام برای کاربران ثبت‌شده ارسال شود؟',reply_markup=menu([[('✅ تأیید ارسال','bc:'+nonce),('لغو','bc:cancel')]])); return True
        if stage=='admin_channel':
            if not re.fullmatch(r'@[A-Za-z0-9_]{5,32}|-100[0-9]{5,18}',value): raise ValueError('channel')
            set_flow(ADMIN,'admin_channel_minutes',chat=value); await m.answer('فاصله انتشار بر حسب دقیقه (۵ تا ۱۴۴۰) را وارد کنید.',reply_markup=cancel_controls(True)); return True
        if stage=='admin_channel_minutes':
            n=int(value)
            if not 5<=n<=1440: raise ValueError('minutes')
            set_flow(ADMIN,'admin_channel_assets',chat=d['chat'],minutes=n); await m.answer('حداکثر ۸ ارز را با ویرگول جدا کنید؛ مثال BTC,USD,GOLD18',reply_markup=cancel_controls(True)); return True
        if stage=='admin_channel_assets':
            pairs=[pair_from(t.strip()) for t in value.replace('،',',').split(',')]
            if not 1<=len(pairs)<=8: raise ValueError('assets')
            ui_state.pop(ADMIN,None); await run_admin(m,bot,'/channeladd',d['chat']+' '+str(d['minutes'])+' '+','.join(a+' '+b for a,b in pairs)); return True
        if stage=='admin_emoji':
            data=custom_data(m)
            if value=='0': eid=''
            elif data and data['id'].isdigit(): eid=data['id']
            else: raise ValueError('emoji')
            save('emoji_'+d['key'],eid)
        elif stage in ('admin_brand','admin_ad'):
            if not 1<=len(value)<=60: raise ValueError('text')
            save('brand' if stage=='admin_brand' else 'sponsor_text',value)
        elif stage=='admin_sponsor':
            if not value.startswith('https://t.me/') or len(value)>200: raise ValueError('url')
            save('sponsor',value)
        elif stage in ('admin_cache','admin_block','admin_unblock'):
            n=int(value)
            if stage=='admin_cache' and not 5<=n<=60: raise ValueError('ttl')
            if stage!='admin_cache' and (n<=0 or n==ADMIN): raise ValueError('uid')
            ui_state.pop(ADMIN,None); await run_admin(m,bot,'/'+stage[6:],str(n)); return True
        else: return False
        ui_state.pop(ADMIN,None); await m.answer('✅ ذخیره شد',reply_markup=admin_home_controls())
    except (ValueError,InvalidOperation,OverflowError):
        await m.answer('ورودی نامعتبر؛ دوباره وارد کنید.',reply_markup=cancel_controls(True))
    return True


async def send_calculation(m,expression):
    try:
        result=await calculate(market,expression)
        lines=['🧮 <b>ماشین حساب هوشمند ارز</b>','']
        for v in result['terms']:
            lines.append(f'{"➕" if v["sign"]>0 else "➖"} {esc(v["amount"])} {esc(v["asset"])} = <b>{esc(v["value"])}</b> {esc(result["target"])}')
        lines.extend(['',f'💰 <b>{"≈ " if result["approx"] else ""}{esc(result["total"])} {esc("toman" if result["target"]=="IRT" else result["target"])}</b>'])
        local=result.get('local')
        if local:
            lines.append(f'💵 <b>{"≈ " if local["approx"] else ""}{esc(local["total"])} toman</b>')
        elif result.get('local_requested'):
            lines.append('💵 نرخ تومان فعلاً در دسترس نیست.')
        if result.get('last_recorded_ts'):
            stamp=jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(result['last_recorded_ts'],ZoneInfo('Asia/Tehran'))).strftime('%Y/%m/%d | %H:%M')
            lines.append('🕒 بر اساس آخرین نرخ ثبت‌شده '+stamp+' (لحظه‌ای نیست)')
        await m.reply('\n'.join(lines),parse_mode='HTML',reply_markup=global_button_markup(None,(await m.bot.me()).username,False))
    except Exception: await m.answer('⚠️ عبارت نامعتبر است یا نرخ معتبر موجود نیست. دوباره عبارت را بنویسید.')


MARKET_TRIGGERS=frozenset(('بازار','وضعیت بازار','داشبورد','داشبورد بازار','مارکت','بازار امروز','market','market status','dashboard','market dashboard'))
CRYPTO_TRIGGERS=frozenset(('کریپتو','کریپتوکارنسی','بازار کریپتو','رمزارزها','ارزهای دیجیتال','crypto','crypto market'))
HELP_TRIGGERS=frozenset(('راهنما','راهنمای ربات','راهنما ربات','help'))
DATE_TRIGGERS=frozenset(('تاریخ','ساعت','تاریخ امروز','ساعت و تاریخ','تاریخ و ساعت','date','time','today'))

FA_WEEKDAYS=('دوشنبه','سه‌شنبه','چهارشنبه','پنجشنبه','جمعه','شنبه','یکشنبه')
FA_MONTHS=('فروردین','اردیبهشت','خرداد','تیر','مرداد','شهریور','مهر','آبان','آذر','دی','بهمن','اسفند')
EN_WEEKDAYS=('Monday','Tuesday','Wednesday','Thursday','Friday','Saturday','Sunday')
EN_MONTHS=('January','February','March','April','May','June','July','August','September','October','November','December')

def date_snapshot(now=None):
    """Iranian local date and progress through the Jalali year, including today."""
    tz=ZoneInfo('Asia/Tehran')
    now=datetime.now(tz) if now is None else now.astimezone(tz)
    today=now.date()
    jd=jdatetime.date.fromgregorian(date=today)
    start=jdatetime.date(jd.year,1,1).togregorian()
    end=jdatetime.date(jd.year+1,1,1).togregorian()
    total=(end-start).days
    passed=(today-start).days+1
    remaining=total-passed
    pct=Decimal(passed)*100/Decimal(total)
    return dict(local_time=now.strftime('%H:%M'),
        jalali_date=f'{FA_WEEKDAYS[today.weekday()]} {jd.day} {FA_MONTHS[jd.month-1]} {jd.year}',
        gregorian_date=f'{EN_WEEKDAYS[today.weekday()]} - {today.day} {EN_MONTHS[today.month-1]} {today.year}',
        passed_days=str(passed),remaining_days=str(remaining),
        passed_pct=f'{pct:.2f}',remaining_pct=f'{100-pct:.2f}')

async def send_date_card(m):
    info=date_snapshot()
    username=(await m.bot.me()).username
    for premium in (True,False):
        values=dict(info,emoji=emoji('brand','🗓',premium),clock=emoji('time','⌚',premium))
        try:
            return await m.reply(tmpl('date_message',values,premium),parse_mode='HTML',
                                 reply_markup=global_button_markup(public_keyboard('date',username,premium),username,premium))
        except TelegramBadRequest:
            if not premium: raise

def shortcut_kind(text):
    value=norm(text)
    if value in MARKET_TRIGGERS:return 'dashboard'
    if value in CRYPTO_TRIGGERS:return 'crypto'
    if value in DATE_TRIGGERS:return 'date'
    if value in HELP_TRIGGERS:return 'help'
    return None

async def send_market_dashboard(m,mode='iran'):
    try:
        _,pic=await fast_market.grid_data(mode)
        photo=fast_market.photo(pic)
        key='crypto_caption' if mode=='crypto' else 'dashboard_caption'
        username=(await m.bot.me()).username
        controls=global_button_markup(dashboard_controls(mode) if m.chat.type=='private' else None,username)
        try:
            sent=await m.answer_photo(photo or BufferedInputFile(pic,'viper-dashboard.jpg'),caption=tmpl(key),parse_mode='HTML',reply_markup=controls)
        except TelegramBadRequest:
            sent=await m.answer_photo(BufferedInputFile(pic,'viper-dashboard.jpg'),caption=tmpl(key,premium=False),parse_mode='HTML',reply_markup=global_button_markup(dashboard_controls(mode,False) if m.chat.type=='private' else None,username,False))
        if sent.photo:fast_market.remember_photo(pic,sent.photo[-1].file_id)
    except Exception:
        await public_send(m,'dashboard_error')

async def send_help(m):
    controls=menu([[('🏠 خانه','u:home')]]) if m.chat.type=='private' else None
    await public_send(m,'help',controls=controls)

async def run_shortcut(m,uid,kind):
    if uid!=ADMIN and setting('maintenance')=='1':
        await public_send(m,'maintenance');return
    if not allowed(uid):return
    track(uid)
    if kind=='dashboard':await send_market_dashboard(m)
    elif kind=='crypto':await send_market_dashboard(m,'crypto')
    elif kind=='date':await send_date_card(m)
    else:await send_help(m)

@dp.callback_query(F.data=='w:help')
async def help_button(c:CallbackQuery):
    if not isinstance(c.message,Message):await c.answer();return
    await c.answer()
    await run_shortcut(c.message,c.from_user.id,'help')

@dp.message(Command('help'))
async def help_command(m:Message):
    if m.from_user and not m.from_user.is_bot:
        await run_shortcut(m,m.from_user.id,'help')


@dp.callback_query(F.data.startswith('plus:'))
async def plus_action(c:CallbackQuery,bot:Bot):
    if not user_callback(c): await c.answer('در پیوی ربات استفاده کنید.',show_alert=True); return
    uid=c.from_user.id; m=c.message; action=c.data
    if uid!=ADMIN and setting('maintenance')=='1': await c.answer('ربات در حال تعمیر است.',show_alert=True); return
    if action=='plus:calc':
        await c.answer();set_flow(uid,'smart_calc')
        await m.answer('🧮 ماشین حساب هوشمند\n\n⌨️ عبارت دلخواهت رو بنویس:\n100 تتر + 200 تتر\n100 دلار + 20 تتر به تومان\n5 میلیون تومان چند گرم طلا میشه؟\n2 BTC - 500 USD به تومان',reply_markup=cancel_controls());return
    if action in ('plus:dash','plus:dashhd','plus:crypto'):
        await c.answer('📊 دریافت داشبورد')
        if not allowed(uid):return
        track(uid)
        await send_market_dashboard(m,'crypto' if action=='plus:crypto' else 'iran')
        return
    if uid!=ADMIN or not is_admin_private(m): await c.answer('دسترسی غیرمجاز',show_alert=True);return
    await c.answer()
    if action=='plus:media':
        ui_state.pop(ADMIN,None);text_edit.clear();await show_media(m);return
    if action in ('plus:backupnew','plus:backuplatest'):
        ui_state.pop(ADMIN,None);text_edit.clear();await send_data_backup(m,action=='plus:backupnew');return
    if action=='plus:miniadmin':
        set_flow(ADMIN,'admin_miniapp');text_edit.clear()
        import httpx
        try:
            async with httpx.AsyncClient(timeout=2,trust_env=False) as client:
                health=await client.get('http://127.0.0.1:'+os.getenv('MINIAPP_PORT','8765')+'/healthz')
                local='✅ سرویس داخلی فعال' if health.status_code==200 else '⚠️ سرویس داخلی پاسخ نامعتبر داد'
        except Exception: local='❌ سرویس داخلی در دسترس نیست'
        url=setting('miniapp_url',os.getenv('MINIAPP_URL',''))
        await m.answer(local+'\n🌐 آدرس فعلی: '+(url or 'تنظیم نشده'))
        await m.answer('🌐 آدرس HTTPS مینی‌اپ را وارد کنید؛ مثال https://exchange.example.com/\nبرای حذف 0 بفرستید. سرور محلی روی 127.0.0.1:8765 است و به reverse proxy HTTPS نیاز دارد.',reply_markup=cancel_controls(True))
    elif action=='plus:storage':
        set_flow(ADMIN,'admin_fast_storage');text_edit.clear()
        await m.answer('⚡ برای ارسال سریع‌تر حتی به کاربر اول، یک کانال خصوصی مخصوص کش تصاویر بسازید و ربات را با اجازه ارسال و حذف پیام ادمین کنید. شناسه عددی -100... را بفرستید. ربات بنرها را در آن آماده می‌کند و نسخه قدیمی را حذف می‌کند. برای خاموش کردن 0 بفرستید.',reply_markup=cancel_controls(True))
    elif action=='plus:iranart':
        set_flow(ADMIN,'admin_iran_art');text_edit.clear()
        await m.answer('🖼 قالب ۱۲ کارتی بازار ایران وایپر را به‌صورت فایل JPG با ابعاد 1671×941 و حداکثر ۵ مگابایت بفرستید. برای بازگرداندن طرح پیش‌فرض عدد 0 را بفرستید.',reply_markup=cancel_controls(True))
    elif action=='plus:cryptoart':
        set_flow(ADMIN,'admin_crypto_art');text_edit.clear()
        await m.answer('🎨 قالب جدید کریپتو را به صورت فایل JPG با ابعاد 1579×996 و حداکثر ۵ مگابایت بفرستید. فقط قالب مخصوص وایپر با چیدمان ۹ کارت. برای بازگرداندن طرح پیش‌فرض عدد 0 را بفرستید.',reply_markup=cancel_controls(True))
    elif action=='plus:art':
        set_flow(ADMIN,'admin_dashboard_art');text_edit.clear()
        await m.answer('🖼 قالب آماده داشبورد را به‌صورت فایل JPG با ابعاد 1648×928 بفرستید؛ فقط قالب بدون اعداد نمونه. برای بازگرداندن طرح پیش‌فرض مشکی‌طلایی وایپر عدد 0 را بفرستید.',reply_markup=cancel_controls(True))

async def save_iran_art(m,bot):
    doc=m.document
    if not doc or doc.file_size is None or not 0<doc.file_size<=5_000_000:
        await m.answer('⚠️ فایل JPG حداکثر ۵ مگابایت بفرستید؛ عکس معمولی نه.');return
    try:
        from PIL import Image
        from assets.market_plus import IRAN_ART_SIZE
        f=await bot.download(doc,destination=BytesIO());f.seek(0)
        with Image.open(f) as im:
            if im.format!='JPEG' or im.size!=IRAN_ART_SIZE:raise ValueError('size or format')
            im.load()
            tmp=fast_market.iran_art.with_suffix('.tmp')
            im.convert('RGB').save(tmp,format='JPEG',quality=97,subsampling=0)
        os.replace(tmp,fast_market.iran_art)
        fast_market.clear();ui_state.pop(ADMIN,None)
        await m.answer('✅ طرح بازار ایران فعال شد. برای مشاهده بنویسید «بازار».',reply_markup=media_controls())
    except Exception:await m.answer('⚠️ فایل JPG معتبر با ابعاد 1671×941 بفرستید.')


async def save_crypto_art(m,bot):
    doc=m.document
    if not doc or doc.file_size is None or not 0<doc.file_size<=5_000_000:
        await m.answer('⚠️ فایل JPG حداکثر ۵ مگابایت بفرستید؛ عکس معمولی نه.');return
    try:
        from PIL import Image
        from assets.market_plus import CRYPTO_ART_SIZE
        f=await bot.download(doc,destination=BytesIO());f.seek(0)
        with Image.open(f) as im:
            if im.format!='JPEG' or im.size!=CRYPTO_ART_SIZE:raise ValueError('size or format')
            im.load()
            tmp=fast_market.crypto_art.with_suffix('.tmp')
            im.convert('RGB').save(tmp,format='JPEG',quality=97,subsampling=0)
        os.replace(tmp,fast_market.crypto_art)
        fast_market.clear();ui_state.pop(ADMIN,None)
        await m.answer('✅ طرح کریپتو فعال شد. برای مشاهده بنویسید «کریپتو».',reply_markup=media_controls())
    except Exception:await m.answer('⚠️ فایل JPG معتبر با ابعاد 1579×996 بفرستید.')


async def save_dashboard_art(m,bot):
    doc=m.document
    if not doc or doc.file_size is None or not 0<doc.file_size<=5_000_000:
        await m.answer('⚠️ فایل JPG حداکثر ۵ مگابایت بفرستید.');return
    try:
        from PIL import Image
        f=await bot.download(doc,destination=BytesIO());f.seek(0)
        with Image.open(f) as im:
            if im.format!='JPEG' or im.size!=(1648,928):raise ValueError()
            im.load()
            tmp=fast_market.art.with_suffix('.tmp')
            im.convert('RGB').save(tmp,format='JPEG',quality=95)
        os.replace(tmp,fast_market.art)
        fast_market.dashboard=None;ui_state.pop(ADMIN,None)
        await m.answer('✅ طرح اختصاصی داشبورد فعال شد.',reply_markup=media_controls())
    except Exception:await m.answer('⚠️ تصویر معتبر نیست. فایل JPG با ابعاد 1648×928 بفرستید.')


@dp.message(F.photo | F.video | F.document | F.animation | F.audio | F.voice | F.sticker)
async def broadcast_media_input(m:Message,bot:Bot):
    if is_admin_private(m) and m.from_user and m.from_user.id==ADMIN:
        d=flow(ADMIN)
        if d and d['stage']=='admin_iran_art': await save_iran_art(m,bot)
        elif d and d['stage']=='admin_crypto_art': await save_crypto_art(m,bot)
        elif d and d['stage']=='admin_dashboard_art': await save_dashboard_art(m,bot)
        elif d and d['stage']=='admin_broadcast': await capture_admin_ui(m,bot,d)


PREMIUM_URL='https://fragment.com/premium/gift'

def premium_request(text):
    return norm(text).strip('؟? ') in {
        'پریمیوم','پرمیوم','پریمیم','پریمیوم تلگرام','پرمیوم تلگرام',
        'قیمت پرمیوم','قیمت پریمیوم','قیمت پرمیوم تلگرام','قیمت پریمیوم تلگرام',
        'نرخ پرمیوم','نرخ پریمیوم','premium','telegram premium','/premium'}

def parse_premium(page):
    plans={}
    for block in page.split('</label>'):
        match=re.search(r'<input\b[^>]*name="months"[^>]*value="(3|6|12)"',block)
        if not match:continue
        months=int(match[1])
        block=html.unescape(re.sub(r'</?span\b[^>]*>','',block[match.end():]))
        ton=re.search(r'class="[^"]*\bicon-ton"\s*>\s*(\d{1,8}(?:\.\d{1,9})?)\s*</div>',block)
        usd=re.search(r'class="tm-radio-desc"\s*>\s*\$([0-9]{1,6}\.\d{2})\s*</div>',block)
        if months in plans or not ton or not usd:raise ValueError('Invalid Fragment package')
        pair=Decimal(usd[1]),Decimal(ton[1])
        if min(pair)<=0:raise ValueError('Invalid Premium price')
        plans[months]=pair
    if len(plans)!=3:raise ValueError('Incomplete Premium prices')
    return plans

async def premium_plans():
    if 'fragment.com' in market.disabled:raise ValueError('Fragment disabled')
    key='fragment-premium-gift'
    page=await market.get(key,PREMIUM_URL,ttl=60,as_text=True)
    try:return parse_premium(page)
    except ValueError:
        market.cache.pop(key,None)
        raise

async def send_premium(m):
    plans,cash=await asyncio.gather(optional_market(premium_plans(),9),
        optional_market(market.cached_rate('USD','IRT'),8))
    valid=cash and cash.rate.is_finite() and cash.rate>0
    lines=['💎 <b>Telegram Premium</b>']
    if plans:
        for months in (3,6,12):
            usd,ton=plans[months]
            toman=f'≈ {usd*cash.rate:,.0f}' if valid else '—'
            lines.extend(['',f'<b>{months} months</b>',
                f'{asset_icon("IRT")} <b>{toman}</b> Toman',
                f'{asset_icon("USD")} <b>{usd:.2f}</b> USD',
                f'{asset_icon("TON")} <b>{ton:f}</b> TON'])
        if not valid:lines.append('\nنرخ تومان در دسترس نیست.')
        elif 'last recorded' in cash.source:
            lines.append('\n🕒 آخرین نرخ ثبت‌شده دلار به تومان · '+market_stamp(cash))
    else:lines.append('\nقیمت معتبر پرمیوم از Fragment دریافت نشد.')
    lines.append(f'\n🔷 <a href="{PREMIUM_URL}">Fragment</a>')
    body='\n'.join(lines)
    try:await m.reply(body,parse_mode='HTML',disable_web_page_preview=True,reply_markup=await optional_quote_footer(m))
    except TelegramBadRequest:
        await m.reply(re.sub(r'</?tg-emoji[^>]*>','',body),parse_mode='HTML',disable_web_page_preview=True)


@dp.message(F.text)
async def quote_message(m:Message,bot:Bot):
    if await capture_market_ui(m,bot): return
    if await capture_text(m,bot): return
    if not m.from_user or m.from_user.is_bot: return
    text=m.text.strip()
    kind=shortcut_kind(text)
    if kind:
        await run_shortcut(m,m.from_user.id,kind);return
    if text in ('گیفت','گیفت های تلگرام','گیفت‌های تلگرام','gifts'):
        if allowed(m.from_user.id): await send_gifts(m,bot)
        return
    if text.lower().startswith('https://t.me/nft/'):
        if allowed(m.from_user.id): await nft_info(m,nft_slug(text))
        return
    if text.lower().startswith(('gift ','گیفت ')):
        if allowed(m.from_user.id): await collection_lookup(m,text.partition(' ')[2])
        return
    premium=premium_request(text)
    req=None if premium else parse(text)
    if not premium and not req:
        try: expression=smart_parse(text)
        except ValueError: expression=None
        if expression is not None and allowed(m.from_user.id):
            track(m.from_user.id)
            await send_calculation(m,text)
        return
    if m.from_user.id!=ADMIN and setting('maintenance')=='1':
        await public_send(m,'maintenance'); return
    if not allowed(m.from_user.id):
        # A recognized quote should not disappear silently when the user
        # tests multiple currency spellings in quick succession.
        uid=m.from_user.id
        if uid!=ADMIN and db.execute('SELECT 1 FROM blocked WHERE uid=?',(uid,)).fetchone():return
        now=time.monotonic()
        if now-quote_wait_notices.get(uid,-100)>=5:
            quote_wait_notices[uid]=now;quote_wait_notices.move_to_end(uid)
            while len(quote_wait_notices)>10000:quote_wait_notices.popitem(last=False)
            await m.reply(plain('wait'))
        return
    track(m.from_user.id,req)
    if premium:return await send_premium(m)
    await send_quote(m,bot,req)

async def optional_quote_footer(m):
    """A broken customization must never suppress a valid text quote."""
    try:
        return global_button_markup(None,(await m.bot.me()).username,False)
    except Exception as exc:
        logging.warning('Quote footer unavailable: %s',type(exc).__name__)
        return None

async def send_quote_text_fallback(m,req):
    """Image and Telegram media failures must not hide an available rate."""
    target,q,extra=await snapshot(req)
    q=card_range_24h(q,History())
    extra=[(code,card_range_24h(x,History())) for code,x in extra]
    kb=await optional_quote_footer(m)
    try:
        text=caption(req,target,q,extra,False,True)
        return await m.reply(text,parse_mode='HTML',reply_markup=kb)
    except (TelegramBadRequest,ValueError,TypeError,KeyError,sqlite3.Error):
        # Independent plain-text fallback if a custom caption is invalid.
        lines=[f'{fmt_amount(req.amount)} {req.base} = {shown_price(req.amount*q.rate,target)} {unit_name(target)}']
        for code,x in extra:lines.append(f'{shown_price(req.amount*x.rate,code)} {unit_name(code)}')
        if any('last recorded; not live' in x.source for _,x in [(target,q),*extra]):
            for code,x in [(target,q),*extra]:
                if 'last recorded; not live' in x.source:
                    lines.append('آخرین نرخ ثبت‌شده '+unit_name(code)+': '+datetime.fromtimestamp(x.ts,ZoneInfo('Asia/Tehran')).strftime('%Y-%m-%d %H:%M')+' (لحظه‌ای نیست)')
        if any('estimate' in x.source.lower() or 'reference' in x.source.lower() for _,x in [(target,q),*extra]):lines.append('نرخ مرجع یا محاسباتی')
        if 'backup' in q.source:lines.append('منبع جایگزین: '+('والکس' if 'Wallex' in q.source else 'TGJU / بازار آزاد' if 'TGJU' in q.source else q.source))
        lines.append('@viperping')
        try:return await m.reply('\n'.join(lines),reply_markup=kb)
        except TelegramBadRequest:
            if kb is None:raise
            return await m.reply('\n'.join(lines))

async def send_quote(m:Message,bot:Bot,req):
    if req.target or req.base==STARS_CODE:
        return await send_conversion(m,req)
    started=time.monotonic()
    try:
        target,q,extra,pic=await produce(req)
        me=await bot.me(); key=remember(req); kb=keyboard(key,me.username)
        file_id=fast_market.photo(pic)
        try:
            sent=await m.reply_photo(file_id or BufferedInputFile(pic,'viper-rate.jpg'),caption=caption(req,target,q,extra),parse_mode='HTML',reply_markup=kb)
        except TelegramBadRequest:
            sent=await m.reply_photo(BufferedInputFile(pic,'viper-rate.jpg'),caption=caption(req,target,q,extra,False),parse_mode='HTML',reply_markup=keyboard(key,me.username,False))
        if sent.photo:
            fast_market.remember_photo(pic,sent.photo[-1].file_id)
            photo_cache[(req.base,req.target)]=(time.monotonic(),sent.photo[-1].file_id,target,q,tuple(extra))
            photo_cache.move_to_end((req.base,req.target))
            while len(photo_cache)>256: photo_cache.popitem(last=False)
        latency.append(time.monotonic()-started)
        if len(latency)>200: del latency[:-200]
    except Exception as e:
        logging.warning('Quote card failed %s/%s: %s',req.base,req.target or default_target(req.base),type(e).__name__)
        try:
            await send_quote_text_fallback(m,req)
            return
        except Exception as fallback:
            logging.warning('Quote text failed %s/%s: %s',req.base,req.target or default_target(req.base),type(fallback).__name__)
        await public_send(m,'quote_error')
@dp.callback_query(F.data.startswith('r:'))
async def refresh(c:CallbackQuery,bot:Bot):
    item=recent.get(c.data[2:])
    if not item or time.time()-item[1]>86400 or not c.message:
        await c.answer(plain('expired'),show_alert=True); return
    if not allowed(c.from_user.id): await c.answer(plain('wait')); return
    await c.answer(plain('refreshing'))
    try:
        req=item[0]; target,q,extra,pic=await produce(req); me=await bot.me()
        try:
            result=await c.message.edit_media(InputMediaPhoto(media=fast_market.photo(pic) or BufferedInputFile(pic,'rate.jpg'),caption=caption(req,target,q,extra),parse_mode='HTML'),reply_markup=keyboard(c.data[2:],me.username))
        except TelegramBadRequest as exc:
            if 'message is not modified' in str(exc).lower():return
            result=await c.message.edit_media(InputMediaPhoto(media=BufferedInputFile(pic,'rate.jpg'),caption=caption(req,target,q,extra,False),parse_mode='HTML'),reply_markup=keyboard(c.data[2:],me.username,False))
        if isinstance(result,Message) and result.photo:fast_market.remember_photo(pic,result.photo[-1].file_id)
    except Exception as e:
        logging.warning('Refresh failed: %s',type(e).__name__)
        await public_send(c.message,'quote_error')
@dp.inline_query()
async def inline(i:InlineQuery):
    req=parse(i.query)
    if not req or not allowed(i.from_user.id): await i.answer([],cache_time=1,is_personal=True); return
    try:
        if req.target or req.base==STARS_CODE:
            values=await conversion_values(req)
            body=conversion_caption(req,values,False)
            title=html.unescape(re.sub(r'<[^>]*>','',body.splitlines()[0]))
            result=InlineQueryResultArticle(id=hashlib.sha256(i.query.encode()).hexdigest()[:32],
                title=title[:256],input_message_content=InputTextMessageContent(message_text=body,parse_mode='HTML'))
            return await i.answer([result],cache_time=5,is_personal=True)
        cached=fast_market.fresh((req.base,req.target))
        if cached:
            target,q,extra,pic=cached;file_id=fast_market.photo(pic) if req.amount==1 else None
            if file_id:
                result=InlineQueryResultCachedPhoto(id=hashlib.sha256((i.query+'photo').encode()).hexdigest()[:32],photo_file_id=file_id,caption=caption(req,target,q,extra,False),parse_mode='HTML')
                await i.answer([result],cache_time=1,is_personal=True);return
        else:target,q,extra=await snapshot(req)
        await i.answer([InlineQueryResultArticle(id=hashlib.sha256(i.query.encode()).hexdigest()[:32],title=html.unescape(re.sub(r'<[^>]*>','',tmpl('inline_title',dict(amount=fmt(req.amount),asset=esc(req.base),price=fmt(req.amount*q.rate),unit=esc(target)),False)))[:256],input_message_content=InputTextMessageContent(message_text=caption(req,target,q,extra,False),parse_mode='HTML'))],cache_time=10,is_personal=True)
    except Exception: await i.answer([],cache_time=1,is_personal=True)
async def catalog_loop():
    while True:
        try: await market.catalog()
        except Exception as e: logging.warning('Catalog unavailable: %s',type(e).__name__)
        await asyncio.sleep(3600)

async def image_storage_loop(bot):
    # Explicitly opt-in, private channel only. Rate limited and no public posting.
    keys=[('USD',None),('BTC',None),('USDT',None),('GOLD18',None),('EMAMI',None),('BRENT',None)]
    index=0
    while True:
        chat=setting('fast_storage_chat')
        if not chat or setting('warm_cache','1')!='1':
            await asyncio.sleep(5);continue
        k=keys[index%len(keys)];index+=1
        try:
            hit=fast_market.fresh(k)
            if hit:
                pic=hit[3]
                if not fast_market.photo(pic):
                    # Do not publish unless the configured channel remains private.
                    info=await bot.get_chat(int(chat))
                    if info.type!='channel' or info.username:
                        save('fast_storage_chat','')
                        continue
                    if setting('fast_storage_chat')!=chat:continue
                    sent=await bot.send_photo(int(chat),BufferedInputFile(pic,'cache.jpg'),caption='Viper Exchange cache • '+k[0],disable_notification=True)
                    if sent.photo:
                        fast_market.remember_photo(pic,sent.photo[-1].file_id)
                        key='fast_storage_message_'+chat+'_'+k[0]
                        previous=setting(key)
                        save(key,str(sent.message_id))
                        if previous.isdigit() and int(previous)!=sent.message_id:
                            try:await bot.delete_message(int(chat),int(previous))
                            except (TelegramBadRequest,TelegramForbiddenError):pass
        except TelegramRetryAfter as e:await asyncio.sleep(min(e.retry_after,60))
        except Exception as e:logging.warning('Image storage: %s',type(e).__name__)
        await asyncio.sleep(2)

async def main():
    logging.basicConfig(level=logging.INFO,format='%(asctime)s %(levelname)s %(message)s')
    migrate_compact_caption()
    migrate_compact_welcome()
    migrate_minimal_quote()
    migrate_help_button()
    migrate_dashboard_caption()
    bot=Bot(TOKEN)
    dp.update.outer_middleware(public_update_context)
    bot.session.middleware(public_response_markup)
    dp.message.middleware(sponsor_gate);dp.callback_query.middleware(sponsor_gate)
    market.quote_ttl=int(setting('quote_ttl','12'))
    market.disabled=set(json.loads(setting('disabled_providers','[]')))
    runner=None
    try: runner=await start_web(fast_market,db,TOKEN,setting,ADMIN,join_check=lambda uid,force=False:sponsor_gate.check(bot,uid,force))
    except Exception as e: logging.warning('Mini App local listener failed: %s',type(e).__name__)
    tasks=[asyncio.create_task(fn) for fn in (catalog_loop(),fast_market.warm(lambda:setting('warm_cache','1')=='1'),alerts_loop(bot),channels_loop(bot),image_storage_loop(bot))]
    try: await dp.start_polling(bot,allowed_updates=dp.resolve_used_update_types(),close_bot_session=False)
    finally:
        if broadcast_task: tasks.append(broadcast_task)
        for task in tasks: task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        if runner: await runner.cleanup()
        await fast_market.close(); await market.close(); await bot.session.close(); db.close()
if __name__=='__main__': asyncio.run(main())
