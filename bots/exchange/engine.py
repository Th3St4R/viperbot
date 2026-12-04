import asyncio, os, re, time, unicodedata
from dataclasses import dataclass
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
FIAT = set(list_currencies()) | {'IRT'}
ALIASES = {}
def norm(s):
    s=unicodedata.normalize('NFKC',s).lower().translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩يك','01234567890123456789یک'))
    s=s.replace('\u200c',' ').replace('٫','.').replace('٬',',')
    return ' '.join(s.split())
def alias(code, names):
    for n in names: ALIASES.setdefault(norm(n),code)
for code in FIAT:
    alias(code,[code,get_currency_name(code,locale='fa'),get_currency_name(code,locale='en')])
for code,(cid,names) in COINS.items():
    alias(code,[code,cid,*names.split('|')])
for code,names in {'IRT':'تومان|تومن|تومن ایران|toman','IRR':'ریال|ریال ایران','USD':'دلار|دلار آمریکا|دلار امریکا','EUR':'یورو','GBP':'پوند|پوند انگلیس','AED':'درهم|درهم امارات','SAR':'ریال عربستان|ریال سعودی','TRY':'لیر|لیر ترکیه','RUB':'روبل|روبل روسیه','CNY':'یوان|یوان چین','JPY':'ین|ین ژاپن','INR':'روپیه هند','AFN':'افغانی','CAD':'دلار کانادا','AUD':'دلار استرالیا','CHF':'فرانک سوئیس','KWD':'دینار کویت','IQD':'دینار عراق','QAR':'ریال قطر','OMR':'ریال عمان','BHD':'دینار بحرین'}.items():
    for n in names.split('|'): ALIASES[norm(n)]=code
@dataclass(frozen=True)
class Request:
    amount: Decimal
    base: str
    target: str|None=None

def parse(text):
    s=norm(text)
    if len(s)>160: return None
    s=re.sub(r'^(?:/price(?:@\w+)?|قیمت|نرخ)\s+','',s)
    s=re.sub(r'\s+(?:چنده|چقدر(?: است)?|چند است|چند میشه|؟|\?)$','',s).strip('؟? ')
    s=re.sub(r'\b(?:to|به|معادل)\b',' ',s).replace('/',' ')
    s=' '.join(s.split())
    amount=D(1)
    m=re.match(r'^(\d[\d,]*(?:\.\d+)?|\.\d+|یک|دو|سه|چهار|پنج|ده|صد)(?:\s+|(?=[a-z\u0600-\u06ff]))',s)
    if m:
        v=m[1]; words={'یک':1,'دو':2,'سه':3,'چهار':4,'پنج':5,'ده':10,'صد':100}
        try: amount=D(words[v] if v in words else v.replace(',',''))
        except InvalidOperation: return None
        s=s[m.end():].strip()
        for word,mult in [('هزار',1000),('میلیون',1000000),('میلیارد',1000000000)]:
            if s.startswith(word+' '):
                amount*=mult; s=s[len(word):].strip(); break
    if not 0<amount<=D('1e18'): return None
    if s in ALIASES: return Request(amount,ALIASES[s])
    for name in sorted(ALIASES,key=len,reverse=True):
        if s.startswith(name+' ') and s[len(name)+1:] in ALIASES:
            return Request(amount,ALIASES[name],ALIASES[s[len(name)+1:]])
    return None

@dataclass
class Quote:
    rate: Decimal
    source: str
    ts: float
    change: float|None=None

def positive(v):
    x=D(str(v))
    if not x.is_finite() or x<=0: raise ValueError('invalid rate')
    return x

class Market:
    def __init__(self):
        self.http=httpx.AsyncClient(timeout=10,limits=httpx.Limits(max_connections=15),headers={'User-Agent':'ViperExchange/1.0'})
        self.cache={}; self.locks={}; self.sem=asyncio.Semaphore(8)
    async def close(self): await self.http.aclose()
    async def get(self,key,url,params=None,ttl=30,headers=None):
        now=time.monotonic()
        if key in self.cache and now-self.cache[key][0]<ttl: return self.cache[key][1]
        lock=self.locks.setdefault(key,asyncio.Lock())
        async with lock:
            if key in self.cache and time.monotonic()-self.cache[key][0]<ttl: return self.cache[key][1]
            async with self.sem:
                res=await self.http.get(url,params=params,headers=headers)
                res.raise_for_status(); data=res.json()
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
            if len(items)!=1 or symbol in FIAT or symbol in COINS: continue
            c=items[0]; COINS[symbol]=(c['id'],''); alias(symbol,[symbol,c['id'],c['name']])
    async def fx(self):
        key=os.getenv('FX_KEY')
        url=f'https://v6.exchangerate-api.com/v6/{key}/latest/USD' if key else 'https://open.er-api.com/v6/latest/USD'
        data=await self.get('fx',url,ttl=900)
        if data.get('result')!='success': raise ValueError('FX unavailable')
        ts=float(data['time_last_update_unix'])
        if time.time()-ts>3*86400: raise ValueError('FX stale')
        return data.get('conversion_rates',data.get('rates')),ts
    async def nob(self,code):
        if code not in COINS: raise ValueError('not crypto')
        sym=code.lower()
        data=await self.get(('nob',sym),'https://apiv2.nobitex.ir/market/stats',{'srcCurrency':sym,'dstCurrency':'rls'},ttl=15)
        row=data['stats'][sym+'-rls']
        # Nobitex market stats rls is IRR, not toman.
        return Quote(positive(row['latest'])/10,'Nobitex (last trade; fetched)',time.time(),float(row['dayChange']) if row.get('dayChange') is not None else None)
    async def usd(self,code):
        if code=='USD': return Quote(D(1),'USD',time.time())
        if code in ('IRR','IRT'):
            n,u=await asyncio.gather(self.nob('USDT'),self.usd('USDT'))
            return Quote(u.rate/n.rate/(10 if code=='IRR' else 1),'Nobitex USDT cross (estimate) + '+u.source,min(n.ts,u.ts))
        if code in FIAT:
            rates,ts=await self.fx()
            return Quote(1/positive(rates[code]),'ExchangeRate-API (reference)',ts)
        cid=COINS[code][0]
        try:
            row=(await self.get(('cg',cid),'https://api.coingecko.com/api/v3/simple/price',{'ids':cid,'vs_currencies':'usd','include_24hr_change':'true','include_last_updated_at':'true'},ttl=40,headers=self.cgheaders()))[cid]
            ts=float(row['last_updated_at'])
            if time.time()-ts>900: raise ValueError('stale crypto')
            return Quote(positive(row['usd']),'CoinGecko',ts,row.get('usd_24h_change'))
        except (httpx.HTTPError,KeyError,ValueError,InvalidOperation):
            # Kraken USD markets only; no USDT=USD assumption.
            pair=('XBT' if code=='BTC' else code)+'USD'
            data=await self.get(('kraken',pair),'https://api.kraken.com/0/public/Ticker',{'pair':pair},ttl=15)
            if data.get('error'): raise ValueError('Kraken unavailable')
            row=next(iter(data['result'].values()))
            return Quote(positive(row['c'][0]),'Kraken (last trade; fetched)',time.time())
    async def rate(self,a,b):
        if a==b: return Quote(D(1),'identity',time.time())
        if {a,b}=={'IRT','IRR'}: return Quote(D(10 if a=='IRT' else '0.1'),'unit conversion',time.time())
        if a in COINS and b in ('IRT','IRR'):
            try:
                q=await self.nob(a)
                return Quote(q.rate*(10 if b=='IRR' else 1),q.source,q.ts,q.change)
            except Exception: pass
        if b in COINS and a in ('IRT','IRR'):
            q=await self.rate(b,a)
            return Quote(1/q.rate,q.source,q.ts)
        x,y=await asyncio.gather(self.usd(a),self.usd(b))
        return Quote(x.rate/y.rate,x.source+' / '+y.source,min(x.ts,y.ts),x.change if b=='USD' else None)
    async def chart(self,a,b):
        if a not in COINS: return []
        try:
            if b in ('IRT','IRR'):
                end=int(time.time())
                data=await self.get(('chart-nob',a),'https://apiv2.nobitex.ir/market/udf/history',{'symbol':a+'IRT','resolution':'15','from':end-86400,'to':end},ttl=180)
                if data.get('s')!='ok': return []
                return [float(positive(x))*(10 if b=='IRR' else 1) for x in data['c']]
            if b!='USD': return []
            cid=COINS[a][0]
            data=await self.get(('chart-cg',cid),'https://api.coingecko.com/api/v3/coins/'+cid+'/market_chart',{'vs_currency':'usd','days':1},ttl=300,headers=self.cgheaders())
            return [float(positive(p[1])) for p in data['prices']]
        except Exception: return []

def fmt(x):
    x=D(x)
    if x==0: return '0'
    digits=2 if abs(x)>=1 else min(30,max(4,-x.adjusted()+3))
    return f'{x:,.{digits}f}'.rstrip('0').rstrip('.') if digits else f'{x:,}'
