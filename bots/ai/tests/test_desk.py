import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

import bot
from providers import Error
from suite.desk import DESK
from suite.runtime import Runtime
from suite.inbox import amount
from suite import guest


class DeskTests(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg=self.root/"providers.json"
        cfg.write_text(json.dumps({"demo":{"uid":"service1","model":"small","kind":"chat","key":"SECRET"}}))
        self.enterContext(patch("bot.CONFIG",cfg))
        self.tg=self.enterContext(patch("bot.request",return_value={"result":{"message_id":88}}))
        self.ai=self.enterContext(patch("bot.generate",return_value="answer"))
        self.b=bot.Bot("100:test",42,self.root/"42.json")
        self.r=Runtime(self.b)
        self.addCleanup(self.r.pool.shutdown)
        self.addCleanup(self.r.guest_pool.shutdown)
        self.box=self.r.inbox
        self.msg("/start")

    def msg(self,text,**extra):
        self.b.handle({"chat":{"type":"private","id":42},"from":{"id":42},"text":text,**extra})

    def key(self,action):
        return next(key for key,value in self.b.desk.actions.items() if value==action)

    def click(self,action):
        self.msg("",_desk=self.key(action),_mid=88)

    def group(self,mid=1,topic=7):
        return {"chat":{"id":-123,"type":"supergroup"},"from":{"id":76},"message_id":mid,
                "message_thread_id":topic,"caption":"واریز ۵٬۰۰۰٬۰۰۰ ریال",
                "photo":[{"file_id":"xyz","file_unique_id":"same"}]}

    def test_owner_buttons_are_private_and_single_use(self):
        key=self.key("tasks")
        cb={"id":"abc","from":{"id":76},"message":{"chat":{"type":"private","id":42},"message_id":88},"data":key}
        self.r.callback(cb)
        self.assertIn(key,self.b.desk.actions)
        self.msg("",_desk=key,_mid=89)
        self.assertIn(key,self.b.desk.actions)
        self.click("tasks")
        self.click("addtask")
        self.msg("تهیه گزارش")
        self.click(("task","1","تهیه گزارش"))
        done=self.key(("done","1","تهیه گزارش"))
        self.msg("",_desk=done,_mid=88)
        self.msg("",_desk=done,_mid=88)
        self.assertFalse(self.b.state["tasks"])
        self.ai.assert_not_called()

    def test_dispatch_callback(self):
        cb={"id":"abc","from":{"id":42},"message":{"chat":{"type":"private","id":42},"message_id":88},"data":self.key("memory")}
        with patch("suite.runtime.request"):
            self.r.callback(cb)
            self.r.pool.shutdown()
        self.assertIn("addnote",self.b.desk.actions.values())
        self.assertTrue(self.tg.call_args.args[0].endswith("editMessageText"))

    def test_backup_restore_excludes_access(self):
        self.click("memory")
        self.click("addnote")
        self.msg("مختصر")
        self.click("home")
        self.click("backup")
        self.click("savecopy")
        f=self.b.desk.copies()[0]
        self.assertNotIn("SECRET",f.read_text())
        self.b.state["notes"]=[]
        self.b.meter.set("guests",{"7":["service1","small",0]})
        self.click(("restore",f))
        self.click(("apply",f))
        self.assertEqual(self.b.state["notes"],["مختصر"])
        self.assertIn("7",self.b.meter.get("guests"))
        self.assertEqual(len(self.b.desk.copies()),2)
        self.ai.assert_not_called()

    def test_guest_expiry_revocation_and_isolation(self):
        self.b.state["prompt"]="private-phrase"
        self.click("access")
        self.click("addguest")
        self.msg("76")
        self.click(("grant",76,"service1","small"))
        grant=self.b.meter.get("guests")["76"]
        self.assertTrue(guest.active(grant))
        self.assertEqual(grant[2],0)
        self.assertFalse(guest.active(["x","y",time.time()-1]))
        with patch("suite.guest.generate",return_value="ok") as model,patch("suite.guest.request") as send:
            self.r.dispatch({"chat":{"id":76,"type":"private"},"from":{"id":76},"text":"hi"})
            self.r.guest_pool.shutdown()
            self.assertEqual(send.call_args.args[1]["chat_id"],76)
            self.assertNotIn("private-phrase",str(model.call_args))
            self.click(("revoke","76"))
            guest.reply(self.b,76,"again",grant)
            model.assert_called_once()
        self.assertFalse(self.b.state["history"])
        self.assertEqual(self.b.meter.guest_usage()[0][:2],(76,1))
        self.click("spend")
        self.ai.assert_not_called()

    def test_guest_back_to_back(self):
        import threading
        self.b.meter.set("guests",{"76":["service1","small",0]})
        start=threading.Event()
        release=threading.Event()
        def answer(*args):
            start.set()
            release.wait(2)
            return "OK"
        msg={"chat":{"type":"private","id":76},"from":{"id":76},"text":"first"}
        with patch("suite.guest.generate",side_effect=answer) as ai,patch("suite.guest.request"):
            self.r.dispatch(msg)
            self.assertTrue(start.wait(2))
            self.r.dispatch(dict(msg,text="second"))
            release.set()
            self.r.guest_pool.shutdown()
        self.assertEqual([x.args[2][0]["content"] for x in ai.call_args_list],["first","second"])

    def test_daily_report_private_once_across_restart(self):
        from datetime import datetime
        from suite.usage import TZ
        self.b.state["tasks"]={"1":"سفارش"}
        self.b.state["notes"]=["private-note"]
        self.b.save()
        self.click("auto")
        self.click("brief")
        self.click("customclock")
        self.msg("۰۸:۳۰")
        self.assertEqual(self.b.meter.get("brief_clock"),"08:30")
        self.click("previewbrief")
        self.assertIn("سفارش",self.tg.call_args.args[1]["text"])
        with patch("suite.runtime.now") as clock, patch("suite.runtime.request") as send:
            clock.return_value=datetime(2026,12,12,8,29,tzinfo=TZ)
            self.r.daily()
            send.assert_not_called()
            self.r.next_digest=0
            clock.return_value=datetime(2026,12,12,8,30,tzinfo=TZ)
            self.r.daily()
            second=Runtime(self.b)
            self.addCleanup(second.pool.shutdown)
            self.addCleanup(second.guest_pool.shutdown)
            second.daily()
            send.assert_called_once()
            self.assertEqual(send.call_args.args[1]["chat_id"],42)
            self.assertNotIn("private-note",str(send.call_args))
            self.click("brief")
            self.click(("clock",None))
            clock.return_value=datetime(2026,12,13,9,0,tzinfo=TZ)
            second.next_digest=0
            second.daily()
            send.assert_called_once()
        self.ai.assert_not_called()

    def test_media_has_no_daily_ceiling(self):
        from suite import panel
        self.b.meter.set("media_max",0)
        with patch("suite.panel.convert",return_value=b"png") as convert,patch("suite.panel.upload",return_value="id"):
            for _ in range(10):
                self.msg(panel.DRAW)
                self.msg("یک درخت")
        self.assertEqual(convert.call_count,10)
        self.msg(panel.USE)
        self.assertIn("تصویر 10",self.tg.call_args.args[1]["text"])
        self.assertNotIn("سقف رسانه",str(self.tg.call_args))
        self.ai.assert_not_called()

    def test_pasted_credentials_bypass_chat_and_receipt_storage(self):
        cfg=json.loads(bot.CONFIG.read_text())
        secret="test-key-never-echo-this"
        cfg["demo"]["key"]=secret
        bot.CONFIG.write_text(json.dumps(cfg))
        self.msg("مدل "+secret)
        self.msg("",photo=[{"file_id":"x"}],caption=secret)
        self.msg("check",reply_to_message={"text":secret})
        self.box.watch(-123,-1,True)
        msg=self.group()
        msg["caption"]="واریز "+secret
        self.r.dispatch(msg)
        self.assertEqual(self.box.summary(),(0,0,0))
        self.assertNotIn(secret,str(self.tg.call_args_list))
        self.assertNotIn(secret,self.b.path.read_text())
        self.ai.assert_not_called()

    def test_api_card_and_probe(self):
        cfg=json.loads(bot.CONFIG.read_text())
        cfg["demo"]["source"]="viper"
        bot.CONFIG.write_text(json.dumps(cfg))
        self.click("models")
        self.assertIn("وایپر",self.tg.call_args.args[1]["text"])
        self.ai.assert_not_called()
        self.click(("open",bot.TEST))
        self.ai.assert_called_once()
        self.msg(DESK)
        self.click("models")
        self.assertIn("موفق",self.tg.call_args.args[1]["text"])
        cfg["demo"]["revision"]="new"
        bot.CONFIG.write_text(json.dumps(cfg))
        self.msg(DESK)
        self.click("models")
        self.assertIn("هنوز تست نشده",self.tg.call_args.args[1]["text"])
        self.assertNotIn("SECRET",str(self.tg.call_args_list))

    def test_watch_topic_and_dedup(self):
        self.r.dispatch(self.group())
        self.assertEqual(self.box.summary(),(0,0,0))
        self.click("groups")
        self.click("addwatch")
        self.msg("-123 7")
        self.click(("watch",-123,7))
        self.r.dispatch(self.group(2,8))
        self.r.dispatch(self.group())
        self.r.dispatch(self.group())
        self.assertEqual(self.box.summary(),(1,0,0))
        self.assertFalse(self.r.sessions)
        self.click("home")
        self.click("inbox")
        self.click(("item",1))
        self.click(("accept",1,500000))
        self.r.dispatch(self.group(3))
        rid=self.box.query("SELECT id FROM receipts WHERE mid=3")[0][0]
        with self.assertRaisesRegex(Error,"همین تصویر"):
            self.box.decide(rid,True)
        self.box.decide(rid,False)
        self.assertEqual(self.box.summary(),(0,1,500000))
        self.assertNotIn("xyz",self.box.export())
        self.assertNotIn("واریز",self.box.export())
        self.assertFalse(self.box.query("SELECT id FROM receipts WHERE photo IS NOT NULL"))
        self.ai.assert_not_called()

    def test_watched_receipts_never_enter_public_chat(self):
        self.box.watch(-123,-1,True)
        msg=self.group()
        msg["from"]["id"]=42
        for level in (2,3):
            self.b.meter.set("group:-123",[level,""])
            self.r.dispatch(msg)
        self.assertFalse(self.r.sessions)
        self.assertIsNone(self.b.meter.get("log:-123:7"))
        self.ai.assert_not_called()

    def test_migration(self):
        import sqlite3
        from suite.usage import Meter
        path=self.root/"legacy.sqlite"
        db=sqlite3.connect(path)
        db.execute("CREATE TABLE calls(day TEXT,model TEXT,i INT,o INT,cost REAL,secs REAL,estimated INT)")
        db.execute("INSERT INTO calls VALUES('2026-01-01','model',1,2,null,0,1)")
        db.commit()
        db.close()
        for _ in range(2):
            meter=Meter(path)
        with meter.db() as db:
            self.assertEqual(db.execute("SELECT i,o,guest FROM calls").fetchone(),(1,2,None))

    def test_notice_only_owner_once(self):
        self.box.watch(-123,-1,True)
        self.r.dispatch(self.group())
        with patch("suite.runtime.request") as notify:
            self.r.notices()
            self.r.next_notice=0
            self.r.notices()
            notify.assert_called_once()
            self.assertEqual(notify.call_args.args[1]["chat_id"],42)
            self.assertNotIn("xyz",str(notify.call_args))

    def test_scan_isolated_and_requires_confirmation(self):
        self.box.watch(-123,-1,True)
        self.r.dispatch(self.group())
        self.click("inbox")
        self.click(("item",1))
        self.click(("scan",1))
        with patch("suite.inbox.fetch",return_value=b"x"),patch("suite.inbox.jpeg",return_value="image"),patch("suite.inbox.generate",return_value='{"amount":7000,"unit":"IRR"}') as model:
            self.click(("read",1))
            self.assertNotIn("واریز",str(model.call_args))
            self.assertEqual(self.box.pending(1)["value"],500000)
            self.click(("use",1,700))
            self.assertEqual(self.box.summary(),(1,0,0))
            self.assertEqual(self.box.pending(1)["value"],700)
            model.return_value='{"tool":"task","args":{}}'
            with self.assertRaises(Error):
                self.box.analyze(self.b,{"uid":"service1"},1)
        self.assertFalse(self.b.state.get("tasks"))

    def test_isolated_instances(self):
        other=self.root/"customer"
        other.mkdir()
        b=bot.Bot("123:other",42,other/"42.json")
        self.box.watch(-123,-1,True)
        self.r.dispatch(self.group())
        r=Runtime(b)
        self.addCleanup(r.pool.shutdown)
        r.dispatch(self.group())
        self.assertEqual(r.inbox.summary(),(0,0,0))
        self.assertEqual(self.box.summary(),(1,0,0))

    def test_amount_ambiguity(self):
        self.assertEqual(amount("۱٬۲۰۰٬۰۰۰ ریال"),120000)
        self.assertEqual(amount("10,000 تومان"),10000)
        for text in ("۱۱ ریال","۱.۵ تومان","۹ تومان و ۳ تومان","۱۲۳۴","1,23 تومان","0 تومان"):
            self.assertIsNone(amount(text),text)
