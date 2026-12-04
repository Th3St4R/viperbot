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
            q=await m.rate('USD','IRT')
            self.assertEqual((q.rate,q.high,q.low),(Decimal(100000),Decimal(105000),Decimal(99000)))
            self.assertEqual((await m.rate('USD','IRR')).rate,Decimal(1000000))
            self.assertEqual((await m.rate('BRENT','USD')).rate,Decimal(80))
            self.assertEqual((await m.rate('BRENT','IRT')).rate,Decimal(8000000))
        finally: await m.close()
