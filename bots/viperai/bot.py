import secrets
import store as commerce
import bsc
import os, sys, json, time, urllib.request, urllib.error, re, sqlite3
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
    token = input("Telegram bot token (visible): ").strip()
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


PRICE_HINT = "قیمت را به دلار وارد کنید. مثال: 15، 15.1 یا 15.01"
COLORS = {"primary": "🔵 آبی", "success": "🟢 سبز", "danger": "🔴 قرمز",
          "default": "پیش‌فرض تلگرام", "reset": "بازنشانی"}


def dollars(value, allow_zero=False):
    """Parse USD at the input boundary only. Ledger amounts remain integers."""
    match = re.fullmatch(r"\s*\$?\s*(\d{1,7})(?:[.٫](\d{1,2}))?\s*(?:دلار|USD)?\s*", value, re.I)
    if not match:
        raise ValueError
    cents = int(match[1]) * 100 + int((match[2] or "").ljust(2, "0"))
    if not (0 if allow_zero else 1) <= cents <= 100000000:
        raise ValueError
    return cents


def dollar_tiers(text):
    if text in ("0", "۰", "٠"):
        return []
    tiers = {}
    for pair in re.split("[,،]", text):
        count, value = pair.split("=")
        n = int(count)
        if not 2 <= n <= 1000000 or n in tiers or len(tiers) >= 12:
            raise ValueError
        tiers[n] = dollars(value)
    return sorted(tiers.items())


def styled(db, btn, target):
    style = db.setting("color:" + target)
    if style == "default":
        btn.pop("style", None)
    elif style in ("primary", "success", "danger"):
        btn["style"] = style
    return btn


def units(text):
    """Telegram reports entity offsets in UTF-16 code units."""
    return len(text.encode("utf-16-le")) // 2


def rich_fields(msg, split=False):
    raw = msg.get("text", "")
    fields = []
    pos = 0
    for part in raw.split("|", 3) if split else [raw]:
        value = part.strip()
        start = pos + units(part) - units(part.lstrip())
        pos += units(part) + 1
        icons = []
        for entity in msg.get("entities", []):
            if entity.get("type") != "custom_emoji" or not entity.get("custom_emoji_id"):
                continue
            offset = entity["offset"] - start
            if 0 <= offset < offset + entity["length"] <= units(value):
                icons.append(dict(entity, offset=offset))
        fields.append((value, icons))
    return fields


def shift_icons(icons, prefix):
    start = units(prefix)
    return [dict(e, offset=e["offset"] + start) for e in icons]


def rich_button(label, data, icons):
    if not icons:
        return button(label, data)
    icon = icons[0]
    start = icon["offset"] * 2
    end = start + icon["length"] * 2
    raw = label.encode("utf-16-le")
    plain = (raw[:start] + raw[end:]).decode("utf-16-le").strip()
    return dict(button(plain or "•", data), icon_custom_emoji_id=icon["custom_emoji_id"])


def emoji_key(field, value):
    return "custom:" + field + ":" + str(value)


def get_icons(db, field, value):
    return json.loads(db.setting(emoji_key(field, value), "[]"))


def set_icons(db, field, value, icons):
    db.save(emoji_key(field, value), json.dumps(icons))


def category_icons(db, path, separator=" › "):
    result = []
    for i, part in enumerate(path):
        prefix = separator.join(path[:i]) + separator if i else ""
        result.extend(shift_icons(get_icons(db, "category", "/".join(path[:i+1])), prefix))
    return result


def product_fields(db, product, prefix="", separator=" › ", details=False):
    parts = product["category"].split("/")
    title = separator.join(parts)
    icons = shift_icons(category_icons(db, parts, separator), prefix)
    before = prefix + title + " › "
    icons.extend(shift_icons(get_icons(db, "name", product["id"]), before))
    body = before + product["name"]
    if details:
        body += "\n\n"
        icons.extend(shift_icons(get_icons(db, "details", product["id"]), body))
        body += product["details"]
    return body, icons


def plain_fallback(payload):
    changed = bool(payload.pop("entities", None))
    for row in payload.get("reply_markup", {}).get("inline_keyboard", []):
        for btn in row:
            if btn.pop("icon_custom_emoji_id", None):
                changed = True
    return changed


class Bot:
    def __init__(self, db, admin):
        self.s = db
        self.admin = admin

    def handle(self, update):
        s = self.s
        if "pre_checkout_query" in update:
            q = update["pre_checkout_query"]
            ok = commerce.review_stars(s, q, q["from"]["id"])
            data = dict(pre_checkout_query_id=q["id"], ok=ok)
            if not ok:
                data["error_message"] = (
                    "Invoice expired or invalid · فاکتور نامعتبر است"
                )
            return [("answerPreCheckoutQuery", data)]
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
        first = not s.one("select 1 from members where uid=?", uid)
        s.run(
            "insert into members(uid,seen) values(?,?) on conflict(uid) do update set seen=excluded.seen,reminded=0",
            uid,
            int(time.time()),
        )
        if not cb and text == "/start" and first:
            action = "lang"
        elif not cb and text.startswith("/start p_") and text[9:].isdigit():
            action = "p:" + text[9:]
        elif not cb and text == "/start":
            action = "home"
        if not cb and text == "/paysupport":
            action = "support"
        en = action == "en" if action in ("fa", "en") else user["lang"] == "en"

        def t(f, e):
            return e if en else f

        labels = dict(
            shop="🏪 فروشگاه",
            wallet="💳 کیف پول",
            profile="👤 پروفایل",
            orders="📦 سفارش‌ها",
            support="🎧 پشتیبانی",
            lang="🌐 زبان",
        )
        results = []
        home = button(t("🏠 منوی اصلی", "🏠 Home"), "home")
        back = button(t("بازگشت", "Back"), "home")
        panel = button("⚙️ مدیریت", "admin")

        def send(body, rows=None, target=uid, private=False, icons=None):
            data = dict(
                chat_id=target,
                text=body,
                protect_content=private,
                link_preview_options={"is_disabled": True},
            )
            if icons:
                data["entities"] = icons
            if rows is None:
                rows = [[home]]
            if rows:
                data["reply_markup"] = {"inline_keyboard": rows}
            results.append(("sendMessage", data))
            return results

        def ask(step, prompt):
            s.run("update users set step=? where uid=?", step, uid)
            rows = [[back]]
            if step.startswith(("tx:", "receipt:")):
                oid = step.split(":")[1]
                rows = [
                    *(
                        [
                            [
                                button(
                                    t("✅ بررسی پرداخت", "Check payment"),
                                    "retry:" + oid,
                                )
                            ]
                        ]
                        if s.setting("hash:" + oid)
                        else []
                    ),
                    [button(t("لغو", "Cancel"), "cancel:" + oid), home],
                ]
            return send(prompt, rows)

        def invoice(oid, amount, address):
            info = s.one(
                "select name,qty from orders o left join product p on p.id=o.pid where o.id=? and uid=?",
                oid,
                uid,
            )
            title = (
                f"📦 {info[0]} × {info[1]}"
                if info[0]
                else t("💳 شارژ کیف پول", "💳 Wallet credit")
            )
            return (
                f"🧾 {title}\n#{oid} · USDT · BEP20 (BSC)\n{amount//1000000}.{amount%1000000:06d} USDT\n{address}\n"
                + t(
                    "مهلت از صدور فاکتور ۲۰ دقیقه است. مبلغ دقیق باید بعد از کسر کارمزد برسد. لینک تراکنش BscScan یا هش را بفرستید.",
                    "20 minutes from issue. Send the exact amount after fees, then paste the BscScan link or hash.",
                )
            )

        s.expire()
        step = user["step"]
        s.run("update users set step='' where uid=?", uid)
        if owner and step.startswith("load:") and not action and "document" in msg:
            imported = commerce.read_stock(msg["document"], os.environ["BOT_TOKEN"])
            if len(imported) > 10000:
                raise ValueError
            text = "\n".join(imported)
        if owner and action.startswith("pull:"):
            step = "load:" + action.split(":")[1]
            text = "\n".join(commerce.pull(step.split(":")[1]))
            action = ""
        if not action and step and text:
            task, _, arg = step.partition(":")
            if task == "ticket":
                if arg:
                    text = arg + "\n" + text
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
                if task == "addcat":
                    parent = int(arg)
                    node = s.one("select path from categories where id=?", parent)
                    if parent and not node:
                        raise ValueError
                    name, icons = rich_fields(msg)[0]
                    path = (node[0] + "/" if node else "") + name
                    if not 1 <= len(name) <= 45 or "/" in name or "|" in name or len(path) > 250:
                        return ask(step, "نام دسته باید ۱ تا ۴۵ حرف و بدون / و | باشد. حداکثر طول مسیر ۲۵۰ حرف است.")
                    if s.one("select 1 from categories where path=? collate nocase", path):
                        return ask(step, "این دسته از قبل وجود دارد. نام دیگری بفرستید.")
                    cid = s.category_id(path)
                    set_icons(s, "category", path, icons)
                    action = f"tree:{cid}"
                if task in ("create", "newcat", "newprice", "newdetails", "inproduct"):
                    draft_key = f"product-draft:{uid}"
                    if task == "inproduct":
                        node = s.one("select path from categories where id=?", arg)
                        if not node:
                            raise ValueError
                        if len(text) > 45:
                            return ask(step, "نام محصول حداکثر ۴۵ حرف باشد.")
                        draft = {"category": [node[0], []], "name": rich_fields(msg)[0], "node": arg}
                    elif task == "create":
                        fields = rich_fields(msg, split=True)
                        if len(fields) < 2:
                            return ask("create", "ایموجی یا دسته و نام را با | جدا کنید.\nمثال\n🤖 | ChatGPT Plus")
                        cat, name = fields[:2]
                        if not 0 < len(name[0]) <= 45:
                            return ask("create", "نام محصول باید بین ۱ تا ۴۵ حرف باشد. دوباره بفرستید.")
                        if len(fields) == 2 and cat[1] and sum(e["length"] for e in cat[1]) == units(cat[0]):
                            # A standalone custom emoji in the two-field shortcut is the product icon.
                            name = (cat[0] + " " + name[0], cat[1] + shift_icons(name[1], cat[0] + " "))
                            if len(name[0]) > 45:
                                return ask("create", "نام را همراه ایموجی حداکثر در ۴۵ حرف بفرستید.")
                            s.save(draft_key, json.dumps({"name": name}))
                            return ask("newcat", "نام دسته را بفرستید. مثال\nهوش مصنوعی/ChatGPT")
                        draft = {"category": cat, "name": name}
                        if len(fields) >= 3:
                            draft["price"] = fields[2][0]
                        if len(fields) == 4:
                            draft["details"] = fields[3]
                    else:
                        draft = json.loads(s.setting(draft_key, "{}"))
                        if "name" not in draft:
                            return ask("create", "دسته | نام محصول")
                        if task == "newcat":
                            draft["category"] = rich_fields(msg)[0]
                        elif task == "newprice":
                            draft["price"] = text
                        else:
                            draft["details"] = rich_fields(msg)[0] if text != "-" else ("", [])
                    cat, cat_icons = draft["category"]
                    name, name_icons = draft["name"]
                    if not 0 < len(cat) <= 250 or not all(0 < len(v.strip()) <= 45 for v in cat.split("/")):
                        return ask(step, "هر سطح دسته باید ۱ تا ۴۵ حرف باشد. ورودی را دوباره بفرستید.")
                    if s.one("select 1 from product where category=? and name=?", cat, name):
                        if draft.get("node"):
                            return ask("inproduct:" + draft["node"], "نام تکراری است. نام دیگری بفرستید.")
                        return ask("create", "این محصول قبلاً ثبت شده. از انبار ویرایش کنید یا دسته | نام جدید بفرستید.")
                    try:
                        price = dollars(draft.get("price", ""))
                    except ValueError:
                        s.save(draft_key, json.dumps(draft))
                        return ask("newprice", PRICE_HINT)
                    if "details" not in draft or len(draft["details"][0]) > 1000:
                        s.save(draft_key, json.dumps(draft))
                        return ask("newdetails", f"💵 ${price/100:.2f}\nتوضیحات و ضمانت را تا ۱۰۰۰ حرف بفرستید. برای رد کردن - بفرستید.")
                    details, detail_icons = draft["details"]
                    pid = s.run(
                        "insert into product(category,name,price,details) values(?,?,?,?)",
                        cat, name, int(price), details,
                    ).lastrowid
                    s.category_id(cat)
                    parts = cat.split("/")
                    start = 0
                    for i, part in enumerate(parts):
                        icons = [dict(e, offset=e["offset"]-start) for e in cat_icons
                                 if start <= e["offset"] < start + units(part)]
                        if icons:
                            set_icons(s, "category", "/".join(parts[:i+1]), icons)
                        start += units(part) + 1
                    set_icons(s, "name", pid, name_icons)
                    set_icons(s, "details", pid, detail_icons)
                    s.run("delete from settings where k=?", draft_key)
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
                        try:
                            price = dollars(text)
                        except ValueError:
                            return ask(step, PRICE_HINT)
                        s.run("update product set price=? where id=?", price, arg)
                        if s.setting("template:" + arg) == "1":
                            s.save("priced:" + arg, "1")
                        alert = price < p["price"]
                    if alert and p["active"]:
                        nowprice = s.one("select price from product where id=?", arg)[0]
                        note = (
                            "🔔 موجود شد!"
                            if task == "load"
                            else f"🏷 کاهش قیمت! ${p['price']/100:.2f} → (−{(1-nowprice/p['price'])*100:.1f}%)"
                        )
                        heading, icons = product_fields(s, p, note + "\n")
                        for w in s.run(
                            "select uid from watch where pid=? union select uid from members where news=1",
                            arg,
                        ):
                            send(
                                f"{heading} · ${nowprice/100:.2f} · 📦 {s.available(arg)}",
                                [[button("🛍 خرید", f"p:{arg}")]],
                                w[0], icons=icons,
                            )
                    action = "manage:" + arg
                elif task == "welcome":
                    if len(text) > 2000:
                        return ask(step, "متن شروع حداکثر ۲۰۰۰ حرف است.")
                    s.save("welcome", text)
                    set_icons(s, "welcome", "fa", rich_fields(msg)[0][1])
                    action = "home"
        key, _, arg = action.partition(":")

        def deliver(customer, oid):
            order = s.one("select * from orders where id=?", oid)
            fa = s.one("select lang from users where uid=?", customer)[0] == "fa"
            title = (
                ("✅ خرید موفق" if fa else "✅ Purchased")
                if order["pid"]
                else ("✅ کیف پول شارژ شد" if fa else "✅ Wallet credited")
            )
            send(
                title + f" · #{oid} · ${order['total']/100:.2f}",
                [[button("📦", "order:" + oid), button("🏠", "home")]],
                customer,
            )
            for code in s.delivery(customer, oid):
                send(code, [], customer, True)
            if customer != self.admin:
                remaining = (
                    f" · انبار {s.available(order['pid'])}"
                    if order["pid"]
                    else " · شارژ کیف پول"
                )
                send(
                    f"✅ #{oid} · {customer} · ${order['total']/100:.2f}" + remaining,
                    [[button("جزئیات", "inspect:" + oid)]],
                    self.admin,
                )
            return results

        if "successful_payment" in msg:
            q = msg["successful_payment"]
            oid = q["invoice_payload"]
            charge = q["telegram_payment_charge_id"]
            if s.one("select 1 from orders where ref=?", "stars:" + charge):
                return []
            if not commerce.review_stars(s, q, uid, True):
                s.run(
                    "insert or ignore into issues values(?,?,?,?)",
                    charge,
                    uid,
                    oid,
                    q["total_amount"],
                )
                send(
                    f"⚠️ پرداخت نیازمند تطبیق دستی #{oid} · {uid} · {q['total_amount']} XTR\n{charge}",
                    [[panel]],
                    self.admin,
                    True,
                )
                return send(
                    t(
                        "پرداخت نیاز به بررسی دارد، دوباره پرداخت نکنید.",
                        "Payment under review. Do not pay again.",
                    )
                )
            return deliver(uid, oid)
        if key == "identity":
            r = s.one("select state from identity where uid=?", uid)
            if r and r[0] == "review":
                return send(t("در انتظار بررسی مدیر", "Under review"))
            if r and r[0] == "verified":
                return send(t("قبلاً تأیید شده است", "Already verified"))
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

        def page(rows, route, number, last):
            number = int(number or 0)
            if number < 0:
                raise ValueError
            nav = []
            if number:
                nav.append(button("◀", f"{route}:{number-1}"))
            if len(rows) > (number + 1) * 16:
                nav.append(button("▶", f"{route}:{number+1}"))
            return rows[number * 16 : number * 16 + 16] + ([nav] if nav else []) + last

        def money(c):
            rate = int(s.setting("toman", os.getenv("TOMAN_RATE") or "0"))
            return f"${c/100:.2f}" + (
                f" (≈ {c*rate//100:,} " + t("تومان", "IRT") + ")" if rate else ""
            )

        def quote(pid, qty, code=""):
            total = commerce.price(s, uid, pid, qty, code) if pid else qty
            if not pid and not 100 <= total <= 10000000:
                raise ValueError
            token = secrets.token_hex(7)
            ratio = int(s.setting("ratio", "0"))
            stars = (total * ratio + 99) // 100
            s.run("delete from drafts where until<=?", time.time())
            s.run(
                "insert into drafts values(?,?,?,?)",
                token,
                uid,
                json.dumps([pid, qty, total, code, stars]),
                int(time.time()) + 1200,
            )
            rows = []
            if pid:
                p = s.one("select * from product where id=?", pid)
                stock = s.available(pid)
                body = (
                    t("روش پرداخت را انتخاب کنید", "Select payment")
                    + f"\n📦 {p['name']}\n✅ {stock} · "
                    + t("تحویل فوری", "Instant delivery")
                    + f"\n{qty} × ${p['price']/100:.2f}"
                )
                if total < qty * p["price"]:
                    body += f"\n🏷 −{money(qty*p['price']-total)}"
                rows.append(
                    [
                        button("−", f"change:{token}:{max(1,qty-1)}"),
                        button(str(qty), f"custom:{token}"),
                        button("+", f"change:{token}:{min(stock,qty+1)}"),
                    ]
                )
                rows.append(
                    [
                        button(t("تعداد دلخواه", "Custom quantity"), "custom:" + token),
                        button(
                            t("🛒 خرید همه", "Buy all") + f" ({stock})",
                            f"change:{token}:{stock}",
                        ),
                    ]
                )
                rows.append(
                    [
                        button(
                            t("💳 پرداخت از کیف پول", "Pay from wallet")
                            + f" (${user['balance']/100:.2f})",
                            "pay:wallet:" + token,
                        )
                    ]
                )
                rows.append(
                    [button(t("کد تخفیف دارم", "Promo code"), "promo:" + token)]
                )
            else:
                body = t("💳 شارژ کیف پول", "💳 Wallet top-up")
            body += "\n🧮 " + t("جمع کل", "Total") + " · " + money(total)
            if stars:
                rows.append(
                    [button(f"⭐ {stars} Stars", "pay:star:" + token, "success")]
                )
            if os.getenv("BSC_ADDRESS"):
                rows.append([button("USDT · BEP20", "pay:bsc:" + token)])
            if os.getenv("BANK_CARD") and os.getenv("TOMAN_RATE"):
                ok = s.one(
                    "select 1 from identity where uid=? and state='verified'", uid
                )
                rows.append(
                    [
                        button(
                            (
                                t("کارت به کارت", "Bank transfer")
                                if ok
                                else t("🪪 احراز هویت برای پرداخت ریالی", "Verify card")
                            ),
                            "pay:card:" + token if ok else "identity",
                        )
                    ]
                )
            if not pid and not rows:
                body += t("\nشارژ هنوز فعال نشده.", "\nTop-up is unavailable.")
            return send(
                body,
                rows + [[button(t("بازگشت", "Back"), f"p:{pid}" if pid else "wallet")]],
                icons=shift_icons(get_icons(s, "name", pid), t("روش پرداخت را انتخاب کنید", "Select payment") + "\n📦 ") if pid else None,
            )

        if key == "qty":
            pid, price, qty = map(int, arg.split(":"))
            if s.one("select 1 from product where id=? and price=?", pid, price):
                return quote(pid, qty)
            raise ValueError
        if key == "topup":
            return ask(
                key,
                t("💵 مبلغ شارژ به دلار، حداقل ۱ دلار", "Amount in USD, minimum $1"),
            )
        if not action and step == "topup":
            if not re.fullmatch(r"\d{1,6}([.٫]\d{1,2})?", text):
                raise ValueError
            from decimal import Decimal

            return quote(None, int(Decimal(text.replace("٫", ".")) * 100))
        if key in ("custom", "promo"):
            return ask(
                action,
                (
                    t("تعداد را بنویسید", "Enter quantity")
                    if key == "custom"
                    else t("کد تخفیف را بفرستید", "Enter promo code")
                ),
            )
        if not action and step.startswith(("custom:", "promo:")):
            key, arg = step.split(":")
        if key in ("change", "custom", "promo", "pay", "bsc", "card"):
            if key in ("card", "bsc"):
                method = key
                pid, price, qty = map(int, arg.split(":"))
                total = price * qty
                code = ""
                if not pid:
                    raise ValueError
            else:
                token = arg.split(":")[-1] if key == "pay" else arg.split(":")[0]
                draft = s.one(
                    "select data from drafts where token=? and uid=? and until>?",
                    token,
                    uid,
                    time.time(),
                )
                if not draft:
                    return send(
                        t(
                            "فاکتور منقضی شده یا استفاده شده است.",
                            "Quote expired or used.",
                        )
                    )
                pid, qty, total, code, stars = json.loads(draft[0])
                if key == "promo":
                    try:
                        return quote(pid, qty, text.upper())
                    except ValueError:
                        return ask(
                            step,
                            t(
                                "کد نامعتبر، مصرف‌شده یا منقضی است.",
                                "Invalid or expired code.",
                            ),
                        )
                if key == "change":
                    return quote(pid, int(arg.split(":")[1]), code)
                if key == "custom":
                    return quote(pid, int(text), code)
                method = arg.split(":")[0]
                s.run("delete from drafts where token=?", token)
            if method == "wallet" and (not pid or user["balance"] < total):
                return send(
                    t("موجودی کافی نیست.", "Insufficient credit."),
                    [[button(t("افزایش موجودی", "Top up"), "topup")], [home]],
                )
            if method == "card" and not (
                os.getenv("BANK_CARD")
                and os.getenv("TOMAN_RATE")
                and s.one(
                    "select 1 from identity where uid=? and state='verified'", uid
                )
            ):
                raise ValueError
            if method == "bsc" and not os.getenv("BSC_ADDRESS"):
                raise ValueError
            current = s.one(
                "select id from orders where uid=? and status in ('pending','authorized','review')",
                uid,
            )
            if current:
                return send(
                    t("یک فاکتور باز دارید.", "You have an open invoice."),
                    [[button("#" + current[0], "order:" + current[0])], [home]],
                )
            oid = commerce.reserve(s, uid, pid, qty, total, code)
            if method == "wallet":
                commerce.move(s, uid, -total, "-" + oid)
                s.settle(uid, oid, total, "wallet:" + oid)
                return deliver(uid, oid)
            if (
                method == "star"
                and (total * int(s.setting("ratio", "0")) + 99) // 100 != stars
            ):
                raise ValueError
            if method == "star" and stars > 0:
                s.run("insert into stars values(?,?,null)", oid, stars)
                title = (
                    s.one("select name from product where id=?", pid)[0]
                    if pid
                    else t("شارژ کیف پول", "Wallet credit")
                )
                results.append(
                    (
                        "sendInvoice",
                        dict(
                            chat_id=uid,
                            title=title[:32],
                            description=f"viperai · #{oid} · {money(total)}",
                            payload=oid,
                            provider_token="",
                            currency="XTR",
                            prices=[dict(label=title, amount=stars)],
                            start_parameter="invoice-" + oid,
                        ),
                    )
                )
                return send(
                    t("مهلت پرداخت ۲۰ دقیقه", "Pay within 20 minutes"),
                    [[button(t("لغو", "Cancel"), "cancel:" + oid)], [home]],
                )
            if method == "bsc":
                address = os.environ["BSC_ADDRESS"]
                amount = s.quote(uid, oid, address)
                return ask("tx:" + oid, invoice(oid, amount, address))
            if method != "card":
                raise ValueError
            rate = int(os.environ["TOMAN_RATE"])
            if rate * total < 100:
                raise ValueError
            s.save("rate:" + oid, str(rate))
            return ask(
                "receipt:" + oid,
                f"#{oid} · مهلت ۲۰ دقیقه\n{rate*total//100:,} تومان\n{os.environ['BANK_CARD']}\nعکس رسید را بفرستید.",
            )
        if key == "cancel":
            if not s.run(
                "update orders set status='expired' where uid=? and id=? and status='pending'",
                uid,
                arg,
            ).rowcount:
                raise ValueError
            s.run("insert or ignore into notices values(?)", arg)
            s.expire()
            return send(
                t(
                    "لغو شد. اگر پرداخت کرده‌اید به پشتیبانی پیام دهید.",
                    "Cancelled. Contact support if already paid.",
                )
            )
        if key == "retry":
            if not s.one("select 1 from orders where uid=? and id=?", uid, arg):
                raise ValueError
            step = "tx:" + arg
            text = s.setting("hash:" + arg)
            action = ""
        if not action and step.startswith("tx:"):
            oid = step.split(":")[1]
            try:
                s.save("hash:" + oid, bsc.parse_hash(text))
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
            prompts = {
                "ratio": "تعداد Stars برای یک دلار. صفر برای توقف صدور فاکتور جدید",
                "toman": "نرخ نمایشی تومان برای هر دلار",
                "dealer": "شناسه عددی مشتری | درصد نمایندگی (صفر برای حذف)",
                "voucher": "کد | درصد | اعتبار به روز | ظرفیت کل",
                "broadcast": "متن خبرنامه برای اعضایی که رضایت داده‌اند",
                "rename": "نام جدید محصول",
                "details": "متن جدید توضیحات و ضمانت",
                "cost": "هزینه تأمین هر واحد به دلار، مثلاً 12.50",
                "tiers": "حداقل تعداد و قیمت واحد به دلار، مثال 10=14.5,20=13.99 یا 0 برای حذف",
                "lookup": "شماره سفارش را بفرستید",
                "label": "نام جدید دکمه را بفرستید. برای بازنشانی - بفرستید.",
                "replace": "شماره سفارش برای جایگزینی یک کد از انبار",
            }
            if key in ("colors", "paint", "shade"):
                if key == "colors":
                    return send("رنگ کدام دکمه را تغییر می‌دهید؟", [
                        [styled(s, button(s.setting("label:" + a, title), "paint:" + a,
                                          {"lang": "success", "support": "danger"}.get(a, "primary")), a)]
                        for a, title in labels.items()
                    ] + [[button("رنگ دسته‌ها و محصولات", "tree:0")], [button("بازگشت", "options")]])
                target, _, style = arg.partition(":")
                if target in labels:
                    back_to = "colors"
                elif re.fullmatch(r"[cp][1-9][0-9]*", target):
                    back_to = ("tree:" if target[0] == "c" else "manage:") + target[1:]
                else:
                    raise ValueError
                if key == "shade":
                    if style not in COLORS:
                        raise ValueError
                    s.save("color:" + target, "" if style == "reset" else style)
                rows = []
                for code, name in COLORS.items():
                    choice = button(name, f"shade:{target}:{code}", code)
                    if code in ("default", "reset"):
                        choice.pop("style")
                    rows.append([choice])
                current = s.setting("color:" + target)
                return send("🎨 رنگ دکمه · " + COLORS.get(current, "رنگ اولیه") +
                            "\nتغییر در نمایش بعدی دکمه اعمال می‌شود.",
                            rows + [[button("بازگشت", back_to)]])
            if key in ("tree", "addcat", "inproduct"):
                route, _, number = arg.partition(":")
                cid = int(route)
                node = s.one("select * from categories where id=?", cid) if cid else None
                if cid and not node:
                    raise ValueError
                path = node["path"] if node else ""
                if key == "addcat":
                    return ask(action, "نام زیر‌دسته را بفرستید." if cid else "نام دسته اصلی را بفرستید.")
                if key == "inproduct":
                    if not cid:
                        raise ValueError
                    return ask(action, "📁 " + path.replace("/", " › ") +
                               "\nنام محصول را با ایموجی دلخواه بفرستید.")
                rows = []
                for child in s.run("select id,path from categories where parent=? order by path collate nocase", cid):
                    name = child["path"].split("/")[-1]
                    btn = rich_button(name, f"tree:{child['id']}", get_icons(s, "category", child["path"]))
                    rows.append([styled(s, btn, f"c{child['id']}")])
                if cid:
                    for item in s.run("select id,name,price,active from product where category=? order by id", path):
                        title = item["name"] + f" · ${item['price']/100:.2f}" + ("" if item["active"] else " · مخفی")
                        btn = rich_button(title, f"manage:{item['id']}", get_icons(s, "name", item["id"]))
                        rows.append([styled(s, btn, f"p{item['id']}")])
                actions = [[button("➕ زیردسته" if cid else "➕ دسته اصلی", f"addcat:{cid}")]]
                if cid:
                    actions[0].append(button("➕ محصول", f"inproduct:{cid}", "success"))
                    actions.append([button("🎨 رنگ دسته", f"paint:c{cid}")])
                    actions.append([button("بازگشت", f"tree:{node['parent']}"), panel])
                else:
                    actions.append([panel])
                return send(path.replace("/", " › ") or "📁 مدیریت دسته‌ها",
                            page(rows, f"tree:{cid}", number, actions),
                            icons=category_icons(s, path.split("/")) if path else None)
            if key == "catalog":
                return send(
                    "الگوها به‌صورت مخفی و بدون موجودی ساخته می‌شوند. قیمت اولیه ۰٫۰۱ دلار فقط جای‌نگهدار است. قبل از نمایش، قیمت و شرایط واقعی را ثبت کنید.",
                    [[button("ساخت الگوهای فروشگاه", "seed")], [panel]],
                )
            if key == "seed":
                for category, names in [
                    ("🧠 هوش مصنوعی/ChatGPT/PLUS", ["اشتراک یک ماهه", "تمدید شخصی"]),
                    ("🧠 هوش مصنوعی/ChatGPT/GO", ["اشتراک یک ماهه"]),
                    ("🧠 هوش مصنوعی/Gemini", ["Plus شش ماهه", "Pro لینک فعال‌سازی"]),
                    ("🧠 هوش مصنوعی/Claude", ["Pro"]),
                    ("🧠 هوش مصنوعی/Cursor", ["Pro"]),
                    ("🧠 هوش مصنوعی/Notion", ["Business"]),
                    ("🧠 هوش مصنوعی/Perplexity", ["Pro"]),
                    ("🧠 هوش مصنوعی/Grok", ["SuperGrok"]),
                    ("🎶 موسیقی/Spotify/Individual", ["یک ماهه", "سه ماهه"]),
                    ("🎁 تلگرام پرمیوم", ["سه ماهه", "شش ماهه", "یک ساله"]),
                    (
                        "سایر محصولات/CapCut",
                        ["Pro یک ماهه", "Pro هفت روزه", "Pro پانزده روزه"],
                    ),
                    ("سایر محصولات/Canva", ["Pro یک ماهه"]),
                ]:
                    s.category_id(category)
                    for name in names:
                        r = s.run(
                            "insert or ignore into product(category,name,price,details,active) values(?,?,1,'توضیحات و شرایط ضمانت را ثبت کنید',0)",
                            category,
                            name,
                        )
                        if r.rowcount:
                            s.save("template:" + str(r.lastrowid), "1")
                return send(
                    "الگوها در انبار هستند.", [[button("انبار", "inventory")], [panel]]
                )
            if key == "allorders":
                rows = [
                    [button(f"#{o[0]} · {o[1]} · {o[2]}", "inspect:" + o[0])]
                    for o in s.run(
                        "select id,uid,status from orders order by created desc,rowid desc"
                    )
                ]
                return send(
                    "سفارش‌های فروشگاه", page(rows, "allorders", arg, [[panel]])
                )
            if key == "inspect":
                step = "lookup"
                text = arg
                action = ""
            if key == "options":
                return send(
                    "تنظیمات فروشگاه",
                    [
                        [button("⭐ نرخ Stars", "ratio"), button("نرخ تومان", "toman")],
                        [button("نماینده", "dealer"), button("کد تخفیف", "voucher")],
                        [
                            button("خبرنامه", "broadcast"),
                            button("نام دکمه‌ها", "labels"),
                        ],
                        [button("🎨 رنگ دکمه‌ها", "colors")],
                        [button("بکاپ رمزدار روی سرور", "snapshot")],
                        [panel],
                    ],
                )
            if key == "labels":
                return send(
                    "دکمه را انتخاب کنید",
                    [
                        [button(s.setting("label:" + a, n), "label:" + a)]
                        for a, n in labels.items()
                    ]
                    + [[panel]],
                )
            if key == "snapshot":
                return send(
                    "نسخه رمزدار ذخیره شد · backups/" + commerce.snapshot(s), [[panel]]
                )
            if key in prompts:
                current = s.setting(key + (":" + arg if arg else ""))
                if key == "cost" and current:
                    current = f"${int(current)/100:.2f}"
                if key == "tiers" and current:
                    current = ", ".join(f"{n}={c/100:.2f}" for n, c in json.loads(current))
                if key in ("details", "rename"):
                    r = s.one("select name,details from product where id=?", arg)
                    if not r:
                        raise ValueError
                    current = r[int(key == "details")]
                    icons = get_icons(s, "name" if key == "rename" else "details", arg)
                    s.run("update users set step=? where uid=?", action, uid)
                    return send("فعلی · " + current + "\n" + prompts[key] + " (با ایموجی دلخواه)",
                                [[back]], icons=shift_icons(icons, "فعلی · "))
                return ask(
                    action,
                    ("فعلی · " + current + "\n" if current else "") + prompts[key],
                )
            if not action and step.split(":")[0] in prompts and text:
                k, _, a = step.partition(":")
                fields = [v.strip() for v in text.split("|")]
                if k == "cost":
                    try:
                        s.save(step, str(dollars(text, allow_zero=True)))
                    except ValueError:
                        return ask(step, prompts[k])
                elif k in ("ratio", "toman"):
                    if not 0 <= int(text) <= 100000000:
                        raise ValueError
                    s.save(step, str(int(text)))
                elif k == "dealer":
                    customer, pct = map(int, fields)
                    if not 0 <= pct <= 99 or customer <= 0:
                        raise ValueError
                    s.save("dealer:" + str(customer), str(pct))
                elif k == "voucher":
                    c, pct, days, uses = fields
                    if (
                        not re.fullmatch("[a-zA-Z0-9_-]{2,30}", c)
                        or not 1 <= int(pct) <= 99
                        or not 1 <= int(days) <= 3650
                        or int(uses) < 1
                    ):
                        raise ValueError
                    s.run(
                        "insert into coupons values(?,?,?,?)",
                        c.upper(),
                        int(pct),
                        int(time.time()) + 86400 * int(days),
                        int(uses),
                    )
                elif k == "broadcast":
                    s.save("draftnews", text[:3500])
                    return send(
                        text[:3500], [[button("تأیید ارسال", "publish")], [panel]]
                    )
                elif k == "tiers":
                    try:
                        s.save(step, json.dumps(dollar_tiers(text)))
                    except ValueError:
                        return ask(step, prompts[k])
                elif k in ("rename", "details"):
                    limit = 45 if k == "rename" else 1000
                    if len(text) > limit:
                        return ask(step, f"حداکثر {limit} حرف مجاز است.")
                    set_icons(s, "name" if k == "rename" else "details", a, rich_fields(msg)[0][1])
                    s.run(
                        (
                            "update product set name=? where id=?"
                            if k == "rename"
                            else "update product set details=? where id=?"
                        ),
                        text[: 45 if k == "rename" else 1000],
                        a,
                    )
                elif k == "label":
                    if a not in labels:
                        raise ValueError
                    if len(text) > 45:
                        return ask(step, "عنوان دکمه حداکثر ۴۵ حرف است.")
                    label = rich_button(text, a, rich_fields(msg)[0][1])
                    s.save(step, labels[a] if text == "-" else label["text"])
                    icon = label.get("icon_custom_emoji_id", "")
                    s.save("icon:" + a, icon)
                elif k in ("lookup", "replace"):
                    oid = text.lstrip("#")
                    o = s.one("select * from orders where id=?", oid)
                    if not o:
                        raise ValueError
                    rows = []
                    if o["status"] == "authorized" and o["expires"] < time.time():
                        s.save("unlock", secrets.token_hex(5) + ":" + oid)
                        rows.append(
                            [
                                button(
                                    "فقط پس از بررسی عدم وصول Stars، آزادسازی",
                                    "unlock:" + s.setting("unlock"),
                                    "danger",
                                )
                            ]
                        )
                    if o["status"] == "paid" and o["pid"]:
                        s.save("replace_token", secrets.token_hex(5) + ":" + oid)
                        rows.append(
                            [
                                button(
                                    "ارسال یک کد جایگزین از انبار",
                                    "swap:" + s.setting("replace_token"),
                                    "danger",
                                )
                            ]
                        )
                    return send(
                        f"#{oid} · {o['uid']} · محصول {o['pid']} × {o['qty']} · {o['status']} · {money(o['total'])}",
                        rows + [[panel]],
                    )
                return send(
                    "ثبت شد ✅",
                    [
                        (
                            [button("محصول", "manage:" + a)]
                            if k in ("cost", "details", "rename", "tiers")
                            else [panel]
                        )
                    ],
                )
            if key == "swap" and arg and arg == s.setting("replace_token"):
                oid = arg.split(":")[1]
                o = s.one("select * from orders where id=? and status='paid'", oid)
                r = s.one(
                    "select id,secret from stock where pid=? and oid is null order by id limit 1",
                    o["pid"],
                )
                if not r:
                    return send("موجودی کافی نیست")
                s.run("update stock set oid=? where id=?", oid, r[0])
                s.run(
                    "insert into replacements values(?,?,?)",
                    oid,
                    r[0],
                    int(time.time()),
                )
                s.run(
                    "update sales set cost=cost+? where oid=?",
                    int(s.setting("cost:" + str(o["pid"]), "0")),
                    oid,
                )
                s.save("replace_token", "")
                send(
                    "🔁 #" + oid + "\n" + s.box.decrypt(r[1]).decode(),
                    [],
                    o["uid"],
                    True,
                )
                return send("کد جایگزین ثبت شد.", [[panel]])
            if key == "publish" and s.setting("draftnews"):
                for r in s.run("select uid from members where news=1"):
                    send(s.setting("draftnews"), [[button("🛍", "shop")]], r[0])
                s.save("draftnews", "")
                return send("در صف ارسال", [[panel]])
            if key == "stats":
                n, rev, cost = s.one(
                    "select count(*),coalesce(sum(total),0),coalesce(sum(cost),0) from orders left join sales on id=oid where status='paid' and pid is not null"
                )
                return send(
                    f"فروش موفق {n} · {money(rev)}\nهزینه ثبت‌شده {money(cost)}\nسود ناخالص برآوردی {money(rev-cost)}\nکاربران {s.one('select count(*) from users')[0]}\nموجودی آزاد {s.one('select count(*) from stock where oid is null')[0]}",
                    [[panel]],
                )
            if key == "admin":
                return send(
                    "⚙️ مدیریت viperai",
                    [
                        [button("📁 دسته‌ها و محصولات", "tree:0")],
                        [button("➕ ثبت سریع", "create"), button("📦 انبار", "inventory")],
                        [
                            button("الگوهای محصولات", "catalog"),
                            button("همه سفارش‌ها", "allorders"),
                        ],
                        [button("🎫 تیکت‌ها", "inbox"), button("متن شروع", "welcome")],
                        [button("📊 آمار", "stats"), button("صف بررسی", "review")],
                        [
                            button("سفارش و جایگزینی", "lookup"),
                            button("تنظیمات", "options"),
                        ],
                        [home],
                    ],
                )
            if key == "unlock" and arg and arg == s.setting("unlock"):
                oid = arg.split(":")[1]
                if not s.run(
                    "update orders set status='expired' where status='authorized' and id=? and expires<?",
                    oid,
                    time.time(),
                ).rowcount:
                    raise ValueError
                s.save("unlock", "")
                s.expire()
                return send("رزرو آزاد شد", [[panel]])
            if key == "welcome":
                return ask(
                    key,
                    s.setting("welcome", "متن پیش‌فرض")
                    + "\nمتن شروع فارسی را بفرستید.",
                )
            if key == "create":
                return ask(
                    key,
                    "ایموجی پرمیوم را از کیبورد تلگرام انتخاب کنید.\nایموجی | نام محصول\nیا دسته | نام محصول\n\nثبت یک‌جا\nدسته | نام محصول | قیمت به دلار | توضیحات\nمثال\nهوش مصنوعی | 🤖 ChatGPT Plus | 15.01 | ضمانت یک ماهه",
                )
            if key == "inventory":
                rows = [
                    [rich_button(f"{p['category']} · {p['name']}", f"manage:{p['id']}",
                                 shift_icons(get_icons(s, "name", p["id"]), p["category"]+" · ")
                                 or category_icons(s, p["category"].split("/"), "/"))]
                    for p in s.run("select * from product order by id desc")
                ]
                return send("📦 انبار", page(rows, "inventory", arg, [[panel]]))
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
                        "هر کد یا لینک مجاز را در یک خط بفرستید یا فایل TXT یا XLSX تک‌ستونی ارسال کنید."
                        if key == "load"
                        else PRICE_HINT
                    ),
                )
            if (
                key in ("manage", "toggle")
                and s.setting("priced:" + arg)
                and s.one(
                    "select 1 from product where id=? and details!=?",
                    arg,
                    "توضیحات و شرایط ضمانت را ثبت کنید",
                )
            ):
                s.save("template:" + arg, "0")
            if key in ("manage", "toggle"):
                if key == "toggle":
                    if s.setting("template:" + arg) == "1":
                        return send(
                            "ابتدا قیمت واقعی و توضیحات را ثبت کنید.",
                            [[button("محصول", "manage:" + arg)]],
                        )
                    s.run("update product set active=1-active where id=?", arg)
                p = s.one("select * from product where id=?", arg)
                if not p:
                    raise ValueError
                preview, icons = product_fields(s, p, f"#{arg} · ", details=True)
                cid = s.category_id(p["category"])
                return send(
                    preview + f"\n💵 ${p['price']/100:.2f} · موجودی {s.available(arg)}",
                    [
                        [
                            button("افزودن موجودی", "load:" + arg),
                            button("قیمت", "price:" + arg),
                        ],
                        [
                            button("نام", "rename:" + arg),
                            button("توضیحات", "details:" + arg),
                        ],
                        [
                            button("قیمت پلکانی", "tiers:" + arg),
                            button("هزینه تأمین", "cost:" + arg),
                        ],
                        [button("➕ محصول دیگر در همین دسته", f"inproduct:{cid}")],
                        [button("🎨 رنگ محصول", "paint:p" + arg),
                         button("📁 دسته محصول", f"tree:{cid}")],
                        *(
                            [[button("دریافت از تأمین‌کننده", "pull:" + arg)]]
                            if os.getenv("SUPPLIER_URL")
                            else []
                        ),
                        [
                            button(
                                "مخفی کردن" if p["active"] else "نمایش", "toggle:" + arg
                            )
                        ],
                        [panel],
                    ],
                    icons=icons,
                )

        if key in ("shop", "cat", "browse"):
            if key == "cat":
                arg = arg + ":99:0"
                key = "browse"
            path = []
            number = arg
            if key == "browse":
                anchor, depth, number = arg.split(":")
                r = s.one("select category from product where id=?", anchor)
                if not r:
                    raise ValueError
                path = r[0].split("/")[: int(depth)]
            nodes = {}
            rows = []
            for p in s.run("select * from product where active order by category,name"):
                parts = p["category"].split("/")
                if parts[: len(path)] != path:
                    continue
                if len(parts) > len(path):
                    nodes.setdefault(parts[len(path)], p["id"])
                else:
                    label = f"{p['name']} — ${p['price']/100:.2f}"
                    if not s.available(p["id"]):
                        label += t(" | ناموجود", " | Sold out")
                    rows.append([styled(s, rich_button(label, f"p:{p['id']}", get_icons(s, "name", p["id"])), f"p{p['id']}")])
            buttons = []
            for name, i in nodes.items():
                target = "/".join(path + [name])
                btn = rich_button(name, f"browse:{i}:{len(path)+1}:0", get_icons(s, "category", target))
                buttons.append(styled(s, btn, f"c{s.category_id(target)}"))
            rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)] + rows
            route = f"browse:{anchor}:{len(path)}" if path else "shop"
            parent = f"browse:{anchor}:{len(path)-1}:0" if path else "home"
            return send(
                " › ".join(path)
                or t("📁 دسته‌ها را انتخاب کنید", "📁 Choose a category"),
                page(
                    rows,
                    route,
                    number,
                    [
                        [
                            button(t("🔎 جستجو", "Search"), "search"),
                            button(t("درخواست محصول", "Request product"), "request"),
                        ],
                        [
                            button(t("به‌روزرسانی", "Refresh"), action),
                            button(t("بازگشت", "Back"), parent),
                        ],
                    ],
                ),
                icons=category_icons(s, path),
            )
        if key == "search":
            return ask(key, t("نام محصول را بنویسید", "Product name"))
        if not action and step == "search":
            rows = [
                [styled(s, rich_button(p["name"], f"p:{p['id']}", get_icons(s, "name", p["id"])), f"p{p['id']}")]
                for p in s.run("select * from product where active")
                if text.casefold() in (p["category"] + " " + p["name"]).casefold()
            ]
            return send(t("نتایج", "Results") + f" · {len(rows)}", rows[:90] + [[home]])
        if key in ("p", "watch"):
            p = s.one("select * from product where active and id=?", arg)
            if not p:
                raise ValueError
            if (
                key == "watch"
                and not s.run(
                    "delete from watch where uid=? and pid=?", uid, arg
                ).rowcount
            ):
                s.run("insert into watch values(?,?)", uid, arg)
            watched = s.one("select 1 from watch where uid=? and pid=?", uid, arg)
            stock = s.available(arg)
            sold = s.one(
                "select coalesce(sum(qty),0) from orders where pid=? and status='paid'",
                arg,
            )[0]
            tiers = "".join(
                f"\n🛍 {n}+ · {money(c)}"
                for n, c in json.loads(s.setting("tiers:" + arg, "[]"))
            )
            title, icons = product_fields(s, p, details=True)
            body = (
                title + "\n\n🔥 "
                + t("تعداد فروش", "Sold")
                + f" · {sold}\n📦 "
                + t("موجودی", "Stock")
                + f" · {stock}\n💵 {money(p['price'])}"
                + tiers
            )
            rows = []
            if stock and (
                user["balance"]
                or int(s.setting("ratio", "0"))
                or os.getenv("BSC_ADDRESS")
                or (os.getenv("BANK_CARD") and os.getenv("TOMAN_RATE"))
            ):
                rows.append(
                    [button(t("خرید", "Buy"), f"qty:{arg}:{p['price']}:1", "success")]
                )
            rows += [
                [
                    button(
                        (
                            t("🔕 لغو اعلان", "Unsubscribe")
                            if watched
                            else t(
                                "🔔 خبرم کن وقتی موجود شد یا قیمت کم شد",
                                "Stock and price alerts",
                            )
                        ),
                        "watch:" + arg,
                    )
                ],
                [button(t("بازگشت", "Back"), "cat:" + arg), home],
            ]
            return send(body, rows, icons=icons)
        if key == "support":
            s.run("update users set step='ticket' where uid=?", uid)
            return send(
                t(
                    "🎧 بخش پشتیبانی · @vipersupp\nپیام خود را بنویسید یا انتخاب کنید.",
                    "🎧 Support · @vipersupp\nWrite a message or choose below.",
                ),
                [
                    [
                        button(t("تیکت جدید", "New ticket"), "subject"),
                        button(t("تیکت‌های من", "My tickets"), "mine"),
                    ],
                    [button(t("مشکل سفارش", "Order issue"), "orders")],
                    [home],
                ],
            )
        if key == "subject":
            return ask(key, t("موضوع تیکت را بنویسید", "Subject"))
        if not action and step == "subject":
            return ask(
                "ticket:" + text[:100],
                t(
                    "پیام خود را بنویسید. رمز یا کد ورود نفرستید.",
                    "Message. Never send passwords or login codes.",
                ),
            )
        if key == "request":
            return ask(
                "ticket:📦 درخواست محصول",
                t("چه محصولی نیاز دارید؟", "Which product do you need?"),
            )
        if key == "issue":
            if not s.one("select 1 from orders where uid=? and id=?", uid, arg):
                raise ValueError
            return ask(
                "ticket:#" + arg,
                t("مشکل این سفارش را توضیح دهید.", "Describe the issue."),
            )
        if key == "mine":
            return send(
                t("تیکت‌های من", "My tickets"),
                page(
                    [
                        [
                            button(
                                ("✅ " if r[2] else "⏳ ") + f"#{r[0]} {r[1][:32]}",
                                f"thread:{r[0]}",
                            )
                        ]
                        for r in s.run(
                            "select id,body,reply from tickets where uid=? order by id desc",
                            uid,
                        )
                    ],
                    "mine",
                    arg,
                    [[home]],
                ),
            )
        if key == "thread":
            r = s.one("select body,reply from tickets where uid=? and id=?", uid, arg)
            if not r:
                raise ValueError
            return send(
                r[0] + "\n\n💬 " + (r[1] or t("در انتظار پاسخ", "Waiting")),
                [[button(t("پیگیری", "Follow up"), "follow:" + arg)], [home]],
                private=True,
            )
        if key == "follow":
            if not s.one("select 1 from tickets where uid=? and id=?", uid, arg):
                raise ValueError
            return ask("ticket:↩ #" + arg, t("پیام خود را بنویسید", "Your message"))
        if key == "orders":
            rows = [
                [button(f"#{o[0]} · {o[1]} · {o[2]}", "order:" + o[0])]
                for o in s.run(
                    "select o.id,coalesce(name,'💳'),status from orders o left join product p on p.id=o.pid where uid=? order by created desc,o.rowid desc",
                    uid,
                )
            ]
            return send(
                t("📦 سفارش‌ها", "Orders") + f" · {len(rows)}",
                page(rows, "orders", arg, [[home]]),
            )
        if key == "order":
            o = s.one(
                "select o.*,coalesce(sales.title,p.name,'💳') title from orders o left join product p on p.id=o.pid left join sales on sales.oid=o.id where o.uid=? and o.id=?",
                uid,
                arg,
            )
            if not o:
                raise ValueError
            if o["status"] == "pending":
                row = s.one("select micro,address from crypto where oid=?", arg)
                if row and row["address"].startswith("0x"):
                    return ask("tx:" + arg, invoice(arg, *row))
                if s.setting("rate:" + arg):
                    return ask(
                        "receipt:" + arg,
                        f"#{arg} · {int(s.setting('rate:'+arg))*o['total']//100:,} تومان\nعکس رسید را بفرستید.",
                    )
            rows = []
            if o["status"] == "pending":
                rows.append([button(t("لغو", "Cancel"), "cancel:" + arg)])
            if o["status"] == "paid" and o["pid"]:
                rows.append(
                    [
                        button(
                            t("📁 اطلاعات تحویل‌شده", "Show delivery"), "codes:" + arg
                        ),
                        button(t("خرید مجدد", "Buy again"), f"p:{o['pid']}"),
                    ]
                )
            rows += [
                [
                    button(t("پشتیبانی", "Report issue"), "issue:" + arg),
                    button(t("لیست سفارش‌ها", "Orders"), "orders"),
                ],
                [home],
            ]
            status = t(
                dict(
                    paid="تأیید شده",
                    pending="در انتظار پرداخت",
                    authorized="در حال پردازش",
                    review="در حال بررسی",
                    expired="بسته شده",
                ).get(o["status"], o["status"]),
                o["status"],
            )
            return send(
                f"🧾 #{arg}\n📌 {o['title']} × {o['qty'] or 1}\n{status}\n💵 {money(o['total'])}\n⏱ "
                + time.strftime("%Y/%m/%d %H:%M UTC", time.gmtime(o["created"])),
                rows,
            )
        if key == "codes":
            for line in s.delivery(uid, arg):
                send(line, [], private=True)
            return send("#" + arg, [[button(t("بازگشت", "Back"), "order:" + arg)]])
        if key == "wallet":
            return send(
                t("💳 موجودی کیف پول", "Wallet balance")
                + "\n"
                + money(user["balance"]),
                [
                    [button(t("افزایش موجودی", "Top up"), "topup", "success")],
                    [button(t("گردش حساب", "Transactions"), "history")],
                    [home],
                ],
            )
        if key == "history":
            lines = [
                f"{r[0]/100:+.2f} USD · {r[1]}"
                for r in s.run(
                    "select delta,reason from ledger where uid=? order by id desc limit 50",
                    uid,
                )
            ]
            return send("💳\n" + "\n".join(lines))
        if key in ("profile", "news"):
            if key == "news":
                s.run("update members set news=1-news where uid=?", uid)
            news = s.one("select news from members where uid=?", uid)[0]
            n, spent = s.one(
                "select count(*),coalesce(sum(total),0) from orders where uid=? and status='paid' and pid is not null",
                uid,
            )
            return send(
                f"👤 {uid}\n💳 {money(user['balance'])}\n📦 {n} · {money(spent)}\n"
                + t("تخفیف نمایندگی", "Reseller discount")
                + f" · {s.setting('dealer:'+str(uid),'0')}%",
                [
                    [
                        button(t("سفارش‌ها", "Orders"), "orders"),
                        button(t("کیف پول", "Wallet"), "wallet"),
                    ],
                    [
                        button(
                            (
                                t("🔕 لغو خبرنامه", "Mute news")
                                if news
                                else t("🔔 عضویت در خبرنامه", "Subscribe to news")
                            ),
                            "news",
                        )
                    ],
                    [home],
                ],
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
        for row in rows:
            for btn in row:
                a = btn["callback_data"]
                styled(s, btn, a)
                if not en:
                    btn["text"] = s.setting("label:" + a, btn["text"])
                icon = s.setting("icon:" + a)
                if icon:
                    btn["icon_custom_emoji_id"] = icon
        if owner:
            rows.append([panel])
        return send(
            t(
                s.setting(
                    "welcome",
                    "🛍 فروشگاه viperai\nهر چیزی که نیاز داری اینجا هست\n\n🏪 فروشگاه — موجودی لحظه‌ای و خرید سریع\n\n💳 کیف پول — افزایش موجودی\n\n👤 پروفایل — اطلاعات کاربر\n\n📦 سفارش‌ها — مشاهده‌ی لیست سفارش‌ها\n\n🎧 پشتیبانی — راهنمایی و مشکلات سفارش\n\nیکی از گزینه‌های زیر را انتخاب کنید 👇\n\n@viperping",
                ),
                "🛍 viperai\nChoose an option below 👇\n@viperping",
            ),
            rows,
            icons=None if en else get_icons(s, "welcome", "fa"),
        )


def maintenance(s):
    now = int(time.time())
    if int(s.setting("maintenance", "0")) > now - 45:
        return
    s.save("maintenance", str(now))

    def notify(uid, text, action):
        payload = dict(
            chat_id=uid,
            text=text,
            reply_markup={"inline_keyboard": [[button("🛍", action)]]},
        )
        s.run(
            "insert into queue(method,payload) values('sendMessage',?)",
            s.box.encrypt(json.dumps(payload).encode()),
        )

    s.expire()
    for r in s.run(
        "select id from orders where status='authorized' and expires<? and not exists(select 1 from notices where oid=id)",
        now,
    ).fetchall():
        s.run("insert into notices values(?)", r[0])
        notify(int(os.environ["ADMIN_ID"]), "بررسی وصول Stars · #" + r[0], "lookup")
    for r in s.run(
        "select uid,id from orders where status='expired' and expires between ? and ? and not exists(select 1 from notices where oid=id) limit 100",
        now - 86400,
        now,
    ).fetchall():
        s.run("insert into notices values(?)", r[1])
        notify(
            r[0],
            "⌛️ #"
            + r[1]
            + " · مهلت پرداخت تمام شد. اگر پرداخت کرده‌اید با پشتیبانی تماس بگیرید. / Expired",
            "issue:" + r[1],
        )
    for r in s.run(
        "select uid from members where news=1 and reminded=0 and seen<? limit 40",
        now - 14 * 86400,
    ).fetchall():
        s.run("update members set reminded=1 where uid=?", r[0])
        notify(
            r[0],
            "👋 سری به محصولات جدید viperai بزنید. / Discover new products",
            "shop",
        )


def main():
    if os.getenv("STORE_TEST_MODE") != "1":
        for key in ("BSC_ADDRESS", "BANK_CARD", "TOMAN_RATE"):
            os.environ.pop(key, None)
    token = os.environ["BOT_TOKEN"]
    db = Store(Path(os.environ["STORE_DIR"]) / "shop.sqlite", os.environ["STORE_KEY"])
    bot = Bot(db, int(os.environ["ADMIN_ID"]))
    db.run(
        "create table if not exists queue(id integer primary key,method text,payload blob,attempts integer default 0)"
    )
    while True:
        try:
            with db.db:
                maintenance(db)
            for job in db.run(
                "select * from queue order by (method='answerPreCheckoutQuery') desc,id limit 8"
            ).fetchall():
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
                    if error.code == 400 and job["method"] == "sendMessage":
                        payload = json.loads(db.box.decrypt(job["payload"]))
                        if plain_fallback(payload):
                            with db.db:
                                db.run(
                                    "update queue set payload=? where id=?",
                                    db.box.encrypt(json.dumps(payload).encode()),
                                    job["id"],
                                )
                            continue
                with db.db:
                    db.run("delete from queue where id=?", job["id"])
            pending = db.one("select 1 from queue")
            updates = api(
                token,
                "getUpdates",
                offset=int(db.setting("offset", "0")),
                timeout=0 if pending else 25,
                allowed_updates=["message", "callback_query", "pre_checkout_query"],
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
                    except (
                        ValueError,
                        sqlite3.IntegrityError,
                        OverflowError,
                        IndexError,
                    ):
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
