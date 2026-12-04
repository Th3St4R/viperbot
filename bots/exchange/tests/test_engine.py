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
        for text,code in [('۲ گرم طلا','GOLD18'),('طلای ۲۴ عیار','GOLD24'),('سکه امامی','EMAMI'),('ربع سکه','QUARTER'),('نقره','SILVER999'),('انس نقره','XAG'),('۱۰۰ استارز','XTR')]:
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
        self.assertNotEqual(theme('BTC'),theme('ETH'))
        self.assertNotEqual(theme('GOLD18'),theme('SILVER999'))
    async def test_chart_no_synthetic(self):
        from unittest.mock import AsyncMock
        m=Market()
        try:
            m.get=AsyncMock(return_value={'prices':[[1,2],[2,3]]})
            self.assertFalse(await m.chart('BTC','USD'))
        finally: await m.close()
