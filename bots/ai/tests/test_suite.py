import concurrent.futures
import io
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

import bot
from suite import files,panel,usage,wire
from suite.runtime import Runtime
from providers import Error


class Workflows(unittest.TestCase):
    def setUp(self):
        base=Path(self.enterContext(tempfile.TemporaryDirectory()))
        cfg=base/"config"
        cfg.write_text(json.dumps({name:dict(kind="chat",uid=name,model="small",key="secret",base="https://example.org")
                                  for name in ("alpha","beta")}))
        self.enterContext(patch("bot.CONFIG",cfg))
        self.send=self.enterContext(patch("bot.request",return_value={"result":{}}))
        self.enterContext(patch("suite.session.request",return_value={"result":{"message_id":50}}))
        self.generate=self.enterContext(patch("bot.generate",return_value="جواب"))
        self.b=bot.Bot("123:fake",42,base/"42.json")
        self.r=Runtime(self.b)
        self.addCleanup(self.r.pool.shutdown)
        self.msg("/start")
        self.send.reset_mock()

    def update(self,text,**extra):
        return {"chat":{"id":42,"type":"private"},"from":{"id":42},"text":text,**extra}

    def msg(self,text,**extra):
        self.b.handle(self.update(text,**extra))

    def test_owner_lock_before_media(self):
        for uid in (0,99):
            m=self.update("hi",voice={"file_id":"x"},photo=[{}],web_app_data={"data":panel.USE})
            m["from"]={"id":uid,"username":"owner"}
            self.r.dispatch(m)
            self.b.handle(m)
        self.r.dispatch(self.update("owner",sender_chat={"id":42}))
        self.send.assert_not_called()
        self.generate.assert_not_called()

    def test_group_scope_and_topic(self):
        self.msg("private password")
        m=self.update("وایپر تکلیف",chat={"id":-5,"type":"supergroup"},message_thread_id=7,message_id=123)
        self.r.dispatch(m)
        self.assertFalse(self.r.sessions)
        self.b.meter.set("group:-5",[1,"concise"])
        self.r.dispatch(dict(m,**{"from":{"id":8}}))
        self.assertFalse(self.r.sessions)
        self.r.dispatch(m)
        self.r.pool.shutdown()
        self.assertNotIn("private password",str(self.generate.call_args))
        args=self.send.call_args.args[1]
        self.assertEqual(args["message_thread_id"],7)
        self.assertEqual(args["reply_parameters"]["message_id"],123)
        self.assertNotIn("reply_markup",args)

    def test_free_controls(self):
        for text in ["سلام",panel.USE,panel.MORE,panel.OWNER,bot.HELP,bot.NEW,panel.PROJECT,bot.BACK]:
            self.msg(text)
        self.generate.assert_not_called()

    def test_zero_budget(self):
        self.msg(panel.LIMIT)
        self.msg("0 0")
        with self.assertRaises(Error):
            self.msg("hello")
        self.generate.assert_not_called()

    def test_atomic_limit(self):
        meter=self.b.meter
        meter.set("limits",[1000,1000])
        def reserve(i):
            try:
                meter.reserve("x",100,500)
                return 1
            except Error:
                return 0
        with concurrent.futures.ThreadPoolExecutor(4) as pool:
            self.assertEqual(sum(pool.map(reserve,range(8))),1)

    def test_short_default(self):
        self.msg("برام متن بنویس")
        p,_,messages,rules=self.generate.call_args.args
        self.assertEqual(p["limit"],240)
        self.assertNotIn("patch(path",rules)
        self.assertIn("short",rules)
        self.msg(panel.LONG)
        self.assertEqual(self.generate.call_args.args[0]["limit"],800)

    def test_usage(self):
        def answer(p,*args):
            p["stats"].update(i=90,o=10)
            return "OK"
        self.generate.side_effect=answer
        self.msg("question")
        self.assertIn("امروز 100 ",self.b.meter.report())

    def test_project_and_restore(self):
        self.msg("secret alpha")
        self.msg(bot.NEW)
        self.msg(panel.HISTORY)
        self.msg("#1 secret alpha")
        self.assertIn("secret alpha",str(self.b.state["history"]))
        self.msg(panel.NEW_PROJECT)
        self.msg("second")
        self.msg("test beta")
        self.assertNotIn("secret alpha",str(self.generate.call_args))
        self.msg(panel.PROJECT)
        self.msg("📂 اصلی")
        self.assertIn("secret alpha",str(self.b.state["history"]))

    def test_skill(self):
        self.msg(panel.NEW_SKILL)
        self.msg("وقتی گزارش\nuse short tables")
        self.msg("گزارش جدید")
        self.assertIn("use short tables",self.generate.call_args.args[3])

    def test_fallback_requires_opt_in(self):
        e=Error("busy")
        e.retry=True
        self.generate.side_effect=[e,"ok",e,"ok"]
        with patch("suite.session.time.sleep"):
            self.msg("first")
        self.assertEqual(self.generate.call_args.args[0]["uid"],"alpha")
        self.msg(panel.FALLBACK)
        self.msg("تأیید • beta")
        self.msg("second")
        self.assertEqual(self.generate.call_args.args[0]["uid"],"beta")

    def test_voice_and_pictures(self):
        with patch("bot.fetch",return_value=b"data"),patch("bot.jpeg",return_value="jpg"),patch("bot.convert",return_value="transcript"):
            self.msg("",voice={"file_id":"x"})
            self.assertEqual(self.generate.call_args.args[2][-1]["content"],"transcript")
            self.msg(panel.PHOTO)
            self.msg("",photo=[{}])
            self.msg("",photo=[{}])
            self.msg(panel.ANALYZE)
            self.assertEqual(self.generate.call_args.args[0]["images"],["jpg","jpg"])

    def test_cancellation(self):
        self.b.cancel=threading.Event()
        self.b.cancel.set()
        with self.assertRaises(Error):
            self.msg("stop")
        self.generate.assert_not_called()

    def test_reminder(self):
        self.b.meter.set("alarms",{"a":[int(time.time())-10,"check",1]})
        with patch("suite.runtime.request") as send:
            self.r.tick()
            self.r.tick()
        self.assertEqual(send.call_count,1)
        self.assertEqual(send.call_args.args[1]["chat_id"],42)

    def test_web_app_allowlist(self):
        self.msg("",web_app_data={"data":"not a button"})
        self.msg("",web_app_data={"data":panel.USE})
        self.assertIn("توکن",self.send.call_args.args[1]["text"])
        self.generate.assert_not_called()


class Formats(unittest.TestCase):
    def test_office(self):
        for ext in files.OFFICE:
            name="report."+ext
            data=files.render(name,"Report 2026\nگزارش")
            self.assertIn("2026",files.read(name,data)["text"])

    def test_zip_edit(self):
        data=io.BytesIO()
        with ZipFile(data,"w") as archive:
            archive.writestr("a/b.py","print(1)")
        doc=files.read("a.zip",data.getvalue())
        edited=files.patch_zip(doc,"a/b.py","1","2")
        self.assertIn("print(2)",files.read("b.zip",edited)["text"])

    def test_zip_traversal(self):
        data=io.BytesIO()
        with ZipFile(data,"w") as archive:
            archive.writestr("../b.py","abc")
        with self.assertRaises(Error):
            files.read("a.zip",data.getvalue())

    def test_usage_all(self):
        for data in [{"usage":{"input_tokens":11,"output_tokens":5}},
                     {"usageMetadata":{"promptTokenCount":11,"candidatesTokenCount":3,"thoughtsTokenCount":2}},
                     {"usage":{"prompt_tokens":11,"completion_tokens":5}}]:
            stats={}
            wire.account(data,stats)
            self.assertEqual(stats,dict(i=11,o=5))

    def test_model_caps(self):
        for kind in ("gemini","claude","chat","responses"):
            body={"contents":[{"parts":[]}],"messages":[{"content":"hi"}]}
            wire.augment(kind,body,dict(base="https://example.com",limit=240,images=["fake"]))
            self.assertIn("240",str(body))
            self.assertIn("fake",str(body))


class Integration(unittest.TestCase):
    def test_api_round_trip(self):
        from http.server import BaseHTTPRequestHandler,HTTPServer
        from providers import generate
        received=[]
        class Local(BaseHTTPRequestHandler):
            def log_message(self,*args):
                pass
            def do_POST(self):
                data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                received.append(data)
                self.send_response(200)
                self.end_headers()
                if data.get("stream"):
                    self.wfile.write(b'data: {"choices":[{"delta":{"content":"hi"}}]}\n\ndata: [DONE]\n')
                else:
                    self.wfile.write(b'{"choices":[{"message":{"content":"ok"}}],"usage":{"prompt_tokens":12,"completion_tokens":2}}')
        with HTTPServer(("127.0.0.1",0),Local) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                profile={"base":"http://127.0.0.1:"+str(server.server_port),"kind":"chat","uid":"uid","key":""}
                base=Path(self.enterContext(tempfile.TemporaryDirectory()))
                meter=usage.Meter(base/"usage")
                messages=[dict(role="user",content="hello")]
                self.assertEqual(usage.call(meter,generate,profile,"example",messages,"brief",240),"ok")
                self.assertIn("امروز 14 ",meter.report())
                parts=[]
                self.assertEqual(usage.call(meter,generate,profile,"example",messages,"brief",240,stream=parts.append),"hi")
                self.assertEqual(parts,["hi"])
                self.assertEqual(received[0]["max_tokens"],240)
            finally:
                server.shutdown()
                thread.join()
