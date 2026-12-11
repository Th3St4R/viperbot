"""Development SMTP receiver, loopback by default. No relay or outbound mail."""
import asyncio
import logging
import os
import signal
import threading
from aiosmtpd.controller import Controller
from store import Store, MailError, MAX_MESSAGE

class Receiver:
    def __init__(self, store):
        self.store=store
    async def handle_RCPT(self, server, session, envelope, address, options):
        if len(envelope.rcpt_tos)>=10:
            return "452 Too many recipients"
        try:
            accepted=await asyncio.to_thread(self.store.accepts,address)
        except Exception:
            return "451 Temporary storage failure"
        if not accepted:
            return "550 Recipient unavailable"
        envelope.rcpt_tos.append(address)
        return "250 OK"
    async def handle_DATA(self, server, session, envelope):
        try:
            await asyncio.to_thread(self.store.deliver,envelope.rcpt_tos,envelope.mail_from,envelope.original_content)
            return "250 Stored"
        except MailError:
            return "552 Recipient unavailable or storage limit exceeded"
        except Exception:
            return "451 Temporary storage failure"

def main():
    logging.basicConfig(level=logging.WARNING)
    store=Store(os.environ["DB_PATH"],os.environ["MAIL_DOMAINS"].split(","))
    controller=Controller(Receiver(store),hostname="127.0.0.1",port=2525,data_size_limit=MAX_MESSAGE,enable_SMTPUTF8=False,timeout=60)
    done=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):
        signal.signal(sig,lambda *_:done.set())
    controller.start()
    try:
        done.wait()
    finally:
        controller.stop()

if __name__=="__main__":
    main()
