"""Deterministic, high-resolution asset-themed market cards. All candles come from OHLC."""
import colorsys, hashlib, tarfile
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageFilter
from engine import fmt, fmt_amount, fmt_rate, readable_unit_rate, conversion_basis, COINS, ASSETS, History
from decimal import Decimal as D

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
GOLD={'GOLD18','GOLD24','GOLDUSED','MESGHAL','MELTED','EMAMI','BAHAR','HALF','QUARTER','GERAMI','XAU'}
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
# Semantic financial colours remain consistent across all asset artwork.
HIGH_STYLE=('#087D55','#E0F5EA','#A4DCC3')
LOW_STYLE=('#C52F40','#FDE7E9','#EFB3BA')
NEUTRAL_STYLE=('#151B25','#EDF1F2','#DCE3E5')

def stat_tile(draw,box,label,value,style):
    color,bg,border=style
    x0,y0,x1,y1=box
    draw.rounded_rectangle(box,radius=15,fill=bg,outline=border,width=2)
    draw.text(((x0+x1)/2,y0+19),label,font=font(17,True),fill=color,anchor='mm')
    draw.text(((x0+x1)/2,y1-22),value,font=fit(draw,value,x1-x0-16,30),fill=color,anchor='mm')

def short_number(x):
    return fmt(x)
# Fixed, generated artwork. Load the named image only; never extract or run
# anything from the archive. Files are immutable and shipped with the source.
ASSET_DIR=Path(__file__).resolve().parent/'assets'
CARD_ARCHIVE=ASSET_DIR/'market-cards.tar.gz'
CARD_KEYS=frozenset(('BTC','ETH','USDT','TON','SOL','USD','TRX','COIN','BRENT',
                     'EUR','GBP','AED','IRT','DOGE','GOLD','SILVER','XTR','OTHER'))
COIN={'EMAMI','BAHAR','HALF','QUARTER','GERAMI'}
def card_key(base):
    if base in COIN: return 'COIN'
    if base in GOLD: return 'GOLD'
    if base in SILVER: return 'SILVER'
    base={'USD_FREE':'USD','EUR_FREE':'EUR','GBP_FREE':'GBP','IRR':'IRT'}.get(base,base)
    return base if base in CARD_KEYS else 'OTHER'

@lru_cache(maxsize=18)
def blank_card(key):
    if key not in CARD_KEYS: raise ValueError('unknown card')
    # The bundle includes original packaging files, but only the whitelisted
    # JPEG member is read. No archive member is written to the filesystem.
    with tarfile.open(CARD_ARCHIVE,'r:gz') as archive:
        member=archive.getmember('assets/cards/'+key+'.jpg')
        if not member.isfile() or not 0<member.size<=2_000_000:
            raise ValueError('invalid card image')
        with archive.extractfile(member) as f:
            with Image.open(f) as im:
                if im.size!=(1800,1012): raise ValueError('invalid card dimensions')
                return im.convert('RGB')

def render_conversion(base,target,quote,amount=D(1),brand='Viper Exchange',extra=()):
    im=blank_card(card_key(base)).copy();d=ImageDraw.Draw(im)
    ink='#151B25';muted='#68717D'
    d.rounded_rectangle((94,96,1200,900),radius=26,fill='#F8FAF9')
    def put(x,y,text,width,size,bold=True,fill=ink,anchor=None):
        d.text((x,y),text,font=fit(d,text,width,size,bold),fill=fill,anchor=anchor)
    def code(c):return 'TOMAN' if c=='IRT' else c
    def money(v,c,unit=False):return ('$' if c=='USD' else '')+(fmt_rate(v) if unit else fmt(v))
    approx='≈ ' if any(s in quote.source.lower() for s in ('estimate','reference')) else ''
    d.rounded_rectangle((120,118,1170,182),radius=18,fill='#E8EDEC')
    put(145,151,'VIPER EXCHANGE  /  '+base+' → '+target,995,27,True,ink,'lm')
    put(132,219,'YOU CONVERT',1020,23,True,muted)
    put(132,260,fmt_amount(amount)+' '+code(base),1020,65)
    d.line((132,352,1155,352),fill='#DDE4E1',width=2)
    put(132,377,'CONVERSION RESULT',1020,24,True,muted)
    put(132,422,approx+money(amount*quote.rate,target,amount==1),1020,100)
    put(138,548,code(target),1020,29,True,muted)
    a,c,v=readable_unit_rate(base,target,quote)
    # The quote may have a verified range even when history is unavailable.
    # Display only native unit extrema; never invent missing statistics.
    has_range=amount==1 and quote.high is not None and quote.low is not None and quote.high>=quote.low>0
    right=650 if has_range else 1162
    d.rounded_rectangle((130,606,right,727),radius=20,fill='#E9EFED')
    put(156,631,'RATE PER UNIT',right-180,21,True,muted)
    put(156,671,'1 '+code(a)+' = '+money(v,c,True)+' '+code(c),right-180,35)
    if has_range:
        stat_tile(d,(662,606,906,727),('24H HIGH' if quote.period=='24h' else 'HIGH')+' / '+target,fmt_rate(quote.high),HIGH_STYLE)
        stat_tile(d,(918,606,1162,727),('24H LOW' if quote.period=='24h' else 'LOW')+' / '+target,fmt_rate(quote.low),LOW_STYLE)
    if extra:put(132,751,'  •  '.join(money(amount*q.rate,c,amount==1)+' '+code(c) for c,q in extra),1025,27,True)
    # Keep provider names out of public artwork. Preserve material rate qualifications.
    if 'estimate' in quote.source.lower():put(132,806,'CROSS RATE (ESTIMATE)',1025,22,True,muted)
    elif 'reference' in quote.source.lower() or 'dated purchase' in quote.source.lower():put(132,806,'REFERENCE RATE',1025,22,True,muted)
    if amount==1:put(1160,806,'24H CHART UNAVAILABLE',410,18,False,muted,'ra')
    stamp=datetime.fromtimestamp(quote.ts,timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    if 'last recorded; not live' in quote.source:stamp='LAST RECORDED · '+stamp
    put(132,854,stamp,720,19,False,muted)
    put(1170,854,brand.upper(),350,20,True,ink,'ra')
    d.rounded_rectangle((105,910,610,986),radius=18,fill='#111827')
    d.text((357,948),'@viperping',font=font(43,True),fill='#FFFFFF',anchor='mm')
    out=BytesIO();im.save(out,format='JPEG',quality=96,subsampling=0);return out.getvalue()

def render(base,target,quote,points,brand='Viper Exchange',extra=()):
    if not isinstance(points,History) or not points:
        return render_conversion(base,target,quote,D(1),brand,extra)
    # Clone the cached, fixed artwork before adding changing text and OHLC.
    w,h=1800,1012
    accent,pale,symbol=theme(base); dark,light=rgb(accent),rgb(pale)
    im=blank_card(card_key(base)).copy(); d=ImageDraw.Draw(im)
    ink='#151B25'; muted='#68717D'; green=HIGH_STYLE[0]; red=LOW_STYLE[0]
    name=ASSETS[base][1] if base in ASSETS else 'Telegram Stars' if base=='XTR' else COINS.get(base,(base,''))[0].replace('-',' ').title()
    d.text((105,108),name.upper(),font=fit(d,name.upper(),1090,36),fill=ink)
    pair=f'{base} / {target}'
    d.text((105,166),pair,font=fit(d,pair,520,27,False),fill=muted)
    if 'estimate' in quote.source.lower():
        d.text((1190,180),'ESTIMATED RATE',font=font(18,True),fill=muted,anchor='ra')
    elif 'reference' in quote.source.lower() or 'dated purchase' in quote.source.lower():
        d.text((1190,180),'REFERENCE RATE',font=font(18,True),fill=muted,anchor='ra')
    price=('$' if target=='USD' else '')+fmt_rate(quote.rate)
    d.text((102,220),price,font=fit(d,price,1080,100),fill=ink)
    unit='UNIT PRICE  ·  '+target
    if extra:
        unit+='  |  '+'  •  '.join(('≈ ' if 'estimate' in q.source.lower() or 'reference' in q.source.lower() else '')+fmt(q.rate)+' '+code for code,q in extra)
    d.text((109,342),unit,font=fit(d,unit,625 if quote.change is not None else 730,23,False),fill=muted)
    if quote.change is not None:
        change=f'{quote.change:+.2f}%'
        reference=' vs daily close' if quote.change_period=='prior daily close' else ' session' if quote.period=='market session' else ' 24h'
        color=green if quote.change>0 else red if quote.change<0 else muted
        style=HIGH_STYLE if quote.change>0 else LOW_STYLE if quote.change<0 else NEUTRAL_STYLE
        label=('▲ ' if quote.change>0 else '▼ ' if quote.change<0 else '')+change+reference
        f=fit(d,label,408,26)
        width=d.textlength(label,font=f)+32
        d.rounded_rectangle((1190-width,315,1190,367),radius=15,fill=style[1],outline=style[2],width=2)
        d.text((1174,341),label,font=f,fill=color,anchor='rm')
    else:d.text((1190,354),'CHANGE —',font=font(22),fill=muted,anchor='ra')
    history=points if isinstance(points,History) else History()
    if history:
        bars=history.candles
        hi=max(c.high for c in bars);lo=min(c.low for c in bars)
        opening=bars[0].open;last=bars[-1].close
        delta=last-opening
        volume=sum((c.volume for c in bars),D(0)) if all(c.volume is not None for c in bars) else None
        # The provider's rolling 24h extrema and the visible completed
        # candles may differ, especially near the current incomplete candle.
        intraday=history.period in ('24h','available','separate market') and history.interval not in ('1D','1W')
        verified=intraday and quote.period=='24h' and quote.high is not None and quote.low is not None and quote.high>=quote.low>0
        high_label='24H HIGH' if verified else 'CHART HIGH'
        low_label='24H LOW' if verified else 'CHART LOW'
        if verified and history.source.lower() not in quote.source.lower():
            high_label='QUOTE 24H HIGH';low_label='QUOTE 24H LOW'
        values=[(high_label,fmt(quote.high if verified else hi),HIGH_STYLE),(low_label,fmt(quote.low if verified else lo),LOW_STYLE),('CHART OPEN',fmt(opening),NEUTRAL_STYLE),('CHART VOL' if volume is not None else 'CHART MOVE',fmt(volume) if volume is not None else ('+' if delta>0 else '')+fmt(delta),NEUTRAL_STYLE if volume is not None or not delta else HIGH_STYLE if delta>0 else LOW_STYLE)]
        for i,(label,val,style) in enumerate(values):
            x=105+i*273
            stat_tile(d,(x,389,x+261,465),label,val,style)
        title='LAST 24H' if intraday else 'PRICE HISTORY'
        if intraday and history.period!='24h':title+=' (PARTIAL)'
        d.text((109,487),title,font=fit(d,title,390,22),fill=ink)
        tag=history.interval+' OHLC'
        if history.source.lower() not in quote.source.lower():tag+='  •  SEPARATE MARKET'
        d.text((1190,498),tag,font=fit(d,tag,730,19,False),anchor='ra',fill=muted)
        x0,y0,x1,y1=290,540,1190,735 if volume is not None else 770
        span=hi-lo;pad=span*D('.10') if span else max(abs(hi)*D('.002'),D('.000000000001'))
        lower=lo-pad;upper=hi+pad;span=upper-lower
        def yy(value):return y1-float((value-lower)/span)*(y1-y0)
        for i in range(4):
            value=upper-span*i/3;y=yy(value)
            d.line((x0,y,x1,y),fill='#DFE2E4',width=1)
            label=fmt(value)
            d.text((x0-20,y),label,font=fit(d,label,174,18,False),anchor='rm',fill=muted)
        step=(x1-x0)/len(bars);half=max(2,min(11,step*.31))
        def xx(i):return x0+(i+.5)*step
        for i,c in enumerate(bars):
            x=xx(i);color=green if c.close>=c.open else red
            d.line((x,yy(c.high),x,yy(c.low)),fill=color,width=2)
            top,bot=sorted((yy(c.open),yy(c.close)))
            d.rounded_rectangle((x-half,top,x+half,max(top+3,bot)),radius=2,fill=color)
        if len(bars)>=20:
            points=[(xx(i),yy(sum((c.close for c in bars[i-19:i+1]),D(0))/20)) for i in range(19,len(bars))]
            if len(points)>1:d.line(points,fill='#9B7D38',width=2)
            d.text((x0,519),'MA20',font=font(15,True),fill='#9B7D38')
        for val,idx,col,above in [(hi,max(range(len(bars)),key=lambda i:bars[i].high),green,True),(lo,min(range(len(bars)),key=lambda i:bars[i].low),red,False)]:
            label=fmt(val);f=fit(d,label,170,16);w=d.textlength(label,font=f)+12
            x=max(x0+w/2,min(x1-w/2,xx(idx)));y=max(y0+9,min(y1-9,yy(val)+(-13 if above else 13)))
            marker_style=HIGH_STYLE if above else LOW_STYLE
            d.rounded_rectangle((x-w/2,y-9,x+w/2,y+9),radius=4,fill=marker_style[1],outline=col,width=2)
            d.text((x,y),label,font=f,fill=col,anchor='mm')
        # Last completed close belongs to this exact series; quote may be newer.
        y=yy(last)
        for x in range(x0,x1,12):d.line((x,y,min(x+6,x1),y),fill='#68717D',width=1)
        label=fmt(last);f=fit(d,label,170,17);w=d.textlength(label,font=f)+14
        d.rounded_rectangle((x1-w,y-12,x1,y+12),radius=5,fill=ink)
        d.text((x1-7,y),label,font=f,fill='white',anchor='rm')
        if volume is not None:
            peak=max(c.volume for c in bars)
            if peak:
                for i,c in enumerate(bars):
                    x=xx(i);height=float(c.volume/peak)*30
                    d.rectangle((x-half,780-height,x+half,780),fill='#B9DCD0' if c.close>=c.open else '#E9BFC3')
            d.text((x0-20,763),'VOL '+base,font=fit(d,'VOL '+base,170,15,False),fill=muted,anchor='rm')
        def stamp(t):
            dt=datetime.fromtimestamp(t,timezone.utc)
            return dt.strftime('%d %b' if history.interval in ('1D','1W') else '%d %b %H:%M')
        for i in sorted({0,len(bars)//3,2*len(bars)//3,len(bars)-1}):
            x=xx(i);d.text((x,805),stamp(bars[i].ts),font=font(16),fill=muted,anchor='mm')
        d.text((109,826),'Chart move: '+('+' if delta>0 else '')+fmt(delta)+'  |  '+f'{(last/opening-1)*100:+.2f}%  •  LAST CLOSE',font=fit(d,'Chart move: '+fmt(delta)+'  |  '+f'{(last/opening-1)*100:+.2f}%  •  LAST CLOSE',1080,18,False),fill=muted)
    else:
        d.text((109,430),'PRICE HISTORY',font=font(24,True),fill=ink)
        d.text((650,635),'HISTORY UNAVAILABLE',font=font(29,True),fill=muted,anchor='mm')
    stamp=datetime.fromtimestamp(quote.ts,timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    if 'last recorded; not live' in quote.source:stamp='LAST RECORDED (NOT LIVE)  ·  '+stamp
    d.text((105,868),stamp,font=fit(d,stamp,620,19,False),fill=muted)
    d.text((1190,868),brand.upper(),font=fit(d,brand.upper(),600,23),fill=ink,anchor='ra')
    # Prominent channel watermark in the left footer, away from the asset art.
    d.rounded_rectangle((105,910,610,986),radius=18,fill='#111827')
    d.text((357,948),'@viperping',font=font(43,True),fill='#FFFFFF',anchor='mm')
    # Telegram recompresses photos anyway; JPEG avoids slow PNG optimization.
    out=BytesIO(); im.save(out,format='JPEG',quality=96,subsampling=0); return out.getvalue()
