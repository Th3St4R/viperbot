"""Deterministic, high-resolution asset-themed market cards. All candles come from OHLC."""
import colorsys, hashlib
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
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
def render(base,target,quote,points,brand='Viper Exchange'):
    w,h=1800,1012
    accent,pale,symbol=theme(base); dark,light=rgb(accent),rgb(pale)
    im=Image.new('RGB',(w,h)); d=ImageDraw.Draw(im)
    for y in range(h):
        d.line((0,y,w,y),fill=blend(dark,light,y/h*.86),width=1)
    # Motifs: large asset medallions and a restrained engraved pattern, not extra fake market bars.
    motif=blend(dark,light,.36)
    for x,y,r in ((85,85,155),(1690,128,240),(1660,850,225),(65,895,180)):
        d.ellipse((x-r,y-r,x+r,y+r),outline=motif,width=10)
        d.ellipse((x-r+15,y-r+15,x+r-15,y+r-15),outline=motif,width=3)
        d.text((x,y),symbol,font=fit(d,symbol,int(r*1.6),int(r*1.18)),anchor='mm',fill=motif)
    for j in range(8):
        d.arc((1110-j*27,-390+j*35,2140+j*60,640+j*36),25,185,fill=blend(dark,light,.57),width=3)
    shadow=Image.new('RGBA',(w,h)); sd=ImageDraw.Draw(shadow)
    sd.rounded_rectangle((74,69,1734,950),radius=64,fill=(10,15,23,105))
    im=Image.alpha_composite(im.convert('RGBA'),shadow.filter(ImageFilter.GaussianBlur(24))).convert('RGB'); d=ImageDraw.Draw(im)
    d.rounded_rectangle((68,53,1732,923),radius=62,fill='#FAF9F5',outline='#FFFFFF',width=4)
    d.rounded_rectangle((85,70,1715,907),radius=49,outline='#E5E3DE',width=2)
    ink='#151B25'; muted='#68717D'; green='#099963'; red='#D83E4C'
    d.ellipse((125,108,231,214),fill=accent)
    d.ellipse((132,115,224,207),outline=blend(dark,(255,255,255),.56),width=2)
    d.text((178,161),symbol,font=fit(d,symbol,82,52),anchor='mm',fill='white')
    name=ASSETS[base][1] if base in ASSETS else 'Telegram Stars' if base=='XTR' else COINS.get(base,(base,''))[0].replace('-',' ').title()
    d.text((253,113),name.upper(),font=fit(d,name.upper(),950,40),fill=ink)
    d.text((254,166),'UNIT PRICE  •  '+base,font=font(23),fill=muted)
    pair=f'{base} / {target}'
    d.rounded_rectangle((1310,112,1666,177),radius=32,fill='#EAEAE7')
    d.text((1488,144),pair,font=fit(d,pair,320,28),anchor='mm',fill='#47515D')
    price=('$' if target=='USD' else '')+fmt(quote.rate)
    d.text((124,224),price,font=fit(d,price,1470,110),fill=ink)
    d.text((130,352),target,font=font(25,True),fill=muted)
    if quote.change is not None:
        color=green if quote.change>=0 else red
        label=f'{quote.change:+.2f}%'
        d.rounded_rectangle((300,342,520,397),radius=24,fill='#E3F3EB' if quote.change>=0 else '#FCE4E4')
        d.text((410,369),label,font=font(30,True),anchor='mm',fill=color)
        d.text((540,369),'MARKET SESSION' if quote.period=='market session' else '24H CHANGE',font=font(21),anchor='lm',fill=muted)
    else:
        d.text((300,369),'CHANGE UNAVAILABLE',font=font(21),anchor='lm',fill=muted)
    history=points if isinstance(points,History) else History()
    d.line((125,425,1670,425),fill='#E0E2E2',width=2)
    d.text((128,451),'PRICE HISTORY',font=font(26,True),fill=ink)
    if history:
        bars=history.candles
        tag=history.interval+' OHLC  •  '+history.source
        d.text((1662,466),tag,font=fit(d,tag,900,23,False),anchor='ra',fill=muted)
        x0,y0,x1,y1=335,530,1645,790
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
        d.rounded_rectangle((126,510,1668,843),radius=28,fill='#F0F1EF',outline='#E0E2E2',width=2)
        d.text((897,655),'OHLC HISTORY UNAVAILABLE',font=font(35,True),anchor='mm',fill=muted)
        d.text((897,710),'No simulated candles  •  Price from the stated provider',font=font(22),anchor='mm',fill=muted)
    footer=brand.upper()+'  •  POWERED BY VIPER PING'
    d.text((900,969),footer,font=fit(d,footer,1500,28),anchor='mm',fill='#FFFFFF')
    out=BytesIO(); im.save(out,format='PNG',optimize=True); return out.getvalue()
