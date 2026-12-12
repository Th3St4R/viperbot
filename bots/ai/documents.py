"""Bounded text attachments, exchanged only with the Telegram Bot API."""
import json
import re
import secrets
import urllib.request

from agent import EXT
from providers import Error, NoRedirect, request


def receive(api, document):
    name = document.get("file_name", "")
    if "." not in name or name.rsplit(".", 1)[-1].lower() not in EXT:
        raise Error("یک فایل متنی مثل TXT، CSV، JSON، MD یا کد بفرست.")
    if document.get("file_size", 0) > 60000:
        raise Error("حداکثر حجم فایل ۶۰ کیلوبایت است.")
    try:
        path = request(api + "getFile", {"file_id": document["file_id"]})["result"]["file_path"]
        if not re.fullmatch(r"[a-zA-Z0-9_/-]+\.[a-zA-Z0-9]+", path):
            raise ValueError
        url = api.replace("telegram.org/bot", "telegram.org/file/bot") + path
        with urllib.request.build_opener(NoRedirect()).open(url, timeout=30) as resp:
            raw = resp.read(60001)
        if not 0 < len(raw) <= 60000 or b"\x00" in raw:
            raise ValueError
        return dict(name=name[-100:], text=raw.decode("utf-8-sig"))
    except Exception:
        raise Error("فایل خوانده نشد. یک فایل متنی UTF-8 تا ۶۰ کیلوبایت بفرست.") from None


def deliver(api, admin, name, content):
    boundary = secrets.token_hex(24)
    payload = (f'--{boundary}\r\nContent-Disposition: form-data; name="chat_id"\r\n\r\n{admin}\r\n'
               f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{name}"\r\n'
               f'Content-Type: application/octet-stream\r\n\r\n{content}\r\n--{boundary}--\r\n')
    req = urllib.request.Request(api + "sendDocument", payload.encode(),
                                 {"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=45) as response:
            if not json.load(response)["ok"]:
                raise ValueError
    except Exception:
        raise Error("ارسال فایل تأیید نشد. پیام‌های تلگرام رو بررسی کن.") from None
