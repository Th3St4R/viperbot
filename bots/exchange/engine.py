import asyncio, os, re, time, unicodedata, math, logging
from datetime import datetime, timezone
from html.parser import HTMLParser
from zoneinfo import ZoneInfo
import jdatetime
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
import httpx
from babel.numbers import list_currencies, get_currency_name

D = Decimal
COINS = {
 'BTC': ('bitcoin','بیت کوین|بیتکوین'), 'ETH': ('ethereum','اتریوم'),
 'USDT': ('tether','تتر'), 'TON': ('the-open-network','تون|تون کوین'),
 'SOL': ('solana','سولانا'), 'BNB': ('binancecoin','بایننس کوین'),
 'XRP': ('ripple','ریپل'), 'DOGE': ('dogecoin','دوج|دوج کوین'),
 'TRX': ('tron','ترون'), 'ADA': ('cardano','کاردانو'),
 'LTC': ('litecoin','لایت کوین'), 'BCH': ('bitcoin-cash','بیت کوین کش'),
 'SHIB': ('shiba-inu','شیبا'), 'PEPE': ('pepe','پپه'),
 'NOT': ('notcoin','نات کوین'), 'USDC': ('usd-coin','یو اس دی سی'),
 'XMR': ('monero','مونرو'), 'DOT': ('polkadot','پولکادات'),
 'AVAX': ('avalanche-2','آوالانچ'), 'SUI': ('sui','سویی'),
 'LINK': ('chainlink','چین لینک'), 'DAI': ('dai','دای'),
}
# Important currencies are available before dynamic catalog discovery.
COINS.update({
 'ETH': ('ethereum','اتریوم|اتر|ایتریوم'),
 'TRX': ('tron','ترون|ترکس|تی آر ایکس'),
 'SOL': ('solana','سولانا|سول'),
 'TON': ('the-open-network','تون|تون کوین|تن کوین'),
 'BNB': ('binancecoin','بایننس کوین|بی ان بی'),
 'XRP': ('ripple','ریپل|ایکس آر پی'),
 'ADA': ('cardano','کاردانو|آدا'),
 'SHIB': ('shiba-inu','شیبا|شیبا اینو'),
 'XLM': ('stellar','استلار|استلار لومن'),
 'HBAR': ('hedera-hashgraph','هدرا|هبار'),
 'HYPE': ('hyperliquid','هایپر لیکویید|هایپرلیکوئید'),
 'TRUMP': ('official-trump','ترامپ|ترامپ رسمی'),
 'NEAR': ('near','نیر|نیر پروتکل'),
 'UNI': ('uniswap','یونی سواپ|یونیسواپ'),
 'ATOM': ('cosmos','کازماس|اتم|کاسموس'),
 'APT': ('aptos','اپتوس|آپتوس'),
 'ARB': ('arbitrum','آربیتروم|اربیتروم'),
 'OP': ('optimism','آپتیمیزم|اپتیمیزم'),
 'AAVE': ('aave','آوه|اوه'),
 'ETC': ('ethereum-classic','اتریوم کلاسیک'),
 'FIL': ('filecoin','فایل کوین'),
 'ICP': ('internet-computer','اینترنت کامپیوتر|آی سی پی'),
 'ALGO': ('algorand','الگوراند'),
 'POL': ('polygon-ecosystem-token','پالیگان|پول پالیگان|ماتیک|matic'),
 
 'VET': ('vechain','وی چین|ویچین'),
 'INJ': ('injective-protocol','اینجکتیو|اینجکتیو پروتکل'),
 'SEI': ('sei-network','سی کوین|سی نتورک'),
 'RENDER': ('render-token','رندر'),
 'FET': ('fetch-ai','فچ ای آی|فچ'),
 'GRT': ('the-graph','گراف|د گراف'),
 'QNT': ('quant-network','کوانت'),
 'IMX': ('immutable-x','ایمیوتبل ایکس|ایمیوتبل'),
 'STX': ('blockstack','استکس'),
 'TAO': ('bittensor','بیت تنسور|تائو'),
 'KAS': ('kaspa','کاسپا'),
 'RUNE': ('thorchain','رون|تورچین'),
 'CRV': ('curve-dao-token','کرو'),
 'LDO': ('lido-dao','لیدو'),
 'ENA': ('ethena','اتنا'),
 'USDE': ('ethena-usde','یو اس دی ای|اتنا دلار'),
 'PYUSD': ('paypal-usd','دلار پی پال|پی پال یو اس دی'),
 'TUSD': ('true-usd','ترو یو اس دی'),
 'FDUSD': ('first-digital-usd','فرست دیجیتال دلار'),
 'PAXG': ('pax-gold','پکس گلد'),
 'XAUT': ('tether-gold','تتر گلد|تتر طلا'),
 'WLD': ('worldcoin-wld','ورلد کوین|ورد کوین'),
 'JUP': ('jupiter-exchange-solana','ژوپیتر|جوپیتر'),
 'BONK': ('bonk','بونک|بانک کوین'),
 'WIF': ('dogwifcoin','داگ ویف هت|ویف'),
 'FLOKI': ('floki','فلوکی'),
 'BRETT': ('based-brett','برت'),
 'MEME': ('memecoin-2','میم کوین'),
 'DOGS': ('dogs-2','داگز|داگس'),
 'HMSTR': ('hamster-kombat','همستر|همستر کامبت'),
 'CATI': ('catizen','کتیزن|کتی زن'),
 'BOME': ('book-of-meme','بوک آف میم'),
 'CAKE': ('pancakeswap-token','پنکیک سواپ|کیک'),
 'PENDLE': ('pendle','پندل'),
 'MKR': ('maker','میکر'),
 'SKY': ('sky','اسکای'),
 'COMP': ('compound-governance-token','کامپاند'),
 'SNX': ('havven','سینتتیکس'),
 'ZEC': ('zcash','زی کش|زد کش'),
 'DASH': ('dash','دش'),
 'EOS': ('eos','ایاس'),
 'IOTA': ('iota','آیوتا'),
 'XTZ': ('tezos','تزوس'),
 'THETA': ('theta-token','تتا'),
 'SAND': ('the-sandbox','سندباکس|سند باکس'),
 'MANA': ('decentraland','مانا|دیسنترالند'),
 'AXS': ('axie-infinity','اکسی اینفینیتی|اکسی'),
 'CHZ': ('chiliz','چیلیز'),
 'ENS': ('ethereum-name-service','ای ان اس'),
 'ONDO': ('ondo-finance','اوندو|اندو'),
 'PENGU': ('pudgy-penguins','پنگو'),
 'S': ('sonic-3','سونیک'),
})

# CLDR contains historical currencies too. Reserve their symbols, but only
# offer tickers in the USD reference feed plus the local toman.
RESERVED_FIAT=set(list_currencies())
FIAT=set(('AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD CAD CDF CHF CLF CLP CNH CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP FOK GBP GEL GGP GHS GIP GMD GNF GTQ GYD HKD HNL HRK HTG HUF IDR ILS IMP INR IQD IRR ISK JEP JMD JOD JPY KES KGS KHR KID KMF KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD SSP STN SYP SZL THB TJS TMT TND TOP TRY TTD TVD TWD TZS UAH UGX USD UYU UZS VES VND VUV WST XAF XCD XCG XDR XOF XPF YER ZAR ZMW ZWG ZWL IRT').split())
# Keep fiat ISO identifiers authoritative in ambiguous ticker cases.
for _code in tuple(COINS):
    if _code in FIAT: del COINS[_code]
CORE_COIN_IDS=tuple(sorted({cid for cid,_ in COINS.values()}))
COUNTRY_ALIASES={
 'USD':'آمریکا|ایالات متحده|دلار ایالات متحده|دلار آمریکایی',
 'EUR':'اروپا|اتحادیه اروپا|یورو اروپا',
 'GBP':'انگلیس|بریتانیا|پوند بریتانیا|پوند استرلینگ',
 'AED':'امارات|دبی|درهم دبی','SAR':'عربستان|عربستان سعودی',
 'TRY':'ترکیه|لیر ترک','RUB':'روسیه','CNY':'چین|رنمینبی','JPY':'ژاپن',
 'INR':'هند|روپیه هندوستان','PKR':'پاکستان|روپیه پاکستان',
 'AFN':'افغانستان|افغانی افغانستان','CAD':'کانادا','AUD':'استرالیا',
 'NZD':'نیوزیلند|دلار نیوزیلند|دلار نیوزلند','CHF':'سوئیس|سوییس|فرانک سوییس',
 'KWD':'کویت','IQD':'عراق','QAR':'قطر','OMR':'عمان','BHD':'بحرین',
 'KZT':'قزاقستان|تنگه قزاقستان|تنگه','UZS':'ازبکستان|سوم ازبکستان',
 'TJS':'تاجیکستان|سامانی تاجیکستان|سامانی','KGS':'قرقیزستان|سوم قرقیزستان',
 'TMT':'ترکمنستان|منات ترکمنستان','AZN':'آذربایجان|منات آذربایجان',
 'AMD':'ارمنستان|درام ارمنستان|درام','GEL':'گرجستان|لاری گرجستان|لاری',
 'HKD':'هنگ کنگ|دلار هنگ کنگ','SGD':'سنگاپور|دلار سنگاپور',
 'KRW':'کره جنوبی|وون کره جنوبی|وون','TWD':'تایوان|دلار تایوان',
 'THB':'تایلند|بات تایلند|بات','MYR':'مالزی|رینگیت مالزی|رینگیت',
 'IDR':'اندونزی|روپیه اندونزی','VND':'ویتنام|دونگ ویتنام|دانگ',
 'PHP':'فیلیپین|پزو فیلیپین','BDT':'بنگلادش|تاکا بنگلادش|تاکا',
 'LKR':'سریلانکا|روپیه سریلانکا','NPR':'نپال|روپیه نپال',
 'EGP':'مصر|پوند مصر','JOD':'اردن|دینار اردن',
 'LBP':'لبنان|لیره لبنان|پوند لبنان','SYP':'سوریه|لیره سوریه',
 'ILS':'اسرائیل|شکل اسرائیل|شیکل','YER':'یمن|ریال یمن',
 'MAD':'مراکش|درهم مراکش','DZD':'الجزایر|دینار الجزایر',
 'TND':'تونس|دینار تونس','LYD':'لیبی|دینار لیبی',
 'ZAR':'آفریقای جنوبی|رند آفریقای جنوبی|رند',
 'NGN':'نیجریه|نایرا','KES':'کنیا|شیلینگ کنیا','ETB':'اتیوپی|بیر اتیوپی',
 'GHS':'غنا|سدی غنا','SEK':'سوئد|کرون سوئد','NOK':'نروژ|کرون نروژ',
 'DKK':'دانمارک|کرون دانمارک','ISK':'ایسلند|کرون ایسلند',
 'PLN':'لهستان|زلوتی لهستان|زلوتی','CZK':'چک|جمهوری چک|کرون چک',
 'HUF':'مجارستان|فورینت مجارستان|فورینت','RON':'رومانی|لئو رومانی',
 'UAH':'اوکراین|گریونا|هریونیا','BYN':'بلاروس|روبل بلاروس',
 'RSD':'صربستان|دینار صربستان','ALL':'آلبانی|لک آلبانی',
 'BAM':'بوسنی|مارک بوسنی','MDL':'مولداوی|لئو مولداوی',
 'BRL':'برزیل|رئال برزیل','MXN':'مکزیک|پزو مکزیک',
 'ARS':'آرژانتین|پزو آرژانتین','CLP':'شیلی|پزو شیلی',
 'COP':'کلمبیا|پزو کلمبیا','PEN':'پرو|سول پرو',
 'UYU':'اروگوئه|پزو اروگوئه','BOB':'بولیوی|بولیویانو',
 'VES':'ونزوئلا|بولیوار ونزوئلا','CRC':'کاستاریکا|کولون کاستاریکا',
 'DOP':'دومینیکن|پزو دومینیکن','JMD':'جامائیکا|دلار جامائیکا',
 'MMK':'میانمار|کیات','KHR':'کامبوج|ریل کامبوج','LAK':'لائوس|کیپ لائوس',
 'MNT':'مغولستان|توگریک','MVR':'مالدیو|روفیه','BND':'برونئی|دلار برونئی',
}

# Explicit country identifiers must work independently of the installed CLDR version.
FIAT.update(COUNTRY_ALIASES)
# Native units, not approximations of the intrinsic gold content of a coin.
IRAN_FEED = 'https://iran-market.github.io/data/'
IRAN_MIRROR = 'https://raw.githubusercontent.com/iran-market/iran-market.github.io/main/data/'
MARKET_ERRORS=(httpx.HTTPError,asyncio.TimeoutError,ValueError,KeyError,InvalidOperation,TypeError,IndexError)
FX_SOURCES={'tgju','alanchand','bonbast'}
METAL_SOURCES={'tgju','bonbast','talair','goldapps'}

ASSETS = {
 'GOLD18': ('GOLD_18K_IRR','Gold 18K / gram','طلا|طلای 18 عیار|طلا 18 عیار|گرم طلا|گرم طلای 18 عیار','IRT','gram'),
 'GOLD24': ('GOLD_24K_IRR','Gold 24K / gram','طلای 24 عیار|طلا 24 عیار|گرم طلای 24 عیار|گرم طلا 24 عیار|طلای 24|طلا 24|24 عیار|طلای 24عیار|طلا 24عیار|24عیار','IRT','gram'),
 'GOLDUSED': ('GOLD_USED_IRR','Used gold / gram','طلای دست دوم|طلا دست دوم','IRT','gram'),
 'MESGHAL': ('GOLD_MESGHAL_IRR','Gold / mesghal','مثقال طلا|مثقال|مظنه|مظنه طلا','IRT','mesghal'),
 'MELTED': ('GOLD_FUTURES','Melted gold cash / mesghal','آبشده نقدی|طلای آبشده|طلا آبشده|آبشده|آب شده|طلای آب شده|طلا آب شده|آب شده نقدی|طلای آبشده نقدی|طلای آب شده نقدی|مثقال آبشده|مثقال آب شده|مثقال طلای آبشده|مثقال طلای آب شده|melted gold','IRT','mesghal'),
 'EMAMI': ('COIN_EMAMI_IRR','Emami coin','سکه|سکه امامی|تمام سکه امامی','IRT','coin'),
 'BAHAR': ('COIN_BAHAR_IRR','Bahar Azadi coin','سکه بهار آزادی|بهار آزادی','IRT','coin'),
 'HALF': ('COIN_HALF_IRR','Half gold coin','نیم سکه|نیم سکه بهار آزادی','IRT','coin'),
 'QUARTER': ('COIN_QUARTER_IRR','Quarter gold coin','ربع سکه|ربع سکه بهار آزادی','IRT','coin'),
 'GERAMI': ('COIN_GRAMI_IRR','Gram gold coin','سکه گرمی','IRT','coin'),
 'SILVER999': ('SILVER_999_IRR','Silver 999 / gram','نقره|نقره 999|گرم نقره|گرم نقره 999','IRT','gram'),
 'SILVER925': ('SILVER_925_IRR','Silver 925 / gram','نقره 925|گرم نقره 925','IRT','gram'),
 'XAU': ('XAU_USD','Gold / troy oz','انس طلا|اونس طلا|انس جهانی طلا|اونس جهانی طلا','USD','troy_ounce'),
 'XAG': ('SILVER','Silver / troy oz','انس نقره|اونس نقره|انس جهانی نقره','USD','troy_ounce'),
 'XPT': ('PLATINUM','Platinum / troy oz','پلاتین|انس پلاتین|اونس پلاتین','USD','troy_ounce'),
 'XPD': ('PALLADIUM','Palladium / troy oz','پالادیوم|انس پالادیوم','USD','troy_ounce'),
 'BRENT': ('BRENT_USD','Brent oil / barrel','نفت برنت|نفت|بشکه نفت|بشکه نفت برنت|قیمت نفت|oil|brent oil','USD','barrel'),
 'USD_FREE': ('USD_IRR_FREE','US Dollar / free market','دلار بازار آزاد|دلار آزاد','IRT','unit'),
 'EUR_FREE': ('EUR_IRR_FREE','Euro / free market','یورو بازار آزاد|یورو آزاد','IRT','unit'),
 'GBP_FREE': ('GBP_IRR_FREE','British Pound / free market','پوند بازار آزاد|پوند آزاد','IRT','unit'),
}
STARS_CODE='XTR'
FREE_FX={'USD':'USD_FREE','EUR':'EUR_FREE','GBP':'GBP_FREE'}
# Verified free-market symbols with published daily OHLC. Prices are per unit
# except JPY, whose feed explicitly quotes 100 yen.
LOCAL_FX=frozenset(('USD','EUR','GBP','AED','TRY','CAD','CHF','CNY','JPY','IQD','AUD','SGD','NZD','HKD','AFN','PKR','RUB','INR','SAR','QAR','BHD','AZN','OMR','KWD','NOK'))
LOCAL_FX=LOCAL_FX.union('ZAR UZS TMT TJS THB SYP SEK PHP MYR MXN LBP KZT KRW IDR GEL DKK BYN BRL AMD'.split())
LOCAL_FX_UNITS={'JPY':D(100)}
DAILY_CRYPTO_USD=frozenset(('BTC','ETH','DOGE','SOL','XRP','BNB','ADA','TRX','LTC','DASH','XMR','XLM','USDT','ETC','BCH','LINK','USDC','SHIB','DOT','AVAX','TON'))
DAILY_CRYPTO_IRT=frozenset(('USDT','BTC','BNB','DOGE','ADA','TRX','SOL','DOT','AVAX','LINK','USDC'))


ALIASES = {}
def norm(s):
    s=unicodedata.normalize('NFKC',s).lower().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك','01234567890123456789یک'))
    # Telegram may include invisible bidi controls or zero-width characters
    # when a Latin ticker is pasted into a Persian conversation.
    s=re.sub(r'[\u061c\u200b\u200d\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff\ufe0e\ufe0f]','',s)
    s=s.replace('\u200c',' ').replace('٫','.').replace('٬',',')
    return ' '.join(s.split())
def alias(code, names):
    for n in names: ALIASES.setdefault(norm(n),code)
for code in sorted(FIAT):
    alias(code,[get_currency_name(code,locale='fa'),get_currency_name(code,locale='en')])
for code in FIAT: ALIASES[norm(code)]=code
for code,(cid,names) in COINS.items():
    alias(code,[code,cid])
    for name in names.split('|'):
        if name: ALIASES[norm(name)]=code
for code,names in {'IRT':'تومان|تومن|تومن ایران|toman','IRR':'ریال|ریال ایران','USD':'دلار|دلار آمریکا|دلار امریکا','EUR':'یورو','GBP':'پوند|پوند انگلیس','AED':'درهم|درهم امارات','SAR':'ریال عربستان|ریال سعودی','TRY':'لیر|لیر ترکیه','RUB':'روبل|روبل روسیه','CNY':'یوان|یوان چین','JPY':'ین|ین ژاپن','INR':'روپیه هند','AFN':'افغانی','CAD':'دلار کانادا','AUD':'دلار استرالیا','CHF':'فرانک سوئیس','KWD':'دینار کویت','IQD':'دینار عراق','QAR':'ریال قطر','OMR':'ریال عمان','BHD':'دینار بحرین'}.items():
    for n in names.split('|'): ALIASES[norm(n)]=code
for code,names in COUNTRY_ALIASES.items():
    for name in names.split('|'): ALIASES[norm(name)]=code
for code,(_,name,aliases,_,_) in ASSETS.items():
    for value in [code,name,*aliases.split('|')]:
        ALIASES[norm(value)]=code
for value in ('gram','گرام','گرم','toncoin','تن کوین'):
    ALIASES[value]='TON'
for value in ['XTR','star','stars','telegram stars','استارز','استار','استار تلگرام','استارز تلگرام','ستاره تلگرام','ستاره های تلگرام']:
    ALIASES[norm(value)]=STARS_CODE
# Prefer canonical fiat codes even if another asset has an ambiguous name.
for code in FIAT: ALIASES[norm(code)]=code
@dataclass(frozen=True)
class Request:
    amount: Decimal
    base: str
    target: str|None=None

def resolve_asset(value):
    """Canonical identifiers take precedence over descriptive catalog aliases."""
    code=value.upper()
    if code in FIAT or code in COINS or code in ASSETS or code==STARS_CODE:
        return code
    return ALIASES.get(value)

def parse(text):
    s=norm(text)
    if len(s)>160: return None
    s=re.sub(r'^(?:/price(?:@\w+)?|قیمت|نرخ)(?:\s*[:：]\s*|\s+)','',s)
    s=re.sub(r'\s+(?:چنده|چقدر(?: است)?|چند است|چند میشه)$','',s.strip('؟? '))
    s=re.sub(r'\b(?:to|به|معادل|چند)\b',' ',s).replace('/',' ')
    s=re.sub(r'\s+(?:میشه|می شود|میشود|است)$','',s)
    s=' '.join(s.split())
    # Accept Telegram cashtags ($USD, $BTC) without treating arbitrary dollar
    # amounts or unknown tags as currency requests.
    s=re.sub(r'(?<!\S)\$(?=[a-z][a-z0-9_]*(?:\s|$))','',s)
    direct=resolve_asset(s)
    if direct:return Request(D(1),direct)
    amount=D(1)
    # Written numbers need a word boundary: "دوج" is DOGE, not "دو" + "ج".
    m=re.match(r'^(\d[\d,]*(?:\.\d+)?|\.\d+|(?:یک|دو|سه|چهار|پنج|ده|صد)(?=\s))(?:\s+|(?=[a-z\u0600-\u06ff]))',s)
    if m:
        v=m[1]; words={'یک':1,'دو':2,'سه':3,'چهار':4,'پنج':5,'ده':10,'صد':100}
        try: amount=D(words[v] if v in words else v.replace(',',''))
        except InvalidOperation: return None
        s=s[m.end():].strip()
        for word,mult in [('هزار',1000),('میلیون',1000000),('میلیارد',1000000000)]:
            if s.startswith(word+' '):
                amount*=mult; s=s[len(word):].strip(); break
    if not 0<amount<=D('1e18'): return None
    direct=resolve_asset(s)
    if direct:return Request(amount,direct)
    # Try longest names first, resolving both legs by canonical ticker first.
    boundaries=[i for i,c in enumerate(s) if c==' ']
    for i in reversed(boundaries):
        a,b=resolve_asset(s[:i]),resolve_asset(s[i+1:])
        if a and b:return Request(amount,a,b)
    return None

@dataclass
class Quote:
    rate: Decimal
    source: str
    ts: float
    change: float|None=None
    high: Decimal|None=None
    low: Decimal|None=None
    period: str|None=None
    change_period: str|None=None
    change_reference: float|None=None

@dataclass(frozen=True)
class Candle:
    ts: float
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal|None=None

@dataclass(frozen=True)
class History:
    candles: tuple[Candle,...]=()
    interval: str=''
    source: str=''
    period: str=''
    def __bool__(self): return len(self.candles)>=2

def recent_history(h,now=None):
    """Only real intraday candles wholly within the trailing 24 hours."""
    if not h:return History()
    step={'1m':60,'5m':300,'15m':900,'30m':1800,'1H':3600,'4H':14400}.get(h.interval)
    if step is None:return History()
    now=time.time() if now is None else now
    # CoinGecko OHLC timestamps are closing times; exchange candles open times.
    closing=h.source=='CoinGecko'
    bars=tuple(c for c in h.candles if
        now-86400<=c.ts-(step if closing else 0)
        and c.ts+(0 if closing else step)<=now)
    if len(bars)<2 or now-bars[-1].ts>max(7200,2*step):return History()
    full=bars[-1].ts-bars[0].ts>=86400-3*step and all(
        b.ts-a.ts==step for a,b in zip(bars,bars[1:]))
    return History(bars,h.interval,h.source,'24h' if full else 'available')

def timestamp(value):
    if isinstance(value,(int,float)): return float(value)
    dt=datetime.fromisoformat(str(value).replace('Z','+00:00'))
    if dt.tzinfo is None: raise ValueError('missing timestamp timezone')
    return dt.timestamp()

def candle_rows(rows,scale=D(1)):
    """Reject malformed OHLC; never synthesize bars from a line series."""
    out={}
    for row in rows:
        try:
            t,o,h,l,c=row[:5]
            volume=None
            if len(row)>5 and row[5] is not None:
                try:
                    v=D(str(row[5]));volume=v if v.is_finite() and v>=0 and math.isfinite(float(v)) else None
                except (ValueError,TypeError,InvalidOperation,OverflowError):pass
            t=timestamp(t)
            o,h,l,c=(positive(v)*scale for v in (o,h,l,c))
            if not math.isfinite(t) or t<=0 or h<max(o,c) or l>min(o,c) or l>h: continue
            if not all(math.isfinite(float(x)) for x in (o,h,l,c)): continue
            out[t]=Candle(t,o,h,l,c,volume)
        except (ValueError,TypeError,InvalidOperation,OverflowError): continue
    return tuple(out[t] for t in sorted(out))

def aggregate_history(history,interval):
    # Aggregate only complete, contiguous, real source candles; never invent OHLC.
    durations={'15m':900,'30m':1800,'1H':3600,'4H':14400,'1D':86400,'1W':604800}
    current=history.interval
    if interval.upper()==current.upper(): return history
    if current not in durations or interval not in durations: return History()
    step=durations[current]; width=durations[interval]
    if width<=step or width%step: return History()
    if current=='1D' and interval=='1W':
        # Market weeks may legitimately omit closed sessions. Aggregate only
        # completed interior weeks, with no fabricated missing bars.
        groups={}
        for c in history.candles:
            day=int(c.ts)//86400; start=(day-(day+3)%7)*86400
            groups.setdefault(start,[]).append(c)
        weeks=[]
        for start,bars in sorted(groups.items())[1:]:
            if start+604800>time.time() or len(bars)<2:continue
            weeks.append(Candle(start,bars[0].open,max(c.high for c in bars),min(c.low for c in bars),bars[-1].close,sum((c.volume for c in bars),D(0)) if all(c.volume is not None for c in bars) else None))
        return History(tuple(weeks),'1W',history.source,'weekly') if len(weeks)>=2 else History()
    groups={}
    for c in history.candles:
        # Keep the source's timestamp convention for intraday candles.
        start=int(c.ts)//width*width
        groups.setdefault(start,[]).append(c)
    out=[]
    for start,bars in sorted(groups.items()):
        if len(bars)!=width//step or any(b.ts-a.ts!=step for a,b in zip(bars,bars[1:])): continue
        out.append(Candle(start,bars[0].open,max(c.high for c in bars),min(c.low for c in bars),bars[-1].close,sum((c.volume for c in bars),D(0)) if all(c.volume is not None for c in bars) else None))
    return History(tuple(out),interval,history.source,history.period) if len(out)>=2 else History()
def optional_positive(v):
    try: return positive(v)
    except (ValueError,InvalidOperation,TypeError): return None

def finite_change(v):
    try:
        x=float(v)
        return x if math.isfinite(x) else None
    except (ValueError,TypeError,OverflowError): return None

def valid_range(high,low):
    return high is not None and low is not None and high>=low>0

def card_range_24h(q,h):
    """Keep only verified rolling-24h provider extrema on ordinary cards."""
    if q.period=='24h' and valid_range(q.high,q.low):
        return q
    # Intraday history can be incomplete at the window boundaries. Its
    # extrema belong to the visible chart, not an asserted full-day range.
    return replace(q,high=None,low=None)

def with_chart_range(q,h):
    if valid_range(q.high,q.low): return q
    if h and h.period in ('24h','available'):
        label=('24h chart' if h.period=='24h' else 'available chart')+' ('+h.source+')'
        return replace(q,high=max(c.high for c in h.candles),low=min(c.low for c in h.candles),period=label)
    return q

def with_verified_change(q,h):
    """Provider zero may mean the feed rolled its reference to the current
    close. Compare against a prior actual daily close, explicitly labelled.
    Never overwrite a nonzero provider change or manufacture a 24h figure."""
    if q.change not in (0,None):return q
    local='Iran Market Data' in q.source and 'estimate' not in q.source.lower()
    if not local and q.change is not None:return q
    if not h or h.interval!='1D':
        return replace(q,change=None) if local and q.change==0 else q
    # Tehran trading days start at UTC 20:30. Exclude the current quote day.
    offset=12600 if local or 'Nobitex' in h.source else 0
    day=int((q.ts+offset)//86400)
    prior=[c for c in h.candles if int((c.ts+offset)//86400)<day and 0<q.ts-c.ts<=7*86400]
    if not prior:return replace(q,change=None) if local and q.change==0 else q
    ref=prior[-1]
    change=finite_change((q.rate/ref.close-D(1))*100)
    return replace(q,change=change,change_period='prior daily close',change_reference=ref.ts)

def positive(v):
    x=D(str(v))
    if not x.is_finite() or x<=0: raise ValueError('invalid rate')
    return x

class FragmentPackages(HTMLParser):
    """Match a Stars quantity only to the USD price inside the same radio label."""
    def __init__(self):
        super().__init__()
        self.packages={}
        self.quantity=self.price=None
        self.reading=False

    def handle_starttag(self,tag,attrs):
        attrs=dict(attrs)
        if tag=='label':
            self.quantity=self.price=None
        if tag=='input' and attrs.get('name')=='stars' and attrs.get('type')=='radio':
            value=attrs.get('value') or ''
            if re.fullmatch(r'[1-9][0-9]{0,9}',value):
                self.quantity=int(value)
        if tag=='div' and 'icon-usd' in (attrs.get('class') or '').split():
            self.price=''
            self.reading=True

    def handle_data(self,data):
        if self.reading and self.price is not None:self.price+=data

    def handle_endtag(self,tag):
        if tag=='div':self.reading=False
        if tag!='label':return
        if self.quantity and self.price:
            value=self.price.strip().lstrip('$').strip()
            if re.fullmatch(r'(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:[.][0-9]{1,2})?',value):
                price=D(value.replace(',',''))
                if price<=0 or self.packages.setdefault(self.quantity,price)!=price:
                    raise ValueError('conflicting Fragment price')
        self.quantity=self.price=None
        self.reading=False

    def unit_price(self):
        if len(self.packages)<2:raise ValueError('missing Fragment packages')
        # Larger packs minimize the effect of rounding to cents (e.g. 75 Stars).
        size=max(self.packages)
        rate=self.packages[size]/size
        if any(abs(rate*n-usd)>D('0.005') for n,usd in self.packages.items()):
            raise ValueError('inconsistent Fragment package rates')
        return rate


class Market:
    def __init__(self):
        self.http=httpx.AsyncClient(timeout=httpx.Timeout(6.5,connect=4.0),limits=httpx.Limits(max_connections=15),headers={'User-Agent':'ViperExchange/1.0'})
        self.cache={}; self.locks={}; self.sem=asyncio.Semaphore(8)
        self.quotes={}; self.quote_locks={}; self.provider_stats={}; self.disabled=set(); self.quote_ttl=12
        self.nob_lock=asyncio.Lock();self.nob_retry_after=0
        self.quote_failures={}; self.last_errors={}; self.retry_after={}
    async def close(self): await self.http.aclose()
    async def get(self,key,url,params=None,ttl=30,headers=None,as_text=False):
        now=time.monotonic()
        from urllib.parse import urlsplit
        host=urlsplit(url).hostname or 'unknown'
        if host in self.disabled:raise ValueError('provider disabled')
        if key in self.cache and now-self.cache[key][0]<ttl: return self.cache[key][1]
        lock=self.locks.setdefault(key,asyncio.Lock())
        async with lock:
            if key in self.cache and time.monotonic()-self.cache[key][0]<ttl: return self.cache[key][1]
            if self.retry_after.get(key,0)>time.monotonic():raise httpx.ConnectError('endpoint cooling down')
            async with self.sem:
                if host in self.disabled: raise ValueError('provider disabled')
                stats=self.provider_stats.setdefault(host,dict(ok=0,errors=0,last_ms=0,last_ok=0))
                started=time.monotonic()
                try:
                    res=await self.http.get(url,params=params,headers=headers)
                    res.raise_for_status(); data=res.text if as_text else res.json()
                except Exception:
                    if len(self.retry_after)>1000:self.retry_after.clear()
                    self.retry_after[key]=time.monotonic()+10
                    stats['errors']+=1
                    raise
                else:
                    self.retry_after.pop(key,None)
                    stats['ok']+=1; stats['last_ok']=time.time()
                finally: stats['last_ms']=round((time.monotonic()-started)*1000)
            if len(self.cache)>4000: self.cache.clear()
            self.cache[key]=(time.monotonic(),data)
            return data
    def cgheaders(self):
        key=os.getenv('COINGECKO_KEY')
        return {'x-cg-demo-api-key':key} if key else {}
    async def catalog(self):
        data=await self.get('catalog','https://api.coingecko.com/api/v3/coins/list',ttl=86400,headers=self.cgheaders())
        by={}
        for c in data: by.setdefault(c['symbol'].upper(),[]).append(c)
        for symbol,items in by.items():
            if len(items)!=1 or symbol in ('GRAM','MATIC') or symbol in RESERVED_FIAT or symbol in FIAT or symbol in COINS or symbol in ASSETS or symbol==STARS_CODE: continue
            if not re.fullmatch(r'[A-Z0-9][A-Z0-9_]{0,19}',symbol): continue
            c=items[0]; COINS[symbol]=(c['id'],''); alias(symbol,[symbol,c['id'],c['name']])
    async def fx(self):
        key=os.getenv('FX_KEY')
        async def standard():
            url=f'https://v6.exchangerate-api.com/v6/{key}/latest/USD' if key else 'https://open.er-api.com/v6/latest/USD'
            data=await self.get('fx',url,ttl=900)
            if data.get('result')!='success' or data.get('base_code','USD')!='USD':raise ValueError('FX unavailable')
            ts=float(data['time_last_update_unix'])
            if not -300<=time.time()-ts<=3*86400:raise ValueError('FX stale')
            rates=data.get('conversion_rates',data.get('rates'))
            if not isinstance(rates,dict) or rates.get('USD')!=1:raise ValueError('FX invalid base')
            return rates,ts
        return await self.primary_or_backup(standard,self.fx_backup)
    async def fx_backup(self):
        data=await self.get('fx-ecb','https://api.frankfurter.dev/v1/latest',{'base':'USD'},ttl=900)
        ts=datetime.strptime(data['date'],'%Y-%m-%d').replace(tzinfo=timezone.utc).timestamp()
        if data['base']!='USD' or data['amount']!=1 or not 0<=time.time()-ts<=5*86400:
            raise ValueError('invalid FX reference')
        return data['rates'],ts
    async def market_rows(self):
        async def read(root):
            key=('iran-market-snapshot',root)
            try:
                payload=(await self.get(key,root+'latest-toman.json',ttl=120))['data']
                if 'generated_at' in payload and not -300<=time.time()-timestamp(payload['generated_at'])<=6*3600:
                    raise ValueError('expired market snapshot')
                rows={r['symbol']:r for items in payload['categories'].values() for r in items}
                if not rows:raise ValueError('empty market snapshot')
                # An expired local listing is missing, never a current trade.
                return {k:v for k,v in rows.items() if not (k.endswith('_IRR_FREE') and v.get('stale'))}
            except MARKET_ERRORS:
                self.cache.pop(key,None)
                raise
        return await self.primary_or_backup(lambda:read(IRAN_FEED),lambda:read(IRAN_MIRROR))
    @staticmethod
    def tgju_stamp(row,max_age=72*3600):
        now=time.time();ts=timestamp(row['timestamp']);age=now-ts
        if row.get('stale') or not math.isfinite(age) or age<-300 or age>max_age or 'spike' in (row.get('quality') or []):
            raise ValueError('market data stale or flagged')
        source='Iran Market Data / '+str(row.get('source','')).upper()+' (last market quote)'
        if age>90*60:
            # The upstream market may not have published a new trade yet.
            # Only accept a recent, explicitly non-stale recheck of the same
            # fixed symbol. Never pretend that checking equals a new trade.
            checked=timestamp(row['checked_at']) if row.get('checked_at') else 0
            if row.get('stale') is not False or row.get('quality') or not -300<=now-checked<=90*60 or checked<ts:
                raise ValueError('last recorded quote not recently verified')
            source+=' (last recorded; not live)'
        return ts,source
    async def dollar(self):
        # Fixed source: Tehran cash USD SELL quote, not midpoint, official
        # government rate or USDT. Public price page; no undocumented API key.
        html=await self.get('alanchand-usd-sell','https://alanchand.com/currencies-price/usd',ttl=60,headers={'Accept':'text/html','Accept-Language':'fa-IR,fa;q=0.9'},as_text=True)
        return parse_alanchand_usd(html)
    async def euro(self):
        page=await self.get('alanchand-eur-sell','https://alanchand.com/currencies-price/eur',ttl=60,headers={'Accept':'text/html','Accept-Language':'fa-IR,fa;q=0.9'},as_text=True)
        return parse_alanchand_usd(page,code='EUR')

    async def asset(self,code):
        if code=='USD_FREE':return await self.dollar()
        symbol,_,_,currency,unit=ASSETS[code]
        row=(await self.market_rows())[symbol]
        allowed=FX_SOURCES if symbol.endswith('_IRR_FREE') else METAL_SOURCES if currency=='IRT' else {'tgju'}
        if str(row.get('source','')).lower() not in allowed:raise ValueError('unexpected market source')
        # TGJU's gold_futures (cash melted gold) is explicitly per mesghal.
        # The aggregator currently mislabels its unit as gram; amounts are
        # unchanged market mesghal quotes already normalized into toman.
        valid_units=('gram','mesghal') if code=='MELTED' and symbol=='GOLD_FUTURES' else (unit,)
        if row.get('currency')!=currency or row.get('unit') not in valid_units or D(str(row.get('unit_size')))!=1:
            raise ValueError('unexpected market unit')
        # Local silver can retain a genuine quote through several inactive
        # sessions. Still require recent, non-stale, unflagged provider checks.
        ts,source=self.tgju_stamp(row,max_age=7*86400 if code in ('SILVER999','SILVER925') else 72*3600)
        high,low=optional_positive(row.get('high')),optional_positive(row.get('low'))
        if high is None or low is None or high<low: high=low=None
        return Quote(positive(row['price']),source,ts,finite_change(row.get('change_pct')),high,low,'market session')
    async def local_fx(self,code):
        row=(await self.market_rows())[code+'_IRR_FREE']
        if str(row.get('source','')).lower() not in FX_SOURCES:raise ValueError('unexpected market source')
        units=LOCAL_FX_UNITS.get(code,D(1))
        if row.get('currency')!='IRT' or row.get('unit')!='unit' or D(str(row.get('unit_size')))!=units:
            raise ValueError('unexpected currency unit')
        ts,source=self.tgju_stamp(row)
        high,low=optional_positive(row.get('high')),optional_positive(row.get('low'))
        if not valid_range(high,low):high=low=None
        return Quote(positive(row['price'])/units,source,ts,finite_change(row.get('change_pct')),high/units if high else None,low/units if low else None,'market session')
    async def stars_reference(self):
        key='fragment-stars-buy'
        url='https://fragment.com/stars/buy'
        if 'fragment.com' in self.disabled:raise ValueError('Fragment disabled')
        page=await self.get(key,url,ttl=300,as_text=True)
        parser=FragmentPackages()
        try:
            parser.feed(page)
            parser.close()
            rate=parser.unit_price()
        except (ValueError,InvalidOperation):
            self.cache.pop(key,None)
            raise
        fetched=self.cache.get(key,(time.monotonic(),))[0]
        return Quote(rate,'Fragment (purchase reference)',time.time()-(time.monotonic()-fetched))

    async def nob(self,code):
        """One shared snapshot of Nobitex's direct rial markets. No USD cross."""
        if code not in COINS:raise ValueError('not crypto')
        key='nob-rls-all'
        async with self.nob_lock:
            if 'apiv2.nobitex.ir' in self.disabled:raise ValueError('Nobitex disabled')
            if time.monotonic()<self.nob_retry_after:raise ValueError('Nobitex temporarily unavailable')
            try:
                data=await self.get(key,'https://apiv2.nobitex.ir/market/stats',{'dstCurrency':'rls'},ttl=10)
                if data.get('status')!='ok' or not isinstance(data.get('stats'),dict):raise ValueError('Nobitex invalid response')
            except Exception:
                self.nob_retry_after=time.monotonic()+8
                self.cache.pop(key,None)
                raise
            fetched=time.time()-max(0,time.monotonic()-self.cache[key][0]) if key in self.cache else time.time()
            row=data['stats'].get(code.lower()+'-rls')
            if not isinstance(row,dict) or row.get('isClosed') is True:raise ValueError('Nobitex market unavailable')
            hi,lo=optional_positive(row.get('dayHigh')),optional_positive(row.get('dayLow'))
            if not valid_range(hi,lo):hi=lo=None
            return Quote(positive(row['latest'])/10,'Nobitex (last trade; fetched)',fetched,finite_change(row.get('dayChange')),hi/10 if hi else None,lo/10 if lo else None,'24h')
    async def wallex(self,code):
        # Public direct TOMAN market. Never treat USDT as cash USD.
        data=await self.get('wallex-markets','https://api.wallex.ir/v1/markets',ttl=15)
        if data.get('success') is not True:raise ValueError('Wallex invalid response')
        row=data['result']['symbols'][code+'TMN']
        if row.get('baseAsset')!=code or row.get('quoteAsset')!='TMN':
            raise ValueError('Wallex market unit mismatch')
        stats=row['stats']
        price=positive(stats['lastPrice'])
        if optional_positive(stats.get('24h_volume')) is None:
            raise ValueError('Wallex has no verified recent volume')
        hi,lo=optional_positive(stats.get('24h_highPrice')),optional_positive(stats.get('24h_lowPrice'))
        if not valid_range(hi,lo) or not lo<=price<=hi:hi=lo=None
        ts=time.time()-max(0,time.monotonic()-self.cache['wallex-markets'][0]) if 'wallex-markets' in self.cache else time.time()
        return Quote(price,'Wallex (backup; last trade; fetched)',ts,finite_change(stats.get('24h_ch')),hi,lo,'24h')

    async def primary_or_backup(self,primary,backup):
        # Give the primary a head start. If slow, overlap the second request
        # so a timeout does not consume the entire quote deadline.
        first=asyncio.create_task(primary())
        second=None
        try:
            if not (await asyncio.wait({first},timeout=1.5))[0]:
                second=asyncio.create_task(backup())
            try:return await asyncio.wait_for(first,4.7)
            except MARKET_ERRORS as original:
                if second is None:second=asyncio.create_task(backup())
                try:return await second
                except MARKET_ERRORS:raise original from None
        finally:
            tasks=[t for t in (first,second) if t is not None]
            for t in tasks:
                if not t.done():t.cancel()
            await asyncio.gather(*tasks,return_exceptions=True)

    async def backup_dollar(self):
        q=await self.local_fx('USD')
        return replace(q,source=q.source+' (backup; free-market reference)')

    async def usd(self,code):
        if code=='USD':return Quote(D(1),'USD',time.time())
        if code==STARS_CODE:
            return await self.stars_reference()
        if code in ASSETS:
            if ASSETS[code][3]=='USD':return await self.asset(code)
            q,fx=await asyncio.gather(self.cached_rate(code,'IRT'),self.cached_rate('USD','IRT'))
            return Quote(q.rate/fx.rate,q.source+' / '+fx.source+' (estimate)',min(q.ts,fx.ts))
        if code in ('IRR','IRT'):
            q=await self.cached_rate('USD','IRT')
            return Quote(D(1)/q.rate/(10 if code=='IRR' else 1),q.source,q.ts)
        if code in FIAT:
            rates,ts=await self.fx()
            return Quote(1/positive(rates[code]),'FX / USD (reference)',ts)
        return await self.primary_or_backup(lambda:self.crypto_usd(code),lambda:self.crypto_backup(code))

    async def crypto_backup(self,code):
        # Coinbase lists units per USD. Only map known, unambiguous tickers.
        if code in ('BTC','ETH','USDT','USDC','SOL','XRP','DOGE','ADA','LTC','BCH','LINK','AVAX','DOT','XLM','SHIB','UNI','ATOM','NEAR','ETC','AAVE'):
            try:
                key='coinbase-usd'
                row=(await self.get(key,'https://api.coinbase.com/v2/exchange-rates',{'currency':'USD'},ttl=35))['data']
                if row['currency']!='USD':raise ValueError('invalid base currency')
                fetched=time.time()-(time.monotonic()-self.cache.get(key,(time.monotonic(),))[0])
                return Quote(D(1)/positive(row['rates'][code]),'Coinbase (backup; fetched)',fetched)
            except MARKET_ERRORS:pass
        cid=COINS[code][0]
        ids=','.join(CORE_COIN_IDS) if cid in CORE_COIN_IDS else cid
        data=await self.get(('cg-simple',ids),'https://api.coingecko.com/api/v3/simple/price',{'ids':ids,'vs_currencies':'usd','include_last_updated_at':'true'},ttl=45,headers=self.cgheaders())
        ts=timestamp(data[cid]['last_updated_at'])
        if not -300<=time.time()-ts<=900:raise ValueError('stale crypto')
        return Quote(positive(data[cid]['usd']),'CoinGecko simple',ts)
    async def crypto_usd(self,code):
        cid=COINS[code][0]
        ids=','.join(CORE_COIN_IDS) if cid in CORE_COIN_IDS else cid
        rows=await self.get(('cg-market',ids),'https://api.coingecko.com/api/v3/coins/markets',{'ids':ids,'vs_currency':'usd','sparkline':'false','per_page':250},ttl=40,headers=self.cgheaders())
        row=next((r for r in rows if r.get('id')==cid),None)
        if row is None:raise ValueError('CoinGecko asset unavailable')
        ts=timestamp(row['last_updated'])
        if not -300<=time.time()-ts<=900:raise ValueError('stale crypto')
        hi,lo=optional_positive(row.get('high_24h')),optional_positive(row.get('low_24h'))
        if not valid_range(hi,lo):hi=lo=None
        return Quote(positive(row['current_price']),'CoinGecko',ts,finite_change(row.get('price_change_percentage_24h')),hi,lo,'24h')
    @staticmethod
    def canonical_pair(a,b):
        # Normalize local currency units and market aliases to one cache entry.
        if a==b or {a,b}=={'IRT','IRR'}:return a,b,D(1)
        factor=D(1)
        if a=='IRR':a='IRT';factor/=10
        if b=='IRR':b='IRT';factor*=10
        aliases={v:k for k,v in FREE_FX.items()}
        if b=='IRT':a=aliases.get(a,a)
        if a=='IRT':b=aliases.get(b,b)
        return a,b,factor
    @staticmethod
    def scaled_quote(q,factor):
        if factor==1:return q
        return replace(q,rate=q.rate*factor,high=q.high*factor if q.high is not None else None,low=q.low*factor if q.low is not None else None)
    def quote_is_current(self,a,b,q):
        a,b,factor=self.canonical_pair(a,b)
        hit=self.quotes.get((a,b))
        if hit is None:return True
        old,current=hit
        return time.monotonic()-old<self.quote_ttl and q.rate==current.rate*factor and q.ts==current.ts and q.source==current.source
    async def cached_rate(self,a,b):
        ca,cb,factor=self.canonical_pair(a,b)
        if (ca,cb)!=(a,b):return self.scaled_quote(await self.cached_rate(ca,cb),factor)
        key=(a,b)
        old=self.quotes.get(key)
        if old and time.monotonic()-old[0]<self.quote_ttl:return old[1]
        lock=self.quote_locks.setdefault(key,asyncio.Lock())
        async with lock:
            old=self.quotes.get(key)
            if old and time.monotonic()-old[0]<self.quote_ttl:return old[1]
            # Keep the original timestamp and source. During a transient outage,
            # a recent verified observation is useful, but never a live price.
            def recorded():
                if not old:return None
                q=old[1]
                if not 0<=time.time()-q.ts<=900:return None
                if any(x in q.source.lower() for x in ('estimate','reference','dated purchase','identity','unit conversion')):return None
                if self.disabled:return None
                source=q.source if 'last recorded; not live' in q.source else q.source+' (last recorded; not live)'
                return replace(q,source=source,change=None,high=None,low=None,period=None,change_period=None,change_reference=None)
            if time.monotonic()<self.quote_failures.get(key,0):
                fallback=recorded()
                if fallback:return fallback
                raise ValueError('market temporarily unavailable')
            try:
                quote=await asyncio.wait_for(self.rate(a,b),7.5)
            except MARKET_ERRORS as exc:
                self.last_errors[key]=type(exc).__name__
                if len(self.last_errors)>2000:self.last_errors.pop(next(iter(self.last_errors)))
                self.quote_failures[key]=time.monotonic()+3
                if len(self.quote_failures)>2000:self.quote_failures.pop(next(iter(self.quote_failures)))
                fallback=recorded()
                if fallback:
                    logging.warning('Market %s/%s temporarily unavailable (%s); serving dated quote',a,b,type(exc).__name__)
                    return fallback
                raise
            self.quote_failures.pop(key,None); self.last_errors.pop(key,None)
            if len(self.quotes)>=2000:self.quotes.pop(next(iter(self.quotes)))
            self.quotes[key]=(time.monotonic(),quote)
            return quote
    async def rate(self,a,b):
        aliases={v:k for k,v in FREE_FX.items()}
        a,b=aliases.get(a,a),aliases.get(b,b)
        if a==b:return Quote(D(1),'identity',time.time())
        if {a,b}=={'IRT','IRR'}:return Quote(D(10 if a=='IRT' else '0.1'),'unit conversion',time.time())
        ca,cb,factor=self.canonical_pair(a,b)
        if (ca,cb)!=(a,b):return self.scaled_quote(await self.cached_rate(ca,cb),factor)
        if a==STARS_CODE and b=='IRT':
            # Keep calculator and quote conversions on the same USDT market.
            stars=await self.cached_rate(STARS_CODE,'USD')
            try:
                usd,local=await asyncio.gather(self.cached_rate('USDT','USD'),self.cached_rate('USDT','IRT'))
                if 'last recorded' in usd.source+local.source:raise ValueError('stale USDT')
                return Quote(stars.rate*local.rate/usd.rate,stars.source+' / USDT (estimate)',min(stars.ts,usd.ts,local.ts))
            except (httpx.HTTPError,asyncio.TimeoutError,ValueError,KeyError,InvalidOperation):
                fx=await self.cached_rate('USD','IRT')
                return Quote(stars.rate*fx.rate,stars.source+' / '+fx.source+' (estimate)',min(stars.ts,fx.ts))
        # Direct markets use the configured primary; a labeled direct-market backup is allowed on failure.
        if b=='IRT':
            if a=='USD':return await self.primary_or_backup(self.dollar,self.backup_dollar)
            if a=='EUR':
                try:
                    q=await self.asset('EUR_FREE')
                except (KeyError,httpx.HTTPError,asyncio.TimeoutError):
                    try:return await self.euro()
                    except MARKET_ERRORS:pass
                else:
                    if 'ALANCHAND' in q.source and 'last recorded' in q.source:
                        try:
                            direct=await asyncio.wait_for(self.euro(),1.5)
                            if direct.ts>q.ts:return direct
                        except MARKET_ERRORS:pass
                    return q
            elif a in LOCAL_FX:
                try:return await self.asset(FREE_FX[a]) if a in FREE_FX else await self.local_fx(a)
                except (KeyError,httpx.HTTPError,asyncio.TimeoutError):pass
            if a in COINS:
                try:return await self.primary_or_backup(lambda:self.nob(a),lambda:self.wallex(a))
                except MARKET_ERRORS:
                    # Require an actual local USDT trade for a synthetic crypto pair.
                    if a=='USDT':raise
                    local=await self.cached_rate('USDT','IRT')
                    coin,usdt=await asyncio.gather(self.cached_rate(a,'USD'),self.cached_rate('USDT','USD'))
                    return Quote(coin.rate*local.rate/usdt.rate,'USD cross / '+local.source+' (estimate)',min(coin.ts,usdt.ts,local.ts))
            if a in ASSETS and ASSETS[a][3]=='IRT':return await self.asset(a)
            x,y=await asyncio.gather(self.cached_rate(a,'USD'),self.cached_rate('USD','IRT'))
            return Quote(x.rate*y.rate,x.source+' / '+y.source+' (estimate)',min(x.ts,y.ts))
        if a=='IRT':
            q=await self.cached_rate(b,'IRT')
            return Quote(1/q.rate,q.source,q.ts)
        if b=='USD':return await self.usd(a)
        if a=='USD':
            q=await self.cached_rate(b,'USD')
            return Quote(1/q.rate,q.source,q.ts)
        # Cross-conversion is explicitly an estimate, calculated consistently
        # from local markets when both have a fixed local price.
        def local(code):return code in COINS or code in LOCAL_FX or (code in ASSETS and ASSETS[code][3]=='IRT')
        if local(a) and local(b):
            try:x,y=await asyncio.gather(self.cached_rate(a,'IRT'),self.cached_rate(b,'IRT'))
            except MARKET_ERRORS:x,y=await asyncio.gather(self.cached_rate(a,'USD'),self.cached_rate(b,'USD'))
        else:
            x,y=await asyncio.gather(self.cached_rate(a,'USD'),self.cached_rate(b,'USD'))
        return Quote(x.rate/y.rate,x.source+' / '+y.source+' (estimate)',min(x.ts,y.ts))

    async def iran_daily(self,symbol,native,scale=D(1),quote=None):
        try:data=await self.get(('daily',symbol),IRAN_FEED+'history/'+symbol+'.json',ttl=1800)
        except MARKET_ERRORS:
            data=await self.get(('daily-mirror',symbol),IRAN_MIRROR+'history/'+symbol+'.json',ttl=1800)
        meta=data['meta']
        if meta.get('currency')!=native or meta.get('interval')!='1d' or meta.get('symbol',symbol)!=symbol:return History()
        now=time.time()
        # A derived row is allowed only if explicitly backed by multiple real
        # observed ticks and has no price-quality flags. Estimated timestamps
        # are daily bucket labels, not exact trade times. Never invent candles.
        def observed(r):
            return r.get('origin')=='derived' and isinstance(r.get('ticks'),int) and r['ticks']>=2 and set(r.get('quality') or [])<= {'timestamp_estimated'}
        rows=[r for r in data['data'][-90:] if (r.get('origin')=='source' and not r.get('quality')) or (symbol.endswith('_IRR') and symbol[:-4] in DAILY_CRYPTO_IRT and observed(r))]
        candles=candle_rows(((r['t'],r['open'],r['high'],r['low'],r['close']) for r in rows),scale)
        source='Iran Market Data / '+str(meta.get('source','TGJU'))
        if any(observed(r) for r in rows):source+=' (sampled OHLC)'
        candles=tuple(c for c in candles if c.ts<=now)
        # Weekend/holiday gaps are legitimate. Label the series daily; never
        # use its multi-day extrema as today's high/low.
        if len(candles)<2 or now-candles[-1].ts>7*86400:return History()
        if quote and not D('0.4')<=candles[-1].close/quote.rate<=D('2.5'):return History()
        return History(candles[-60:],'1D',source,'daily')
    async def nob_history(self,a,b,quote,resolution='15'):
        end=int(time.time())
        step={'15':900,'60':3600,'D':86400}[resolution]
        intraday=resolution!='D'
        start=end-(86400 if intraday else 60*86400)
        data=await self.get(('ohlc-nob',a,resolution),'https://apiv2.nobitex.ir/market/udf/history',{'symbol':a+'IRT','resolution':resolution,'from':start,'to':end},ttl=120 if intraday else 900)
        if data.get('s')!='ok':return History()
        volume=data.get('v')
        if not isinstance(volume,list) or len(volume)!=len(data['t']):volume=[None]*len(data['t'])
        candles=candle_rows(zip(data['t'],data['o'],data['h'],data['l'],data['c'],volume),D(10 if b=='IRR' else 1))
        candles=tuple(c for c in candles if start<=c.ts and c.ts+step<=end)
        if len(candles)<2 or end-candles[-1].ts>(max(3600,2*step) if intraday else 5*86400):return History()
        if quote and not D('0.4')<=candles[-1].close/quote.rate<=D('2.5'):return History()
        if intraday:
            return recent_history(History(candles,'15m' if resolution=='15' else '1H','Nobitex','available'),end)
        return History(candles[-45:],'1D','Nobitex','daily')
    async def wallex_history(self,a,b,quote=None):
        # Wallex officially documents hourly OHLC for TMN markets.
        end=int(time.time())
        data=await self.get(('ohlc-wallex',a,'60'),'https://api.wallex.ir/v1/udf/history',
            {'symbol':a+'TMN','resolution':'60','from':end-86400,'to':end},ttl=120)
        if data.get('s')!='ok':return History()
        n=len(data['t'])
        if not all(isinstance(data.get(k),list) and len(data[k])==n for k in ('o','h','l','c')):return History()
        volume=data.get('v')
        if not isinstance(volume,list) or len(volume)!=n:volume=[None]*n
        candles=candle_rows(zip(data['t'],data['o'],data['h'],data['l'],data['c'],volume),D(10 if b=='IRR' else 1))
        if quote and candles and not D('0.4')<=candles[-1].close/quote.rate<=D('2.5'):return History()
        return recent_history(History(candles,'1H','Wallex','available'),end)

    async def chart(self,a,b,quote=None,interval=None):
        """Actual provider OHLC in requested currency; no synthetic crosses."""
        strict=interval=='24H'
        try:
            if a in ('USD','USD_FREE') and b in ('IRT','IRR'):
                # Historical TGJU candles are a different market reference;
                # never present them as the new Alanchand sell series.
                return History()
            if a in LOCAL_FX and b in ('IRT','IRR'):
                if strict:return History()
                scale=D(10 if b=='IRR' else 1)/LOCAL_FX_UNITS.get(a,D(1))
                return await self.iran_daily(a+'_IRR_FREE','IRT',scale,quote)
            if a in ASSETS:
                if strict:return History()
                symbol,_,_,native,_=ASSETS[a]
                if b!=native and not (native=='IRT' and b=='IRR'):return History()
                return await self.iran_daily(symbol,native,D(10 if b=='IRR' else 1),quote)
            if a not in COINS:return History()
            if b in ('IRT','IRR'):
                if strict:
                    # Prefer the source of the displayed quote. If its OHLC
                    # is down, a separately labelled real exchange is valid.
                    async def attempt(name,fn):
                        try:
                            h=recent_history(await asyncio.wait_for(fn(),2.5))
                            if h:return h
                            logging.info('History %s %s/%s: no recent candles',name,a,b)
                        except Exception as exc:
                            logging.info('History %s %s/%s: %s',name,a,b,type(exc).__name__)
                        return History()
                    nob=[('Nobitex '+res,lambda res=res:self.nob_history(a,b,quote,res)) for res in ('15','60')]
                    wal=[('Wallex 60',lambda:self.wallex_history(a,b,quote))]
                    providers=wal+nob if quote and quote.source.startswith('Wallex') else nob+wal
                    for name,fn in providers:
                        h=await attempt(name,fn)
                        if h:return h
                    return History()
                resolutions=('15','60') if strict else ('D',) if interval in ('1D','1W') else ('15','D')
                for res in resolutions:
                    try:
                        h=await self.nob_history(a,b,quote,res)
                        if strict:h=recent_history(h)
                        if h:
                            if strict and quote and not quote.source.startswith('Nobitex'):return History()
                            # If price comes from an unrelated estimate, do not
                            # treat the exchange's extrema as its live range.
                            if quote and not quote.source.startswith('Nobitex') and h.period!='daily':
                                h=History(h.candles,h.interval,h.source,'separate market')
                            return h
                    except Exception:pass
                if strict:return History()
                if a in DAILY_CRYPTO_IRT:
                    return await self.iran_daily(a+'_IRR','IRT',D(10 if b=='IRR' else 1),quote)
                return History()
            if b!='USD': return History()
            cid=COINS[a][0]
            daily=interval in ('1D','1W')
            async def kraken(res):
                pair=('XBT' if a=='BTC' else a)+'USD';end=int(time.time())
                step=res*60;start=end-(60*86400 if res==1440 else 86400)
                data=await self.get(('ohlc-kraken',pair,res),'https://api.kraken.com/0/public/OHLC',{'pair':pair,'interval':res,'since':start},ttl=900 if res==1440 else 120)
                if data.get('error'):return History()
                series=next(v for k,v in data['result'].items() if k!='last')
                candles=candle_rows((row[0],row[1],row[2],row[3],row[4],row[6] if len(row)>6 else None) for row in series[:-1])
                candles=tuple(c for c in candles if start<=c.ts and c.ts+step<=end)
                if len(candles)<2 or end-candles[-1].ts>(5*86400 if res==1440 else 3600):return History()
                return History(candles[-60:] if res==1440 else candles[-96:],'1D' if res==1440 else '15m','Kraken','daily' if res==1440 else '24h' if candles[-1].ts-candles[0].ts>=22*3600 else 'available')
            if not daily:
                try:
                    h=await kraken(15)
                    if strict:h=recent_history(h)
                    if h:return h
                except Exception:pass
                try:
                    data=await self.get(('ohlc-cg',cid),'https://api.coingecko.com/api/v3/coins/'+cid+'/ohlc',{'vs_currency':'usd','days':1},ttl=300,headers=self.cgheaders())
                    candles=candle_rows((float(t)/1000,o,h,l,c) for t,o,h,l,c in data)
                    now=time.time();candles=tuple(c for c in candles if now-86400<=c.ts<=now)
                    if len(candles)>=2 and now-candles[-1].ts<=7200:
                        h=History(candles[-48:],'30m','CoinGecko','24h' if candles[-1].ts-candles[0].ts>=22*3600 else 'available')
                        return recent_history(h) if strict else h
                except Exception:pass
            if strict:return History()
            try:
                h=await kraken(1440)
                if h:return h
            except Exception:pass
            if a in DAILY_CRYPTO_USD:return await self.iran_daily(a+'_USD','USD',quote=quote)
            return History()

        except Exception:
            return History()


def fmt(x):
    x=D(x)
    if x==0: return '0'
    digits=2 if abs(x)>=1 else min(30,max(4,-x.adjusted()+3))
    return f'{x:,.{digits}f}'.rstrip('0').rstrip('.') if digits else f'{x:,}'


class PublicPriceText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[];self.skip=0
    def handle_starttag(self,tag,attrs):
        if tag in ('script','style','noscript'):self.skip+=1
    def handle_endtag(self,tag):
        if tag in ('script','style','noscript') and self.skip:self.skip-=1
    def handle_data(self,data):
        if not self.skip:self.parts.append(data)

def parse_alanchand_usd(html,now=None,*,code='USD'):
    """Parse only the labelled cash sell quote with its published Tehran date.
    Fail closed on a layout change, ambiguous rate, or stale response."""
    parser=PublicPriceText();parser.feed(html)
    s=norm(' '.join(parser.parts))
    s=s.replace('٬',',').replace('،',',')
    # Only use a sale heading or a matching conversion in toman.
    name={'USD':'دلار آمریکا','EUR':'یورو'}[code]
    heading=re.search(r'قیمت فروش '+name+r'(?:\s*اشتراک گذاری)?\s*(?:\(\s*تومان\s*\))?\s*[:：]?\s*([0-9][0-9,]*)',s)
    # The converter text is a second exact, labelled statement on this page.
    eq=re.search(r'\b1\s+'+name+r'\s+برابر\s+است\s+با\s+([0-9][0-9,]*)\s+تومان',s)
    if not heading and not eq:raise ValueError('Alanchand sell quote missing')
    def number(m):return positive(m.group(1).replace(',',''))
    rate=number(heading or eq)
    if eq and number(eq)!=rate:raise ValueError('Alanchand inconsistent sell quote')
    if not D(10000)<=rate<=D(10000000):raise ValueError('Alanchand unexpected toman price')
    month='فروردین اردیبهشت خرداد تیر مرداد شهریور مهر آبان آذر دی بهمن اسفند'.split()
    stamp=re.search(r'(?:آخرین\s+)?(?:به\s*روز\s*رسانی|بروز\s*رسانی)(?:\s+قیمت\s*ها)?\s*[:：]?\s*(?:ساعت\s+)?(\d{1,2}):(\d{2})(?::(\d{2}))?\s*(?:به\s+وقت\s+تهران\s*)?\(?\s*(?:شنبه|یکشنبه|دو\s*شنبه|سه\s*شنبه|چهار\s*شنبه|پنج\s*شنبه|جمعه)?\s*(\d{1,2})\s+('+'|'.join(month)+r')\s+(\d{4})',s)
    if not stamp:raise ValueError('Alanchand published timestamp missing')
    h,m,sec,day,mon,year=stamp.groups()
    dt=jdatetime.datetime(int(year),month.index(mon)+1,int(day),int(h),int(m),int(sec or 0)).togregorian().replace(tzinfo=ZoneInfo('Asia/Tehran'))
    ts=dt.timestamp();age=(time.time() if now is None else now)-ts
    if not -300<=age<=72*3600:raise ValueError('Alanchand quote outside valid time window')
    source='Alanchand / Tehran cash sell' if code=='USD' else 'Alanchand / EUR cash sell'
    if age>15*60 or 'بیش از 15 دقیقه' in s:source+=' (last recorded; not live)'
    return Quote(rate,source,ts,period='market session')

def fmt_amount(x):
    text=format(D(x),',f')
    return text.rstrip('0').rstrip('.') if '.' in text else text

def fmt_rate(x):
    x=D(x)
    if x==0:return '0'
    digits=min(30,max(2,8-1-abs(x).adjusted()))
    return f'{x:,.{digits}f}'.rstrip('0').rstrip('.')

def readable_unit_rate(a,b,q):
    if 0<q.rate<D('0.001') and a!=b:return b,a,D(1)/q.rate
    return a,b,q.rate

def conversion_basis(a,b,q):
    if {a,b}=={'USD','USDT'} and 'CoinGecko' in q.source:return 'GLOBAL USD / USDT'
    if 'estimate' in q.source.lower():return 'CROSS RATE (ESTIMATE)'
    if 'Alanchand' in q.source:return 'ALANCHAND / TEHRAN SELL'
    if 'Wallex' in q.source:return 'WALLEX / BACKUP MARKET'
    if 'Nobitex' in q.source:return 'NOBITEX / LOCAL MARKET'
    if 'TGJU' in q.source:return 'TGJU / FREE MARKET'
    if 'CoinGecko' in q.source:return 'COINGECKO / GLOBAL MARKET'
    return 'CONVERSION RATE'
