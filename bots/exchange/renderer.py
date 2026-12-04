from PIL import Image, ImageDraw, ImageFont
from io import BytesIO
from engine import fmt, COINS

def render(base,target,quote,points,brand='Viper Exchange'):
    w,h=1200,675
    im=Image.new('RGB',(w,h))
    d=ImageDraw.Draw(im)
    for y in range(h):
        t=y/h
        d.line((0,y,w,y),fill=(int(42+30*t),int(35+18*t),int(25+5*t)))
    d.rounded_rectangle((47,42,1153,615),radius=42,fill='#0c1015')
    d.rounded_rectangle((42,33,1158,606),radius=42,fill='#171d24',outline='#a68b55',width=2)
    def f(size,bold=False):
        return ImageFont.truetype('/usr/share/fonts/truetype/dejavu/DejaVuSans'+('-Bold' if bold else '')+'.ttf',size)
    color='#47cba1' if quote.change is None or quote.change>=0 else '#e97177'
    d.ellipse((77,68,149,140),fill='#b39558')
    d.text((113,104),base[:4],font=f(21,True),anchor='mm',fill='#151719')
    name=COINS.get(base,(base,''))[0].replace('-',' ').title()
    d.text((170,78),name,font=f(38,True),fill='#f0eee7')
    d.rounded_rectangle((1002,75,1118,120),radius=22,fill='#34322d')
    d.text((1060,97),target,font=f(23,True),anchor='mm',fill='#e8cc8d')
    price=fmt(quote.rate); size=94
    while d.textlength(price,font=f(size,True))>1010 and size>25: size-=4
    d.text((78,150),price,font=f(size,True),fill='#f5dfae')
    d.text((1110,264),f'{quote.change:+.2f}%  /  24H' if quote.change is not None else '24H MARKET',font=f(23),anchor='ra',fill=color)
    x0,y0,x1,y1=180,305,1110,540
    if len(points)>1:
        low,high=min(points),max(points); span=high-low or max(abs(high)*.001,1e-12)
        for i in range(5):
            y=y0+(y1-y0)*i/4
            d.line((x0,y,x1,y),fill='#303841',width=1)
            d.text((160,y),f'{high-span*i/4:,.5g}',font=f(17),fill='#919ba3',anchor='rm')
        xy=[(x0+(x1-x0)*i/(len(points)-1),y1-(y1-y0)*(v-low)/span) for i,v in enumerate(points)]
        if quote.change is None: color='#47cba1' if points[-1]>=points[0] else '#e97177'
        d.polygon([(x0,y1),*xy,(x1,y1)],fill='#203831' if color=='#47cba1' else '#38282e')
        d.line(xy,fill=color,width=5,joint='curve')
        x,y=xy[-1]; d.ellipse((x-8,y-8,x+8,y+8),fill=color)
        d.text((x0,560),'24H AGO',font=f(18),fill='#9aa4ae')
        d.text((x1,560),'LATEST',font=f(18),fill='#9aa4ae',anchor='ra')
    else:
        d.text((600,425),'Historical data unavailable',font=f(28),fill='#9aa4ae',anchor='mm')
    d.text((600,644),brand.upper()+'  |  POWERED BY VIPER PING  •  @viperping',font=f(23,True),fill='#e7c98e',anchor='mm')
    out=BytesIO(); im.save(out,format='PNG'); return out.getvalue()
