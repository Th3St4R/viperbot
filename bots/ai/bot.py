"""Private, single-admin Telegram assistant."""
import json
import os
import time
from pathlib import Path

from configure import CONFIG
from providers import Error, generate, model_id, models, request

HOME = [["✨ گفتگوی جدید", "🧠 انتخاب مدل"], ["🔌 سرویس‌ها", "🎯 دستور ثابت"],
        ["🧪 تست اتصال", "📖 راهنما"]]
NEW, MODEL, SERVICE, PROMPT, TEST, HELP = sum(HOME, [])
BACK = "🏠 بازگشت"
MANUAL = "✍️ شناسه دلخواه"
CLEAR = "🗑 حذف دستور"
NEXT, PREV = "بعدی ←", "→ قبلی"


def chunks(text):
    # At most 3800 UTF-16 units, including astral characters.
    while text:
        n = 3800
        if not text[:n].isascii() and len(text[:n].encode("utf-16-le")) > 7600:
            n = 1900
        if len(text) > n:
            cut = text.rfind("\n", n // 2, n)
            if cut >= 0:
                n = cut + 1
        yield text[:n]
        text = text[n:]


class Bot:
    def __init__(self, token, admin, path):
        self.api = "https://api.telegram.org/bot" + token + "/"
        self.admin = admin
        self.path = path
        self.state = json.loads(path.read_text()) if path.exists() else {}
        self.mode = ""
        self.options = {}

    def save(self):
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.state))
        temp.replace(self.path)

    def send(self, text, rows=HOME):
        for i, part in enumerate(chunks(text)):
            if i:
                time.sleep(1.05)
            request(self.api + "sendMessage", {
                "chat_id": self.admin, "text": part,
                "link_preview_options": {"is_disabled": True},
                "reply_markup": {"keyboard": rows, "resize_keyboard": True, "is_persistent": True}
            }, timeout=25)

    def select(self, name, p):
        self.state = dict(name=name, uid=p["uid"], model=p["model"], history=[], prompt="")
        self.mode = ""
        self.save()

    def menu(self, page=0):
        self.page = page
        rows = [[label] for label in list(self.options)[page * 8:page * 8 + 8]]
        nav = ([PREV] if page else []) + ([NEXT] if len(self.options) > (page+1)*8 else [])
        if nav:
            rows.append(nav)
        if self.mode == "model":
            rows.append([MANUAL])
        self.send("انتخاب کن • با تغییر مدل یا سرویس، گفتگوی فعلی پاک می‌شود.", rows + [[BACK]])

    def handle(self, msg):
        if (msg.get("chat", {}).get("type") != "private" or msg["chat"]["id"] != self.admin
                or msg.get("from", {}).get("id") != self.admin):
            return
        text = msg.get("text", "").strip()
        profiles = json.loads(CONFIG.read_text())
        s = self.state
        if not s:
            name = next(iter(profiles))
            self.select(name, profiles[name])
            s = self.state
        p = profiles.get(s["name"])
        if not p or s["uid"] != p["uid"]:
            if self.mode == "service" and text in self.options:
                name = self.options[text]
                if self.profile_ids.get(name) == profiles.get(name, {}).get("uid"):
                    self.select(name, profiles[name])
                    return self.send("سرویس فعال • " + name + "\n" + self.state["model"])
            if self.mode == "service" and text in (NEXT, PREV):
                return self.menu(max(0, min((len(self.options)-1)//8,
                                            self.page + (1 if text == NEXT else -1))))
            self.mode = ""
            if text != SERVICE:
                return self.send("تنظیمات تغییر کرده. سرویس را دوباره انتخاب کن.", [[SERVICE]])
        if text == SERVICE:
            self.mode = "service"
            self.options = {"🔹 " + k: k for k in profiles}
            self.profile_ids = {k: v["uid"] for k, v in profiles.items()}
            return self.menu()
        if text in ("/start", BACK, HELP):
            self.mode = ""
            return self.send(f"Viper AI  •  {s['name']}\n{s['model']}\n\n"
                             "پیامت رو بفرست. می‌تونم متن بنویسم، ترجمه کنم یا کد رو بررسی کنم.\n"
                             "برای تعیین سبک پاسخ از «دستور ثابت» استفاده کن.\n"
                             "کلید API رو اینجا نفرست. برای افزودن سرویس از گزینه ۱۲ روی سرور استفاده کن.")
        if text == MODEL:
            self.mode = "model"
            try:
                names = models(p)
            except (Error, TypeError, AttributeError):
                names = []
            self.options = {"▫️ " + v: v for v in dict.fromkeys([p["model"], *names])}
            return self.menu()
        if text == NEW:
            self.mode = ""
            s["history"] = []
            self.save()
            return self.send("حافظهٔ گفتگو پاک شد. دستور ثابت حفظ شد.")
        if text == PROMPT:
            self.mode = "prompt"
            return self.send("دستور فعلی\n" + (s["prompt"] or "تنظیم نشده") +
                             "\n\nدستور جدید رو بفرست.", [[CLEAR], [BACK]])
        if text == TEST:
            self.mode = ""
            generate(p, s["model"], [{"role": "user", "content": "Reply OK"}])
            return self.send("✅ پاسخ دریافت شد\n" + s["name"] + " • " + s["model"])
        if not text:
            return self.send("فعلاً پیام متنی بفرست.", [[BACK]] if self.mode else HOME)
        if self.mode in ("service", "model"):
            if text in (NEXT, PREV):
                return self.menu(max(0, min((len(self.options)-1)//8,
                                            self.page + (1 if text == NEXT else -1))))
            if self.mode == "model" and text == MANUAL:
                self.mode = "manual"
                return self.send("شناسه دقیق مدل رو بفرست.", [[BACK]])
            if text not in self.options:
                return self.menu()
            name = self.options[text]
            if self.mode == "service":
                if self.profile_ids.get(name) != profiles.get(name, {}).get("uid"):
                    self.mode = ""
                    return self.send("فهرست تغییر کرد. دوباره انتخاب کن.")
                if name != s["name"]:
                    self.select(name, profiles[name])
                self.mode = ""
                return self.send("سرویس فعال • " + name + "\n" + self.state["model"])
            text = name
            self.mode = "manual"
        if self.mode == "manual":
            try:
                name = model_id(p["kind"], text)
            except ValueError:
                return self.send("شناسه معتبر نیست. دوباره بفرست.", [[BACK]])
            if name != s["model"]:
                s.update(model=name, history=[])
                self.save()
            self.mode = ""
            return self.send("مدل فعال • " + name)
        if self.mode == "prompt":
            s["prompt"] = "" if text == CLEAR else text
            self.mode = ""
            self.save()
            return self.send("دستور ثابت ذخیره شد." if s["prompt"] else "دستور حذف شد.")
        if text in (CLEAR, MANUAL, NEXT, PREV) or text.startswith(("🔹 ", "▫️ ")):
            return self.send("دوباره از منو انتخاب کن.")
        try:
            request(self.api + "sendChatAction", {"chat_id": self.admin, "action": "typing"}, timeout=4)
        except Error:
            pass
        messages = s["history"] + [dict(role="user", content=text)]
        reply = generate(p, s["model"], messages, s["prompt"])
        self.send(reply)
        history = (messages + [dict(role="assistant", content=reply)])[-20:]
        while sum(len(m["content"]) for m in history) > 32000:
            history = history[2:]
        s["history"] = history
        self.save()

    def run(self):
        offset = 0
        while True:
            try:
                updates = request(self.api + "getUpdates", {"offset": offset, "timeout": 35,
                                  "allowed_updates": ["message"]}, timeout=50)["result"]
                for update in updates:
                    offset = update["update_id"] + 1
                    try:
                        self.handle(update.get("message", {}))
                    except Exception as exc:
                        self.mode = ""
                        print("Message error", type(exc).__name__)
                        self.send(str(exc) if isinstance(exc, Error) else "پردازش پیام انجام نشد.")
            except Exception as exc:
                print("Polling error", type(exc).__name__)
                time.sleep(5)


if __name__ == "__main__":
    os.umask(0o077)
    admin = int(os.environ["ADMIN_ID"])
    Bot(os.environ["BOT_TOKEN"], admin, Path(f"/var/lib/viper-ai/{admin}.json")).run()
