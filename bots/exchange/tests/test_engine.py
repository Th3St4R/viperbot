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
