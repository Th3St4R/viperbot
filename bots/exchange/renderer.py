"""Deterministic, high-resolution asset-themed market cards. All candles come from OHLC."""
import colorsys, hashlib
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from engine import fmt, COINS, ASSETS, History

THEMES={
    'BTC':('#F7931A','#FFD46D','₿'),
    'ETH':('#6576C9','#C8D2FF','Ξ'),
    'USDT':('#16896F','#94E4CD','₮'),
    'USDC':('#2468D5','#A7D3FF','USDC'),
    'TON':('#007DC6','#8FE1FF','TON'),
    'SOL':('#5144A7','#85F3D0','SOL'),
    'BNB':('#B58B12','#F9DD65','BNB'),
    'XRP':('#202C40','#9DAEC5','XRP'),
    'DOGE':('#AC8C3D','#EAD8A1','Ð'),
    'TRX':('#C83A42','#FFACAE','TRX'),
    'ADA':('#235CB5','#A8C6FF','ADA'),
    'XTR':('#D49B11','#FFE6A0','★'),
    'USD':('#287553','#B9DFB8','$'),
    'USD_FREE':('#287553','#B9DFB8','$'),
    'EUR':('#1646A1','#A8C9FD','€'),
    'EUR_FREE':('#1646A1','#A8C9FD','€'),
    'GBP':('#843D75','#F0C0D9','£'),
    'GBP_FREE':('#843D75','#F0C0D9','£'),
    'JPY':('#B62F4C','#FBD0D6','¥'),
    'CNY':('#A93632','#FFD382','¥'),
    'TRY':('#B8323F','#FFD2CB','₺'),
    'AED':('#237658','#BAE6CC','AED'),
    'SAR':('#17674C','#ABDCBE','SAR'),
    'IRT':('#2C7B75','#B7E7DF','IRT'),
    'IRR':('#2C7B75','#B7E7DF','IRR'),
    'BRENT':('#383F52','#B1B8C6','OIL'),
}
GOLD={'GOLD18','GOLD24','GOLDUSED','MESGHAL','EMAMI','BAHAR','HALF','QUARTER','GERAMI','XAU'}
SILVER={'SILVER999','SILVER925','XAG','XPT','XPD'}
def rgb(v): return tuple(int(v[i:i+2],16) for i in (1,3,5))
def blend(a,b,t): return tuple(round(x+(y-x)*t) for x,y in zip(a,b))
def theme(base):
    if base in THEMES: return THEMES[base]
    if base in GOLD: return '#A87313','#FFE4A0','Au'
    if base in SILVER: return '#63778E','#E6EDF5','Ag' if base in ('SILVER999','SILVER925','XAG') else base[-2:]
    hue=int(hashlib.sha256(base.encode()).hexdigest()[:8],16)/0xffffffff
    def hx(s,v): return '#'+''.join(f'{round(x*255):02x}' for x in colorsys.hsv_to_rgb(hue,s,v))
    return hx(.67,.69),hx(.24,.98),base[:5]
@lru_cache(maxsize=64)
def font(size,bold=False):
    return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans'+('-Bold' if bold else '')+'.ttf',size)
def fit(draw,text,max_width,size,bold=True):
    while size>14 and draw.textlength(text,font=font(size,bold))>max_width: size-=2
    return font(size,bold)
def short_number(x):
    return fmt(x)
# Source artwork is a fixed 3 x 3 atlas of blank themed backgrounds.
ASSET_DIR=Path(__file__).resolve().parent/'assets'
ATLAS=ASSET_DIR/'market-atlas.jpg'
TILES={'BTC':0,'ETH':1,'USDT':2,'TON':3,'SOL':4,'USD':5,'USD_FREE':5,'XTR':8}
def artwork_index(base):
    if base in GOLD: return 6
    if base in SILVER: return 7
    return TILES.get(base)

@lru_cache(maxsize=32)
def blank_card(base):
    w,h=1800,1012
    accent,pale,symbol=theme(base); dark,light=rgb(accent),rgb(pale)
    index=artwork_index(base)
    if index is not None and ATLAS.is_file():
        with Image.open(ATLAS) as source:
            sw,sh=source.size
            col,row=index%3,index//3
            # Trim the atlas seams; preserve each original tile's aspect.
            crop=source.crop((round(col*sw/3)+2,round(row*sh/3)+2,round((col+1)*sw/3)-2,round((row+1)*sh/3)-2))
            im=crop.convert('RGB').resize((w,h),Image.Resampling.LANCZOS)
    else:
        # Never use the artwork/logo of an unrelated asset.
        im=Image.new('RGB',(w,h)); d=ImageDraw.Draw(im)
        for y in range(h):
            d.line((0,y,w,y),fill=blend(dark,light,y/h*.65),width=1)
        for r in (220,196,180):
            d.ellipse((1540-r,350-r,1540+r,350+r),outline=blend(dark,light,.65),width=6)
        d.text((1540,350),symbol,font=fit(d,symbol,310,170),anchor='mm',fill=pale)
    shadow=Image.new('RGBA',(w,h)); sd=ImageDraw.Draw(shadow)
    sd.rounded_rectangle((62,64,1265,950),radius=60,fill=(4,9,15,145))
    im=Image.alpha_composite(im.convert('RGBA'),shadow.filter(ImageFilter.GaussianBlur(24))).convert('RGB')
    d=ImageDraw.Draw(im)
    d.rounded_rectangle((50,48,1252,925),radius=54,fill='#FAF9F6',outline='#FFFFFF',width=3)
    d.rounded_rectangle((64,62,1238,911),radius=43,outline='#E5E3DE',width=2)
    return im

def render(base,target,quote,points,brand='Viper Exchange'):
    # Clone the cached, fixed artwork before adding changing text and OHLC.
    w,h=1800,1012
    accent,pale,symbol=theme(base); dark,light=rgb(accent),rgb(pale)
    im=blank_card(base).copy(); d=ImageDraw.Draw(im)
    ink='#151B25'; muted='#68717D'; green='#099963'; red='#D83E4C'
    d.ellipse((103,102,197,196),fill=accent)
    d.ellipse((109,108,191,190),outline=blend(dark,(255,255,255),.56),width=2)
    d.text((150,149),symbol,font=fit(d,symbol,75,47),anchor='mm',fill='white')
    name=ASSETS[base][1] if base in ASSETS else 'Telegram Stars' if base=='XTR' else COINS.get(base,(base,''))[0].replace('-',' ').title()
    d.text((220,108),name.upper(),font=fit(d,name.upper(),665,36),fill=ink)
    d.text((221,155),'UNIT PRICE  •  '+base,font=font(21),fill=muted)
    pair=f'{base} / {target}'
    d.rounded_rectangle((914,105,1198,164),radius=27,fill='#EAEAE7')
    d.text((1056,134),pair,font=fit(d,pair,260,25),anchor='mm',fill='#47515D')
    price=('$' if target=='USD' else '')+fmt(quote.rate)
    d.text((103,216),price,font=fit(d,price,1090,104),fill=ink)
    d.text((108,340),target,font=font(25,True),fill=muted)
    if quote.change is not None:
        color=green if quote.change>=0 else red
        label=f'{quote.change:+.2f}%'
        d.rounded_rectangle((300,342,520,397),radius=24,fill='#E3F3EB' if quote.change>=0 else '#FCE4E4')
        d.text((410,369),label,font=font(30,True),anchor='mm',fill=color)
        d.text((540,369),'MARKET SESSION' if quote.period=='market session' else '24H CHANGE',font=font(21),anchor='lm',fill=muted)
    else:
        d.text((300,369),'CHANGE UNAVAILABLE',font=font(21),anchor='lm',fill=muted)
    history=points if isinstance(points,History) else History()
    d.line((103,420,1198,420),fill='#E0E2E2',width=2)
    d.text((106,448),'PRICE HISTORY',font=font(24,True),fill=ink)
    if history:
        bars=history.candles
        tag=history.interval+' OHLC  •  '+history.source
        d.text((1193,460),tag,font=fit(d,tag,730,22,False),anchor='ra',fill=muted)
        x0,y0,x1,y1=295,515,1188,802
        lo=min(c.low for c in bars); hi=max(c.high for c in bars)
        span=hi-lo
        pad=span*type(span)('0.06') if span else max(abs(hi)*type(span)('0.002'),type(span)('0.000000000001'))
        lo-=pad; hi+=pad; span=hi-lo
        def yy(value): return y1-float((value-lo)/span)*(y1-y0)
        for i in range(5):
            value=hi-span*i/4; y=yy(value)
            d.line((x0,y,x1,y),fill='#DFE2E4',width=2)
            label=short_number(value)
            d.text((x0-20,y),label,font=fit(d,label,190,20,False),anchor='rm',fill=muted)
        step=(x1-x0)/len(bars); half=max(2,min(11,step*.32))
        for i,c in enumerate(bars):
            x=x0+(i+.5)*step; color=green if c.close>=c.open else red
            d.line((x,yy(c.high),x,yy(c.low)),fill=color,width=3)
            top,bot=sorted((yy(c.open),yy(c.close)))
            d.rounded_rectangle((x-half,top,x+half,max(top+3,bot)),radius=2,fill=color)
        def stamp(t):
            dt=datetime.fromtimestamp(t,timezone.utc)
            return dt.strftime('%d %b' if history.interval=='1D' else '%d %b %H:%M')
        d.text((x0,824),stamp(bars[0].ts)+' UTC',font=font(19),fill=muted)
        d.text((x1,824),stamp(bars[-1].ts)+' UTC',font=font(19),anchor='ra',fill=muted)
    else:
        d.rounded_rectangle((104,510,1198,843),radius=28,fill='#F0F1EF',outline='#E0E2E2',width=2)
        d.text((650,655),'OHLC HISTORY UNAVAILABLE',font=font(32,True),anchor='mm',fill=muted)
        d.text((650,710),'No simulated candles  •  Price from the stated provider',font=font(20),anchor='mm',fill=muted)
    footer=brand.upper()+'  •  POWERED BY VIPER PING'
    d.text((650,970),footer,font=fit(d,footer,1150,26),anchor='mm',fill='#FFFFFF',stroke_width=1,stroke_fill='#17202B')
    out=BytesIO(); im.save(out,format='PNG',optimize=True); return out.getvalue()
