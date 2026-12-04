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
from aiogram.utils.text_decorations import html_decoration
from urllib.parse import urlsplit
import jdatetime
from engine import Market, parse, fmt, Request, ASSETS, COINS, FIAT, STARS_CODE, History, with_chart_range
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


# Appearance editor: existing settings/database are retained.
FIELDS={
 'welcome':('خوش‌آمدگویی',''),
 'quote':('قالب کامل قیمت','{header}\n\n{prices}\n{change}\n{ranges}\n\n{clock}\n{notice}\n\n{sponsor}'),
 'header':('عنوان ارز','{emoji} <b>{amount} {asset}</b>'),
 'price':('قیمت اصلی','{emoji} <b>{price} {unit}</b>'),
 'extra':('قیمت دوم','💲 <b>{price} {unit}</b>'),
 'change':('درصد تغییر','{direction} {change} | {period}'),
 'range':('سقف و کف','<b>{unit}</b> · {period}\n🔺 سقف: <b>{high}</b>\n🔻 کف: <b>{low}</b>'),
 'ranges':('بخش سقف و کف','<blockquote>📊 <b>سقف و کف قیمت هر واحد</b>\n\n{content}</blockquote>'),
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
 'stars_intro':('مقدمه استارز','⭐ <b>Telegram Stars</b>\n\nقیمت خرید به بسته، کشور و روش پرداخت بستگی دارد.'),
 'stars_rate':('قیمت استارز','آخرین نرخ مشاهده‌شده Fragment: <b>{price} USD / Star</b>\nتاریخ مشاهده: {time} UTC\n<i>داده مرجع، نه قیمت لحظه‌ای یا نرخ فروش مجدد.</i>'),
 'stars_stale':('هشدار استارز','⚠️ این مشاهده قدیمی است و در تبدیل ارز استفاده نمی‌شود.'),
 'stars_error':('خطای استارز','نرخ مرجع قابل تأیید فعلاً در دسترس نیست.'),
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
def tmpl(key,values=None,premium=True,draft=None,defaults=False):
    raw=setting('text_'+key) if not defaults else ''
    data=draft if draft is not None else json.loads(raw) if raw else None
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
def asset_icon(code,premium=True,defaults=False):
    raw='' if defaults else setting('asset_emoji_'+code)
    if not raw and not defaults and code.endswith('_FREE'): raw=setting('asset_emoji_'+code.split('_')[0])
    if not raw: return emoji('coin','💎',premium)
    d=json.loads(raw); fallback=esc(d['fallback'])
    return f'<tg-emoji emoji-id="{d["id"]}">{fallback}</tg-emoji>' if premium else fallback
def known_code(code):
    return bool(re.fullmatch(r'[A-Z0-9_]{1,20}',code)) and code in FIAT|set(COINS)|set(ASSETS)|{STARS_CODE}

SCOPES={'welcome':'منوی شروع','quote':'پیام قیمت','gifts':'گیفت‌ها','stars':'استارز','nft':'NFT','collections':'مجموعه‌ها'}
def default_buttons(scope):
    def item(label,action,row,style='',icon='',fallback=''):
        return dict(label=label,action=action,row=row,style=style,icon=icon,fallback=fallback)
    if scope=='welcome':
        return [item('نرخ دلار','quote:USD',1,'primary','money','💵'),item('نرخ بیتکوین','quote:BTC',1,'success','coin','₿'),
                item('طلا ۱۸ عیار','quote:GOLD18',2,fallback='🪙'),item('سکه امامی','quote:EMAMI',2,fallback='🟡'),
                item('گیفت‌های تلگرام','gifts',3,fallback='🎁'),item('Telegram Stars','stars',3,fallback='⭐'),
                item('افزودن به گروه','group',4,fallback='➕'),item('Viper Ping','sponsor',5,icon='brand',fallback='🐍')]
    if scope=='quote':
        return [item(setting('sponsor_text','Viper Ping | سرویس پرسرعت و پایدار'),'sponsor',1,'success','brand','🐍'),
                item('به‌روزرسانی','refresh',2,'primary','time','🔄'),item('افزودن به گروه','group',3,fallback='➕')]
    if scope=='gifts':
        return [item('‹ قبلی','prev',1),item('بعدی ›','next',1),item('نرخ مرجع Stars','stars',2,fallback='⭐'),item('بازار گیفت‌های کلکسیونی','url:https://fragment.com/gifts',3)]
    if scope=='stars': return [item('مشاهده قیمت خرید در Fragment','url:https://fragment.com/stars/buy',1)]
    if scope=='nft': return [item('مشاهده NFT','nft',1)]
    if scope=='collections': return [item('{name}','items',1)]
    return []
def specs_for(scope):
    raw=setting('buttons_'+scope)
    return json.loads(raw) if raw else default_buttons(scope)
def valid_action(action,scope):
    if action.startswith('url:'):
        try:
            u=urlsplit(action[4:])
            return u.scheme=='https' and bool(u.hostname) and not u.username and not u.password and len(action)<=500
        except ValueError: return False
    if action.startswith('quote:'): return known_code(action[6:])
    return action in ('group','sponsor','gifts','stars') or (scope=='quote' and action=='refresh') or (scope=='gifts' and action in ('prev','next')) or (scope=='nft' and action=='nft') or (scope=='collections' and action=='items')
def public_keyboard(scope,username='',premium=True,key='',page=0,count=0,slug='',items=None,specs=None):
    rows={}
    for b in specs_for(scope) if specs is None else specs:
        action=b['action']
        if action.startswith('url:'): attrs={'url':action[4:]}
        elif action.startswith('quote:'): attrs={'callback_data':'q:'+action[6:]}
        elif action=='group' and username: attrs={'url':'https://t.me/'+username+'?startgroup=true'}
        elif action=='sponsor': attrs={'url':setting('sponsor',os.getenv('SPONSOR','https://t.me/viperping'))}
        elif action=='refresh' and key: attrs={'callback_data':'r:'+key}
        elif action in ('gifts','stars'): attrs={'callback_data':'w:'+action}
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

async def public_send(m,key,content='',scope=None,slug='',page=0,count=0,items=None,edit=False):
    username=(await m.bot.me()).username if scope else ''
    for premium in (True,False):
        text=tmpl(key,{'content':content},premium)
        # Dynamic content may contain custom emoji from its own editable sections.
        if not premium: text=re.sub(r'</?tg-emoji\b[^>]*>','',text)
        kb=public_keyboard(scope,username,premium,slug=slug,page=page,count=count,items=items) if scope else None
        try:
            if edit: return await m.edit_text(text,parse_mode='HTML',reply_markup=kb)
            return await m.answer(text,parse_mode='HTML',reply_markup=kb)
        except TelegramBadRequest as exc:
            if 'message is not modified' in str(exc).lower(): return
            if not premium: raise

def menu(rows):
    return InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=t,callback_data=a) for t,a in row] for row in rows])
def text_menu():
    return menu([[('📝 متن‌ها و قالب قیمت','txt:list:0')],[('💎 ایموجی ارزها','txt:asset')],[('🎛 دکمه‌ها','txt:buttons')],[('لغو','txt:cancel')]])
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
    rows=[[(str(i+1)+'. '+b['label'][:40],f'txt:button:{scope}:{i}')] for i,b in enumerate(specs_for(scope))]
    return menu(rows+[[('➕ افزودن','txt:add:'+scope),('پیش‌نمایش','txt:kbpreview:'+scope)],[('بازگردانی پیش‌فرض','txt:kbreset:'+scope)],[('بازگشت','txt:buttons')]])
def begin(**kwargs):
    text_edit.clear(); text_edit.update(expires=time.monotonic()+900,nonce=secrets.token_urlsafe(10),**kwargs)
def confirm():
    return menu([[('✅ ذخیره','txt:save:'+text_edit['nonce']),('لغو','txt:cancel')]])
def sample():
    return dict(emoji='💎',amount='1',asset='BTC',price='100,000',unit='تومان',direction='🟢',change='+2.00%',period='۲۴ ساعت',high='105,000',low='95,000',time='1405/09/13 | 12:00:00',header='💎 <b>1 BTC</b>',prices='💵 <b>100,000 تومان</b>',ranges='📊 سقف: 105,000 / کف: 95,000',clock='⚡ 12:00:00',notice='',sponsor='اسپانسر: @viperping',content='نمونه داده‌های واقعی اینجا قرار می‌گیرند.',count='10',page='1',pages='2',name='Sample',id='123',number='10',value='Sample',rarity=' (5%)',issued='100',captured='50')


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
    return public_keyboard('welcome',username,premium)

def keyboard(key,username,premium=True):
    return public_keyboard('quote',username,premium,key=key)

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

def caption(req,target,q,extra,premium=True,defaults=False):
    stamp=jdatetime.datetime.fromgregorian(datetime=datetime.fromtimestamp(q.ts,ZoneInfo('Asia/Tehran'))).strftime('%Y/%m/%d | %H:%M:%S')
    unit=''
    if req.base in ASSETS:
        unit={'gram':' گرم','coin':' عدد','mesghal':' مثقال','troy_ounce':' اونس تروا','barrel':' بشکه'}.get(ASSETS[req.base][4],'')
    def part(key,**values): return tmpl(key,values,premium,defaults=defaults)
    asset=esc(asset_name(req.base)); amount=esc(fmt(req.amount)+unit)
    em=asset_icon(req.base,premium,defaults)
    price=esc(fmt(req.amount*q.rate)); currency=esc(unit_name(target))
    header=part('header',emoji=em,amount=amount,asset=asset)
    prices=[part('price',emoji=emoji('money','💵',premium),price=price,unit=currency)]
    prices.extend(part('extra',price=esc(fmt(req.amount*x.rate)),unit=esc(unit_name(code))) for code,x in extra)
    change=''
    if q.change is not None:
        change=part('change',direction='🟢' if q.change>=0 else '🔴',change=f'{q.change:+.2f}%',period='جلسه بازار' if q.period=='market session' else '۲۴ ساعت')
    ranges=[]
    for code,x in [(target,q),*extra]:
        if x.high is not None and x.low is not None and x.high>=x.low>0:
            label='جلسه بازار' if x.period=='market session' else 'بازه نمودار' if x.period and 'chart' in x.period else '۲۴ ساعت'
            ranges.append(part('range',unit=esc(unit_name(code)),period=label,high=esc(fmt(x.high)),low=esc(fmt(x.low))))
    notice=[]
    if any('estimate' in x.source for _,x in [(target,q),*extra]): notice.append(part('estimate'))
    if any('dated purchase' in x.source for _,x in [(target,q),*extra]): notice.append(part('dated'))
    values=dict(header=header,prices='\n'.join(prices),change=change,ranges=part('ranges',content='\n\n'.join(ranges)) if ranges else '',
                clock=part('clock',emoji=emoji('time','⚡',premium),time=stamp),notice='\n'.join(notice),sponsor=part('sponsor'),
                emoji=em,amount=amount,asset=asset,price=price,unit=currency,time=stamp)
    text=part('quote',**values) if not defaults and setting('text_quote') else '\n\n'.join(v for v in [header,'\n'.join(prices+([change] if change else [])),values['ranges'],'\n'.join(x for x in (values['clock'],values['notice']) if x),values['sponsor']] if v)
    if not defaults and len(html.unescape(re.sub(r'<[^>]*>','',text)).encode('utf-16-le'))//2>1024:
        return caption(req,target,q,extra,premium,True)
    return text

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
    track(c.from_user.id)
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
        await public_send(m,'gifts',text,scope='gifts',page=page,count=count,edit=edit)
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

async def send_stars(m):
    text=tmpl('stars_intro')
    try:
        q=await market.stars_reference()
        stamp=datetime.fromtimestamp(q.ts,ZoneInfo('UTC')).strftime('%Y-%m-%d')
        text+='\n\n'+tmpl('stars_rate',dict(price=fmt(q.rate),time=stamp))
        if time.time()-q.ts>7*86400: text+='\n'+tmpl('stars_stale')
    except Exception: text+='\n\n'+tmpl('stars_error')
    await public_send(m,'stars',text,scope='stars')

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
        await public_send(m,'nft','\n'.join(lines),scope='nft',slug=slug)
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
        await public_send(m,'collections','\n\n'.join(lines),scope='collections',items=buttons)
    except Exception: await public_send(m,'collections_error')

@dp.message(Command('admin'))
async def admin(m:Message):
    if not m.from_user or m.from_user.id!=ADMIN or m.chat.type!='private': return
    users=db.execute('SELECT count(*) FROM users').fetchone()[0]
    requests=db.execute('SELECT count(*) FROM requests WHERE ts>?',(time.time()-86400,)).fetchone()[0]
    await m.answer(f'Viper Exchange • Admin\nUsers: {users}\n24h requests: {requests}\n\n/setbrand نام\n/setsponsor https://t.me/...\n/setad متن تبلیغ\n/setemoji brand|coin|money|time ID (0 = reset)\n/emojiid (reply to custom emoji)\n/design مدیریت ظاهر، متن‌ها، ایموجی‌ها و دکمه‌ها\n/health',reply_markup=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='✏️ مدیریت متن‌ها',callback_data='txt:menu')]]))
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
@dp.message(Command('texts','design','buttons','emojis'))
async def texts(m:Message):
    if not is_admin_private(m) or not m.from_user or m.from_user.id!=ADMIN: return
    text_edit.clear()
    cmd=m.text.split('@')[0].split()[0]
    if cmd=='/buttons': await m.answer('مدیریت دکمه‌ها',reply_markup=scope_menu()); return
    if cmd=='/emojis':
        begin(stage='asset_code'); await m.answer('نام یا کد ارز را ارسال کنید؛ مثال BTC، تتر، نفت یا USD.'); return
    await m.answer('پنل طراحی ربات',reply_markup=text_menu())

@dp.callback_query(F.data.startswith('txt:'))
async def text_action(c:CallbackQuery,bot:Bot):
    if c.from_user.id!=ADMIN or not is_admin_private(c.message):
        await c.answer('دسترسی غیرمجاز',show_alert=True); return
    await c.answer()
    m=c.message; p=c.data.split(':'); action=p[1]; key=p[2] if len(p)>2 else ''
    if action in ('menu','cancel'):
        text_edit.clear(); await m.answer('پنل طراحی ربات',reply_markup=text_menu()); return
    if action=='list':
        await m.answer('متن موردنظر را انتخاب کنید.',reply_markup=fields_menu(int(key))); return
    if action=='asset':
        begin(stage='asset_code'); await m.answer('نام یا کد ارز را ارسال کنید؛ مثال BTC، تتر، نفت، USD.',reply_markup=menu([[('لغو','txt:cancel')]])); return
    if action=='buttons':
        await m.answer('بخش دکمه‌ها را انتخاب کنید.',reply_markup=scope_menu()); return
    if action=='save':
        if time.monotonic()>text_edit.get('expires',0) or key!=text_edit.get('nonce') or text_edit.get('stage')!='preview':
            await m.answer('تأیید منقضی شده است. /design را بزنید.'); return
        save(text_edit['setting'],text_edit['value']); scope=text_edit.get('scope'); text_edit.clear()
        await m.answer('✅ ذخیره شد؛ تغییر برای پیام‌های جدید فعال است.',reply_markup=buttons_menu(scope) if scope else text_menu()); return
    if key in FIELDS:
        if action=='field':
            await m.answer(FIELDS[key][0],reply_markup=menu([[('ویرایش','txt:edit:'+key),('نمایش','txt:view:'+key)],[('بازگردانی پیش‌فرض','txt:reset:'+key)],[('بازگشت','txt:list:0')]])); return
        if action=='view':
            if key=='welcome': await send_welcome(m,bot)
            else:
                try: await m.answer(tmpl(key,sample()),parse_mode='HTML')
                except TelegramBadRequest: await m.answer(tmpl(key,sample(),False),parse_mode='HTML')
            return
        if action=='edit':
            begin(stage='text_input',key=key)
            tokens=sorted(set(TOKENS.findall(FIELDS[key][1])))
            if key=='quote': tokens+=['asset','amount','price','unit','emoji','time']
            guide='\n\nمتغیرها: '+' '.join('{'+t+'}' for t in tokens) if tokens else ''
            raw=setting('text_'+key)
            source=json.loads(raw)['text'] if raw else html.unescape(re.sub(r'<[^>]*>','',FIELDS[key][1]))
            await m.answer('متن را با قالب‌بندی تلگرام و ایموجی پرمیوم بفرستید. متغیرها را دقیقاً با آکولاد بنویسید.'+guide+('\n\nقالب فعلی:\n'+source if source else ''),reply_markup=menu([[('لغو','txt:cancel')]])); return
        if action=='reset':
            begin(stage='preview',setting='text_'+key,value='')
            await m.answer('متن پیش‌فرض بازگردانده شود؟',reply_markup=confirm()); return
    if key not in SCOPES: return
    scope=key; specs=specs_for(scope)
    if action=='scope':
        await m.answer('دکمه‌های '+SCOPES[scope],reply_markup=buttons_menu(scope)); return
    if action=='kbpreview':
        try: await m.answer('پیش‌نمایش دکمه‌ها',reply_markup=public_keyboard(scope,(await bot.me()).username,key='preview',page=1,count=24,slug='PlushPepe-123',items=[InlineKeyboardButton(text='نمونه',url='https://fragment.com/gifts')]))
        except TelegramBadRequest: await m.answer('تلگرام این دکمه یا ایموجی را نپذیرفت.')
        return
    if action=='kbreset':
        begin(stage='preview',scope=scope,setting='buttons_'+scope,value='')
        await m.answer('دکمه‌های پیش‌فرض برگردند؟',reply_markup=confirm()); return
    if action=='add':
        if len(specs)>=24: await m.answer('حداکثر ۲۴ دکمه در هر بخش.'); return
        i=len(specs)
    elif action in ('button','be','bd','bu','bn'):
        if len(p)!=4 or not p[3].isdigit() or int(p[3])>=len(specs): return
        i=int(p[3])
    else: return
    if action=='button':
        b=specs[i]; tail=scope+':'+str(i)
        await m.answer(f"{b['label']}\nعملکرد: {b['action']}\nردیف: {b['row']}\nرنگ: {b.get('style') or 'default'}",reply_markup=menu([[('ویرایش','txt:be:'+tail),('حذف','txt:bd:'+tail)],[('⬆️ بالا','txt:bu:'+tail),('⬇️ پایین','txt:bn:'+tail)],[('بازگشت','txt:scope:'+scope)]])); return
    if action in ('bd','bu','bn'):
        if action=='bd': specs.pop(i)
        else:
            j=i+(-1 if action=='bu' else 1)
            if not 0<=j<len(specs): return
            specs[i]['row'],specs[j]['row']=specs[j]['row'],specs[i]['row']; specs[i],specs[j]=specs[j],specs[i]
        begin(stage='preview',scope=scope,setting='buttons_'+scope,value=json.dumps(specs,ensure_ascii=False))
        await m.answer('تغییر دکمه‌ها ذخیره شود؟',reply_markup=confirm()); return
    begin(stage='button_input',scope=scope,index=i)
    await m.answer('چهار خط بفرستید:\n۱. متن دکمه (ایموجی پرمیوم در همین خط)\n۲. عملکرد: quote:BTC یا url:https://t.me/viperping یا group / sponsor / gifts / stars / refresh (قیمت) / prev / next (گیفت) / nft (NFT) / items (مجموعه‌ها، {name} نام مجموعه است)\n۳. رنگ: primary / success / danger / default\n۴. شماره ردیف (۱ تا ۲۴)\n\nمثال:\nنرخ نفت\nquote:BRENT\nsuccess\n2',reply_markup=menu([[('لغو','txt:cancel')]]))

async def capture_text(m,bot):
    if not is_admin_private(m) or not m.from_user or m.from_user.id!=ADMIN: return False
    stage=text_edit.get('stage')
    if stage not in ('text_input','asset_code','asset_input','button_input'): return False
    if time.monotonic()>text_edit.get('expires',0):
        text_edit.clear(); await m.answer('زمان ویرایش پایان یافت. /design را بزنید.'); return True
    if not m.text or not m.text.strip(): return True
    if stage=='asset_code':
        code=m.text.strip().upper()
        if not known_code(code):
            req=parse(m.text.strip()); code=req.base if req and not req.target else ''
        if not known_code(code): await m.answer('ارز پیدا نشد. کد یا نام معتبر بفرستید.'); return True
        text_edit.update(stage='asset_input',code=code)
        await m.answer(f'ایموجی پرمیوم مخصوص {code} را ارسال کنید. برای حذف، 0 بفرستید.'); return True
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
    limit=3500 if key=='welcome' else 900 if key in ('quote','header','price','extra','range','ranges','change','clock','sponsor','estimate','dated') else 2000
    if len(m.text.encode('utf-16-le'))//2>limit: await m.answer(f'حداکثر {limit} کاراکتر.'); return True
    try:
        if key=='welcome': await send_welcome(m,bot,preview={'text':m.text,'entities':m.entities or []})
        else: await m.answer(tmpl(key,sample(),draft=data),parse_mode='HTML')
    except TelegramBadRequest:
        await m.answer('تلگرام قالب یا ایموجی را نپذیرفت. متن را اصلاح کنید.'); return True
    text_edit.update(stage='preview',setting='text_'+key,value=json.dumps(data,ensure_ascii=False))
    await m.answer('پیش‌نمایش بالا ذخیره شود؟',reply_markup=confirm()); return True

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
            await c.message.edit_media(InputMediaPhoto(media=BufferedInputFile(pic,'rate.jpg'),caption=caption(req,target,q,extra),parse_mode='HTML'),reply_markup=keyboard(c.data[2:],me.username))
        except TelegramBadRequest:
            await c.message.edit_media(InputMediaPhoto(media=BufferedInputFile(pic,'rate.jpg'),caption=caption(req,target,q,extra,False),parse_mode='HTML'),reply_markup=keyboard(c.data[2:],me.username,False))
    except Exception as e: logging.warning('Refresh failed: %s',type(e).__name__)
@dp.inline_query()
async def inline(i:InlineQuery):
    req=parse(i.query)
    if not req or not allowed(i.from_user.id): await i.answer([],cache_time=1,is_personal=True); return
    try:
        target,q,extra=await snapshot(req)
        await i.answer([InlineQueryResultArticle(id=hashlib.sha256(i.query.encode()).hexdigest()[:32],title=html.unescape(re.sub(r'<[^>]*>','',tmpl('inline_title',dict(amount=fmt(req.amount),asset=esc(req.base),price=fmt(req.amount*q.rate),unit=esc(target)),False)))[:256],input_message_content=InputTextMessageContent(message_text=caption(req,target,q,extra,False),parse_mode='HTML'))],cache_time=10,is_personal=True)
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
