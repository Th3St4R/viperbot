import unittest
from decimal import Decimal
from engine import parse, Request, Market, fmt
class ParserTests(unittest.TestCase):
    def test_examples(self):
        for text,amount,a,b in [
            ('1 دلار بیتکوین','1','USD','BTC'),
            ('۱ بیتکوین تومان','1','BTC','IRT'),
            ('1 بیتکوین ریال عربستان','1','BTC','SAR'),
            ('1000000 تومان تتر','1000000','IRT','USDT'),
            ('یک میلیون تومان تتر','1000000','IRT','USDT'),
            ('۲.۵ بیت کوین','2.5','BTC',None),
            ('100 USD to BTC','100','USD','BTC'),
            ('12 تتر','12','USDT',None),
        ]:
            self.assertEqual(parse(text),Request(Decimal(amount),a,b))
    def test_written_numbers_do_not_consume_currency_names(self):
        self.assertEqual(parse('دوج'),Request(Decimal(1),'DOGE'))
        self.assertEqual(parse('دوج تومان'),Request(Decimal(1),'DOGE','IRT'))
        self.assertEqual(parse('دو دوج'),Request(Decimal(2),'DOGE'))
        self.assertEqual(parse('100دوج'),Request(Decimal(100),'DOGE'))
        self.assertEqual(parse('دونگ ویتنام'),Request(Decimal(1),'VND'))
    def test_invalid(self):
        self.assertIsNone(parse('hello world'))
        self.assertIsNone(parse('0 BTC'))
    def test_fmt(self):
        self.assertEqual(fmt(Decimal('1000')),'1,000')
        self.assertEqual(fmt(Decimal('0.000001')),'0.000001')
class Units(unittest.IsolatedAsyncioTestCase):
    async def test_units(self):
        m=Market()
        try:
            self.assertEqual((await m.rate('IRT','IRR')).rate,Decimal(10))
            self.assertEqual((await m.rate('IRR','IRT')).rate,Decimal('0.1'))
        finally: await m.close()


class NewMarkets(unittest.IsolatedAsyncioTestCase):
    def test_asset_aliases(self):
        for text,code in [('۲ گرم طلا','GOLD18'),('طلای ۲۴ عیار','GOLD24'),('سکه امامی','EMAMI'),('ربع سکه','QUARTER'),('نقره','SILVER999'),('انس نقره','XAG'),('۱۰۰ استارز','XTR'),('نفت','BRENT'),('۲ بشکه نفت','BRENT')]:
            self.assertEqual(parse(text).base,code)
    async def test_native_assets(self):
        import time
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.market_rows=AsyncMock(return_value={'GOLD_18K_IRR':{'currency':'IRT','unit':'gram','unit_size':1,'price':100,'high':110,'low':90,'timestamp':time.time(),'source':'TGJU','change_pct':2}})
            q=await m.rate('GOLD18','IRT')
            self.assertEqual(q.rate,Decimal(100))
            self.assertEqual(q.high,Decimal(110))
            self.assertEqual((await m.rate('GOLD18','IRR')).rate,Decimal(1000))
        finally: await m.close()
    async def test_stale_assets(self):
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.market_rows=AsyncMock(return_value={'GOLD_18K_IRR':{'currency':'IRT','unit':'gram','unit_size':1,'price':100,'timestamp':1}})
            with self.assertRaises(ValueError): await m.rate('GOLD18','IRT')
        finally: await m.close()
    def test_real_candles_and_render(self):
        from engine import candle_rows, History, Quote
        from renderer import render, theme
        from PIL import Image
        from io import BytesIO
        bars=candle_rows([(100,10,12,9,11),(200,11,13,10,12),(300,14,10,8,11)])
        self.assertEqual(len(bars),2)
        q=Quote(Decimal(12),'fixture',200,1.0)
        im=Image.open(BytesIO(render('BTC','USD',q,History(bars,'15m','fixture','available'))))
        self.assertEqual(im.size,(1800,1012))
        self.assertEqual(im.format,'JPEG')
        self.assertNotEqual(theme('BTC'),theme('ETH'))
        self.assertNotEqual(theme('GOLD18'),theme('SILVER999'))
    async def test_chart_no_synthetic(self):
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.get=AsyncMock(return_value={'prices':[[1,2],[2,3]]})
            self.assertFalse(await m.chart('BTC','USD'))
        finally: await m.close()


class MarketRangeTests(unittest.IsolatedAsyncioTestCase):
    async def test_coingecko_direct_range(self):
        from datetime import datetime, timezone
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.get=AsyncMock(return_value=[{'id':'bitcoin','current_price':100,'high_24h':115,'low_24h':90,'price_change_percentage_24h':2,'last_updated':datetime.now(timezone.utc).isoformat()}])
            q=await m.usd('BTC')
            self.assertEqual((q.high,q.low),(Decimal(115),Decimal(90)))
            self.assertIn('/coins/markets',m.get.call_args.args[1])
        finally: await m.close()
    def test_partial_range_fallback(self):
        from engine import Quote, History, candle_rows, with_chart_range
        q=Quote(Decimal(12),'fixture',300,None,Decimal(13),None)
        bars=candle_rows([(100,10,12,9,11),(200,11,14,10,12)])
        result=with_chart_range(q,History(bars,'15m','fixture','available'))
        self.assertEqual((result.high,result.low),(Decimal(14),Decimal(9)))
        self.assertIn('available chart',result.period)
    def test_blank_card_asset_mapping(self):
        from renderer import blank_card, card_key
        self.assertEqual(card_key('BTC'),'BTC')
        self.assertEqual(card_key('GOLD18'),'GOLD')
        self.assertEqual(card_key('XRP'),'OTHER')
        self.assertEqual(blank_card(card_key('BTC')).size,(1800,1012))
        self.assertEqual(blank_card(card_key('XRP')).size,(1800,1012))


class ArtworkTests(unittest.TestCase):
    def test_artwork_bundle(self):
        from renderer import CARD_ARCHIVE, CARD_KEYS, blank_card, card_key
        import hashlib
        self.assertEqual(hashlib.sha256(CARD_ARCHIVE.read_bytes()).hexdigest(),'60966f74dff0e225e52a5c3d33c9bea86b1cf8a2685af96569814b542a5bf37a')
        self.assertEqual(len(CARD_KEYS),18)
        for key in CARD_KEYS:
            self.assertEqual(blank_card(key).size,(1800,1012))
        for base,key in [('BTC','BTC'),('TRX','TRX'),('USDT','USDT'),('EMAMI','COIN'),('GOLD18','GOLD'),('SILVER999','SILVER'),('BRENT','BRENT'),('USD_FREE','USD'),('IQD','OTHER'),('KWD','OTHER')]:
            self.assertEqual(card_key(base),key)
        self.assertNotEqual(blank_card('GOLD').tobytes(),blank_card('COIN').tobytes())
        blank_card.cache_clear()

class DirectMarketTests(unittest.IsolatedAsyncioTestCase):
    async def test_free_fx_and_oil(self):
        import time
        from unittest.mock import AsyncMock
        m=Market()
        try:
            now=time.time()
            m.market_rows=AsyncMock(return_value={
                'USD_IRR_FREE':{'currency':'IRT','unit':'unit','unit_size':1,'price':100000,'high':105000,'low':99000,'timestamp':now,'source':'TGJU'},
                'BRENT_USD':{'currency':'USD','unit':'barrel','unit_size':1,'price':80,'high':82,'low':78,'timestamp':now,'source':'TGJU'},
            })
            from engine import Quote
            m.dollar=AsyncMock(return_value=Quote(Decimal(100000),'Alanchand',now,None,Decimal(105000),Decimal(99000)))
            q=await m.rate('USD','IRT')
            self.assertEqual((q.rate,q.high,q.low),(Decimal(100000),Decimal(105000),Decimal(99000)))
            self.assertEqual((await m.rate('USD','IRR')).rate,Decimal(1000000))
            self.assertEqual((await m.rate('BRENT','USD')).rate,Decimal(80))
            self.assertEqual((await m.rate('BRENT','IRT')).rate,Decimal(8000000))
        finally: await m.close()


class AppearanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os, tempfile, importlib
        from unittest.mock import patch
        cls.tmp=tempfile.TemporaryDirectory()
        with patch.dict(os.environ,{'BOT_TOKEN':'123456:TEST_TOKEN','ADMIN_ID':'1','DATA_DIR':cls.tmp.name}):
            cls.bot=importlib.import_module('bot')
    @classmethod
    def tearDownClass(cls):
        import asyncio
        cls.bot.db.close()
        asyncio.run(cls.bot.market.close())
        cls.tmp.cleanup()

    def test_quote_template_and_asset_emoji(self):
        import json, time
        from unittest.mock import patch
        from engine import Quote, Request
        b=self.bot
        data={'text':'{emoji} {asset}: {price} {unit}','entities':[]}
        settings={'text_quote':json.dumps(data),'asset_emoji_BTC':json.dumps({'id':'123456789','fallback':'💎'})}
        with patch.object(b,'setting',side_effect=lambda k,d='':settings.get(k,d)):
            q=Quote(Decimal('100000'),'fixture',time.time())
            req=Request(Decimal(2),'BTC','IRT')
            self.assertIn('<tg-emoji emoji-id="123456789">💎</tg-emoji>',b.caption(req,'IRT',q,[]))
            self.assertIn('200,000 toman',b.caption(req,'IRT',q,[]))
            self.assertNotIn('tg-emoji',b.caption(req,'IRT',q,[],False))

    def test_template_preserves_utf16_entities(self):
        import json
        from unittest.mock import patch
        b=self.bot
        data={'text':'💎 {price}','entities':[{'type':'custom_emoji','offset':0,'length':2,'custom_emoji_id':'123456789'},{'type':'bold','offset':3,'length':7}]}
        with patch.object(b,'setting',side_effect=lambda k,d='':json.dumps(data) if k=='text_price' else d):
            value=b.tmpl('price',{'price':'123'})
            self.assertIn('emoji-id="123456789"',value)
            self.assertIn('<b>123</b>',value)
            self.assertNotIn('tg-emoji',b.tmpl('price',{'price':'123'},False))

    def test_button_layout_and_empty_override(self):
        import json
        from unittest.mock import patch
        b=self.bot
        items=[dict(label='Oil',action='quote:BRENT',row=2,style='success',emoji_id='123456789',fallback='🛢️'),
               dict(label='Refresh',action='refresh',row=1,style='primary')]
        with patch.object(b,'setting',side_effect=lambda k,d='':json.dumps(items) if k=='buttons_quote' else d):
            kb=b.public_keyboard('quote','examplebot',key='abc')
            self.assertEqual(kb.inline_keyboard[0][0].callback_data,'r:abc')
            self.assertEqual(kb.inline_keyboard[1][0].callback_data,'q:BRENT')
            self.assertEqual(kb.inline_keyboard[1][0].icon_custom_emoji_id,'123456789')
            self.assertIsNone(b.public_keyboard('quote','examplebot',False,key='abc').inline_keyboard[1][0].icon_custom_emoji_id)
        with patch.object(b,'setting',side_effect=lambda k,d='':'[]' if k=='buttons_quote' else d):
            self.assertIsNone(b.public_keyboard('quote','examplebot',key='abc'))
        self.assertFalse(b.valid_action('refresh','welcome'))
        self.assertFalse(b.valid_action('url:javascript:alert(1)','quote'))
        self.assertTrue(b.valid_action('quote:BRENT','welcome'))

    def test_default_caption_has_real_values(self):
        import time
        from unittest.mock import patch
        from engine import Quote, Request
        b=self.bot
        with patch.object(b,'setting',side_effect=lambda k,d='':d):
            q=Quote(Decimal(100000),'fixture',time.time(),high=Decimal(105000),low=Decimal(95000))
            text=b.caption(Request(Decimal(1),'USD'),'IRT',q,[])
            self.assertIn('100,000',text)
            self.assertIn('105,000',text)
            self.assertNotIn('@viperping',text)
            self.assertIn('High &amp; Low',text)
            self.assertIn('<b>105,000 / 95,000</b> toman',text)
            self.assertNotIn('جلسه بازار',text)
            self.assertNotIn(r'\n',text)


class MarketUpgradeTests(unittest.IsolatedAsyncioTestCase):
    async def test_cached_rate(self):
        from engine import Quote
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.rate=AsyncMock(return_value=Quote(Decimal(20),'fixture',100))
            x,y=await __import__('asyncio').gather(m.cached_rate('BTC','USD'),m.cached_rate('BTC','USD'))
            self.assertEqual(x.rate,y.rate)
            self.assertEqual(m.rate.await_count,1)
        finally: await m.close()
    def test_aggregate_complete(self):
        from engine import History, candle_rows, aggregate_history
        bars=candle_rows([(3600+i*900,10+i,12+i,9+i,11+i) for i in range(8)])
        h=aggregate_history(History(bars,'15m','fixture','available'),'1H')
        self.assertEqual(len(h.candles),2)
        self.assertEqual((h.candles[0].open,h.candles[0].high,h.candles[0].low,h.candles[0].close),(Decimal(10),Decimal(15),Decimal(9),Decimal(14)))
        self.assertFalse(aggregate_history(History(bars[:-1],'15m','fixture','available'),'1H'))


class ButtonNavigationTests(unittest.TestCase):
    def test_menu_actions(self):
        # Reuse the bot module while isolating its temporary database.
        import importlib, os, tempfile, asyncio
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as root:
            with patch.dict(os.environ,{'BOT_TOKEN':'123456:TEST_TOKEN','ADMIN_ID':'1','DATA_DIR':root}):
                b=importlib.import_module('bot')
                # Other tests may already have imported/closed this module.
                kb=b.market_menu()
                actions={v.callback_data for row in kb.inline_keyboard for v in row}
                self.assertTrue({'w:favorites','w:alerts','w:portfolio','w:charts'}<=actions)
                a=b.admin_home_controls()
                self.assertIn('a:providers',{v.callback_data for row in a.inline_keyboard for v in row})
                k=b.market_controls('fav',[('BTC','IRT')])
                self.assertIn('u:del:fav:BTC:IRT',{v.callback_data for row in k.inline_keyboard for v in row})
                b.set_flow(123,'asset_alert')
                self.assertEqual(b.flow(123)['stage'],'asset_alert')
                self.assertIsNone(b.flow(456))
                b.ui_state.pop(123,None)


class CompactCaptionTests(unittest.TestCase):
    def test_screenshot_layout(self):
        import time, importlib
        from unittest.mock import patch
        from engine import Quote, Request
        b=importlib.import_module('bot')
        with patch.object(b,'setting',side_effect=lambda k,d='':d):
            primary=Quote(Decimal('301250'),'fixture',time.time(),-0.79,Decimal('306300'),Decimal('301234'),'24h')
            secondary=Quote(Decimal(1),'fixture',time.time())
            text=b.caption(Request(Decimal(1),'USDT',None),'IRT',primary,[('USD',secondary)],False)
            self.assertIn('<b>1 USDT :</b>',text)
            self.assertIn('<b>301,250</b> toman',text)
            self.assertIn('<b>$1</b> dollar',text)
            self.assertIn('<b>306,300 / 301,234</b> toman',text)
            self.assertNotIn('قیمت هر واحد',text)
            self.assertNotIn('جلسه بازار',text)
            self.assertNotIn('اسپانسر',text)
            primary.source='cross (estimate)'
            text=b.caption(Request(Decimal(1),'USDT',None),'IRT',primary,[],False)
            self.assertIn('≈<b>301,250</b>',text)
            self.assertNotIn('قیمت برآوردی',text)
    def test_migration_only_once(self):
        import importlib, sqlite3, json
        from unittest.mock import patch
        b=importlib.import_module('bot')
        db=sqlite3.connect(':memory:')
        try:
            db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            db.executemany('INSERT INTO settings VALUES (?,?)',[('text_quote','old'),('asset_emoji_BTC','keep'),('text_welcome','keep'),('buttons_quote','keep')])
            db.commit()
            with patch.object(b,'db',db):
                b.migrate_compact_caption()
                self.assertEqual(b.setting('text_quote'),'')
                self.assertEqual(json.loads(b.setting('caption_layout_v1_backup'))['quote'],'old')
                self.assertEqual(b.setting('asset_emoji_BTC'),'keep')
                self.assertEqual(b.setting('text_welcome'),'keep')
                self.assertEqual(b.setting('buttons_quote'),'keep')
                b.save('text_quote','new')
                b.migrate_compact_caption()
                self.assertEqual(b.setting('text_quote'),'new')
        finally: db.close()


class CompactWelcomeTests(unittest.TestCase):
    def test_default_and_migrated_buttons(self):
        import importlib
        from unittest.mock import patch
        b=importlib.import_module('bot')
        with patch.object(b,'setting',side_effect=lambda k,d='':d):
            specs=b.default_buttons('welcome')
            self.assertEqual([x['action'] for x in specs],['market','group','sponsor','help'])
            self.assertIn('فقط اسم ارز',b.welcome_text(False))
            old=[dict(label='BTC',action='quote:BTC',row=1),
                 dict(label='Alert',action='alerts',row=2),
                 dict(label='My sponsor',action='sponsor',row=3,emoji_id='123'),
                 dict(label='Link',action='url:https://example.com',row=4)]
            new=b.compact_welcome_buttons(old)
            self.assertEqual([x['action'] for x in new],['market','sponsor','url:https://example.com'])
            self.assertEqual(new[1]['emoji_id'],'123')
    def test_migration_preserves_user_settings(self):
        import importlib, sqlite3, json
        from unittest.mock import patch
        b=importlib.import_module('bot')
        db=sqlite3.connect(':memory:')
        try:
            db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            raw=json.dumps([dict(label='USD',action='quote:USD',row=1)])
            db.executemany('INSERT INTO settings VALUES (?,?)',[('buttons_welcome',raw),('text_welcome','custom'),('asset_emoji_USD','keep')])
            db.commit()
            with patch.object(b,'db',db):
                b.migrate_compact_welcome()
                self.assertEqual(b.setting('welcome_buttons_v1_backup'),raw)
                self.assertEqual(b.setting('text_welcome'),'custom')
                self.assertEqual(b.setting('asset_emoji_USD'),'keep')
                self.assertEqual(json.loads(b.setting('buttons_welcome'))[0]['action'],'market')
                b.save('buttons_welcome','[]')
                b.migrate_compact_welcome()
                self.assertEqual(b.setting('buttons_welcome'),'[]')
        finally: db.close()


class MarketPlusTests(unittest.IsolatedAsyncioTestCase):
    def test_smart_parser_and_auth(self):
        from assets.market_plus import smart_parse,verify_init_data
        import hmac,hashlib,json
        from urllib.parse import urlencode
        items,target=smart_parse('100 دلار + 20 تتر به تومان')
        self.assertEqual(target,'IRT')
        self.assertEqual([(n,a) for _,n,a in items],[(Decimal(100),'USD'),(Decimal(20),'USDT')])
        items,target=smart_parse('5 میلیون تومان چند گرم طلا میشه؟')
        self.assertEqual(target,'GOLD18')
        self.assertEqual(items[0][1],Decimal(5000000))
        data={'auth_date':'1000','user':json.dumps({'id':123})}
        check='\n'.join(k+'='+v for k,v in sorted(data.items()))
        key=hmac.new(b'WebAppData',b'test',hashlib.sha256).digest()
        data['hash']=hmac.new(key,check.encode(),hashlib.sha256).hexdigest()
        self.assertEqual(verify_init_data(urlencode(data),'test',1001),123)
        with self.assertRaises(ValueError):verify_init_data(urlencode(data),'wrong',1001)
        with self.assertRaises(ValueError):verify_init_data(urlencode(data),'test',100000)
    async def test_calculation(self):
        from assets.market_plus import calculate
        from engine import Quote
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.cached_rate=AsyncMock(side_effect=lambda a,b:Quote(Decimal(2 if a=='USD' else 3),'fixture',100))
            result=await calculate(m,'100 USD + 20 USDT to IRT')
            self.assertEqual(result['total'],'260')
        finally:await m.close()
    def test_dashboard_blank_data(self):
        from assets.market_plus import dashboard_image,DASH_PAIRS
        from engine import History
        from pathlib import Path
        from PIL import Image
        from io import BytesIO
        im=Image.open(BytesIO(dashboard_image([(p,None) for p in DASH_PAIRS],History(),Path('/nonexistent'))))
        self.assertEqual(im.size,(1648,928))


class FastCacheTests(unittest.IsolatedAsyncioTestCase):
    async def test_hot_requests_singleflight_and_file_id(self):
        import asyncio
        from unittest.mock import AsyncMock, patch
        from assets.market_plus import FastMarket
        from engine import Quote, Request, History
        m=Market()
        try:
            m.cached_rate=AsyncMock(return_value=Quote(Decimal(100),'fixture',100))
            m.chart=AsyncMock(return_value=History())
            f=FastMarket(m,lambda:'Viper','/tmp/nonexistent-art.jpg')
            req=Request(Decimal(1),'BTC','USD')
            with patch('assets.market_plus.render',return_value=b'image') as renderer:
                a,b=await asyncio.gather(f.get(req),f.get(req))
                self.assertEqual(a,b);self.assertEqual(renderer.call_count,1)
                self.assertEqual(m.cached_rate.await_count,1)
                for _ in range(20):self.assertEqual(await f.get(req),a)
                self.assertEqual(renderer.call_count,1)
                f.remember_photo(a[3],'telegram-file')
                self.assertEqual(f.photo(a[3]),'telegram-file')
                self.assertIsNone(f.photo(b'changed-image'))
            await f.close()
        finally:await m.close()


class BundledDashboardTests(unittest.TestCase):
    def test_default_art_integrity_and_render(self):
        import hashlib
        from pathlib import Path
        from io import BytesIO
        from PIL import Image
        from assets.market_plus import BUNDLED_DASHBOARD, dashboard_base, dashboard_image, DASH_PAIRS
        from engine import History
        self.assertEqual(hashlib.sha256(BUNDLED_DASHBOARD.read_bytes()).hexdigest(),'26225c38c432444ed2f1da19582aea6d41c8ff776558ea29038a6f733739dbab')
        path=Path('/nonexistent/override.jpg')
        base=dashboard_base(path)
        self.assertEqual(base.size,(1648,928))
        base.putpixel((0,0),(255,0,255))
        self.assertNotEqual(dashboard_base(path).getpixel((0,0)),(255,0,255))
        with Image.open(BytesIO(dashboard_image([(pair,None) for pair in DASH_PAIRS],History(),path))) as im:
            self.assertEqual(im.size,(1648,928))
    def test_custom_art_retained(self):
        import tempfile
        from pathlib import Path
        from PIL import Image
        from assets.market_plus import dashboard_base
        with tempfile.TemporaryDirectory() as root:
            custom=Path(root)/'dashboard-template.jpg'
            Image.new('RGB',(1648,928),'white').save(custom,format='JPEG')
            self.assertEqual(dashboard_base(custom).getpixel((0,0)),(255,255,255))


class ExpandedMarketTests(unittest.IsolatedAsyncioTestCase):
    def test_expanded_aliases(self):
        for name,code in [('اتر','ETH'),('دوج','DOGE'),('ترون','TRX'),('هایپر لیکویید','HYPE'),('تتر طلا','XAUT'),('پکس گلد','PAXG'),('دلار سنگاپور','SGD'),('ژاپن','JPY'),('وون کره جنوبی','KRW'),('منات آذربایجان','AZN'),('پزو آرژانتین','ARS'),('درهم مراکش','MAD'),('روپیه پاکستان','PKR'),('کرون سوئد','SEK')]:
            with self.subTest(name=name,code=code):
                result=parse(name)
                self.assertIsNotNone(result,name)
                self.assertEqual(result.base,code,name)
        self.assertEqual(parse('۱۰۰ تتر درهم امارات').target,'AED')
    async def test_same_asset_no_network(self):
        from assets.market_plus import calculate
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.cached_rate=AsyncMock(side_effect=AssertionError('identity should not call providers'))
            for expr,total,code in [('100 تتر + 200 تتر','300','USDT'),('۲ سکه + ۳ سکه','5','EMAMI'),('0.123456 BTC + 0.000001 BTC','0.123457','BTC'),('200 دوج-100 دوج','100','DOGE'),('2 گرم طلا + 3 گرم طلا','5','GOLD18')]:
                result=await calculate(m,expr,include_local=False)
                self.assertEqual((result['total'],result['target']),(total,code),expr)
            self.assertEqual(m.cached_rate.await_count,0)
        finally:await m.close()
    async def test_mixed_default_and_explicit(self):
        from assets.market_plus import calculate
        from engine import Quote
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.cached_rate=AsyncMock(return_value=Quote(Decimal(2),'fixture',100))
            result=await calculate(m,'100 تتر + 200 دلار')
            self.assertEqual((result['total'],result['target']),('600','IRT'))
            result=await calculate(m,'100 تتر + 200 تتر به تومان')
            self.assertEqual((result['total'],result['target']),('600','IRT'))
        finally:await m.close()


class DualCurrencyTests(unittest.IsolatedAsyncioTestCase):
    async def test_same_asset_and_toman(self):
        from assets.market_plus import calculate
        from engine import Quote
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.cached_rate=AsyncMock(return_value=Quote(Decimal(300000),'fixture',100))
            result=await calculate(m,'100 تتر + 200 تتر')
            self.assertEqual((result['total'],result['target']),('300','USDT'))
            self.assertEqual(result['local']['total'],'90,000,000')
            m.cached_rate.assert_awaited_once_with('USDT','IRT')
            m.cached_rate=AsyncMock(side_effect=ValueError('offline'))
            result=await calculate(m,'2 سکه + 3 سکه')
            self.assertEqual((result['total'],result['target']),('5','EMAMI'))
            self.assertIsNone(result['local'])
            self.assertTrue(result['local_requested'])
            m.cached_rate.reset_mock()
            result=await calculate(m,'100 تومان + 200 تومان')
            self.assertEqual(result['total'],'300')
            self.assertFalse(result['local_requested'])
            m.cached_rate.assert_not_awaited()
        finally:await m.close()

class DashboardHDTests(unittest.TestCase):
    def test_native_details_dimensions(self):
        from assets.market_plus import native_dashboard_details
        from PIL import Image
        im=native_dashboard_details(Image.new('RGB',(1648,928),'#14100a'))
        self.assertEqual(im.size,(1648,928))
        self.assertEqual(im.getpixel((890,403)),(18,17,15))


class MinimalNavigationTests(unittest.TestCase):
    def test_quote_cleanup_preserves_custom_icons(self):
        import importlib
        from unittest.mock import patch
        b=importlib.import_module('bot')
        with patch.object(b,'setting',side_effect=lambda k,d='':d):
            self.assertEqual([x['action'] for x in b.default_buttons('quote')],['sponsor','refresh'])
            old=[dict(label='Sponsor',action='sponsor',row=1,emoji_id='123'),
                 dict(label='Group',action='group',row=2),
                 dict(label='Refresh',action='refresh',row=3),
                 dict(label='Refresh again',action='refresh',row=4)]
            new=b.compact_quote_buttons(old)
            self.assertEqual([x['action'] for x in new],['sponsor','refresh'])
            self.assertEqual(new[0]['emoji_id'],'123')
            self.assertEqual(new[1]['row'],2)
    def test_dashboard_and_alert_controls(self):
        import importlib
        b=importlib.import_module('bot')
        from unittest.mock import patch
        with patch.object(b,'setting',return_value=''):
            self.assertEqual([x.callback_data for row in b.dashboard_controls().inline_keyboard for x in row],['plus:dash','w:market'])
        self.assertEqual([x.callback_data for row in b.market_controls('alert',[]).inline_keyboard for x in row],['u:add:alert','w:market'])
    def test_quote_migration_once(self):
        import importlib,sqlite3,json
        from unittest.mock import patch
        b=importlib.import_module('bot')
        db=sqlite3.connect(':memory:')
        try:
            db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            raw=json.dumps([dict(label='Group',action='group',row=1),dict(label='Refresh',action='refresh',row=2)])
            db.execute('INSERT INTO settings VALUES (?,?)',('buttons_quote',raw));db.commit()
            with patch.object(b,'db',db):
                b.migrate_minimal_quote()
                self.assertEqual(b.setting('quote_buttons_v2_backup'),raw)
                self.assertEqual([x['action'] for x in json.loads(b.setting('buttons_quote'))],['refresh'])
                b.save('buttons_quote','[]')
                b.migrate_minimal_quote()
                self.assertEqual(b.setting('buttons_quote'),'[]')
        finally:db.close()


class SimpleAppearanceEditTests(unittest.IsolatedAsyncioTestCase):
    def make_message(self,text,entities=None):
        from types import SimpleNamespace
        return SimpleNamespace(text=text,entities=entities or [])
    def test_button_label_preserves_action_and_uses_utf16(self):
        import importlib
        from aiogram.types import MessageEntity
        from unittest.mock import patch
        b=importlib.import_module('bot')
        original=dict(label='Old',action='url:https://t.me/viperping',row=2,style='success',icon='brand',fallback='🐍')
        message=self.make_message('🐍 تبلیغ 💎 جدید ⭐',[
            MessageEntity(type='custom_emoji',offset=len('🐍 تبلیغ '.encode('utf-16-le'))//2,length=2,custom_emoji_id='12345'),
            MessageEntity(type='custom_emoji',offset=len('🐍 تبلیغ 💎 جدید '.encode('utf-16-le'))//2,length=1,custom_emoji_id='67890')])
        item=b.relabel_button(original,message)
        self.assertEqual(item['emoji_id'],'12345')
        self.assertEqual(item['fallback'],'💎')
        self.assertEqual(item['label'],'🐍 تبلیغ  جدید ⭐')
        self.assertEqual((item['action'],item['row'],item['style']),(original['action'],2,'success'))
        self.assertEqual(item['icon'],'')
        self.assertEqual(original['label'],'Old')
        with patch.object(b,'setting',side_effect=lambda k,d='':d):
            preview=b.label_preview(item).inline_keyboard[0][0]
            self.assertEqual(preview.icon_custom_emoji_id,'12345')
            self.assertEqual(preview.callback_data,'txt:noop')
            self.assertIn('emoji-id="12345"',b.button_label_html(item))
            self.assertIn('⭐',b.button_label_html(item))
        plain=b.relabel_button(item,self.make_message('متن عادی'))
        self.assertEqual(plain['emoji_id'],'')
        self.assertEqual(plain['fallback'],'')
        with self.assertRaises(ValueError):b.relabel_button(item,self.make_message('a\nb'))
    async def test_show_current_text_has_literal_placeholders_and_entities(self):
        import importlib,json
        from unittest.mock import patch,AsyncMock
        b=importlib.import_module('bot')
        m=AsyncMock()
        data={'text':'💎 {price}','entities':[{'type':'custom_emoji','offset':0,'length':2,'custom_emoji_id':'12345'}]}
        with patch.object(b,'setting',side_effect=lambda k,d='':json.dumps(data) if k=='text_price' else d):
            await b.show_current_text(m,'price')
            self.assertIn('{price}',m.answer.call_args.args[0])
            self.assertIn('emoji-id="12345"',m.answer.call_args.args[0])
        m.reset_mock()
        with patch.object(b,'setting',side_effect=lambda k,d='':d):
            await b.show_current_text(m,'welcome')
            self.assertIn('دنیای بازار',m.answer.call_args.kwargs['text'])


class MarketShortcutTests(unittest.IsolatedAsyncioTestCase):
    def test_keywords_exact_and_normalized(self):
        import importlib
        b=importlib.import_module('bot')
        for s in ('بازار',' وضعیت  بازار ','داشبورد','داشبورد بازار','بازار امروز','مارکت','MARKET','Market Status','dashboard'):
            self.assertEqual(b.shortcut_kind(s),'dashboard',s)
        for s in ('راهنما','HELP','راهنمای ربات'):
            self.assertEqual(b.shortcut_kind(s),'help',s)
        for s in ('100 تتر','دلار','بازار دلار','100 تتر + 200 تتر'):
            self.assertIsNone(b.shortcut_kind(s),s)
    def test_help_button_migration_and_keyboard(self):
        import importlib, sqlite3, json
        from unittest.mock import patch
        b=importlib.import_module('bot')
        db=sqlite3.connect(':memory:')
        try:
            db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            old=[dict(label='بازار',action='market',row=1,emoji_id='12345'),dict(label='Viper',action='sponsor',row=2)]
            raw=json.dumps(old)
            db.execute('INSERT INTO settings VALUES (?,?)',('buttons_welcome',raw));db.commit()
            with patch.object(b,'db',db):
                b.migrate_help_button()
                new=b.specs_for('welcome')
                self.assertEqual(new[:2],old)
                self.assertEqual(new[2]['action'],'help')
                self.assertEqual(b.setting('welcome_help_v1_backup'),raw)
                kb=b.public_keyboard('welcome','examplebot')
                self.assertIn('w:help',[v.callback_data for row in kb.inline_keyboard for v in row])
                self.assertTrue(b.valid_action('help','welcome'))
                self.assertIn('ماشین‌حساب',b.tmpl('help'))
                b.save('buttons_welcome',raw)
                b.migrate_help_button()
                self.assertEqual(b.specs_for('welcome'),old)
        finally:db.close()
    async def test_shortcut_before_parser_and_shared_dispatch(self):
        import importlib
        from unittest.mock import patch,AsyncMock
        from types import SimpleNamespace
        b=importlib.import_module('bot')
        m=SimpleNamespace(text='بازار',from_user=SimpleNamespace(id=2,is_bot=False))
        with patch.object(b,'capture_market_ui',AsyncMock(return_value=False)),patch.object(b,'capture_text',AsyncMock(return_value=False)),patch.object(b,'run_shortcut',AsyncMock()) as run,patch.object(b,'parse',side_effect=AssertionError('shortcut should not parse')):
            await b.quote_message(m,None)
            run.assert_awaited_once_with(m,2,'dashboard')
        with patch.object(b,'setting',return_value=''),patch.object(b,'allowed',return_value=True),patch.object(b,'track'),patch.object(b,'send_market_dashboard',AsyncMock()) as dash:
            await b.run_shortcut(m,2,'dashboard')
            dash.assert_awaited_once_with(m)
        with patch.object(b,'setting',return_value=''),patch.object(b,'allowed',return_value=False),patch.object(b,'send_market_dashboard',AsyncMock()) as dash:
            await b.run_shortcut(m,2,'dashboard')
            dash.assert_not_awaited()


class PrivateSponsorTests(unittest.IsolatedAsyncioTestCase):
    async def test_membership_and_toggle(self):
        import json
        from assets.sponsor_gate import SponsorGate
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        cfg={}
        gate=SponsorGate(lambda k,d='':cfg.get(k,d),lambda k,v:cfg.__setitem__(k,v),1,AsyncMock(),lambda uid:False)
        rows=[dict(id=-100123456,title='A',url='https://t.me/aaaaa'),dict(id=-100987654,title='B',url='https://t.me/bbbbb')]
        bot=SimpleNamespace(get_chat_member=AsyncMock(side_effect=[SimpleNamespace(status='member'),SimpleNamespace(status='left')]))
        self.assertTrue((await gate.check(bot,2))[0])
        bot.get_chat_member.assert_not_awaited()
        gate.set_channels(rows);gate.set_enabled(True)
        self.assertEqual(await gate.check(bot,2),(False,[rows[1]],False))
        await gate.check(bot,2)
        self.assertEqual(bot.get_chat_member.await_count,2)
        bot.get_chat_member=AsyncMock(return_value=SimpleNamespace(status='member'))
        self.assertTrue((await gate.check(bot,2,True))[0])
        gate.invalidate(2,rows[0]['id'])
        bot.get_chat_member=AsyncMock(side_effect=RuntimeError('offline'))
        self.assertEqual(await gate.check(bot,2),(False,rows,True))
        self.assertTrue((await gate.check(bot,1))[0])
        gate.set_enabled(False);self.assertTrue((await gate.check(bot,2))[0])
        gate.set_enabled(True);gate.set_channels([]);self.assertFalse(gate.active())
    async def test_group_and_inline_never_checked(self):
        from datetime import datetime,timezone
        from aiogram.types import Message,Chat,User,CallbackQuery,InlineQuery
        from assets.sponsor_gate import SponsorGate,private_event
        from unittest.mock import AsyncMock
        user=User(id=2,is_bot=False,first_name='Test')
        group=Message(message_id=1,date=datetime.now(timezone.utc),chat=Chat(id=-100123,type='supergroup'),from_user=user,text='تتر')
        private=Message(message_id=2,date=datetime.now(timezone.utc),chat=Chat(id=2,type='private'),from_user=user,text='تتر')
        callback=CallbackQuery(id='abc',from_user=user,chat_instance='x',message=group,data='r:abc')
        inline=InlineQuery(id='abc',from_user=user,query='تتر',offset='')
        gate=SponsorGate(lambda k,d='':'1' if k=='required_join' else d,lambda k,v:None,1,AsyncMock(),lambda uid:False)
        gate.check=AsyncMock(return_value=(False,[],True));gate.notify=AsyncMock()
        handler=AsyncMock()
        for event in (group,callback,inline):
            self.assertFalse(private_event(event))
            await gate(handler,event,{'bot':None})
        self.assertEqual(handler.await_count,3);gate.check.assert_not_awaited()
        self.assertTrue(private_event(private))
        await gate(handler,private,{'bot':None})
        gate.check.assert_awaited_once_with(None,2);gate.notify.assert_awaited_once()
        self.assertEqual(handler.await_count,3)
    async def test_channel_registration(self):
        from assets.sponsor_gate import channel_info
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(id=12)),get_chat=AsyncMock(return_value=SimpleNamespace(id=-100123456,title='Sponsor',type='channel',username='viperping')),get_chat_member=AsyncMock(return_value=SimpleNamespace(status='administrator')))
        result=await channel_info(bot,'@viperping')
        self.assertEqual(result['url'],'https://t.me/viperping')
        bot.get_chat_member.return_value=SimpleNamespace(status='member')
        with self.assertRaises(ValueError):await channel_info(bot,'@viperping')


class LocalHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def test_try_direct_and_yen_units(self):
        import time
        from unittest.mock import AsyncMock
        m=Market()
        try:
            now=time.time()
            row=dict(currency='IRT',unit='unit',unit_size=1,price=5820,high=5900,low=5810,timestamp=now,source='tgju')
            m.market_rows=AsyncMock(return_value={'TRY_IRR_FREE':row,'JPY_IRR_FREE':dict(row,unit_size=100,price=184300,high=185000,low=184000)})
            self.assertEqual((await m.rate('TRY','IRT')).rate,Decimal(5820))
            self.assertEqual((await m.rate('TRY','IRR')).high,Decimal(59000))
            self.assertEqual((await m.rate('JPY','IRT')).rate,Decimal(1843))
            self.assertEqual((await m.rate('IRT','TRY')).rate,Decimal(1)/Decimal(5820))
        finally:await m.close()
    async def test_daily_history_preserves_source_and_scale(self):
        import time
        from engine import Quote,with_chart_range
        from unittest.mock import AsyncMock
        m=Market()
        try:
            now=time.time()
            rows=[dict(t=now-i*86400,open=5800,high=5900,low=5700,close=5820,origin='source',quality=[]) for i in (4,3,2)]
            rows.append(dict(rows[-1],t=now-86400,origin='derived',quality=[]))
            m.get=AsyncMock(return_value=dict(meta=dict(symbol='TRY_IRR_FREE',currency='IRT',interval='1d',source='TGJU'),data=rows))
            q=Quote(Decimal(5820),'Iran Market Data',now)
            h=await m.chart('TRY','IRT',q)
            self.assertEqual(h.interval,'1D')
            self.assertEqual(len(h.candles),3)
            self.assertEqual(h.candles[-1].close,Decimal(5820))
            self.assertIsNone(with_chart_range(q,h).high)
            h=await m.chart('TRY','IRR',Quote(Decimal(58200),'Iran Market Data',now))
            self.assertEqual(h.candles[-1].close,Decimal(58200))
            self.assertIn('TRY_IRR_FREE.json',m.get.call_args.args[1])
        finally:await m.close()
    async def test_usdt_nobitex_daily_fallback(self):
        import time
        from unittest.mock import AsyncMock
        from engine import Quote
        m=Market()
        try:
            now=int(time.time())
            rows={'s':'ok','t':[now-3*86400,now-2*86400,now-86401],'o':[290000]*3,'h':[310000]*3,'l':[280000]*3,'c':[300000]*3}
            m.get=AsyncMock(side_effect=[{'s':'no_data'},rows])
            h=await m.chart('USDT','IRT',Quote(Decimal(300000),'Nobitex (last trade; fetched)',now))
            self.assertEqual((h.interval,h.period,h.source),('1D','daily','Nobitex'))
            self.assertEqual(h.candles[-1].close,Decimal(300000))
            self.assertEqual(m.get.call_args.args[2]['resolution'],'D')
        finally:await m.close()


class VerifiedChartUpgradeTests(unittest.TestCase):
    def test_change_prior_day_zero_and_missing(self):
        import time
        from engine import Quote,History,candle_rows,with_verified_change
        now=time.time()
        h=History(candle_rows([(now-3*86400,100,105,95,100),(now-2*86400,100,105,98,100)]),'1D','TGJU','daily')
        q=Quote(Decimal(110),'Iran Market Data / TGJU',now,0)
        out=with_verified_change(q,h)
        self.assertAlmostEqual(out.change,10)
        self.assertEqual(out.change_period,'prior daily close')
        self.assertEqual(with_verified_change(Quote(Decimal(100),q.source,now,0),h).change,0)
        self.assertIsNone(with_verified_change(q,History()).change)
        self.assertEqual(with_verified_change(Quote(Decimal(110),q.source,now,2),h).change,2)
    def test_volume_and_card(self):
        import time
        from engine import Quote,History,candle_rows
        from renderer import render
        from PIL import Image
        from io import BytesIO
        now=time.time()
        bars=candle_rows([(now-(25-i)*900,100+i,103+i,99+i,102+i,i+1) for i in range(25)])
        self.assertEqual(bars[-1].volume,Decimal(25))
        self.assertIsNone(candle_rows([(now,100,105,99,102,-1)])[0].volume)
        h=History(bars,'15m','fixture','available')
        q=Quote(Decimal(126),'fixture',now,2.0)
        im=Image.open(BytesIO(render('BTC','USD',q,h,extra=(('IRT',Quote(Decimal(37800000),'fixture',now)),))))
        self.assertEqual(im.size,(1800,1012))


class FixedSourcePriceTests(unittest.IsolatedAsyncioTestCase):
    async def test_shared_nobitex_snapshot_units_and_no_alternative(self):
        import time, asyncio
        from unittest.mock import AsyncMock
        m=Market()
        try:
            now=time.monotonic()
            data={'status':'ok','stats':{
                'usdt-rls':{'latest':'3000000','dayHigh':'3100000','dayLow':'2900000','dayChange':'2.1','isClosed':False},
                'btc-rls':{'latest':'140000000000','isClosed':False}}}
            async def get(key,url,params,ttl):
                self.assertEqual(params,{'dstCurrency':'rls'})
                self.assertIn('apiv2.nobitex.ir',url)
                m.cache[key]=(now,data);return data
            m.get=AsyncMock(side_effect=get)
            a,b,c=await asyncio.gather(m.cached_rate('USDT','IRT'),m.cached_rate('USDT','IRR'),m.cached_rate('IRT','USDT'))
            self.assertEqual(a.rate,Decimal(300000))
            self.assertEqual(b.rate,Decimal(3000000))
            self.assertEqual(a.high,Decimal(310000))
            self.assertEqual(a.ts,b.ts)
            self.assertEqual(c.rate,1/a.rate)
            self.assertEqual(m.get.await_count,1)
            btc=await m.cached_rate('BTC','IRT')
            self.assertEqual(btc.rate,Decimal(14000000000))
            self.assertEqual(btc.source,a.source)
            m.usd=AsyncMock(side_effect=AssertionError('no USD cross'))
            m.get=AsyncMock(side_effect=RuntimeError('offline'))
            m.wallex=AsyncMock(side_effect=ValueError('backup unavailable'))
            m.quotes.clear();m.cache.clear()
            for coin in ('USDT','BTC'):
                with self.assertRaises((ValueError,RuntimeError)):
                    await m.cached_rate(coin,'IRT')
            m.usd.assert_not_awaited()
            self.assertEqual(m.get.await_count,1)
        finally:await m.close()
    async def test_dollar_gold_fiat_no_automatic_fallback(self):
        import time
        from unittest.mock import AsyncMock
        m=Market()
        try:
            row=dict(currency='IRT',unit='unit',unit_size=1,price=290000,timestamp=time.time(),source='tgju')
            m.market_rows=AsyncMock(return_value={'USD_IRR_FREE':row,'TRY_IRR_FREE':dict(row,price=5800)})
            from engine import Quote
            m.dollar=AsyncMock(return_value=Quote(Decimal(290000),'Alanchand',time.time()))
            q=await m.cached_rate('USD','IRT')
            alias=await m.cached_rate('USD_FREE','IRT')
            self.assertEqual(alias,q)
            self.assertEqual(m.dollar.await_count,1)
            self.assertEqual(m.market_rows.await_count,0)
            self.assertEqual((await m.cached_rate('TRY','IRT')).rate,Decimal(5800))
            m.market_rows=AsyncMock(side_effect=RuntimeError('offline'))
            m.dollar=AsyncMock(side_effect=RuntimeError('offline'))
            m.usd=AsyncMock(side_effect=AssertionError('no fallback'))
            m.nob=AsyncMock(side_effect=AssertionError('no USDT fallback'))
            m.quotes.clear()
            for code in ('USD','TRY','GOLD18','EMAMI'):
                with self.assertRaises(RuntimeError):await m.cached_rate(code,'IRT')
            m.usd.assert_not_awaited();m.nob.assert_not_awaited()
        finally:await m.close()
    async def test_old_local_quote_rejected_and_usd_source_fixed(self):
        import time
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.market_rows=AsyncMock(return_value={'USD_IRR_FREE':dict(currency='IRT',unit='unit',unit_size=1,price=100000,timestamp=time.time()-91*60,source='tgju')})
            with self.assertRaises(ValueError):await m.local_fx('USD')
            m.get=AsyncMock(side_effect=RuntimeError('CoinGecko offline'))
            with self.assertRaises(RuntimeError):await m.rate('BTC','USD')
            self.assertEqual(m.get.await_count,1)
            self.assertIn('api.coingecko.com',m.get.call_args.args[1])
        finally:await m.close()

    async def test_upstream_market_source_cannot_switch(self):
        import time
        from unittest.mock import AsyncMock
        m=Market()
        try:
            row=dict(currency='IRT',unit='unit',unit_size=1,price=300000,timestamp=time.time(),source='other')
            m.market_rows=AsyncMock(return_value={'USD_IRR_FREE':row,'TRY_IRR_FREE':row,'COIN_EMAMI_IRR':dict(row,unit='coin')})
            for code in ('TRY','EMAMI'):
                with self.assertRaisesRegex(ValueError,'unexpected market source'):
                    await m.rate(code,'IRT')
        finally:await m.close()


class GoldMarketExpansionTests(unittest.IsolatedAsyncioTestCase):
    def test_gold_aliases(self):
        from engine import parse
        from assets.market_plus import smart_parse
        for text,code,n in [
            ('طلای ۲۴ عیار','GOLD24',1),('24 عیار','GOLD24',1),
            ('۲ گرم طلای ۲۴ عیار','GOLD24',2),('آب شده','MELTED',1),
            ('طلای آب‌شده','MELTED',1),('۳ مثقال آب شده','MELTED',3),
            ('آبشده نقدی','MELTED',1),('مثقال طلا','MESGHAL',1)]:
            req=parse(text)
            self.assertIsNotNone(req,text)
            self.assertEqual((req.base,req.amount),(code,Decimal(n)),text)
        self.assertEqual(parse('2 طلا 24 تومان').target,'IRT')
        terms,target=smart_parse('2 مثقال آب شده + 3 مثقال آبشده')
        self.assertEqual(target,'MELTED')
        self.assertEqual(sum(n for _,n,_ in terms),Decimal(5))
    async def test_fixed_native_rates_and_history(self):
        import time
        from unittest.mock import AsyncMock
        from engine import ASSETS
        m=Market()
        try:
            now=time.time()
            row=dict(currency='IRT',unit='gram',unit_size=1,price=113000000,high=114000000,low=112000000,timestamp=now,source='tgju')
            m.market_rows=AsyncMock(return_value={'GOLD_FUTURES':row,'GOLD_24K_IRR':dict(row,price=34500000,high=35000000,low=34000000)})
            self.assertEqual(ASSETS['MELTED'][4],'mesghal')
            self.assertEqual((await m.rate('MELTED','IRT')).rate,Decimal(113000000))
            self.assertEqual((await m.rate('MELTED','IRR')).rate,Decimal(1130000000))
            self.assertEqual((await m.rate('GOLD24','IRT')).rate,Decimal(34500000))
            data=[dict(t=now-i*86400,open=112000000,high=114000000,low=111000000,close=113000000,origin='source',quality=[]) for i in (3,2,1)]
            m.get=AsyncMock(return_value=dict(meta=dict(symbol='GOLD_FUTURES',currency='IRT',interval='1d',source='TGJU'),data=data))
            h=await m.chart('MELTED','IRT')
            self.assertTrue(h)
            self.assertEqual(h.candles[-1].close,Decimal(113000000))
            self.assertIn('GOLD_FUTURES.json',m.get.call_args.args[1])
            m.market_rows=AsyncMock(return_value={'GOLD_FUTURES':dict(row,source='other')})
            with self.assertRaises(ValueError):await m.rate('MELTED','IRT')
        finally:await m.close()


class LastRecordedMarketTests(unittest.IsolatedAsyncioTestCase):
    async def test_recently_checked_last_dollar_preserves_original_time(self):
        import time
        from unittest.mock import AsyncMock
        m=Market()
        try:
            now=time.time()
            row=dict(currency='IRT',unit='unit',unit_size=1,price=289500,source='tgju',
                     timestamp=now-12*3600,checked_at=now-1800,stale=False,quality=[])
            m.market_rows=AsyncMock(return_value={'EUR_IRR_FREE':row})
            q=await m.cached_rate('EUR','IRT')
            self.assertEqual(q.rate,Decimal(289500))
            self.assertEqual(q.ts,row['timestamp'])
            self.assertIn('last recorded; not live',q.source)
            self.assertEqual((await m.cached_rate('EUR','IRR')).rate,Decimal(2895000))
            self.assertIn('last recorded; not live',(await m.cached_rate('IRT','EUR')).source)
            from assets.market_plus import calculate
            result=await calculate(m,'2 یورو تومان')
            self.assertEqual(result['total'],'579,000')
            self.assertEqual(result['last_recorded_ts'],q.ts)
            for updates in (dict(stale=True),dict(checked_at=now-7200),dict(timestamp=now-73*3600),dict(quality=['spike']),dict(source='other')):
                m.market_rows.return_value={'EUR_IRR_FREE':dict(row,**updates)}
                m.quotes.clear()
                with self.assertRaises(ValueError):await m.cached_rate('EUR','IRT')
        finally:await m.close()


class AlanchandDollarAndConversionTests(unittest.IsolatedAsyncioTestCase):
    async def test_source_and_reciprocal(self):
        from engine import parse_alanchand_usd,Quote
        from unittest.mock import AsyncMock
        from zoneinfo import ZoneInfo
        import jdatetime,time
        now=time.time()
        dt=jdatetime.datetime.fromtimestamp(now,ZoneInfo('Asia/Tehran'))
        months='فروردین اردیبهشت خرداد تیر مرداد شهریور مهر آبان آذر دی بهمن اسفند'.split()
        page=f'<h1>قیمت دلار آمریکا</h1><p>به‌روزرسانی قیمت‌ها: {dt.hour:02}:{dt.minute:02} {dt.day} {months[dt.month-1]} {dt.year}</p><h2>قیمت فروش دلار آمریکا</h2><b>۲۹۵٬۶۵۰</b><p>۱ دلار آمریکا برابر است با ۲۹۵٬۶۵۰ تومان</p>'
        q=parse_alanchand_usd(page,now)
        self.assertEqual(q.rate,Decimal(295650))
        with self.assertRaises(ValueError):parse_alanchand_usd(page.replace('۲۹۵٬۶۵۰','۲۹۰٬۰۰۰',1),now)
        with self.assertRaises(ValueError):parse_alanchand_usd(page,now+73*3600)
        m=Market()
        try:
            m.get=AsyncMock(return_value=page)
            q=await m.cached_rate('USD','IRT')
            self.assertIn('Alanchand',q.source)
            self.assertEqual((await m.cached_rate('IRT','USD')).rate,1/q.rate)
            self.assertEqual((await m.cached_rate('USD','IRR')).rate,2956500)
            self.assertFalse(await m.chart('USD','IRT',q))
            self.assertEqual(m.get.await_count,1)
        finally:await m.close()
    async def test_amount_render_cache(self):
        from engine import fmt_rate,readable_unit_rate,Quote,Request,History
        from renderer import render_conversion
        from assets.market_plus import FastMarket
        from unittest.mock import AsyncMock,patch
        from io import BytesIO
        from PIL import Image
        import time
        q=Quote(Decimal(1)/Decimal(290000),'Alanchand',time.time())
        self.assertEqual(fmt_rate(readable_unit_rate('IRT','USD',q)[2]),'290,000')
        self.assertEqual(fmt_rate(Decimal('1.00025306')),'1.0002531')
        self.assertEqual(Image.open(BytesIO(render_conversion('IRT','USD',q,Decimal(1000000)))).size,(1800,1012))
        m=Market()
        try:
            m.cached_rate=AsyncMock(return_value=q);m.chart=AsyncMock(return_value=History())
            f=FastMarket(m,lambda:'Viper','/tmp/no-art.jpg')
            with patch('assets.market_plus.render',return_value=b'one'),patch('assets.market_plus.render_conversion',side_effect=lambda a,b,q,n,*args:str(n).encode()) as card:
                a=await f.get(Request(Decimal(1),'IRT','USD'))
                b=await f.get(Request(Decimal(1000000),'IRT','USD'))
                c=await f.get(Request(Decimal(2000000),'IRT','USD'))
                self.assertEqual((a[3],b[3],c[3]),(b'one',b'1000000',b'2000000'))
                self.assertEqual(await f.get(Request(Decimal(1000000),'IRT','USD')),b)
                self.assertEqual(card.call_count,2)
            await f.close()
        finally:await m.close()


class SplitMarketGridTests(unittest.IsolatedAsyncioTestCase):
    def test_reference_layout_and_pairs(self):
        from assets.market_plus import GRID_PAIRS,grid_image
        from engine import Quote,COINS
        from PIL import Image
        from io import BytesIO
        import time
        crypto=GRID_PAIRS['crypto'];iran=GRID_PAIRS['iran']
        self.assertEqual(tuple(a for a,b in crypto),('BTC','ETH','SOL','TON','LTC','XMR','XRP','BNB','TRX'))
        self.assertTrue(all(b=='USD' and a in COINS for a,b in crypto))
        self.assertFalse(any(a in COINS for a,b in iran))
        self.assertEqual(len(iran),12)
        for mode,pairs in GRID_PAIRS.items():
            q=Quote(Decimal('123456789.123'),'fixture',time.time(),-1.23)
            im=Image.open(BytesIO(grid_image(mode,[(pair,q if i%2 else None) for i,pair in enumerate(pairs)])))
            self.assertEqual(im.width,1800)
            self.assertGreater(im.height,1000)
    async def test_shortcuts_separate_and_cached(self):
        from assets.market_plus import FastMarket,GRID_PAIRS
        from engine import Quote
        from unittest.mock import AsyncMock,patch
        import importlib,time
        b=importlib.import_module('bot')
        self.assertEqual(b.shortcut_kind(' کریپتو '),'crypto')
        self.assertEqual(b.shortcut_kind('بازار'),'dashboard')
        self.assertIsNone(b.shortcut_kind('100 تتر'))
        with patch.object(b,'setting',return_value=''):
            self.assertEqual(b.dashboard_controls('crypto').inline_keyboard[0][0].callback_data,'plus:crypto')
        m=Market()
        try:
            m.cached_rate=AsyncMock(return_value=Quote(Decimal(5),'fixture',time.time(),1))
            f=FastMarket(m,lambda:'Viper','/tmp/no-art')
            with patch('assets.market_plus.grid_image',side_effect=lambda mode,rows:mode.encode()) as draw:
                a=await f.grid_data('crypto')
                c=await f.grid_data('iran')
                self.assertEqual(a[1],b'crypto')
                self.assertEqual(c[1],b'iran')
                self.assertEqual(await f.grid_data('crypto'),a)
                self.assertEqual(draw.call_count,2)
                self.assertEqual(m.cached_rate.await_count,sum(map(len,GRID_PAIRS.values())))
            f.clear();self.assertEqual(f.grids,{})
            await f.close()
        finally:await m.close()


class LuxuryCryptoTemplateTests(unittest.IsolatedAsyncioTestCase):
    def test_native_size_and_data_surface_clearing(self):
        from assets.market_plus import CRYPTO_ART_SIZE,CRYPTO_GRID,crypto_luxury_image
        from PIL import Image
        from pathlib import Path
        from io import BytesIO
        from tempfile import TemporaryDirectory
        from engine import Quote
        import time
        with TemporaryDirectory() as root:
            art=Path(root)/'crypto-luxury-template.jpg'
            Image.new('RGB',CRYPTO_ART_SIZE,'#aa0000').save(art,'JPEG')
            q=Quote(Decimal('46739.12'),'fixture',time.time(),-1.33)
            rows=[(pair,q if i%2 else None) for i,pair in enumerate(CRYPTO_GRID)]
            with Image.open(BytesIO(crypto_luxury_image(rows,art))) as im:
                self.assertEqual(im.size,CRYPTO_ART_SIZE)
                self.assertLess(im.getpixel((300,370))[0],80)
                self.assertGreater(im.getpixel((100,250))[0],100)
    async def test_uploaded_art_only_for_crypto(self):
        from assets.market_plus import FastMarket
        from engine import Quote
        from unittest.mock import AsyncMock,patch
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import time
        m=Market()
        try:
            m.cached_rate=AsyncMock(return_value=Quote(Decimal(5),'fixture',time.time(),1))
            with TemporaryDirectory() as root:
                f=FastMarket(m,lambda:'Viper',Path(root)/'dashboard-template.jpg')
                f.crypto_art.touch()
                with patch('assets.market_plus.crypto_luxury_image',return_value=b'luxury') as draw,patch('assets.market_plus.grid_image',return_value=b'iran'):
                    self.assertEqual((await f.grid_data('crypto'))[1],b'luxury')
                    self.assertEqual((await f.grid_data('iran'))[1],b'iran')
                    draw.assert_called_once()
                await f.close()
        finally:await m.close()


class PortableBackupTests(unittest.TestCase):
    def test_backup_live_wal_and_templates(self):
        import sqlite3,zipfile,json,os
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from assets.backup import create_backup,prepare_assets,backup_files
        with TemporaryDirectory() as work:
            root=Path(work);db=sqlite3.connect(root/'bot.sqlite3')
            try:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('CREATE TABLE settings(key TEXT,value TEXT)')
                db.execute("INSERT INTO settings VALUES ('brand','Viper')")
                db.commit()
                (root/'crypto-luxury-template.jpg').write_bytes(b'old-art')
                (root/'.env').write_text('BOT_TOKEN=secret')
                assets=prepare_assets(root)
                self.assertEqual((assets/'crypto-luxury-template.jpg').read_bytes(),b'old-art')
                self.assertFalse((root/'crypto-luxury-template.jpg').exists())
                (assets/'dashboard-template.jpg').write_bytes(b'old-market')
                path=create_backup(root)
                self.assertEqual(path.stat().st_mode & 0o777,0o600)
                self.assertEqual(backup_files(root),[path])
                with zipfile.ZipFile(path) as z:
                    self.assertEqual(set(z.namelist()),{'bot.sqlite3','assets/crypto-luxury-template.jpg','assets/dashboard-template.jpg','manifest.json'})
                    self.assertFalse(json.loads(z.read('manifest.json'))['credentials_included'])
                    copy=root/'restored.sqlite3';copy.write_bytes(z.read('bot.sqlite3'))
                restored=sqlite3.connect(copy)
                try:self.assertEqual(restored.execute('SELECT value FROM settings').fetchone()[0],'Viper')
                finally:restored.close()
            finally:db.close()
    def test_media_menu_buttons(self):
        import importlib
        b=importlib.import_module('bot')
        buttons=[x.callback_data for row in b.admin_home_controls().inline_keyboard for x in row]
        self.assertIn('plus:media',buttons)
        self.assertNotIn('plus:cryptoart',buttons)
        self.assertNotIn('plus:art',buttons)
        sub=[x.callback_data for row in b.media_controls().inline_keyboard for x in row]
        self.assertIn('plus:backupnew',sub)
        self.assertIn('plus:backuplatest',sub)


class LuxuryIranTemplateTests(unittest.IsolatedAsyncioTestCase):
    def test_exact_slots_and_native_dimensions(self):
        from assets.market_plus import IRAN_GRID,IRAN_ART_SIZE,iran_luxury_image
        from engine import Quote
        from PIL import Image
        from io import BytesIO
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import time
        self.assertEqual(tuple(a for a,_ in IRAN_GRID),('USD','EUR','TRY','GOLD18','GOLD24','MELTED','EMAMI','HALF','QUARTER','SILVER999','AED','BRENT'))
        with TemporaryDirectory() as root:
            art=Path(root)/'iran.jpg';Image.new('RGB',IRAN_ART_SIZE,'#aa0000').save(art)
            q=Quote(Decimal('123456789.12'),'fixture',time.time(),-1.23)
            rows=[(pair,q if i%2 else None) for i,pair in enumerate(IRAN_GRID)]
            with Image.open(BytesIO(iran_luxury_image(rows,art))) as im:
                self.assertEqual(im.size,IRAN_ART_SIZE)
                self.assertLess(im.getpixel((300,170))[0],80)
                self.assertGreater(im.getpixel((90,220))[0],100)
    async def test_uploaded_iran_art_separate_cache(self):
        from assets.market_plus import FastMarket
        from engine import Quote
        from unittest.mock import AsyncMock,patch
        from tempfile import TemporaryDirectory
        from pathlib import Path
        import time
        m=Market()
        try:
            m.cached_rate=AsyncMock(return_value=Quote(Decimal(5),'fixture',time.time(),1))
            with TemporaryDirectory() as root:
                f=FastMarket(m,lambda:'Viper',Path(root)/'dashboard-template.jpg')
                f.iran_art.touch()
                with patch('assets.market_plus.iran_luxury_image',return_value=b'iran-luxury') as draw,patch('assets.market_plus.grid_image',return_value=b'crypto'):
                    self.assertEqual((await f.grid_data('iran'))[1],b'iran-luxury')
                    self.assertEqual((await f.grid_data('crypto'))[1],b'crypto')
                    draw.assert_called_once()
                await f.close()
        finally:await m.close()
    def test_backup_contains_iran_art(self):
        import sqlite3,zipfile,importlib
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from assets.backup import prepare_assets,create_backup
        with TemporaryDirectory() as root:
            path=Path(root);db=sqlite3.connect(path/'bot.sqlite3')
            db.execute('CREATE TABLE settings(key TEXT,value TEXT)');db.commit();db.close()
            assets=prepare_assets(path);(assets/'iran-luxury-template.jpg').write_bytes(b'iran-art')
            with zipfile.ZipFile(create_backup(path)) as z:
                self.assertEqual(z.read('assets/iran-luxury-template.jpg'),b'iran-art')
        b=importlib.import_module('bot')
        self.assertIn('plus:iranart',[x.callback_data for row in b.media_controls().inline_keyboard for x in row])


class DashboardAppearanceTests(unittest.TestCase):
    def test_caption_cleanup_and_premium_offsets(self):
        import importlib, sqlite3,json
        from unittest.mock import patch
        b=importlib.import_module('bot')
        db=sqlite3.connect(':memory:')
        try:
            db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
            line='🕒 زمان و تغییرات بر اساس داده موجود هر منبع.\n'
            prefix='بازار\n'+line
            data={'text':prefix+'💎 اختصاصی','entities':[{'type':'custom_emoji','offset':len(prefix.encode('utf-16-le'))//2,'length':2,'custom_emoji_id':'123456789'}]}
            raw=json.dumps(data,ensure_ascii=False)
            with patch.object(b,'db',db):
                b.save('text_dashboard_caption',raw)
                b.save('caption_cleanup_v4','1')  # previously marked complete despite key collision
                b.migrate_dashboard_caption()
                result=json.loads(b.setting('text_dashboard_caption'))
                self.assertEqual(result['text'],'بازار\n💎 اختصاصی')
                self.assertEqual(result['entities'][0]['offset'],len('بازار\n'.encode('utf-16-le'))//2)
                self.assertEqual(result['entities'][0]['custom_emoji_id'],'123456789')
                self.assertEqual(b.setting('dashboard_caption_v1_backup'),raw)
                self.assertNotIn('زمان و تغییرات',b.FIELDS['dashboard_caption'][1])
                b.save('text_dashboard_caption',raw)
                b.migrate_dashboard_caption()
                self.assertEqual(b.setting('text_dashboard_caption'),raw)
        finally:db.close()
    def test_dashboard_button_scopes_premium(self):
        import importlib,json
        from unittest.mock import patch
        b=importlib.import_module('bot')
        spec=[dict(label='بروزرسانی',action='dashboard_refresh',row=1,emoji_id='123456789',fallback='💎')]
        with patch.object(b,'setting',side_effect=lambda k,d='':json.dumps(spec) if k=='buttons_crypto_dashboard' else d):
            button=b.dashboard_controls('crypto').inline_keyboard[0][0]
            self.assertEqual(button.callback_data,'plus:crypto')
            self.assertEqual(button.icon_custom_emoji_id,'123456789')
            plain=b.dashboard_controls('crypto',False).inline_keyboard[0][0]
            self.assertEqual(plain.text,'💎 بروزرسانی')
            self.assertIsNone(plain.icon_custom_emoji_id)
            self.assertTrue(b.valid_action('dashboard_refresh','iran_dashboard'))
            self.assertFalse(b.valid_action('dashboard_refresh','quote'))


class SilverAndCaptionRegressionTests(unittest.IsolatedAsyncioTestCase):
    async def test_silver_last_recorded_only_if_recently_checked(self):
        import time
        from unittest.mock import AsyncMock
        m=Market()
        try:
            now=time.time()
            row=dict(currency='IRT',unit='gram',unit_size=1,price=437800,source='tgju',
                     timestamp=now-4*86400,checked_at=now-1800,stale=False,quality=[])
            m.market_rows=AsyncMock(return_value={'SILVER_999_IRR':row,'SILVER_925_IRR':dict(row,price=404961),'GOLD_18K_IRR':row})
            q=await m.rate('SILVER999','IRT')
            self.assertEqual(q.rate,Decimal(437800))
            self.assertEqual(q.ts,row['timestamp'])
            self.assertIn('last recorded; not live',q.source)
            self.assertEqual((await m.rate('SILVER999','IRR')).rate,Decimal(4378000))
            self.assertEqual((await m.rate('SILVER925','IRT')).rate,Decimal(404961))
            with self.assertRaises(ValueError):await m.rate('GOLD18','IRT')
            for update in (dict(stale=True),dict(checked_at=now-7200),dict(timestamp=now-8*86400),dict(quality=['spike']),dict(source='other'),dict(unit='unit')):
                m.market_rows.return_value={'SILVER_999_IRR':dict(row,**update)}
                with self.assertRaises(ValueError):await m.rate('SILVER999','IRT')
        finally:await m.close()
    def test_restored_caption_cannot_show_obsolete_line(self):
        import importlib,json
        from unittest.mock import patch
        b=importlib.import_module('bot')
        data={'text':'بازار\n🕒 زمان و تغییرات بر اساس داده موجود هر منبع.\nمتن دلخواه','entities':[]}
        with patch.object(b,'setting',side_effect=lambda k,d='':json.dumps(data,ensure_ascii=False) if k=='text_dashboard_caption' else d):
            self.assertEqual(b.tmpl('dashboard_caption'),'بازار\nمتن دلخواه')
            self.assertEqual(b.tmpl('dashboard_caption',premium=False),'بازار\nمتن دلخواه')


class ObsoleteCaptionDeliveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_old_captions_removed_from_both_photo_modes_and_channel(self):
        import importlib,json
        from types import SimpleNamespace
        from unittest.mock import patch,AsyncMock
        b=importlib.import_module('bot')
        old='عنوان دلخواه\n🕒 زمان و \u2067تغییرات\u2069 بر اساس داده موجود هر منبع.\nمتن دیگر'
        raw=json.dumps({'text':old,'entities':[]},ensure_ascii=False)
        settings={'text_'+k:raw for k in b.CAPTION_KEYS}
        m=SimpleNamespace(chat=SimpleNamespace(type='group'),bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='examplebot'))),answer_photo=AsyncMock(return_value=SimpleNamespace(photo=[])))
        with patch.object(b,'setting',side_effect=lambda k,d='':settings.get(k,d)), \
             patch.object(b.fast_market,'grid_data',AsyncMock(return_value=([],b'fixture'))), \
             patch.object(b.fast_market,'photo',return_value=None):
            for mode in ('iran','crypto'):
                await b.send_market_dashboard(m,mode)
                self.assertEqual(m.answer_photo.call_args.kwargs['caption'],'عنوان دلخواه\nمتن دیگر')
                rows=m.answer_photo.call_args.kwargs['reply_markup'].inline_keyboard
                self.assertEqual(rows[1][0].url,'https://t.me/examplebot?startgroup=true')
            for key in b.CAPTION_KEYS:
                for premium in (True,False):
                    self.assertEqual(b.tmpl(key,premium=premium),'عنوان دلخواه\nمتن دیگر')


class DateShortcutTests(unittest.IsolatedAsyncioTestCase):
    def test_calendar_and_year_progress(self):
        import importlib
        from datetime import datetime, timezone
        from zoneinfo import ZoneInfo
        b=importlib.import_module('bot')
        info=b.date_snapshot(datetime(2026,12,13,11,39,tzinfo=timezone.utc))
        self.assertEqual(info['local_time'],'15:09')
        self.assertEqual(info['jalali_date'],'یکشنبه 22 آذر 1405')
        self.assertEqual(info['gregorian_date'],'Sunday - 13 December 2026')
        self.assertEqual((info['passed_days'],info['remaining_days']),('268','97'))
        self.assertEqual((info['passed_pct'],info['remaining_pct']),('73.42','26.58'))
        import jdatetime
        for year in (1403,1404,1405):
            first=jdatetime.date(year,1,1).togregorian()
            following=jdatetime.date(year+1,1,1).togregorian()
            from datetime import timedelta
            total=(following-first).days
            for day,passed,remaining in ((first,1,total-1),(following-timedelta(days=1),total,0)):
                d=b.date_snapshot(datetime(day.year,day.month,day.day,12,tzinfo=ZoneInfo('Asia/Tehran')))
                self.assertEqual((int(d['passed_days']),int(d['remaining_days'])),(passed,remaining))
        self.assertEqual(b.date_snapshot(datetime(2026,12,13,21,tzinfo=timezone.utc))['local_time'],'00:30')

    async def test_date_shortcut_dispatch(self):
        import importlib
        from unittest.mock import patch,AsyncMock
        from types import SimpleNamespace
        b=importlib.import_module('bot')
        for s in ('تاریخ',' تاریخ ','ساعت','تاریخ و ساعت','DATE'):
            self.assertEqual(b.shortcut_kind(s),'date')
        self.assertIsNone(b.shortcut_kind('تاریخ خرید دلار'))
        m=SimpleNamespace(text='تاریخ',from_user=SimpleNamespace(id=2,is_bot=False))
        with patch.object(b,'capture_market_ui',AsyncMock(return_value=False)),patch.object(b,'capture_text',AsyncMock(return_value=False)),patch.object(b,'run_shortcut',AsyncMock()) as run,patch.object(b,'parse',side_effect=AssertionError('date should not parse')):
            await b.quote_message(m,None)
            run.assert_awaited_once_with(m,2,'date')
        with patch.object(b,'setting',return_value=''),patch.object(b,'allowed',return_value=True),patch.object(b,'track'),patch.object(b,'send_date_card',AsyncMock()) as send:
            await b.run_shortcut(m,2,'date')
            send.assert_awaited_once_with(m)

    async def test_date_card_premium_fallback(self):
        import importlib
        from unittest.mock import patch,AsyncMock
        from types import SimpleNamespace
        from aiogram.exceptions import TelegramBadRequest
        from aiogram.methods import SendMessage
        b=importlib.import_module('bot')
        error=TelegramBadRequest(method=SendMessage(chat_id=1,text='test'),message='emoji unavailable')
        m=SimpleNamespace(bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='examplebot'))),reply=AsyncMock(side_effect=[error,None]))
        with patch.object(b,'setting',side_effect=lambda key,default='': '12345' if key in ('emoji_time','emoji_brand') else default):
            await b.send_date_card(m)
        first,last=m.reply.call_args_list
        self.assertIn('tg-emoji',first.args[0])
        self.assertNotIn('tg-emoji',last.args[0])
        self.assertIn('ساعت و تاریخ',last.args[0])
        self.assertIn('روزهای باقی‌مانده',last.args[0])
        self.assertNotIn('{local_time}',last.args[0])
        urls=[v.url for row in last.kwargs['reply_markup'].inline_keyboard for v in row]
        self.assertIn('https://t.me/examplebot?startgroup=true',urls)


class EnglishTickerRegressionTests(unittest.IsolatedAsyncioTestCase):
    def test_usd_spellings_and_canonical_priority(self):
        from engine import ALIASES
        from unittest.mock import patch
        expected=Request(Decimal(1),'USD')
        for s in ('usd','USD','Usd',' دلار ','دلار آمریکا','\u200eusd\u200f','ＵＳＤ','$USD','u\u200bsd','USD?','قیمت USD'):
            self.assertEqual(parse(s),expected,s)
        self.assertEqual(parse('100 USD to IRT'),Request(Decimal(100),'USD','IRT'))
        self.assertEqual(parse('1 دلار BTC'),Request(Decimal(1),'USD','BTC'))
        self.assertEqual(parse('12 usdt'),Request(Decimal(12),'USDT'))
        with patch.dict(ALIASES,{'usd':'USDT','irt':'BTC'}):
            self.assertEqual(parse('usd'),expected)
            self.assertEqual(parse('100 usd irt'),Request(Decimal(100),'USD','IRT'))

    async def test_usd_and_persian_dollar_dispatch_same_request(self):
        import importlib
        from unittest.mock import patch,AsyncMock
        from types import SimpleNamespace
        b=importlib.import_module('bot')
        with patch.object(b,'capture_market_ui',AsyncMock(return_value=False)),patch.object(b,'capture_text',AsyncMock(return_value=False)),patch.object(b,'setting',return_value=''),patch.object(b,'allowed',return_value=True),patch.object(b,'track'),patch.object(b,'send_quote',AsyncMock()) as send:
            for value in ('usd','USD','دلار','تتر'):
                m=SimpleNamespace(text=value,from_user=SimpleNamespace(id=2,is_bot=False))
                await b.quote_message(m,None)
            self.assertEqual([x.args[2].base for x in send.await_args_list],['USD','USD','USD','USDT'])


class FinancialCardColorTests(unittest.TestCase):
    def test_high_low_color_tiles_with_and_without_history(self):
        from renderer import render, HIGH_STYLE, LOW_STYLE, rgb
        from engine import Quote, History, candle_rows
        from PIL import Image
        from io import BytesIO
        import time
        now=time.time()
        q=Quote(Decimal('293569'),'fixture',now,9.12,Decimal('308500'),Decimal('266200'))
        h=History(candle_rows([(now-3600,269024,300000,266200,290000),(now-1800,290000,308500,280000,293569)]),'30m','fixture','available')
        def check(image,point,style):
            actual=image.getpixel(point)
            self.assertTrue(all(abs(a-b)<=15 for a,b in zip(actual,rgb(style[1]))),(point,actual,style))
        im=Image.open(BytesIO(render('USDT','IRT',q,h))).convert('RGB')
        check(im,(125,430),HIGH_STYLE)
        check(im,(398,430),LOW_STYLE)
        im=Image.open(BytesIO(render('USDT','IRT',q,History()))).convert('RGB')
        check(im,(680,657),HIGH_STYLE)
        check(im,(936,657),LOW_STYLE)


class RollingDayCardTests(unittest.IsolatedAsyncioTestCase):
    def test_strict_window_and_range(self):
        from engine import Quote, History, candle_rows, recent_history, card_range_24h
        now=1800000000
        rows=[(now-48*3600,206698,270000,206698,269000),
              (now-3600,290000,295000,289000,293000),
              (now-1800,293000,296000,292000,294000),
              (now+900,100000,100000,100000,100000)]
        bars=candle_rows(rows)
        h=recent_history(History(bars,'15m','Nobitex','available'),now)
        self.assertEqual(len(h.candles),2)
        self.assertEqual(min(c.low for c in h.candles),Decimal(289000))
        self.assertFalse(recent_history(History(bars,'1D','TGJU','daily'),now))
        q=Quote(Decimal(294000),'Nobitex',now,-.34,Decimal(300000),Decimal(288000),'24h')
        self.assertEqual(card_range_24h(q,h),q)
        q2=Quote(Decimal(294000),'TGJU',now,None,Decimal(308499),Decimal(206698),'market session')
        self.assertIsNone(card_range_24h(q2,h).low)

    async def test_no_daily_fallback_for_default_card_mode(self):
        from unittest.mock import AsyncMock
        from engine import History,Quote
        import time
        m=Market()
        try:
            q=Quote(Decimal(294000),'Nobitex',time.time(),None,None,None,'24h')
            m.nob_history=AsyncMock(return_value=History())
            m.wallex_history=AsyncMock(return_value=History())
            m.iran_daily=AsyncMock(side_effect=AssertionError('daily fallback forbidden'))
            self.assertFalse(await m.chart('USDT','IRT',q,interval='24H'))
            self.assertEqual([x.args[-1] for x in m.nob_history.await_args_list],['15','60'])
            m.iran_daily.assert_not_awaited()
            self.assertFalse(await m.chart('TRY','IRT',interval='24H'))
            m.iran_daily.assert_not_awaited()
        finally:await m.close()

    async def test_card_rejects_daily_history_even_if_provider_returns_it(self):
        import time
        from unittest.mock import AsyncMock,patch
        from engine import Quote,History,candle_rows
        from assets.market_plus import FastMarket
        now=time.time()
        q=Quote(Decimal(293800),'Nobitex',now,-.34,Decimal(299000),Decimal(290000),'24h')
        h=History(candle_rows([(now-3*86400,206698,270000,206698,269000),(now-86400,269000,295000,268000,293000)]),'1D','TGJU','daily')
        m=Market();f=FastMarket(m,lambda:'Viper','/tmp/no-art')
        try:
            m.cached_rate=AsyncMock(return_value=q)
            m.chart=AsyncMock(return_value=h)
            with patch('assets.market_plus.render',return_value=b'card') as render:
                _,out,_,_=await f.get(Request(Decimal(1),'USDT','IRT'))
                self.assertEqual(out.low,Decimal(290000))
                self.assertFalse(render.call_args.args[3])
                self.assertEqual(m.chart.call_args.kwargs['interval'],'24H')
        finally:await f.close();await m.close()


class ReliableQuoteTests(unittest.IsolatedAsyncioTestCase):
    async def test_backup_direct_market_units_and_source(self):
        import httpx,time
        from unittest.mock import AsyncMock
        from engine import Quote
        m=Market()
        try:
            m.nob=AsyncMock(side_effect=httpx.ConnectError('offline'))
            m.get=AsyncMock(return_value={'success':True,'result':{'symbols':{'USDTTMN':{
                'baseAsset':'USDT','quoteAsset':'TMN','stats':{'lastPrice':'293800','24h_volume':'100',
                '24h_highPrice':'296115','24h_lowPrice':'290318','24h_ch':-.34}}}}})
            q=await m.cached_rate('USDT','IRT')
            self.assertEqual((q.rate,q.high,q.low),(Decimal(293800),Decimal(296115),Decimal(290318)))
            self.assertIn('Wallex (backup',q.source)
            self.assertEqual((await m.cached_rate('USDT','IRR')).rate,Decimal(2938000))
            m.dollar=AsyncMock(side_effect=httpx.ConnectError('offline'))
            m.local_fx=AsyncMock(return_value=Quote(Decimal(294000),'Iran Market Data / TGJU',time.time(),period='market session'))
            dollar=await m.cached_rate('USD','IRT')
            self.assertIn('backup',dollar.source)
            self.assertEqual(dollar.rate,Decimal(294000))
            m.local_fx.assert_awaited_once_with('USD')
            # No backup call when the primary is healthy.
            m.quotes.clear()
            m.dollar=AsyncMock(return_value=Quote(Decimal(295000),'Alanchand',time.time()))
            self.assertEqual((await m.cached_rate('USD','IRT')).rate,Decimal(295000))
            self.assertEqual(m.local_fx.await_count,1)
        finally:await m.close()

    async def test_temporary_outage_preserves_original_timestamp(self):
        import time,httpx
        from unittest.mock import AsyncMock
        from engine import Quote
        m=Market()
        try:
            q=Quote(Decimal(293800),'Nobitex',time.time()-50,-.34,Decimal(296115),Decimal(290318),'24h')
            m.quotes['USDT','IRT']=(time.monotonic()-60,q)
            m.rate=AsyncMock(side_effect=httpx.ConnectError('offline'))
            last=await m.cached_rate('USDT','IRT')
            self.assertEqual((last.rate,last.ts),(q.rate,q.ts))
            self.assertIn('last recorded; not live',last.source)
            self.assertIsNone(last.high)
            self.assertIsNone(last.change)
            m.quote_failures.clear()
            m.quotes['USDT','IRT']=(time.monotonic()-60,Quote(q.rate,q.source,time.time()-901))
            with self.assertRaises(httpx.ConnectError):await m.cached_rate('USDT','IRT')
        finally:await m.close()

    async def test_premium_packages(self):
        import bot as b
        rows=[f'<label><input name="months" value="{n}"><div class="tm-value icon-ton">{n}<span class="mini-frac">.34</span></div><div class="tm-radio-desc">&#036;{n}.99</div></label>' for n in (12,6,3)]
        self.assertEqual(b.parse_premium(''.join(rows))[3],(Decimal('3.99'),Decimal('3.34')))
        for page in (rows[0],''.join(rows*2),''.join(rows).replace('3.99','0.00')):
            with self.assertRaises(ValueError):b.parse_premium(page)
        for word in ('پریمیوم','پرمیوم','Telegram Premium','/premium'):
            self.assertTrue(b.premium_request(word))
        self.assertFalse(b.premium_request('premium service'))

    async def test_premium_html_and_custom_emoji_retry(self):
        import bot as b
        from types import SimpleNamespace
        from unittest.mock import AsyncMock,patch
        plans={n:(Decimal('10.00'),Decimal('12.34')) for n in (3,6,12)}
        m=SimpleNamespace(reply=AsyncMock(side_effect=[b.TelegramBadRequest(method=None,message='invalid emoji'),None]))
        with patch.object(b,'asset_icon',return_value='<tg-emoji emoji-id="123">💵</tg-emoji>'),patch.object(b,'premium_plans',AsyncMock(return_value=plans)),patch.object(b.market,'cached_rate',AsyncMock(return_value=None)),patch.object(b,'optional_quote_footer',AsyncMock(return_value=None)):
            await b.send_premium(m)
        first,retry=m.reply.await_args_list
        for call in (first,retry):
            self.assertEqual(call.kwargs['parse_mode'],'HTML')
            self.assertIn('<b>Telegram Premium</b>',call.args[0])
            self.assertNotIn('Fragment',call.args[0])
        self.assertIn('<tg-emoji',first.args[0])
        self.assertNotIn('tg-emoji',retry.args[0])
        self.assertIn('💵',retry.args[0])

    async def test_premium_with_and_without_cash(self):
        import bot as b
        from unittest.mock import AsyncMock,patch
        from types import SimpleNamespace
        from engine import Quote
        plans={n:(Decimal('10.00'),Decimal('12.34')) for n in (3,6,12)}
        for cash,expected in [(None,'—'),(Quote(Decimal('200000'),'cash',1),'2,000,000')]:
            m=SimpleNamespace(reply=AsyncMock())
            with patch.object(b,'setting',return_value=''),patch.object(b,'premium_plans',AsyncMock(return_value=plans)),patch.object(b.market,'cached_rate',AsyncMock(return_value=cash)),patch.object(b,'optional_quote_footer',AsyncMock(return_value=None)):
                await b.send_premium(m)
            body=m.reply.await_args.args[0]
            self.assertIn(expected,body)
            self.assertEqual(body.count('12.34'),3)
            self.assertNotIn(b.PREMIUM_URL,body)

    async def test_pair_replies_without_rendering_and_keeps_footer(self):
        import bot as b,time
        from unittest.mock import AsyncMock,patch
        from types import SimpleNamespace
        from engine import Quote
        m=SimpleNamespace(reply=AsyncMock(),bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='examplebot'))))
        async def rate(base,target):
            return Quote(Decimal({'IRT':'293800','USD':'0.9994'}[target]),'market',time.time())
        with patch.object(b,'setting',side_effect=lambda k,d='':d),patch.object(b.market,'cached_rate',rate),patch.object(b,'produce',AsyncMock()) as render:
            await b.send_quote(m,None,parse('1 USDT IRT'))
            render.assert_not_awaited()
            m.reply.assert_awaited_once()
            self.assertIn('293,800',m.reply.await_args.args[0])
            self.assertIn('0.9994',m.reply.await_args.args[0])
            self.assertEqual(m.reply.await_args.kwargs['reply_markup'].inline_keyboard[1][0].url,'https://t.me/examplebot?startgroup=true')

    async def test_pair_survives_closed_settings_database(self):
        import bot as b,sqlite3
        from unittest.mock import AsyncMock,patch
        from types import SimpleNamespace
        m=SimpleNamespace(reply=AsyncMock(),bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='examplebot'))))
        values=('IRT',Decimal(293800),[('USD',Decimal('0.9994'))])
        with patch.object(b,'conversion_values',AsyncMock(return_value=values)) as rates,patch.object(b,'setting',side_effect=sqlite3.ProgrammingError('closed database')):
            await b.send_quote(m,None,parse('1 USDT IRT'))
            rates.assert_awaited_once()
            m.reply.assert_awaited_once()
            self.assertIn('293,800',m.reply.await_args.args[0])
            self.assertIn('0.9994',m.reply.await_args.args[0])
            self.assertIsNone(m.reply.await_args.kwargs.get('reply_markup'))

    async def test_render_failure_still_replies_with_price(self):
        import importlib,time
        from unittest.mock import AsyncMock,patch
        from types import SimpleNamespace
        from engine import Quote
        b=importlib.import_module('bot')
        q=Quote(Decimal(293800),'Nobitex',time.time(),period='24h')
        m=SimpleNamespace(reply=AsyncMock(),bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='examplebot'))))
        req=Request(Decimal(1),'USDT')
        with patch.object(b,'setting',side_effect=lambda k,d='':d),patch.object(b,'produce',AsyncMock(side_effect=OSError('image unavailable'))),patch.object(b,'snapshot',AsyncMock(return_value=('IRT',q,[]))),patch.object(b,'caption',return_value='293,800 toman'),patch.object(b,'public_send',AsyncMock()) as err:
            await b.send_quote(m,None,req)
            self.assertEqual(m.reply.await_count,1)
            self.assertEqual(m.reply.await_args.args,('293,800 toman',))
            self.assertEqual(m.reply.await_args.kwargs['parse_mode'],'HTML')
            self.assertEqual(m.reply.await_args.kwargs['reply_markup'].inline_keyboard[1][0].url,'https://t.me/examplebot?startgroup=true')
            err.assert_not_awaited()


    async def test_text_quote_survives_unavailable_button_database(self):
        import importlib,time,sqlite3
        from unittest.mock import AsyncMock,patch
        from types import SimpleNamespace
        from engine import Quote
        b=importlib.import_module('bot')
        q=Quote(Decimal(293800),'Nobitex',time.time(),period='24h')
        m=SimpleNamespace(reply=AsyncMock(),bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='examplebot'))))
        req=Request(Decimal(1),'USDT')
        with patch.object(b,'produce',AsyncMock(side_effect=OSError('image unavailable'))),patch.object(b,'snapshot',AsyncMock(return_value=('IRT',q,[]))),patch.object(b,'setting',side_effect=sqlite3.ProgrammingError('closed database')),patch.object(b,'public_send',AsyncMock()) as err:
            await b.send_quote(m,None,req)
            self.assertEqual(m.reply.await_count,1)
            self.assertIn('293,800',m.reply.await_args.args[0])
            self.assertIsNone(m.reply.await_args.kwargs.get('reply_markup'))
            err.assert_not_awaited()


class SharedButtonsAndAssetPickerTests(unittest.IsolatedAsyncioTestCase):
    def test_footer_order_dedup_and_saved_styles(self):
        import importlib,json
        from unittest.mock import patch
        from aiogram.types import InlineKeyboardMarkup,InlineKeyboardButton
        b=importlib.import_module('bot')
        sponsor='https://t.me/viperping'
        group='https://t.me/examplebot?startgroup=true'
        specs=[dict(label='VIP Sponsor',action='sponsor',row=9,style='danger',emoji_id='12345',fallback='🐍'),
               dict(label='Add me',action='group',row=1,style='success')]
        common=[dict(label='Market home',action='cb:w:market',original_label='بازگشت',row=1,style='primary',edited=True)]
        values={'buttons_global':json.dumps(specs),'buttons_common':json.dumps(common),'sponsor':sponsor}
        old=InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text='old',url=sponsor),InlineKeyboardButton(text='old group',url=group)],[InlineKeyboardButton(text='بازگشت',callback_data='w:market')]])
        with patch.object(b,'setting',side_effect=lambda k,d='':values.get(k,d)):
            kb=b.global_button_markup(old,'examplebot')
            rows=kb.inline_keyboard
            self.assertEqual(len(rows),3)
            self.assertEqual((rows[0][0].url,rows[1][0].url),(sponsor,group))
            self.assertEqual((rows[0][0].style,rows[1][0].style),('danger','success'))
            self.assertEqual(rows[0][0].icon_custom_emoji_id,'12345')
            self.assertEqual(rows[2][0].text,'Market home')
            self.assertEqual(rows[2][0].callback_data,'w:market')
            self.assertEqual(b.global_button_markup(kb,'examplebot'),kb)
            fallback=b.global_button_markup(old,'examplebot',False)
            self.assertIsNone(fallback.inline_keyboard[0][0].icon_custom_emoji_id)

    async def test_middleware_only_keeps_explicit_feature_footer(self):
        import importlib
        from unittest.mock import AsyncMock,patch
        from types import SimpleNamespace
        from aiogram.methods import SendMessage
        b=importlib.import_module('bot')
        bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='examplebot')))
        send=AsyncMock()
        method=SendMessage(chat_id=22,text='menu')
        with patch.object(b,'setting',side_effect=lambda k,d='':d):
            token=b.public_response_context.set(True)
            try:
                await b.public_response_markup(send,bot,method)
                self.assertIsNone(send.await_args.args[1].reply_markup)
                nav=method.model_copy(update={'reply_markup':b.market_menu()})
                await b.public_response_markup(send,bot,nav)
                self.assertFalse(any(x.url for row in send.await_args.args[1].reply_markup.inline_keyboard for x in row))
                result=method.model_copy(update={'text':'price','reply_markup':b.keyboard('abc','examplebot')})
                await b.public_response_markup(send,bot,result)
                rows=send.await_args.args[1].reply_markup.inline_keyboard
                self.assertIn('viperping',rows[0][0].url)
                self.assertEqual(rows[1][0].url,'https://t.me/examplebot?startgroup=true')
                self.assertEqual(rows[2][0].callback_data,'r:abc')
                welcome=b.welcome_keyboard('examplebot')
                self.assertFalse(any(x.url for row in welcome.inline_keyboard for x in row))
            finally:b.public_response_context.reset(token)
            send.reset_mock()
            await b.public_response_markup(send,bot,method)
            self.assertIsNone(send.await_args.args[1].reply_markup)

    def test_asset_categories_cover_registry_and_pagination(self):
        import importlib,json
        from unittest.mock import patch
        b=importlib.import_module('bot')
        values={'asset_emoji_USDT':json.dumps({'id':'12345','fallback':'💎'})}
        with patch.object(b,'setting',side_effect=lambda k,d='':values.get(k,d)),patch.dict(b.COINS,{'TESTCOIN':('test-coin','')}):
            groups=b.asset_groups()
            found=set().union(*(set(groups[k]) for k in ('fiat','crypto','market','other')))
            expected={c for c in set(b.FIAT)|set(b.COINS)|set(b.ASSETS)|{b.STARS_CODE} if b.known_code(c)}
            self.assertEqual(found,expected)
            self.assertIn('TESTCOIN',groups['crypto'])
            self.assertIn('USD',groups['fiat'])
            self.assertEqual(groups['saved'],['USDT'])
            page=groups['crypto'].index('USDT')//b.ASSET_PAGE_SIZE
            _,kb=b.asset_page('crypto',page)
            buttons=[x for row in kb.inline_keyboard for x in row]
            item=next(x for x in buttons if x.callback_data.startswith('txt:assetpick:USDT:'))
            self.assertEqual(item.icon_custom_emoji_id,'12345')
            self.assertIn('✅',item.text)
            self.assertTrue(all(len(x.callback_data.encode())<=64 for x in buttons))
            _,last=b.asset_page('crypto',999999)
            self.assertLessEqual(len(last.inline_keyboard),b.ASSET_PAGE_SIZE+2)

    async def test_picker_preserves_return_page(self):
        import importlib
        from unittest.mock import AsyncMock,patch
        from types import SimpleNamespace
        b=importlib.import_module('bot')
        m=SimpleNamespace(answer=AsyncMock())
        with patch.object(b,'setting',side_effect=lambda k,d='':d),patch.object(b,'text_edit',{}):
            await b.choose_asset_emoji(m,'USDT','crypto',2)
            self.assertEqual(b.text_edit['stage'],'asset_input')
            self.assertEqual(b.text_edit['code'],'USDT')
            self.assertEqual(b.text_edit['asset_page'],2)
            self.assertEqual(b.text_edit['asset_group'],'crypto')


class FeatureOnlyFooterTests(unittest.IsolatedAsyncioTestCase):
    async def test_result_and_error_with_same_scope(self):
        import importlib
        from types import SimpleNamespace
        from unittest.mock import AsyncMock,patch
        b=importlib.import_module('bot')
        m=SimpleNamespace(bot=SimpleNamespace(me=AsyncMock(return_value=SimpleNamespace(username='examplebot'))),answer=AsyncMock())
        with patch.object(b,'setting',side_effect=lambda k,d='':d):
            await b.public_send(m,'nft_error',scope='nft',slug='PlushPepe-123')
            urls=[x.url for row in m.answer.await_args.kwargs['reply_markup'].inline_keyboard for x in row]
            self.assertEqual(urls,['https://t.me/nft/PlushPepe-123'])
            await b.public_send(m,'nft','result',scope='nft',slug='PlushPepe-123',result=True)
            urls=[x.url for row in m.answer.await_args.kwargs['reply_markup'].inline_keyboard for x in row]
            self.assertEqual(urls[:2],['https://t.me/viperping','https://t.me/examplebot?startgroup=true'])
            await b.public_send(m,'quote_error')
            self.assertIsNone(m.answer.await_args.kwargs['reply_markup'])


class IntradayChartRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_wallex_hourly_fallback_preserves_toman_and_rolling_window(self):
        import time
        from engine import Quote,History
        from unittest.mock import AsyncMock
        m=Market()
        try:
            now=int(time.time())
            hour=now//3600*3600
            stamps=[hour-48*3600,hour-7200,hour-3600,hour]
            data={'s':'ok','t':stamps,'o':[206698,290000,291000,292000],
                  'h':[207000,292000,293000,293000],'l':[206000,289000,290000,291000],
                  'c':[206900,291000,292000,292500],'v':[5,10,12,1]}
            m.nob_history=AsyncMock(return_value=History())
            m.get=AsyncMock(return_value=data)
            q=Quote(Decimal(292000),'Nobitex',now,period='24h')
            h=await m.chart('USDT','IRT',q,interval='24H')
            self.assertEqual((h.source,h.interval),('Wallex','1H'))
            self.assertEqual([x.ts for x in h.candles],stamps[1:3])
            self.assertEqual(min(x.low for x in h.candles),Decimal(289000))
            self.assertEqual(m.get.call_args.args[2]['symbol'],'USDTTMN')
            self.assertEqual(m.get.call_args.args[2]['resolution'],'60')
            self.assertEqual(q.source,'Nobitex')
            self.assertEqual((await m.wallex_history('USDT','IRR')).candles[-1].close,Decimal(2920000))
            m.nob_history.reset_mock()
            await m.chart('USDT','IRT',Quote(q.rate,'Wallex (backup)',now),interval='24H')
            m.nob_history.assert_not_awaited()
        finally:await m.close()

    async def test_cold_crypto_history_is_not_dropped_after_650ms(self):
        import asyncio,time
        from unittest.mock import AsyncMock,patch
        from engine import Quote,History,candle_rows
        from assets.market_plus import FastMarket
        now=time.time();q=Quote(Decimal(292000),'Nobitex',now)
        h=History(candle_rows([(now-3600,290000,292000,289000,291000),
                               (now-1800,291000,293000,290000,292000)]),'15m','Nobitex','available')
        m=Market();f=FastMarket(m,lambda:'Viper','/tmp/no-art')
        async def slower(*args,**kwargs):
            await asyncio.sleep(.8)
            return h
        try:
            m.cached_rate=AsyncMock(return_value=q)
            m.chart=AsyncMock(side_effect=slower)
            with patch('assets.market_plus.render',return_value=b'card') as render:
                await f.get(Request(Decimal(1),'USDT','IRT'))
                self.assertTrue(render.call_args.args[3])
        finally:await f.close();await m.close()

class RateCoverageTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.market=Market()
        self.addAsyncCleanup(self.market.close)

    async def test_real_feed_providers_and_units(self):
        import time
        from unittest.mock import AsyncMock
        m=self.market
        rows={}
        for symbol,provider,unit,price,size in [
            ('EUR_IRR_FREE','alanchand','unit',312200,1),
            ('JPY_IRR_FREE','alanchand','unit',180200,100),
            ('GOLD_18K_IRR','bonbast','gram',24862643,1),
            ('COIN_EMAMI_IRR','talair','coin',250600000,1),
            ('SILVER_999_IRR','goldapps','gram',417880,1)]:
            rows[symbol]=dict(source=provider,unit=unit,unit_size=size,currency='IRT',
                              timestamp=time.time(),price=price,stale=False,quality=[])
        m.market_rows=AsyncMock(return_value=rows)
        for text,expected in [('نرخ یورو',312200),('ین ژاپن',1802),('طلا',24862643),('سکه',250600000),('نقره',417880)]:
            self.assertEqual((await m.cached_rate(parse(text).base,'IRT')).rate,expected)
        rows['EUR_IRR_FREE']['currency']='IRR'
        with self.assertRaises(ValueError):await m.asset('EUR_FREE')

    async def test_snapshot_mirror_and_expired_rows(self):
        import httpx,time
        from unittest.mock import AsyncMock
        m=self.market
        data={'data':{'generated_at':time.time(),'categories':{'currency':[
            {'symbol':'USD_IRR_FREE','stale':True},
            {'symbol':'EUR_IRR_FREE','stale':False}]}}}
        m.get=AsyncMock(side_effect=[httpx.ConnectError('offline'),data])
        self.assertEqual(list(await m.market_rows()),['EUR_IRR_FREE'])
        self.assertNotEqual(*(call.args[1] for call in m.get.await_args_list))

    async def test_crypto_cross_requires_real_tether_rate(self):
        import time
        from engine import Quote
        from unittest.mock import AsyncMock
        m=self.market
        m.nob=AsyncMock(side_effect=ValueError('not listed'))
        m.wallex=AsyncMock(side_effect=KeyError('not listed'))
        async def sample(a,b):
            return Quote(Decimal({('USDT','IRT'):'300000',('USDT','USD'):'0.99',('BTC','USD'):'49500'}[a,b]),'test',time.time())
        m.cached_rate=sample
        q=await m.rate('BTC','IRT')
        self.assertEqual(q.rate,15000000000)
        self.assertIn('estimate',q.source)
        with self.assertRaises(ValueError):await m.rate('USDT','IRT')

    async def test_unavailable_usd_market_uses_verified_backup(self):
        import httpx
        from unittest.mock import AsyncMock
        m=self.market
        m.get=AsyncMock(side_effect=[httpx.ConnectError('offline'),{'data':{'currency':'USD','rates':{'BTC':'0.00002'}}}])
        self.assertEqual((await m.usd('BTC')).rate,50000)

    async def test_fallback_keeps_secondary_currency(self):
        import bot as b,time
        from unittest.mock import patch
        from engine import Quote
        async def fetch(a,c):
            if c=='IRT':raise ValueError('offline')
            return Quote(Decimal('1.07'),'reference',time.time())
        with patch.object(b.market,'cached_rate',fetch):
            code,q,rows=await b.snapshot(parse('نرخ یورو'))
            self.assertEqual((code,q.rate,rows),('USD',Decimal('1.07'),[]))

    async def test_recorded_euro_has_visible_time(self):
        import bot as b,time
        from engine import Quote
        from unittest.mock import patch
        async def fetch(a,c):
            return Quote(Decimal(312200),'market (last recorded; not live)',time.time()-7200)
        with patch.object(b.market,'cached_rate',fetch),patch.object(b,'setting',return_value=''):
            req=parse('۲ یورو تومان')
            msg=b.conversion_caption(req,await b.conversion_values(req))
            self.assertIn('624,400',msg)
            self.assertNotIn('لحظه‌ای نیست',msg)
            self.assertRegex(msg,r'\d{4}/\d{2}/\d{2} \| \d{2}:\d{2}')


    async def test_public_usd_caption_hides_backup_provider(self):
        import bot as b,time
        from engine import Quote
        from unittest.mock import patch
        q=Quote(Decimal(298850),'Iran Market Data / BONBAST (backup; free-market reference) (last recorded; not live)',time.time(),change=1.82)
        with patch.object(b,'setting',return_value=''):
            for defaults in (False,True):
                msg=b.caption(parse('دلار'),'IRT',q,[],False,defaults)
                self.assertIn('298,850',msg)
                self.assertIn('+1.82%',msg)
                self.assertNotRegex(msg,'BONBAST|منبع|Iran Market|ثبت‌شده|backup|reference')
