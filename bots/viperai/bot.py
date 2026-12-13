import bsc
import os, sys, json, time, urllib.request, urllib.error, getpass, re, sqlite3
from pathlib import Path
from store import Store, Fernet


def api(token, method, **payload):
    req = urllib.request.Request(
        "https://api.telegram.org/bot" + token + "/" + method,
        json.dumps(payload).encode(),
        {"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        result = json.load(r)
        if not result.get("ok"):
            raise ValueError
        return result["result"]


def configure(path):
    token = getpass.getpass("Telegram bot token: ").strip()
    owner = input("Owner Telegram ID: ").strip()
    if not re.fullmatch("[1-9][0-9]{0,15}", owner) or not re.fullmatch(
        "[0-9]+:[a-zA-Z0-9_-]+", token
    ):
        raise ValueError
    for f in Path("/etc").glob("viper-*/bot.env"):
        for line in f.read_text().splitlines():
            if (
                line.startswith(("TELEGRAM_BOT_TOKEN=", "BOT_TOKEN="))
                and token.split(":")[0]
                == line.split("=", 1)[1].strip().strip('"').split(":")[0]
            ):
                raise ValueError
    if not api(token, "getMe")["is_bot"] or api(token, "getWebhookInfo").get("url"):
        raise ValueError
    os.umask(0o077)
    with open(path, "x") as out:
        print(
            f"BOT_TOKEN={token}\nADMIN_ID={owner}\nSTORE_KEY={Fernet.generate_key().decode()}",
            file=out,
        )


def button(label, data, style="primary"):
    return dict(text=label, callback_data=data, style=style)


class Bot:
    def __init__(self, db, admin):
        self.s = db
        self.admin = admin

    def handle(self, update):
        s = self.s
        cb = update.get("callback_query", {})
        msg = cb.get("message") or update.get("message", {})
        if msg.get("chat", {}).get("type") != "private":
            return []
        uid = msg["chat"]["id"]
        if (cb or msg).get("from", {}).get("id") != uid:
            return []
        owner = uid == self.admin
        s.run("insert or ignore into users(uid) values(?)", uid)
        user = s.one("select * from users where uid=?", uid)
        action = cb.get("data", "")
        text = msg.get("text", "").strip()
        if text == "/start":
            action = "home"
        if text == "/paysupport":
            action = "support"
        en = action == "en" if action in ("fa", "en") else user["lang"] == "en"

        def t(f, e):
            return e if en else f

        results = []
        home = button(t("🏠 منوی اصلی", "🏠 Home"), "home")
        back = button(t("بازگشت", "Back"), "home")
        panel = button("⚙️ مدیریت", "admin")

        def send(body, rows=None, target=uid, private=False):
            data = dict(
                chat_id=target,
                text=body,
                protect_content=private,
                link_preview_options={"is_disabled": True},
            )
            if rows is None:
                rows = [[home]]
            if rows:
                data["reply_markup"] = {"inline_keyboard": rows}
            results.append(("sendMessage", data))
            return results

        def ask(step, prompt):
            s.run("update users set step=? where uid=?", step, uid)
            return send(prompt, [[back]])

        def invoice(oid, amount, address):
            return (
                f"#{oid} · USDT · BEP20 (BSC)\n{amount//1000000}.{amount%1000000:06d} USDT\n{address}\n"
                + t(
                    "مهلت از صدور فاکتور ۲۰ دقیقه است. مبلغ دقیق باید بعد از کسر کارمزد برسد. لینک تراکنش BscScan یا هش را بفرستید.",
                    "20 minutes from issue. Send the exact amount after fees, then paste the BscScan link or hash.",
                )
            )

        s.expire()
        step = user["step"]
        s.run("update users set step='' where uid=?", uid)
        if not action and step and text:
            task, _, arg = step.partition(":")
            if task == "ticket":
                tid = s.run(
                    "insert into tickets(uid,body) values(?,?)", uid, text[:1500]
                ).lastrowid
                send(
                    f"🎫 #{tid} · {uid}\n" + text[:1500],
                    [[button("پاسخ", f"reply:{tid}")]],
                    self.admin,
                )
                return send(t("تیکت ثبت شد", "Ticket submitted") + f" #{tid}")
            if owner:
                if task == "reply":
                    ticket = s.one(
                        "select * from tickets where id=? and reply is null", arg
                    )
                    if not ticket:
                        raise ValueError
                    s.run("update tickets set reply=? where id=?", text[:2000], arg)
                    send(f"🎫 #{arg}\n" + text[:2000], target=ticket["uid"])
                    return send("پاسخ ثبت شد", [[panel]])
                if task == "create":
                    cat, name, price, details = map(str.strip, text.split("|", 3))
                    if not (
                        0 < len(cat) <= 30
                        and 0 < len(name) <= 45
                        and 0 < int(price) <= 100000000
                        and len(details) <= 1000
                    ):
                        raise ValueError
                    pid = s.run(
                        "insert into product(category,name,price,details) values(?,?,?,?)",
                        cat,
                        name,
                        int(price),
                        details,
                    ).lastrowid
                    action = f"manage:{pid}"
                elif task in ("load", "price"):
                    p = s.one("select * from product where id=?", int(arg))
                    if not p:
                        raise ValueError
                    alert = False
                    if task == "load":
                        old = s.available(arg)
                        count = s.supply(int(arg), text.splitlines())
                        send(f"{count} مورد جدید اضافه شد.", [])
                        alert = not old and count
                    else:
                        if not 0 < int(text) <= 100000000:
                            raise ValueError
                        s.run("update product set price=? where id=?", int(text), arg)
                        alert = int(text) < p["price"]
                    if alert and p["active"]:
                        for w in s.run("select uid from watch where pid=?", arg):
                            send(
                                "🔔 "
                                + p["name"]
                                + " · "
                                + ("موجود شد" if task == "load" else "کاهش قیمت"),
                                [[button("🛍", f"p:{arg}")]],
                                w[0],
                            )
                    action = "manage:" + arg
                elif task == "welcome":
                    s.save("welcome", text[:2000])
                    action = "home"
        key, _, arg = action.partition(":")

        def deliver(customer, oid):
            send("✅ #" + oid, [[button("📦", "order:" + oid)]], customer)
            for code in s.delivery(customer, oid):
                send(code, [], customer, True)
            return results

        if key == "identity":
            if not os.getenv("BANK_CARD") or not os.getenv("TOMAN_RATE"):
                raise ValueError
            return ask(
                "proof",
                "برای بررسی دستی، تصویر تأیید مالکیت کارت با نام و فقط چهار رقم آخر را بفرستید. اطلاعات دیگر را بپوشانید. عکس برای مدیر ارسال می‌شود. در صورت عدم موافقت بازگشت را بزنید.",
            )
        if not action and (step == "proof" or step.startswith("receipt:")):
            if not msg.get("photo"):
                raise ValueError
            img = msg["photo"][-1]
            if step == "proof":
                s.identify(uid, img["file_id"])
                send("درخواست احراز جدید", [[button("صف بررسی", "review")]], self.admin)
                return send("درخواست بررسی هویت ثبت شد.")
            oid = step.split(":")[1]
            order = s.one("select total from orders where uid=? and id=?", uid, oid)
            if not order:
                raise ValueError
            s.receipt(
                uid,
                oid,
                img["file_id"],
                img["file_unique_id"],
                int(s.setting("rate:" + oid)) * order[0] // 100,
            )
            send("رسید جدید #" + oid, [[button("صف بررسی", "review")]], self.admin)
            return send("رسید برای بررسی واریز ثبت شد.")
        if owner and key == "review":
            rows = [
                [button("احراز " + str(r[0]), "kyc:" + str(r[0]))]
                for r in s.run("select uid from identity where state='review' limit 40")
            ]
            rows += [
                [button("رسید " + r[0], "see:" + r[0])]
                for r in s.run(
                    "select oid from receipts where proof is not null limit 40"
                )
            ]
            return send("صف بررسی", rows + [[panel]])
        if owner and key in ("kyc", "see"):
            if key == "kyc":
                r = s.one(
                    "select proof from identity where uid=? and state='review'", arg
                )
                caption = "بررسی مالکیت کارت · " + arg
                choices = [
                    button("تأیید", "yes:" + arg),
                    button("رد", "no:" + arg, "danger"),
                ]
            else:
                r = s.one(
                    "select proof,toman,uid from receipts join orders on oid=id where oid=? and proof is not null",
                    arg,
                )
                if not r:
                    raise ValueError
                caption = f"#{arg} · {r[2]} · {r[1]} تومان\nواریز و نام صاحب کارت را با گردش حساب تطبیق دهید."
                choices = [
                    button("ثبت شناسه بانکی", "bank:" + arg),
                    button("رد", "reject:" + arg, "danger"),
                ]
            if not r:
                raise ValueError
            results.append(
                (
                    "sendPhoto",
                    dict(
                        chat_id=uid,
                        photo=s.box.decrypt(r[0]).decode(),
                        caption=caption,
                        protect_content=True,
                        reply_markup={"inline_keyboard": [choices]},
                    ),
                )
            )
            return results
        if owner and key in ("yes", "no"):
            s.check_identity(int(arg), key == "yes")
            send(
                "هویت تأیید شد." if key == "yes" else "درخواست احراز رد شد.",
                target=int(arg),
            )
            return send("ثبت شد.", [[panel]])
        if owner and key == "reject":
            customer = s.reconcile(arg)
            send("رسید رد شد. #" + arg, target=customer)
            return send("رد شد.", [[panel]])
        if owner and key == "bank":
            return ask(
                action,
                "فقط پس از مشاهده واریز قطعی، شناسه یکتای گردش حساب بانکی را وارد کنید.",
            )
        if owner and not action and step.startswith("bank:"):
            if not re.fullmatch("[0-9]{6,40}", text):
                raise ValueError
            oid = step.split(":")[1]
            customer = s.reconcile(oid, text)
            send("تأیید شد.", [[panel]])
            return deliver(customer, oid)
        if key == "qty":
            pid, price, qty = map(int, arg.split(":"))
            if not 1 <= qty <= 10 or qty > s.available(pid):
                raise ValueError
            rows = []
            if os.getenv("BSC_ADDRESS"):
                rows.append([button("USDT · BEP20", "bsc:" + arg)])
            if os.getenv("BANK_CARD") and os.getenv("TOMAN_RATE"):
                verified = s.one(
                    "select 1 from identity where uid=? and state='verified'", uid
                )
                rows.append(
                    [
                        button(
                            (
                                "کارت به کارت"
                                if verified
                                else "احراز هویت برای پرداخت ریالی"
                            ),
                            "card:" + arg if verified else "identity",
                        )
                    ]
                )
            controls = [
                button(str(n), f"qty:{pid}:{price}:{n}")
                for n in range(1, min(10, s.available(pid)) + 1)
            ]
            return send(
                f"{qty} × ${price/100:.2f} = ${price*qty/100:.2f}",
                [controls[:5]]
                + ([controls[5:]] if len(controls) > 5 else [])
                + rows
                + [[home]],
            )
        if key in ("bsc", "card"):
            pid, price, qty = map(int, arg.split(":"))
            if key == "card" and (
                not os.getenv("BANK_CARD")
                or not os.getenv("TOMAN_RATE")
                or not s.one(
                    "select 1 from identity where uid=? and state='verified'", uid
                )
            ):
                raise ValueError
            if key == "bsc" and not os.getenv("BSC_ADDRESS"):
                raise ValueError
            oid = s.reserve(uid, pid, qty, price)
            if key == "bsc":
                address = os.environ["BSC_ADDRESS"]
                amount = s.quote(uid, oid, address)
                return ask(
                    "tx:" + oid,
                    invoice(oid, amount, address),
                )
            rate = int(os.environ["TOMAN_RATE"])
            if rate * price * qty < 100:
                raise ValueError
            s.save("rate:" + oid, str(rate))
            return ask(
                "receipt:" + oid,
                f"#{oid} · مهلت ۲۰ دقیقه\n{rate*price*qty//100} تومان\n{os.environ['BANK_CARD']}\nعکس رسید را بفرستید.",
            )
        if not action and step.startswith("tx:"):
            oid = step.split(":")[1]
            try:
                if not s.verify(uid, oid, text):
                    return send(t("این سفارش قبلاً تحویل شده.", "Already delivered."))
            except bsc.PaymentError as err:
                messages = {
                    "format": t(
                        "لینک تراکنش BscScan یا هش ۶۴ رقمی را بفرستید.",
                        "Send a BscScan transaction link or 64-digit hash.",
                    ),
                    "offline": t(
                        "ارتباط با شبکه برقرار نشد. کمی بعد دوباره بررسی کنید.",
                        "Network unavailable. Retry later.",
                    ),
                    "pending": t(
                        "تراکنش پیدا نشد یا هنوز نهایی نشده. کمی بعد دوباره هش را بفرستید.",
                        "Not found or awaiting finality. Retry later.",
                    ),
                    "failed": t("تراکنش موفق نیست.", "Transaction failed."),
                    "destination": t(
                        "انتقال یکتای USDT روی BEP20 به آدرس فاکتور پیدا نشد.",
                        "No unique BEP20 USDT transfer to this address.",
                    ),
                    "time": t(
                        "زمان تراکنش با مهلت فاکتور تطابق ندارد.",
                        "Transfer outside invoice window.",
                    ),
                    "amount": t(
                        "مبلغ دریافتی با مبلغ دقیق فاکتور تطابق ندارد.",
                        "Amount mismatch.",
                    ),
                    "used": t("این تراکنش قبلاً ثبت شده.", "Transaction already used."),
                    "expired": t(
                        "مهلت فاکتور تمام شده. با پشتیبانی تماس بگیرید.",
                        "Invoice closed. Contact support.",
                    ),
                    "address": t(
                        "این فاکتور مربوط به شبکه فعلی نیست.",
                        "Incompatible invoice network.",
                    ),
                }
                why = (
                    messages[str(err)]
                    + "\n"
                    + t("دوباره پرداخت نکنید.", "Do not pay twice.")
                )
                if str(err) in ("address", "expired"):
                    return send(
                        why, [[button(t("پشتیبانی", "Support"), "support")], [home]]
                    )
                return ask(step, why)
            except sqlite3.IntegrityError:
                return send(t("این تراکنش قبلاً ثبت شده.", "Transaction already used."))
            return deliver(uid, oid)
        if owner:
            if key == "admin":
                return send(
                    "⚙️ مدیریت viperai",
                    [
                        [button("➕ محصول", "create"), button("📦 انبار", "inventory")],
                        [button("🎫 تیکت‌ها", "inbox"), button("متن شروع", "welcome")],
                        [button("📊 آمار", "stats"), button("صف بررسی", "review")],
                        [home],
                    ],
                )
            if key == "welcome":
                return ask(key, "متن شروع فارسی را بفرستید.")
            if key == "stats":
                row = s.one(
                    "select count(*),coalesce(sum(total),0) from orders where status='paid'"
                )
                return send(
                    f"فروش موفق {row[0]} · مجموع {row[1]/100:.2f} USD", [[panel]]
                )
            if key == "create":
                return ask(
                    key,
                    "دسته | نام محصول | قیمت به سنت دلار | توضیحات\nمثال\nGemini | Plus | 150 | اشتراک شش‌ماهه",
                )
            if key == "inventory":
                rows = [
                    [button(f"{p['category']} · {p['name']}", f"manage:{p['id']}")]
                    for p in s.run("select * from product order by id desc")
                ]
                return send("📦 انبار", rows[:90] + [[panel]])
            if key == "inbox":
                return send(
                    "تیکت‌های باز",
                    [
                        [button(f"#{r[0]} {r[1][:32]}", f"reply:{r[0]}")]
                        for r in s.run(
                            "select id,body from tickets where reply is null limit 40"
                        )
                    ]
                    + [[panel]],
                )
            if key == "reply":
                r = s.one("select body from tickets where id=?", arg)
                if not r:
                    raise ValueError
                return ask(action, r[0] + "\nپاسخ را بفرستید.")
            if key in ("load", "price"):
                return ask(
                    action,
                    (
                        "هر کد یا لینک مجاز را در یک خط بفرستید."
                        if key == "load"
                        else "قیمت جدید به سنت دلار"
                    ),
                )
            if key in ("manage", "toggle"):
                if key == "toggle":
                    s.run("update product set active=1-active where id=?", arg)
                p = s.one("select * from product where id=?", arg)
                if not p:
                    raise ValueError
                return send(
                    f"{p['name']} · ${p['price']/100:.2f} · موجودی {s.available(arg)}",
                    [
                        [
                            button("افزودن موجودی", "load:" + arg),
                            button("قیمت", "price:" + arg),
                        ],
                        [
                            button(
                                "مخفی کردن" if p["active"] else "نمایش", "toggle:" + arg
                            )
                        ],
                        [panel],
                    ],
                )
        if key == "shop":
            rows = [
                [button(p[0], f"cat:{p[1]}")]
                for p in s.run(
                    "select category,min(id) from product where active group by category"
                )
            ]
            return send(
                (
                    t("🛍 دسته‌بندی", "🛍 Categories")
                    if rows
                    else t("فعلاً محصولی ثبت نشده", "No products yet")
                ),
                rows[:90] + [[home]],
            )
        if key == "cat":
            rows = [
                [
                    button(
                        f"{p['name']} · ${p['price']/100:.2f} · {s.available(p['id'])}",
                        f"p:{p['id']}",
                    )
                ]
                for p in s.run(
                    "select * from product where active and category=(select category from product where id=?)",
                    arg,
                )
            ]
            return send(
                t("انتخاب محصول · قیمت · تعداد", "Product · Price · Stock"),
                rows[:90] + [[button("🛍", "shop")]],
            )
        if key in ("p", "watch"):
            p = s.one("select * from product where active and id=?", arg)
            if not p:
                raise ValueError
            if key == "watch":
                if not s.run(
                    "delete from watch where uid=? and pid=?", uid, arg
                ).rowcount:
                    s.run("insert into watch values(?,?)", uid, arg)
            watched = s.one("select 1 from watch where uid=? and pid=?", uid, arg)
            rows = [
                [
                    button(
                        (
                            t("🔕 لغو اعلان", "🔕 Unsubscribe")
                            if watched
                            else t("🔔 موجودی و کاهش قیمت", "🔔 Stock and price alerts")
                        ),
                        "watch:" + arg,
                    )
                ],
                [button("🛍", "shop"), home],
            ]
            if s.available(arg) and (
                os.getenv("BSC_ADDRESS")
                or (os.getenv("BANK_CARD") and os.getenv("TOMAN_RATE"))
            ):
                rows.insert(0, [button(t("خرید", "Buy"), f"qty:{arg}:{p['price']}:1")])
            return send(
                f"{p['name']}\n{p['details']}\n💵 ${p['price']/100:.2f}\n📦 {s.available(arg)}",
                rows,
            )
        if key == "support":
            return ask(
                "ticket",
                t(
                    "پیام و شماره سفارش را بنویسید. رمز یا کد ورود نفرستید.",
                    "Send your question and order number. Never send passwords or login codes.",
                ),
            )
        if key == "orders":
            rows = [
                [button(f"#{o[0]} · {o[1]}", "order:" + o[0])]
                for o in s.run(
                    "select id,status from orders where uid=? order by created desc limit 50",
                    uid,
                )
            ]
            return send(
                (
                    t("📦 سفارش‌ها", "📦 Orders")
                    if rows
                    else t("سفارشی ندارید", "No orders")
                ),
                rows + [[home]],
            )
        if key == "order":
            o = s.one("select * from orders where uid=? and id=?", uid, arg)
            if not o:
                raise ValueError
            if o["status"] == "pending":
                if s.one("select 1 from crypto where oid=?", arg):
                    row = s.one("select micro,address from crypto where oid=?", arg)
                    if not row["address"].startswith("0x"):
                        return send(
                            t(
                                "فاکتور قدیمی است. با پشتیبانی تماس بگیرید.",
                                "Legacy invoice. Contact support.",
                            )
                        )
                    return ask("tx:" + arg, invoice(arg, *row))
                return ask("receipt:" + arg, "عکس رسید · #" + arg)
            for code in s.delivery(uid, arg):
                send(code, [], private=True)
            return send(
                f"#{arg} · {o['status']} · ${o['total']/100:.2f}",
                [[button(t("پشتیبانی", "Support"), "support")], [home]],
            )
        if key in ("wallet", "profile"):
            return send(
                f"👤 {uid}\n💳 ${user['balance']/100:.2f}",
                [[button(t("📦 سفارش‌ها", "📦 Orders"), "orders")], [home]],
            )
        if key == "lang":
            return send(
                "🌐 زبان / Language",
                [[button("فارسی", "fa"), button("English", "en")], [home]],
            )
        if key in ("fa", "en"):
            s.run("update users set lang=? where uid=?", key, uid)
        rows = [
            [button(t("🏪 فروشگاه", "🏪 Shop"), "shop")],
            [
                button(t("💳 کیف پول", "💳 Wallet"), "wallet"),
                button(t("👤 پروفایل", "👤 Profile"), "profile"),
            ],
            [
                button(t("🎧 پشتیبانی", "🎧 Support"), "support", "danger"),
                button(t("📦 سفارش‌ها", "📦 Orders"), "orders"),
            ],
            [button(t("🌐 زبان", "🌐 Language"), "lang", "success")],
        ]
        if owner:
            rows.append([panel])
        return send(
            t(
                s.setting(
                    "welcome",
                    "🛍 فروشگاه viperai\nهر چیزی که نیاز داری اینجا هست\n\n🏪 فروشگاه — موجودی لحظه‌ای و خرید سریع\n\n💳 کیف پول — موجودی حساب\n\n👤 پروفایل — اطلاعات کاربر\n\n📦 سفارش‌ها — مشاهده‌ی لیست سفارش‌ها\n\n🎧 پشتیبانی — راهنمایی و مشکلات سفارش\n\nیکی از گزینه‌های زیر را انتخاب کنید 👇",
                ),
                "🛍 viperai\nChoose an option below 👇",
            ),
            rows,
        )


def main():
    token = os.environ["BOT_TOKEN"]
    db = Store(Path(os.environ["STORE_DIR"]) / "shop.sqlite", os.environ["STORE_KEY"])
    bot = Bot(db, int(os.environ["ADMIN_ID"]))
    db.run(
        "create table if not exists queue(id integer primary key,method text,payload blob,attempts integer default 0)"
    )
    while True:
        try:
            for job in db.run("select * from queue order by id limit 15").fetchall():
                try:
                    api(
                        token,
                        job["method"],
                        **json.loads(db.box.decrypt(job["payload"])),
                    )
                except urllib.error.HTTPError as error:
                    if error.code == 429:
                        time.sleep(3)
                        break
                    if error.code not in (400, 403):
                        raise
                    print("Telegram rejected message", error.code)
                with db.db:
                    db.run("delete from queue where id=?", job["id"])
            pending = db.one("select 1 from queue")
            updates = api(
                token,
                "getUpdates",
                offset=int(db.setting("offset", "0")),
                timeout=0 if pending else 25,
                allowed_updates=["message", "callback_query"],
            )
            for u in updates:
                if "callback_query" in u:
                    try:
                        api(
                            token,
                            "answerCallbackQuery",
                            callback_query_id=u["callback_query"]["id"],
                        )
                    except urllib.error.HTTPError:
                        pass
                with db.db:
                    db.run("savepoint incoming")
                    try:
                        jobs = bot.handle(u)
                    except (ValueError, sqlite3.IntegrityError, OverflowError):
                        db.run("rollback to incoming")
                        m = u.get("message") or u.get("callback_query", {}).get(
                            "message", {}
                        )
                        jobs = (
                            [
                                (
                                    "sendMessage",
                                    dict(
                                        chat_id=m["chat"]["id"],
                                        text="ورودی نامعتبر یا تکراری است. دوباره تلاش کنید. / Invalid or duplicate input.",
                                    ),
                                )
                            ]
                            if "chat" in m
                            else []
                        )
                    for method, payload in jobs:
                        db.run(
                            "insert into queue(method,payload) values(?,?)",
                            method,
                            db.box.encrypt(json.dumps(payload).encode()),
                        )
                    db.save("offset", str(u["update_id"] + 1))
        except Exception as error:
            print("Retrying:", type(error).__name__)
            time.sleep(4)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--configure"]:
        try:
            configure(sys.argv[2])
        except Exception:
            sys.exit("Check token, owner ID, existing bot instances and webhook.")
    else:
        main()
