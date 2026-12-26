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
    timeout = (
        45
        if method == "getUpdates"
        else 4 if method in ("answerPreCheckoutQuery", "answerCallbackQuery") else 8
    )
    with urllib.request.urlopen(req, timeout=timeout) as r:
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
    icons = getattr(label, "icons", [])
    result = (
        rich_button(str(label), data, icons)
        if icons
        else dict(text=str(label), callback_data=data)
    )
    chosen = getattr(label, "style", "") or style
    if chosen == "default":
        result.pop("style", None)
    else:
        result["style"] = chosen
    return result


PRICE_HINT = "قیمت را به دلار وارد کنید. مثال: 15، 15.1 یا 15.01"
COLORS = {
    "primary": "🔵 آبی",
    "success": "🟢 سبز",
    "danger": "🔴 قرمز",
    "default": "پیش‌فرض تلگرام",
    "reset": "بازنشانی",
}


def dollars(value, allow_zero=False):
    """Parse USD at the input boundary only. Ledger amounts remain integers."""
    match = re.fullmatch(
        r"\s*\$?\s*(\d{1,7})(?:[.٫](\d{1,2}))?\s*(?:دلار|USD)?\s*", value, re.I
    )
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
            if entity.get("type") != "custom_emoji" or not entity.get(
                "custom_emoji_id"
            ):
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
    return dict(
        button(plain or "•", data), icon_custom_emoji_id=icon["custom_emoji_id"]
    )


def emoji_key(field, value):
    return "custom:" + field + ":" + str(value)


def get_icons(db, field, value):
    return json.loads(db.setting(emoji_key(field, value), "[]"))


def set_icons(db, field, value, icons):
    db.save(emoji_key(field, value), json.dumps(icons))


def category_caption(db, parts, separator=" › "):
    title = Caption("")
    for i, part in enumerate(parts):
        path = "/".join(parts[: i + 1])
        cid = db.one("select id from categories where path=?", path)
        label = (
            CategoryButton(db, cid[0]).current(None)
            if cid
            else Caption(part, get_icons(db, "category", path))
        )
        title += (separator if i else "") + label
    return title


def product_fields(db, product, prefix="", separator=" › ", details=False):
    title = Caption(prefix) + category_caption(
        db, product["category"].split("/"), separator
    )
    before = title + " › "
    icons = before.icons + shift_icons(get_icons(db, "name", product["id"]), before)
    body = str(before) + product["name"]
    if details:
        body += "\n\n"
        icons.extend(shift_icons(get_icons(db, "details", product["id"]), body))
        body += product["details"]
    return body, icons


def plain_fallback(payload):
    # Retry a rejected keyboard icon without losing product emoji in the body.
    removed = False
    for row in payload.get("reply_markup", {}).get("inline_keyboard", []):
        for btn in row:
            if btn.pop("icon_custom_emoji_id", None):
                removed = True
    if removed:
        return True
    entities = payload.pop("entities", [])
    ordinary = [e for e in entities if e["type"] != "custom_emoji"]
    if ordinary and len(ordinary) < len(entities):
        payload["entities"] = ordinary
    return bool(entities)


# Keep Telegram entity offsets when a translated caption is joined to dynamic text.
class Caption(str):
    def __new__(cls, text, icons=(), style=""):
        obj = super().__new__(cls, text)
        obj.icons, obj.style = list(icons), style
        return obj

    def __add__(self, other):
        return Caption(
            str(self) + str(other),
            self.icons + shift_icons(getattr(other, "icons", []), self),
            self.style or getattr(other, "style", ""),
        )

    def __radd__(self, other):
        return Caption(other) + self


GROUPS = {
    "main": "خانه و زبان",
    "shop": "فروشگاه و جستجو",
    "pay": "خرید و پرداخت",
    "wallet": "کیف پول و پروفایل",
    "orders": "سفارش و تحویل",
    "help": "پشتیبانی",
    "alerts": "اعلان‌ها",
    "bank": "بررسی پرداخت",
    "admin": "پنل مدیریت",
    "stock": "مدیریت محصول",
    "nav": "مسیریابی و خطاها",
    "tools": "دکمه‌های مدیریت و ویرایش",
}
HOME_IDS = {"shop", "wallet", "profile", "orders", "support", "lang"}


def variables(body):
    return sorted(re.findall(r"\{[a-z_]+\}", body))


def interpolate(template, fields):
    # No eval, attribute access or recursive substitution of customer input.
    out = Caption("")
    index = offset = 0
    for match in re.finditer(r"\{([a-z_]+)\}", template):
        part = template[index : match.start()]
        end = offset + units(part)
        out += Caption(
            part,
            [
                dict(e, offset=e["offset"] - offset)
                for e in template.icons
                if offset <= e["offset"] < end
            ],
        )
        out += fields[match[1]]
        index = match.end()
        offset = end + units(match[0])
    out += Caption(
        template[index:],
        [
            dict(e, offset=e["offset"] - offset)
            for e in template.icons
            if e["offset"] >= offset
        ],
    )
    out.style = template.style
    return out


class StoreUI:
    def __init__(self, db, en=False):
        self.db = db
        self.lang = "en" if en else "fa"

    def key(self, item):
        return "ui:" + self.lang + ":" + item

    def current(self, item):
        group, kind, fa, en, style = commerce.UI_ITEMS[item]
        value = en if self.lang == "en" else fa
        icons = []
        if item == "welcome" and self.lang == "fa":
            value = self.db.setting("welcome", fa)
            icons = get_icons(self.db, "welcome", "fa")
        if item in HOME_IDS:
            style = self.db.setting("color:" + item) or style
            if self.lang == "fa":
                value = self.db.setting("label:" + item, fa)
        data = json.loads(self.db.setting(self.key(item), "{}"))
        if item in ("product", "checkout") and "text" in data:
            # Remove obsolete sales/instant-delivery fields and keep UTF-16 offsets valid.
            pattern = (
                r"(?m)^[^{}\n]*\{sold\}[^{}\n]*\n?|\{sold\}"
                if item == "product"
                else r" · (?:تحویل فوری|Instant delivery)"
            )
            body = data["text"]
            entities = data.get("icons", [])
            for match in reversed(list(re.finditer(pattern, body))):
                start, end = match.span()
                left, right = units(body[:start]), units(body[:end])
                entities = [
                    e for e in entities if e["offset"] + e["length"] <= left
                ] + [
                    dict(e, offset=e["offset"] - right + left)
                    for e in entities
                    if e["offset"] >= right
                ]
                body = body[:start] + body[end:]
            data["text"], data["icons"] = body, entities
        if item in HOME_IDS and self.lang == "fa" and "text" not in data:
            icon = self.db.setting("icon:" + item)
            if icon:
                value = "⭐ " + value
                icons = [
                    dict(type="custom_emoji", offset=0, length=1, custom_emoji_id=icon)
                ]
        return Caption(
            data.get("text", value), data.get("icons", icons), data.get("style", style)
        )

    def __call__(self, item, **fields):
        value = self.current(item)
        if fields:
            return interpolate(value, fields)
        return value

    def save(self, item, text=None, icons=None, style=None):
        data = json.loads(self.db.setting(self.key(item), "{}"))
        if text is not None:
            data.update(text=text, icons=icons)
        if style:
            data["style"] = style
        self.db.save(self.key(item), json.dumps(data))

    def reset(self, item):
        self.db.run("delete from settings where k=?", self.key(item))
        if item in HOME_IDS and self.lang == "en":
            self.save(item, style=commerce.UI_ITEMS[item][4])
        if self.lang == "fa":
            if item == "welcome":
                self.db.run(
                    "delete from settings where k in ('welcome','custom:welcome:fa')"
                )
            if item in HOME_IDS:
                for prefix in ("label:", "icon:", "color:"):
                    self.db.run("delete from settings where k=?", prefix + item)


def emoji_ranges(current):
    # Custom emoji entities are authoritative; also list standard emoji clusters.
    raw = current.encode("utf-16-le")
    spans = []
    for e in current.icons:
        start = len(raw[: 2 * e["offset"]].decode("utf-16-le"))
        end = len(raw[: 2 * (e["offset"] + e["length"])].decode("utf-16-le"))
        spans.append((start, end))
    emoji = r"[\U0001F000-\U0001FAFF\u2600-\u27bf\u2300-\u23ff\u2b00-\u2bff]\ufe0f?[\U0001F3FB-\U0001F3FF]?"
    for m in re.finditer(
        r"[\U0001F1E6-\U0001F1FF]{2}|[0-9#*]\ufe0f?\u20e3|"
        + emoji
        + "(?:\u200d"
        + emoji
        + ")*",
        current,
    ):
        if not any(a < m.end() and b > m.start() for a, b in spans):
            spans.append(m.span())
    return sorted(spans)


class ProductUI:
    def __init__(self, db, field, pid):
        self.db, self.field, self.pid = db, field, pid
        self.original_key = "original:" + field + ":" + pid
        if not db.setting(self.original_key):
            value = self.current(None)
            db.save(self.original_key, json.dumps([str(value), value.icons]))

    def original(self):
        return Caption(*json.loads(self.db.setting(self.original_key)))

    def current(self, item):
        row = self.db.one("select name,details from product where id=?", self.pid)
        if not row:
            raise ValueError
        return Caption(row[self.field], get_icons(self.db, self.field, self.pid))

    def save(self, item, text, icons):
        sql = (
            "update product set name=? where id=?"
            if self.field == "name"
            else "update product set details=? where id=?"
        )
        self.db.run(sql, text, self.pid)
        set_icons(self.db, self.field, self.pid, icons)

    def reset(self, item):
        original = self.original()
        self.save(item, str(original), original.icons)


def marked(text, kind):
    return Caption(text, [dict(type=kind, offset=0, length=units(text))])


def alert_caption(template, product, cents, old, stock, rate, en):
    price = f"${cents/100:.2f}"
    if rate:
        price += f" (≈ {cents*rate//100:,} " + ("IRT" if en else "تومان") + ")"
    # Round half up using integer cents, keeping small nonzero discounts visible.
    pct = (200 * (old - cents) + old) // (2 * old) if old else 0
    percent = (
        "<1" if pct == 0 and old > cents else (">99" if pct >= 100 else str(pct))
    ) + ("%" if en else "٪")
    body = interpolate(
        template,
        dict(
            product=product,
            price=marked(price, "bold"),
            old=marked(f"${old/100:.2f}", "strikethrough"),
            stock=str(stock),
            percent=percent,
        ),
    )
    heading = template.partition("\n")[0]
    if heading.strip() and not variables(heading):
        body.icons.append(dict(type="bold", offset=0, length=units(heading)))
    return body


def low_stock_caption(s, product, remaining, ui):
    heading, icons = product_fields(s, product, separator=" — ")
    return ui("stock_warning", product=Caption(heading, icons), stock=str(remaining))


def product_alerts(s, p, old, send, preview_uid=None):
    pid = p["id"]
    stock = s.available(pid)
    rate = int(s.setting("toman", os.getenv("TOMAN_RATE") or "0"))
    heading, icons = product_fields(s, p, separator=" — ")
    recipients = [(preview_uid,)] if preview_uid is not None else s.run(
        "select uid from watch where pid=? union select uid from members where news=1",
        pid,
    )
    for row in recipients:
        uid = row[0]
        if s.setting(f"blocked:{uid}") == "1":
            continue
        recipient = for_user(s, uid)
        caption = alert_caption(
            recipient.current("drop" if old else "available"),
            Caption(heading, icons),
            p["price"],
            old,
            stock,
            rate,
            recipient.lang == "en",
        )
        send(caption, [[button(recipient("alertbuy"), f"p:{pid}")]], uid)


class CategoryButton:
    def __init__(self, db, cid):
        self.db = db
        self.key = "category-button:" + str(cid)
        row = db.one("select path from categories where id=?", cid)
        if not row:
            raise ValueError
        self.path = row[0]

    def original(self):
        return Caption(
            self.path.split("/")[-1], get_icons(self.db, "category", self.path)
        )

    def current(self, item):
        data = self.db.setting(self.key)
        return Caption(*json.loads(data)) if data else self.original()

    def save(self, item, text, icons):
        self.db.save(self.key, json.dumps([text, icons]))

    def reset(self, item):
        self.db.run("delete from settings where k=?", self.key)


def editor(s, uid, action, step, msg, send, panel):
    # Only called from the owner's private conversation.
    key, _, arg = action.partition(":")
    if not action and step.startswith("design"):
        key, _, arg = step.partition(":")
        if key == "designwrite":
            key = "designinput"
    controls = for_user(s, uid)
    if key == "design":
        return send(
            "🎨 شخصی‌سازی\nزبان متن و دکمه را انتخاب کنید.",
            [
                [
                    button(controls("ctrl_6dd407c"), "designlang:fa"),
                    button(controls("ctrl_9e41828"), "designlang:en"),
                ],
                [button(controls("alert_edit"), "alertsettings")],
                [button(controls("ctrl_3607686"), "tree:0")],
                [panel],
            ],
        )
    lang, _, name = arg.partition(":")
    if lang not in ("fa", "en"):
        raise ValueError
    ui = StoreUI(s, lang == "en")
    root = button(controls("ctrl_0b6e2c1"), "design")
    if key == "designlang":
        entries = [
            button(controls("section_" + g), f"designgroup:{lang}:{g}")
            for g, label in GROUPS.items()
            if any(v[0] == g for v in commerce.UI_ITEMS.values())
        ]
        return send(
            "بخش موردنظر را انتخاب کنید · " + lang.upper(),
            [entries[i : i + 2] for i in range(0, len(entries), 2)] + [[root]],
        )
    if key == "designgroup":
        group, _, page = name.partition(":")
        if group not in GROUPS:
            raise ValueError
        items = [(k, v) for k, v in commerce.UI_ITEMS.items() if v[0] == group]
        n = max(0, int(page or 0))
        rows = []
        for item, (_, kind, fa, en, _) in items[n * 10 : n * 10 + 10]:
            original = (en if lang == "en" else fa).strip().split("\n")[0]
            title = commerce.UI_TITLES.get(item, original)
            marker = "🔘" if kind == "b" else "📝"
            rows.append([button(f"{marker} {title[:43]}", f"designitem:{lang}:{item}")])
        nav = []
        for i, caption in [(n - 1, "◀"), (n + 1, "▶")]:
            if 0 <= i * 10 < len(items):
                nav.append(
                    button(
                        controls("prev" if i < n else "next"),
                        f"designgroup:{lang}:{group}:{i}",
                    )
                )
        if nav:
            rows.append(nav)
        return send(
            GROUPS[group] + " · " + lang.upper() + "\n📝 متن    🔘 دکمه و رنگ",
            rows + [[button(controls("ctrl_0b6e2c1"), "designlang:" + lang)]],
        )
    item, _, option = name.partition(":")
    product = re.fullmatch(r"(name|details|category)([1-9][0-9]*)", item)
    if product:
        field, pid = product.groups()
        ui = CategoryButton(s, pid) if field == "category" else ProductUI(s, field, pid)
        fa = en = ui.original()
        group, kind = "stock", "t"
        fields = []
        back = button(
            controls("ctrl_0b6e2c1"),
            ("tree:" if field == "category" else "manage:") + pid,
        )
    else:
        if item not in commerce.UI_ITEMS:
            raise ValueError
        group, kind, fa, en, _ = commerce.UI_ITEMS[item]
        fields = variables(fa)
        items = [k for k, v in commerce.UI_ITEMS.items() if v[0] == group]
        back = button(
            controls("ctrl_0b6e2c1"),
            f"designgroup:{lang}:{group}:{items.index(item)//10}",
        )
    current = ui.current(item)
    ref = lang + ":" + item
    cancel = button(controls("ctrl_67acf55"), "designitem:" + ref)
    draft_key = f"ui-draft:{uid}"
    if key != "designsave":
        s.run("delete from settings where k=?", draft_key)

    def preview(value):
        if item in ("available", "drop"):
            body = alert_caption(
                value,
                "هوش مصنوعی — ChatGPT › ChatGPT Plus 1 Month",
                1171,
                1269 if item == "drop" else 0,
                12,
                int(s.setting("toman", os.getenv("TOMAN_RATE") or "0")),
                lang == "en",
            )
            return send(
                body, [[button(ui("alertbuy"), "designitem:" + lang + ":alertbuy")]]
            )
        sample = {
            "price": "$15.01",
            "balance": "$30.00",
            "total": "$30.02",
            "title": "ChatGPT Plus",
            "product": "هوش مصنوعی › ChatGPT Plus\n\nاشتراک یک ماهه",
            "stock": "12",
            "tiers": "",
            "uid": "123456",
            "count": "2",
            "spent": "$30.02",
            "discount": "10%",
            "id": "A123",
            "status": "تأیید شده",
            "date": "2026/12/13",
            "qty": "2",
            "savings": "",
            "stars": "120",
            "name": "Viper",
            "old": "$18.00",
            "percent": "16.6%",
        }
        rendered = interpolate(value, sample) if fields else value
        if kind == "b":
            return send("پیش‌نمایش دکمه", [[button(rendered, "designitem:" + ref)]])
        return send(rendered, [])

    def prompt(reason=""):
        s.run("update users set step=? where uid=?", "designwrite:" + ref, uid)
        note = (
            "عنوان جدید دکمه را بفرستید. حداکثر یک ایموجی سفارشی."
            if kind == "b"
            else "متن جدید را بفرستید."
        )
        if item == "completion_notice":
            note += "\nمتغیرهای اختیاری (هر کدام حداکثر یک بار)\n{id} شماره سفارش · {title} محصول · {qty} تعداد"
        elif fields:
            note += "\nاین متغیرها را هر کدام یک بار نگه دارید.\n" + "  ".join(fields)
        if item in ("available", "drop"):
            note += "\n{stock} برای نمایش موجودی اختیاری است. نرخ تومان از تنظیمات خوانده می‌شود."
        return send(reason + note, [[cancel]])

    def originals():
        send("📄 متن پیش‌فرض", [])
        send((en if lang == "en" else fa) or "بدون متن", [])
        send("✏️ متن فعلی", [])
        send(current or "بدون متن", [])

    if key == "designpick":
        spans = emoji_ranges(current)
        if option == "add":
            start = end = 0
        else:
            start, end = spans[int(option)]
        s.save("slice:" + str(uid), json.dumps([ref, str(current), start, end]))
        s.run("update users set step=? where uid=?", "designpatch:" + ref, uid)
        return send("ایموجی جدید را بفرستید. برای حذف فقط - بفرستید.", [[cancel]])
    if key in ("designedit", "designfind", "designemoji"):
        originals()
        if key == "designedit":
            return prompt()
        if key == "designemoji":
            spans = emoji_ranges(current)
            n = max(0, int(option or "0"))
            choices = []
            for index, (a, b) in enumerate(spans[n * 12 : n * 12 + 12], n * 12):
                val = current[a:b]
                icons = [
                    dict(e, offset=0)
                    for e in current.icons
                    if e["offset"] == units(current[:a])
                ]
                choices.append(
                    rich_button(
                        val + f" · {index+1}", f"designpick:{ref}:{index}", icons
                    )
                )
            rows = [choices[i : i + 3] for i in range(0, len(choices), 3)]
            nav = [
                button(label, f"designemoji:{ref}:{i}")
                for i, label in [(n - 1, "◀"), (n + 1, "▶")]
                if 0 <= i * 12 < len(spans)
            ]
            if nav:
                rows.append(nav)
            return send(
                "کدام ایموجی را تغییر می‌دهید؟ شماره‌ها به ترتیب متن هستند.",
                rows
                + [
                    [button(controls("ctrl_01ef1fe"), "designpick:" + ref + ":add")],
                    [cancel],
                ],
            )
        s.run("update users set step=? where uid=?", "designpart:" + ref, uid)
        return send("قسمتی که می‌خواهید عوض کنید را از متن فعلی کپی کنید.", [[cancel]])
    if key == "designpart":
        needle, entities = rich_fields(msg)[0]
        if not needle:
            return send("لطفاً متن بفرستید.", [[cancel]])
        positions = [m.start() for m in re.finditer(re.escape(needle), current)]
        if entities:
            positions = [
                i
                for i in positions
                if any(
                    e["offset"] == units(current[:i]) + entities[0]["offset"]
                    and e["custom_emoji_id"] == entities[0]["custom_emoji_id"]
                    for e in current.icons
                )
            ]
        if len(positions) != 1:
            s.run("update users set step=? where uid=?", step, uid)
            return send(
                "این عبارت تکراری است یا پیدا نشد. همراه چند حرف قبل یا بعدش بفرستید.",
                [[cancel]],
            )
        start = positions[0]
        end = start + len(needle)
        s.save("slice:" + str(uid), json.dumps([ref, str(current), start, end]))
        s.run("update users set step=? where uid=?", "designpatch:" + ref, uid)
        return send("جایگزین را بفرستید. برای حذف فقط - بفرستید.", [[cancel]])
    if key in ("designinput", "designpatch"):
        value, icons = rich_fields(msg)[0]
        if key == "designpatch":
            previous, body, start, end = json.loads(s.setting("slice:" + str(uid)))
            if previous != ref or body != current or not value:
                return send("ویرایش را دوباره شروع کنید.", [[cancel]])
            if value == "-":
                value, icons = "", []
            left, right = units(body[:start]), units(body[:end])
            if any(
                e["offset"] < n < e["offset"] + e["length"]
                for n in (left, right)
                for e in current.icons
            ):
                return send("ایموجی را کامل انتخاب کنید.", [[cancel]])
            head = Caption(
                body[:start],
                [e for e in current.icons if e["offset"] + e["length"] <= left],
            )
            tail = Caption(
                body[end:],
                [
                    dict(e, offset=e["offset"] - right)
                    for e in current.icons
                    if e["offset"] >= right
                ],
            )
            edited = (
                head
                + Caption(value, icons)
                + (" " if start == end and value else "")
                + tail
            )
            value, icons = str(edited), edited.icons
        limit = 48 if kind == "b" else 2000 if item == "welcome" else 600
        if product:
            limit = 45 if field != "details" else 1000
        if (
            not value
            or not value.strip()
            or len(value) > limit
            or (product and field == "category" and ("\n" in value or len(icons) > 1))
            or len(icons) > 80
            or (kind == "b" and ("\n" in value or len(icons) > 1))
        ):
            return prompt(f"ورودی نامعتبر است. حداکثر {limit} حرف.\n")
        if fields and (
            (
                variables(value) != fields
                and not (
                    item == "completion_notice"
                    and variables(value) == sorted(set(variables(value)).intersection(fields))
                )
                and not (
                    item in ("available", "drop")
                    and variables(value) == sorted(fields + ["{stock}"])
                )
            )
            or re.search(r"[{}]", re.sub(r"\{[a-z_]+\}", "", value))
        ):
            return prompt("متغیرها با متن اصلی مطابقت ندارند.\n")
        nonce = secrets.token_hex(4)
        s.save(draft_key, json.dumps([ref, nonce, value, icons]))
        preview(Caption(value, icons, current.style))
        return send(
            "این پیش‌نمایش را ذخیره کنم؟",
            [
                [
                    button(
                        controls("ctrl_aaea70f"),
                        "designsave:" + ref + ":" + nonce,
                        "success",
                    ),
                    cancel,
                ]
            ],
        )
    if key == "designsave":
        draft = json.loads(s.setting(draft_key, "[]"))
        if draft[:2] != [ref, option]:
            return send("پیش‌نمایش قدیمی است.", [[cancel]])
        ui.save(item, draft[2], draft[3])
        s.run("delete from settings where k=?", draft_key)
    elif key == "designcolor" and kind == "b":
        if not option:
            rows = []
            for code, title in COLORS.items():
                if code == "reset":
                    continue
                rows.append(
                    [
                        button(
                            Caption(
                                controls("palette_" + code),
                                controls("palette_" + code).icons,
                                style=code,
                            ),
                            "designcolor:" + ref + ":" + code,
                        )
                    ]
                )
            return send("رنگ جدید را انتخاب کنید.", rows + [[cancel]])
        if option not in ("primary", "success", "danger", "default"):
            raise ValueError
        ui.save(item, style=option)
    elif key == "designreset":
        if option != "yes":
            return send(
                "متن و رنگ این مورد به حالت اولیه برگردد؟",
                [
                    [
                        button(
                            controls("ctrl_e11747e"),
                            "designreset:" + ref + ":yes",
                            "danger",
                        ),
                        cancel,
                    ]
                ],
            )
        ui.reset(item)
    elif key != "designitem":
        raise ValueError
    current = ui.current(item)
    originals()
    if fields or kind == "b":
        preview(current)
    rows = [[button(controls("ctrl_c0b231c"), "designedit:" + ref)]]
    if kind == "b":
        rows[0].append(button(controls("ctrl_15825b2"), "designcolor:" + ref))
    rows.append(
        [
            button(controls("ctrl_94af4ff"), "designfind:" + ref),
            button(controls("ctrl_9701a1e"), "designemoji:" + ref),
        ]
    )
    return send(
        GROUPS[group] + " · " + lang.upper() + " · ویرایش",
        rows
        + [[button(controls("ctrl_e11747e"), "designreset:" + ref, "danger"), back]],
    )


LOAD_HINTS = {
    "account": "برای هر حساب مجاز یک سطر بفرستید. ایمیل | رمز اولیه موقت. رمز مشتری را نفرستید.",
    "link": "هر لینک فعال‌سازی HTTPS را در یک سطر بفرستید.",
    "key": "هر کد فعال‌سازی یا گیفت‌کارت را در یک سطر بفرستید.",
    "legacy": "هر کد یا لینک مجاز را در یک خط بفرستید یا فایل TXT یا XLSX تک‌ستونی ارسال کنید.",
    **{
        kind: "چند سفارش دیگر می‌توانید انجام دهید؟ تعداد ظرفیت جدید را بفرستید."
        for kind in commerce.MANUAL
    },
}


def terms_info(s, oid, en):
    r = s.one("select * from terms where oid=?", oid)
    if not r or not r["started"]:
        return "", []
    now = int(time.time())
    info = ""
    rows = []
    for field, label in (
        ("days", "Subscription" if en else "اشتراک"),
        ("warranty", "Warranty" if en else "گارانتی"),
    ):
        if not r[field]:
            continue
        end = r["started"] + 86400 * r[field]
        left = max(0, (end - now + 86399) // 86400)
        info += f"\n{label} · " + (
            (f"{left} days left" if en else f"{left} روز باقی‌مانده")
            if left
            else ("Expired" if en else "پایان یافته")
        )
        info += " · " + time.strftime("%Y-%m-%d", time.gmtime(end + 12600))
        if field == "days" and s.one(
            "select 1 from orders o join product p on o.pid=p.id where o.id=? and p.active",
            oid,
        ):
            rows.append(
                [
                    button(
                        StoreUI(s, en)("repeat_subscription"),
                        "p:" + str(s.one("select pid from orders where id=?", oid)[0]),
                    )
                ]
            )
        elif field == "warranty" and left:
            rows.append([button(StoreUI(s, en)("claim_ticket"), "claim:" + oid)])
    return info, rows


def desk(bot, uid, action, step, msg, send, results, home, panel, ui, agent):
    s = bot.s
    en = ui.lang == "en"

    def tr(f, e):
        return e if en else f

    now = int(time.time())
    key, _, arg = (action or step).partition(":")
    text = (msg.get("text") or msg.get("caption") or "").strip()
    back = button(ui("b_back_4cbfa"), "support")

    def prompt(state, label, dest="support", rows=None):
        s.run("update users set step=? where uid=?", state, uid)
        return send(
            label, (rows or []) + [[button(ui("b_cancel_ca764"), dest, "danger")]]
        )

    if action == "support":
        s.run("update users set step='ticket' where uid=?", uid)
        return send(
            ui("t_support_vipersu_363ee"),
            [
                [button(ui("b_new_ticket_a2d5b"), "subject")],
                [button(ui("b_my_tickets_7c89d"), "mine")],
                [button(ui("b_back_4cbfa"), "home")],
            ],
        )
    if key == "subject":
        if action or not 1 <= len(text) <= 80 or "\n" in text:
            return prompt("subject", ui("t_subject_8d7e1"), "home", rows=[[back]])
        return prompt("ticket:" + text, ui("t_message_never_s_3f8f1"))
    if key == "request":
        return prompt("ticket:📦 درخواست محصول", ui("t_which_product_d_81200"))
    if key in ("issue", "claim"):
        if not s.one("select 1 from orders where uid=? and id=?", uid, arg):
            raise ValueError
        if key == "claim" and not s.one(
            "select 1 from terms where oid=? and warranty>0 and started+warranty*86400>?",
            arg,
            now,
        ):
            return send(tr("گارانتی تمام شده است.", "Warranty expired."), [[back]])
        return prompt(
            "caseorder:" + key + ":" + arg,
            ui("t_describe_the_is_ff612"),
            "order:" + arg,
        )
    if key in ("mine", "inbox", "archive"):
        team = key != "mine"
        if team and not agent:
            return send(ui("invalid"))
        page = int(arg or 0)
        if not 0 <= page <= 1000000:
            raise ValueError
        where = (
            "state='closed'"
            if key == "archive"
            else "state!='closed'" if team else "uid=?"
        )
        data = s.run(
            "select c.* from cases c join tickets t on t.id=c.id where "
            + where
            + " order by (state='open') desc,updated desc,c.id desc limit 11 offset ?",
            *(() if team else (uid,)),
            page * 10,
        ).fetchall()
        route = "desk" if team else "thread"
        rows = [
            [
                button(
                    ui(
                        "case_" + r["state"] + "_btn",
                        id=str(r["id"]),
                        title=r["subject"][:34],
                    ),
                    f"{route}:{r['id']}",
                )
            ]
            for r in data[:10]
        ]
        nav = ([button(ui("prev"), f"{key}:{page-1}")] if page else []) + (
            [button(ui("next"), f"{key}:{page+1}")] if len(data) > 10 else []
        )
        if nav:
            rows.append(nav)
        if team:
            rows.append(
                [
                    button(
                        ui("active_btn" if key == "archive" else "closed_btn"),
                        "inbox" if key == "archive" else "archive",
                    ),
                    button(ui("ctrl_d24d2f1"), "canned"),
                ]
            )
        return send(
            ("🎫 صندوق پشتیبانی" if team else ui("t_my_tickets_4055c"))
            + (
                "\n⏳ "
                + tr("منتظر پاسخ", "Pending")
                + " · 💬 "
                + tr("پاسخ داده شده", "Answered")
                + " · 🔒 "
                + tr("بسته", "Closed")
                if data
                else tr("\nموردی پیدا نشد.", "\nNo tickets.")
            ),
            rows + [[panel if team and uid == bot.admin else home if team else back]],
            private=True,
        )
    if key == "canned" and agent:
        rows = [
            [
                button(
                    ui("template_row", id=str(r[0]), title=r[1][:32]),
                    f"template:{r[0]}",
                )
            ]
            for r in s.run("select * from canned order by id")
        ]
        return send(
            "پاسخ‌های آماده",
            rows
            + (
                [[button(ui("ctrl_ee7c1fb"), "newtemplate")]]
                if uid == bot.admin and len(rows) < 20
                else []
            )
            + [[button(ui("ctrl_0b6e2c1"), "inbox")]],
        )
    if key == "template" and agent:
        body = s.one("select body from canned where id=?", arg)
        if not body:
            raise ValueError
        return send(
            body[0],
            (
                [[button(ui("ctrl_dff7bdb"), "deltemplate:" + arg, "danger")]]
                if uid == bot.admin
                else []
            )
            + [[button(ui("ctrl_0b6e2c1"), "canned")]],
        )
    if key in ("newtemplate", "deltemplate") and uid == bot.admin:
        if key == "newtemplate":
            if action or not 1 <= len(text) <= 1500:
                return prompt(
                    "newtemplate", "پاسخ آماده را بفرستید. حداکثر ۱۵۰۰ حرف", "canned"
                )
            if s.one("select count(*) from canned")[0] >= 20:
                raise ValueError
            s.run("insert into canned(body) values(?)", text)
        else:
            s.run("delete from canned where id=?", arg)
        return send("ثبت شد.", [[button(ui("ctrl_d24d2f1"), "canned")]])
    new = not action and key in ("ticket", "caseorder")
    if not new and key not in (
        "thread",
        "desk",
        "reply",
        "follow",
        "closecase",
        "closeown",
        "reopen",
        "useanswer",
        "answer",
    ):
        return None
    if "successful_payment" in msg:
        return None
    oid = None
    staff = key in ("desk", "reply", "closecase", "useanswer", "answer")
    if staff and not agent:
        return send(ui("invalid"))
    if new:
        customer = uid
        subject = arg or tr("پشتیبانی", "Support")
        if key == "caseorder":
            kind, oid = arg.split(":")
            if not s.one("select 1 from orders where id=? and uid=?", oid, uid):
                raise ValueError
            if kind == "claim" and not s.one(
                "select 1 from terms where oid=? and warranty>0 and started+warranty*86400>?",
                oid,
                now,
            ):
                return send(tr("گارانتی تمام شده است.", "Warranty expired."))
            subject = (
                (
                    tr("🛡 گارانتی", "Warranty")
                    if kind == "claim"
                    else tr("مشکل سفارش", "Order issue")
                )
                + " #"
                + oid
            )
    else:
        tid, _, extra = arg.partition(":")
        r = s.one(
            "select c.*,t.uid from cases c join tickets t on t.id=c.id where c.id=?",
            tid,
        )
        if not r or (not staff and uid != r["uid"]):
            raise ValueError
        customer, subject, oid = r["uid"], r["subject"], r["oid"]
        route = ("desk:" if staff else "thread:") + tid
        if key in ("closeown", "closecase", "reopen"):
            state = "open" if key == "reopen" else "closed"
            if (r["state"] == "closed") != (key == "reopen"):
                return send(ui("invalid"))
            s.run("update cases set state=?,updated=? where id=?", state, now, tid)
            if staff:
                send(
                    (
                        "Ticket closed"
                        if for_user(s, customer).lang == "en"
                        else "تیکت بسته شد"
                    )
                    + f" #{tid}",
                    [
                        [
                            button(
                                for_user(s, customer)("case_button", id=tid),
                                "thread:" + tid,
                            )
                        ]
                    ],
                    customer,
                    True,
                )
            elif state == "open":
                send(
                    f"تیکت #{tid} دوباره باز شد.",
                    [[button(ui("ctrl_f39afa3"), "desk:" + tid)]],
                    bot.admin,
                    True,
                )
            return send(
                tr("وضعیت تغییر کرد.", "Status updated."),
                [[button(ui("case_button", id=tid), route)]],
            )
        if key in ("thread", "desk"):
            offset = int(extra or 0)
            if not 0 <= offset <= 1000000:
                raise ValueError
            posts = s.run(
                "select * from posts where tid=? order by id desc limit 5 offset ?",
                tid,
                offset * 4,
            ).fetchall()
            for item in reversed(posts[:4]):
                body, media, file = json.loads(s.box.decrypt(item["content"]))
                label = (
                    tr("پشتیبانی", "Support")
                    if item["staff"]
                    else tr("مشتری", "Customer")
                )
                stamp = (
                    time.strftime(" · %m/%d %H:%M", time.gmtime(item["stamp"] + 12600))
                    if item["stamp"]
                    else ""
                )
                send(f"#{tid} · {label}{stamp}\n" + body, [], private=True)
                if media:
                    results.append(
                        (
                            "sendPhoto" if media == "photo" else "sendDocument",
                            {"chat_id": uid, media: file, "protect_content": True},
                        )
                    )
            nav = (
                [button(ui("older_btn"), route + ":" + str(offset + 1))]
                if len(posts) > 4
                else []
            ) + (
                [button(ui("newer_btn"), route + ":" + str(offset - 1))]
                if offset
                else []
            )
            rows = [nav] if nav else []
            if r["state"] != "closed":
                rows.append(
                    [
                        button(
                            ui("b_help_cb0d4") if staff else ui("b_follow_up_bc790"),
                            ("reply:" if staff else "follow:") + tid,
                        ),
                        button(
                            ui("close_ticket"),
                            ("closecase:" if staff else "closeown:") + tid,
                            "danger",
                        ),
                    ]
                )
            elif not staff:
                rows.append([button(ui("reopen_ticket"), "reopen:" + tid)])
            if oid and (not staff or uid == bot.admin):
                rows.append(
                    [
                        button(
                            ui("order_button", id=oid),
                            ("inspect:" if staff else "order:") + oid,
                        )
                    ]
                )
            rows.append([button(ui("b_back_4cbfa"), "inbox" if staff else "mine")])
            return send(
                f"🎫 #{tid} · {subject}"
                + (f"\n👤 {customer}" if staff else "")
                + ("\n🔒" if r["state"] == "closed" else ""),
                rows,
                private=True,
            )
        if r["state"] == "closed":
            return send(
                tr("تیکت بسته شده است.", "Ticket closed."),
                [[button(ui("case_button", id=tid), route)]],
            )
        if action and key in ("reply", "follow"):
            choices = (
                [
                    [
                        button(
                            ui("template_reply", title=row[1][:36]),
                            f"useanswer:{tid}:{row[0]}",
                        )
                    ]
                    for row in s.run("select * from canned")
                ]
                if staff
                else []
            )
            return prompt(
                action, ui("t_your_message_0190d") + f" · #{tid}", route, choices
            )
        if key in ("useanswer", "answer"):
            template = s.one("select body from canned where id=?", extra)
            if not template:
                raise ValueError
            if key == "useanswer":
                return send(
                    f"#{tid}\n" + template[0],
                    [
                        [button(ui("ctrl_2431af8"), "answer:" + arg)],
                        [button(ui("ctrl_1b58d39"), route)],
                    ],
                )
            text = template[0]
    media = file = ""
    if not action and msg.get("photo"):
        media, file = "photo", msg["photo"][-1]["file_id"]
    elif not action and msg.get("document"):
        media, file = "document", msg["document"]["file_id"]
    if (
        new
        and not agent
        and s.setting("flag:spam", "1") == "1"
        and s.one(
            "select count(*) from tickets t join posts p on t.id=p.tid where t.uid=? and p.staff=0 and p.stamp>?",
            uid,
            now - 60,
        )[0]
        >= 6
    ):
        return prompt(
            step,
            tr(
                "برای تیکت جدید یک دقیقه صبر کنید.",
                "Wait one minute before opening a new ticket.",
            ),
        )
    if not (text or file) or len(text) > 3000:
        return prompt(
            step,
            tr(
                "متن تا ۳۰۰۰ حرف، عکس یا فایل بفرستید.",
                "Send text up to 3000 characters, a photo or file.",
            ),
            "support" if new else route,
        )
    if new:
        tid = str(s.run("insert into tickets(uid,body) values(?,'')", uid).lastrowid)
        s.run("insert into cases values(?,?,?,'open',?)", tid, subject, oid, now)
    s.post(tid, uid, staff, [text, media, file], now)
    if staff:
        cu = for_user(s, customer)
        send(
            cu("case_reply", id=str(tid)) + "\n" + text,
            [
                [
                    button(cu("b_follow_up_bc790"), "follow:" + tid),
                    button(
                        for_user(s, customer)("case_button", id=tid), "thread:" + tid
                    ),
                ]
            ],
            customer,
            True,
        )
        if media:
            results.append(
                (
                    "sendPhoto" if media == "photo" else "sendDocument",
                    {"chat_id": customer, media: file, "protect_content": True},
                )
            )
        return send(
            ui("t_help_2274d"),
            [
                [
                    button(ui("ctrl_f39afa3"), "desk:" + tid),
                    button(ui("ctrl_cce0eb0"), "inbox"),
                ]
            ],
        )
    for admin in {bot.admin} | {
        r[0] for r in s.run("select uid from staff where role in ('support','both')")
    }:
        send(
            f"🎫 #{tid} · {uid}\n{subject}\n"
            + (text if admin == bot.admin else "پیام جدید")
            + ("\n📎 پیوست در تیکت" if media else ""),
            [
                [
                    button(ui("ctrl_f39afa3"), "desk:" + tid),
                    button(ui("ctrl_da352e6"), "reply:" + tid),
                ]
            ],
            admin,
            True,
        )
    return send(
        (
            ui("case_received", id=str(tid))
            if oid
            else "✅ "
            + ui("t_ticket_submitte_8e75c")
            + f" #{tid}"
            + tr(". به‌زودی بررسی می‌شود.", ". We will review it shortly.")
        ),
        [
            [button(ui("shop"), "shop")],
            [button(ui("wallet"), "wallet"), button(ui("profile"), "profile")],
            [button(ui("support"), "support"), button(ui("orders"), "orders")],
            [button(ui("lang"), "lang")],
        ],
        private=True,
    )


def report(s, period):
    now = int(time.time())
    day = (now + 12600) // 86400 * 86400 - 12600
    if period not in ("day", "week", "month"):
        raise ValueError
    days = {"day": 1, "week": 7, "month": 30}[period]
    start = day - (days - 1) * 86400
    data = s.run(
        """select (stamp-?)/86400,sum(total),sum(cost),count(*),sum(qty)
       from sales join orders on sales.oid=orders.id where stamp>=? and status='paid' group by 1""",
        start,
        start,
    ).fetchall()
    revenue, cost, count, qty = [sum(r[i] for r in data) for i in range(1, 5)]
    values = [0] * days
    for r in data:
        values[min(r[0], days - 1)] = r[1]
    peak = max(values) or 1
    chart = "".join("▁▂▃▄▅▆▇█"[int(v * 7 / peak)] for v in values)
    return f"📊 {days} روز تا امروز · تهران\n{count} سفارش · {qty} عدد\nفروش ${revenue/100:,.2f}\nهزینه ثبت‌شده ${cost/100:,.2f}\nسود ناخالص برآوردی ${(revenue-cost)/100:,.2f}\n\nروند روزانه فروش از قدیم به جدید\n{chart}\nبیشترین فروش روزانه ${max(values)/100:,.2f}"


def operations(s, uid, action, step, text, send, ask, panel, home, owner, analyst):
    ui = for_user(s, uid)
    k, _, a = (action or step).partition(":")
    if k == "report" and analyst:
        return send(
            report(s, a or "week"),
            [
                [
                    button(ui("ctrl_bd4cd5a"), "report:day"),
                    button(ui("ctrl_b57c3c1"), "report:week"),
                    button(ui("ctrl_1668b30"), "report:month"),
                ],
                [panel if owner else home],
            ],
        )
    if not owner:
        return None
    back = button(ui("ctrl_0b6e2c1"), "ops")
    if k == "ops":
        rows = [
            [button(ui("ctrl_fb394cd"), "report"), button(ui("ctrl_eacdc4a"), "team")],
            [
                button(ui("ctrl_47ae524"), "restrictions"),
                button(ui("ctrl_57cfa87"), "audit"),
            ],
            [
                button(ui("ctrl_d24d2f1"), "canned"),
                button(ui("ctrl_d054208"), "unverify"),
            ],
        ]
        for code, name, default in FLAGS:
            rows.append(
                [
                    button(
                        ("✅ " if s.setting("flag:" + code, default) == "1" else "▫️ ")
                        + ui("switch_" + code),
                        "switch:" + code,
                    )
                ]
            )
        return send(
            "مدیریت فروشگاه\nآخرین بکاپ خودکار · "
            + s.setting("lastbackup", "هنوز ثبت نشده"),
            rows + [[panel]],
        )
    if k == "switch":
        default = {x: z for x, _, z in FLAGS}.get(a)
        if default is None:
            raise ValueError
        s.save("flag:" + a, "0" if s.setting("flag:" + a, default) == "1" else "1")
        return operations(s, uid, "ops", "", "", send, ask, panel, home, owner, analyst)
    if k == "team":
        rows = [
            [
                button(
                    ui("remove_staff", uid=str(r[0]), title=r[1]),
                    "removeagent:" + str(r[0]),
                    "danger",
                )
            ]
            for r in s.run("select * from staff")
        ]
        return send(
            "پشتیبان فقط تیکت‌ها را می‌بیند. تحلیلگر فقط گزارش تجمیعی فروش را می‌بیند.",
            rows
            + [
                [
                    button(ui("ctrl_21ae4b5"), "assign:support"),
                    button(ui("ctrl_0412236"), "assign:analyst"),
                    button(ui("ctrl_e2fbb8c"), "assign:both"),
                ],
                [back],
            ],
        )
    if k == "restrictions":
        return send(
            "محدودیت خرید و پیام‌های جدید کاربر",
            [
                [
                    button(ui("ctrl_c64876e"), "blockuser"),
                    button(ui("ctrl_f8f7894"), "unblockuser"),
                ],
                [back],
            ],
        )
    if k in ("assign", "blockuser", "unblockuser", "unverify"):
        if action:
            return ask(
                action, "شناسه عددی کاربری که قبلاً ربات را شروع کرده وارد کنید."
            )
        if (
            not text.isdecimal()
            or len(text) > 16
            or int(text) == uid
            or not s.one("select 1 from users where uid=?", int(text))
        ):
            raise ValueError
        target = str(int(text))
        return send(
            f"شناسه کاربر · {target}\nعملیات · {step}",
            [
                [button(ui("ctrl_329252f"), f"applyuser:{target}:{step}", "danger")],
                [back],
            ],
        )
    if k == "applyuser":
        target, cmd, *role = a.split(":")
        target = int(target)
        if target == uid or not s.one("select 1 from users where uid=?", target):
            raise ValueError
        if cmd == "assign" and role and role[0] in ("support", "analyst", "both"):
            if s.setting(f"blocked:{target}") == "1":
                raise ValueError
            s.run("replace into staff values(?,?)", target, role[0])
        elif cmd in ("blockuser", "unblockuser"):
            if cmd == "blockuser":
                s.run("delete from staff where uid=?", target)
            s.save(f"blocked:{target}", "1" if cmd == "blockuser" else "0")
        elif cmd == "unverify":
            if not s.run(
                "update identity set proof=null,state='rejected' where uid=? and state='verified'",
                target,
            ).rowcount:
                return send("این کاربر کارت تأییدشده ندارد.", [[back]])
        else:
            raise ValueError
        return send("ثبت شد.", [[back]])
    if k == "removeagent":
        s.run("delete from staff where uid=?", a)
        return send("دسترسی لغو شد.", [[back]])
    if k == "audit":
        page = int(a or 0)
        data = s.run(
            "select * from audit order by id desc limit 16 offset ?", page * 15
        ).fetchall()
        rows = (
            [[button(ui("ctrl_97c11cf"), f"audit:{page+1}")]] if len(data) > 15 else []
        ) + [[back]]
        return send(
            "📋 فعالیت مدیران\n"
            + "\n".join(
                time.strftime("%m/%d %H:%M", time.gmtime(r["stamp"] + 12600))
                + f" · {r['uid']} · {r['event']}"
                for r in data[:15]
            ),
            rows,
        )
    if k in ("policy", "duration", "warranty", "low", "duplicate"):
        pid = str(int(a))
        p = s.one("select * from product where id=?", pid)
        if not p:
            raise ValueError
        terms = json.loads(s.setting("term:" + pid, "[0,0]"))
        low = s.setting("low:" + pid, "3")
        cost = int(s.setting("cost:" + pid, "0"))
        if k == "duplicate":
            name = p["name"][:29] + " · کپی " + secrets.token_hex(3)
            new = str(
                s.run(
                    "insert into product(category,name,price,details,active) values(?,?,?,?,0)",
                    p["category"],
                    name,
                    p["price"],
                    p["details"],
                ).lastrowid
            )
            for prefix in (
                "term:",
                "low:",
                "delivery:",
                "cost:",
                "tiers:",
                "template:",
                "priced:",
                "color:p",
            ):
                if s.setting(prefix + pid):
                    s.save(prefix + new, s.setting(prefix + pid))
            for field in ("name", "details"):
                if field == "details" or len(p["name"]) <= 29:
                    set_icons(s, field, new, get_icons(s, field, pid))
            return send(
                "کپی مخفی و بدون موجودی ساخته شد.",
                [[button(ui("ctrl_aec088a"), "manage:" + new)]],
            )
        if k != "policy":
            if action or not text.isdecimal() or len(text) > 4:
                return ask(
                    k + ":" + pid, "عدد صحیح از ۰ تا ۹۹۹۹ بفرستید. صفر برای خاموش کردن."
                )
            if k == "low":
                low = str(int(text))
                s.save("low:" + pid, low)
                s.save("warn:" + pid, "")
            else:
                terms[int(k == "warranty")] = int(text)
                s.save("term:" + pid, json.dumps(terms))
        return send(
            f"{p['name']}\nاشتراک {terms[0]} روز · گارانتی {terms[1]} روز\nهشدار موجودی {low} عدد\nهزینه هر واحد ${cost/100:.2f} · حاشیه سود {(p['price']-cost)*100/p['price']:.1f}٪\nمدت‌ها از تحویل سفارش‌های جدید محاسبه می‌شوند. صفر یعنی غیرفعال.",
            [
                [
                    button(ui("ctrl_3345761"), "duration:" + pid),
                    button(ui("ctrl_fc280ae"), "warranty:" + pid),
                ],
                [
                    button(ui("ctrl_15f3e94"), "low:" + pid),
                    button(ui("ctrl_c652189"), "cost:" + pid),
                ],
                [button(ui("ctrl_92ffc26"), "duplicate:" + pid)],
                [button(ui("ctrl_0b6e2c1"), "manage:" + pid)],
            ],
        )


FLAGS = [
    ("maintenance", "حالت تعمیرات", "0"),
    ("backup", "بکاپ خودکار روزانه", "1"),
    ("renew", "یادآوری تمدید", "1"),
    ("cart", "یادآوری خرید نیمه‌کاره", "1"),
    ("stock", "هشدار کمبود موجودی", "1"),
    ("spam", "کنترل اسپم", "1"),
]


def scheduled(s, now, notify):
    owner = int(os.getenv("ADMIN_ID") or 0)
    if (
        owner
        and os.getenv("STORE_DIR")
        and s.setting("flag:backup", "1") == "1"
        and int(s.setting("backup-at", "0")) <= now
    ):
        try:
            name = commerce.snapshot(s)
        except (OSError, sqlite3.Error):
            s.save("backup-at", str(now + 3600))
            notify(owner, "⚠️ ذخیره بکاپ ناموفق بود. فضای دیسک را بررسی کنید.", "ops")
        else:
            s.save("backup-at", str(now + 86400))
            s.save("lastbackup", name)
    if owner and s.setting("flag:stock", "1") == "1":
        for p in s.run("select id,name,category from product where active=1").fetchall():
            pid = str(p[0])
            low = int(s.setting("low:" + pid, "3"))
            remaining = s.available(pid)
            key = "warn:" + pid
            state = s.method(pid) if low and remaining <= low else ""
            if state != s.setting(key):
                s.save(key, state)
                if state:
                    notify(
                        owner,
                        low_stock_caption(s, p, remaining, for_user(s, owner)),
                        "manage:" + pid,
                    )
    s.run("delete from abandoned where stamp<?", now - 86400)
    if s.setting("flag:maintenance") == "1":
        return
    if s.setting("flag:cart", "1") == "1":
        for r in s.run(
            "select a.*,p.name,p.active from abandoned a join product p on a.pid=p.id where stamp<=? limit 100",
            now - 1800,
        ).fetchall():
            uid = r["uid"]
            s.run("delete from abandoned where uid=?", uid)
            if (
                not r["active"]
                or s.available(r["pid"]) < r["qty"]
                or s.setting(f"blocked:{uid}") == "1"
                or s.setting(f"mute:{uid}") == "1"
                or int(s.setting(f"cart-sent:{uid}", "0")) > now - 86400
                or s.one(
                    "select 1 from orders where uid=? and (status in ('pending','review','authorized') or (pid=? and created>=?))",
                    uid,
                    r["pid"],
                    r["stamp"],
                )
            ):
                continue
            s.save(f"cart-sent:{uid}", str(now))
            notify(
                uid,
                for_user(s, uid)("unfinished") + f" · {r['name']} × {r['qty']}",
                "p:" + str(r["pid"]),
            )
    if s.setting("flag:renew", "1") == "1":
        for r in s.run(
            """select t.*,o.uid,o.pid,s.title from terms t join orders o on o.id=t.oid join sales s on s.oid=t.oid
         where days>0 and status='paid' and started+days*86400>? and started+days*86400<=? and (one=0 and started+days*86400<=? or three=0) limit 100""",
            now,
            now + 259200,
            now + 86400,
        ).fetchall():
            left = 1 if r["started"] + r["days"] * 86400 <= now + 86400 else 3
            s.run(
                "update terms set three=1,one=? where oid=?", int(left == 1), r["oid"]
            )
            uid = r["uid"]
            if (
                r["days"] <= left
                or s.setting(f"blocked:{uid}") == "1"
                or s.setting(f"mute:{uid}") == "1"
            ):
                continue
            notify(
                uid,
                for_user(s, uid)("renew" + str(left)) + f" · {r['title']} #{r['oid']}",
                "order:" + r["oid"],
            )


class Bot:
    def __init__(self, db, admin):
        self.s = db
        self.admin = admin

    def handle(self, update):
        s = self.s
        if "pre_checkout_query" in update:
            q = update["pre_checkout_query"]
            ok = s.setting(
                "blocked:" + str(q["from"]["id"])
            ) != "1" and commerce.review_stars(s, q, q["from"]["id"])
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

        ui = StoreUI(s, en)
        labels = dict(
            shop="🏪 فروشگاه",
            wallet="💳 کیف پول",
            profile="👤 پروفایل",
            orders="📦 سفارش‌ها",
            support="🎧 پشتیبانی",
            lang="🌐 زبان",
        )
        results = []
        home = button(ui("b_home_cd3de"), "home")
        back = button(ui("b_back_4cbfa"), "home")
        panel = button(ui("b_nav_11978"), "admin")

        def send(body, rows=None, target=uid, private=False, icons=None):
            data = dict(
                chat_id=target,
                text=body,
                protect_content=private,
                link_preview_options={"is_disabled": True},
            )
            combined = (icons or []) + getattr(body, "icons", [])
            if combined:
                data["entities"] = sorted(
                    combined, key=lambda e: (e["offset"], -e["length"])
                )[:100]
            if rows is None:
                rows = [[home]]
            if rows:
                data["reply_markup"] = {"inline_keyboard": rows}
            results.append(("sendMessage", data))
            return results

        def catalog_image(kind, item):
            photo = s.setting(f"banner:{kind}:{item}")
            if photo:
                results.append(("sendPhoto", {"chat_id": uid, "photo": photo}))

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
                                    ui("b_check_payment_53652"),
                                    "retry:" + oid,
                                )
                            ]
                        ]
                        if s.setting("hash:" + oid)
                        else []
                    ),
                    [button(ui("b_cancel_ca764"), "cancel:" + oid), home],
                ]
            return send(prompt, rows)

        def capacity_prompt(pid, kind, reason=""):
            free, busy = s.capacity(pid, kind)
            current = s.method(pid)
            state = f"setqty:{pid}:{kind}:{current}:{free+busy}"
            s.run("update users set step=? where uid=?", state, uid)
            switch = ""
            if kind != current:
                switch = "با ثبت عدد، روش تحویل تغییر می‌کند. موجودی روش قبلی محفوظ می‌ماند.\n"
            return send(
                reason
                + commerce.METHODS[kind][0]
                + "\n"
                + switch
                + f"ظرفیت فعلی {free+busy} · قابل فروش {free} · درگیر سفارش {busy}\n"
                + "کل ظرفیت باقی‌مانده را بین ۰ و ۱۰۰۰۰ بفرستید، مثلاً ۳۰. "
                + "رزروها و فعال‌سازی‌های در انتظار از این عدد کسر می‌شوند.",
                [[button(ui("ctrl_1b58d39"), "manage:" + pid)]],
            )

        def invoice(oid, amount, address):
            info = s.one(
                "select name,qty from orders o left join product p on p.id=o.pid where o.id=? and uid=?",
                oid,
                uid,
            )
            title = (
                f"📦 {info[0]} × {info[1]}" if info[0] else ui("t_wallet_credit_d83cc")
            )
            return (
                f"🧾 {title}\n#{oid} · USDT · BEP20 (BSC)\n{amount//1000000}.{amount%1000000:06d} USDT\n{address}\n"
                + ui("t_20_minutes_from_22f36")
            )

        s.expire()
        step = user["step"]
        role = s.one("select role from staff where uid=?", uid)
        role = role[0] if role else ""
        agent = owner or role in ("support", "both")
        analyst = owner or role in ("analyst", "both")
        if "successful_payment" in msg:
            step = ""
            text = ""
        else:
            now = int(time.time())
            request = (action or step).partition(":")[0]
            if (
                not owner
                and s.setting(f"blocked:{uid}") == "1"
                and request
                not in ("orders", "order", "codes", "cancel", "receipt", "tx", "retry")
            ):
                return send(
                    t(
                        "دسترسی محدود شده است. @vipersupp",
                        "Access restricted. @vipersupp",
                    ),
                    [[button(ui("orders"), "orders")]],
                )
            if (
                not owner
                and s.setting("flag:maintenance") == "1"
                and request
                in (
                    "shop",
                    "cat",
                    "browse",
                    "p",
                    "qty",
                    "pay",
                    "custom",
                    "change",
                    "buyeremail",
                    "editemail",
                    "promo",
                    "card",
                    "bsc",
                    "topup",
                    "walletredeem",
                )
            ):
                return send(
                    t(
                        "فروشگاه در حال تعمیر است. سفارش‌ها و پشتیبانی در دسترس‌اند.",
                        "Under maintenance. Orders and support are available.",
                    ),
                    [
                        [
                            button(ui("orders"), "orders"),
                            button(ui("support"), "support"),
                        ]
                    ],
                )
            if (
                not owner
                and not role
                and s.setting("flag:spam", "1") == "1"
                and request
                not in ("receipt", "tx", "retry", "cancel", "order", "codes")
            ):
                s.run(
                    "insert into limits values(?,?,1) on conflict(uid) do update set n=case when stamp<=excluded.stamp-10 then 1 else n+1 end,stamp=case when stamp<=excluded.stamp-10 then excluded.stamp else stamp end",
                    uid,
                    now,
                )
                n = s.one("select n from limits where uid=?", uid)[0]
                if n > 25:
                    return (
                        send(t("چند ثانیه صبر کنید.", "Please wait a few seconds."), [])
                        if n == 26
                        else []
                    )
            if (owner or role) and request and request != "audit":
                event = (action or step).split(":")
                # Only record action identifiers, never message bodies, credentials or file IDs.
                safe = (
                    event[0][:30]
                    if re.fullmatch("[a-zA-Z0-9_]+", event[0])
                    else "input"
                )
                if safe in (
                    "applyuser",
                    "removeagent",
                    "manage",
                    "reply",
                    "closecase",
                    "duration",
                    "warranty",
                    "low",
                    "duplicate",
                    "choosemethod",
                    "inspect",
                    "switch",
                    "bank",
                    "yes",
                    "no",
                    "complete",
                    "price",
                    "load",
                    "setqty",
                    "cost",
                    "toggle",
                    "assign",
                    "policy",
                    "swap",
                    "answer",
                    "finish",
                ):
                    safe += ":" + ":".join(
                        x for x in event[1:3] if re.fullmatch("[a-zA-Z0-9_]{1,24}", x)
                    )
                s.run(
                    "insert into audit(uid,stamp,event) values(?,?,?)", uid, now, safe
                )

        s.run("update users set step='' where uid=?", uid)
        if owner and not action.startswith("finish:"):
            s.run("delete from settings where k=?", "completion:" + str(uid))
        if "successful_payment" not in msg:
            handled = desk(
                self, uid, action, step, msg, send, results, home, panel, ui, agent
            )
            if handled is not None:
                return handled
            handled = operations(
                s, uid, action, step, text, send, ask, panel, home, owner, analyst
            )
            if handled is not None:
                return handled
        if owner and (
            action.startswith("design") or (not action and step.startswith("design"))
        ):
            return editor(s, uid, action, step, msg, send, panel)
        # A plain number in automatic inventory may be either a code or a capacity.
        if owner and not action.startswith("singlecode:"):
            s.run("delete from settings where k='singlecode'")
        if owner and action.startswith("singlecode:"):
            saved = s.setting("singlecode")
            if not saved:
                return send(ui("invalid"))
            token, pid, method, value = json.loads(s.box.decrypt(saved.encode()))
            if action != "singlecode:" + token or s.method(pid) != method:
                return send(ui("invalid"))
            s.run("delete from settings where k='singlecode'")
            step, action, text = "load:" + pid, "", value
        elif (
            owner
            and not action
            and step.startswith("load:")
            and text.isdecimal()
            and len(text) <= 5
            and int(text) <= 10000
        ):
            pid = step.split(":")[1]
            method = s.method(pid)
            if method not in commerce.MANUAL:
                rows = [[button(ui("numeric_stock"), "number:" + pid)]]
                if method in ("legacy", "key"):
                    token = secrets.token_hex(8)
                    data = json.dumps([token, pid, method, text]).encode()
                    s.save("singlecode", s.box.encrypt(data).decode())
                    rows.append([button(ui("ctrl_b36f12b"), "singlecode:" + token)])
                return send(
                    "برای تعیین تعداد فعال‌سازی، تنظیم موجودی عددی را بزنید. هنوز چیزی ثبت نشده.",
                    rows + [[button(ui("ctrl_1b58d39"), "manage:" + pid)]],
                )
        if owner and step.startswith("load:") and not action and "document" in msg:
            imported = commerce.read_stock(msg["document"], os.environ["BOT_TOKEN"])
            if len(imported) > 10000:
                raise ValueError
            text = "\n".join(imported)
        if (
            owner
            and action.startswith("pull:")
            and s.method(action.split(":")[1]) in commerce.MANUAL
        ):
            raise ValueError
        if owner and action.startswith("pull:"):
            step = "load:" + action.split(":")[1]
            text = "\n".join(commerce.pull(step.split(":")[1]))
            action = ""
        if not action and step and text:
            task, _, arg = step.partition(":")
            if owner:
                if task == "addcat":
                    parent = int(arg)
                    node = s.one("select path from categories where id=?", parent)
                    if parent and not node:
                        raise ValueError
                    name, icons = rich_fields(msg)[0]
                    path = (node[0] + "/" if node else "") + name
                    if (
                        not 1 <= len(name) <= 45
                        or "/" in name
                        or "|" in name
                        or len(path) > 250
                    ):
                        return ask(step, ui("t_stock_56176"))
                    if s.one(
                        "select 1 from categories where path=? collate nocase", path
                    ):
                        return ask(step, ui("t_stock_89cd7"))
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
                            return ask(step, ui("t_stock_aa95c"))
                        draft = {
                            "category": [node[0], []],
                            "name": rich_fields(msg)[0],
                            "node": arg,
                        }
                    elif task == "create":
                        fields = rich_fields(msg, split=True)
                        if len(fields) < 2:
                            return ask("create", ui("t_stock_a64b5"))
                        cat, name = fields[:2]
                        if not 0 < len(name[0]) <= 45:
                            return ask("create", ui("t_stock_f03e0"))
                        if (
                            len(fields) == 2
                            and cat[1]
                            and sum(e["length"] for e in cat[1]) == units(cat[0])
                        ):
                            # A standalone custom emoji in the two-field shortcut is the product icon.
                            name = (
                                cat[0] + " " + name[0],
                                cat[1] + shift_icons(name[1], cat[0] + " "),
                            )
                            if len(name[0]) > 45:
                                return ask("create", ui("t_stock_e7c14"))
                            s.save(draft_key, json.dumps({"name": name}))
                            return ask("newcat", ui("t_stock_206e1"))
                        draft = {"category": cat, "name": name}
                        if len(fields) >= 3:
                            draft["price"] = fields[2][0]
                        if len(fields) == 4:
                            draft["details"] = fields[3]
                    else:
                        draft = json.loads(s.setting(draft_key, "{}"))
                        if "name" not in draft:
                            return ask("create", ui("t_stock_ca26a"))
                        if task == "newcat":
                            draft["category"] = rich_fields(msg)[0]
                        elif task == "newprice":
                            draft["price"] = text
                        else:
                            draft["details"] = (
                                rich_fields(msg)[0] if text != "-" else ("", [])
                            )
                    cat, cat_icons = draft["category"]
                    name, name_icons = draft["name"]
                    if not 0 < len(cat) <= 250 or not all(
                        0 < len(v.strip()) <= 45 for v in cat.split("/")
                    ):
                        return ask(step, ui("t_stock_7053c"))
                    if s.one(
                        "select 1 from product where category=? and name=?", cat, name
                    ):
                        if draft.get("node"):
                            return ask(
                                "inproduct:" + draft["node"], ui("t_stock_e21a4")
                            )
                        return ask("create", ui("t_stock_2f4e6"))
                    try:
                        price = dollars(draft.get("price", ""))
                    except ValueError:
                        s.save(draft_key, json.dumps(draft))
                        return ask("newprice", PRICE_HINT)
                    if "details" not in draft or len(draft["details"][0]) > 1000:
                        s.save(draft_key, json.dumps(draft))
                        return ask(
                            "newdetails",
                            f"💵 ${price/100:.2f}\nتوضیحات و ضمانت را تا ۱۰۰۰ حرف بفرستید. برای رد کردن - بفرستید.",
                        )
                    details, detail_icons = draft["details"]
                    pid = s.run(
                        "insert into product(category,name,price,details) values(?,?,?,?)",
                        cat,
                        name,
                        int(price),
                        details,
                    ).lastrowid
                    s.category_id(cat)
                    parts = cat.split("/")
                    start = 0
                    for i, part in enumerate(parts):
                        icons = [
                            dict(e, offset=e["offset"] - start)
                            for e in cat_icons
                            if start <= e["offset"] < start + units(part)
                        ]
                        if icons:
                            set_icons(s, "category", "/".join(parts[: i + 1]), icons)
                        start += units(part) + 1
                    set_icons(s, "name", pid, name_icons)
                    set_icons(s, "details", pid, detail_icons)
                    s.run("delete from settings where k=?", draft_key)
                    action = f"manage:{pid}"
                elif task in ("load", "price", "setqty"):
                    if task == "setqty":
                        arg, selected, previous, expected = arg.split(":")
                    p = s.one("select * from product where id=?", int(arg))
                    if not p:
                        raise ValueError
                    alert = False
                    if task == "setqty":
                        free, busy = s.capacity(arg, selected)
                        if s.method(arg) != previous or free + busy != int(expected):
                            return capacity_prompt(
                                arg,
                                selected,
                                "وضعیت محصول تغییر کرد. عدد را دوباره بررسی کنید.\n",
                            )
                        if not text.isdecimal() or len(text) > 5 or int(text) > 10000:
                            return capacity_prompt(
                                arg, selected, "عدد صحیح از ۰ تا ۱۰۰۰۰ وارد کنید.\n"
                            )
                        if int(text) < busy:
                            return capacity_prompt(
                                arg,
                                selected,
                                f"حداقل ظرفیت فعلی {busy} است. سفارش‌های جاری محفوظ می‌مانند.\n",
                            )
                        old = s.available(arg)
                        remaining = s.set_capacity(arg, selected, int(text))
                        send(
                            f"✅ ظرفیت {int(text)} ثبت شد.\nقابل فروش {remaining} · درگیر سفارش {busy}",
                            [],
                        )
                        alert = not old and remaining > 0
                    elif task == "load":
                        old = s.available(arg)
                        kind = s.method(arg)
                        if kind in commerce.MANUAL:
                            if not text.isdecimal() or not 1 <= int(text) <= 10000:
                                return ask(
                                    step, "تعداد ظرفیت جدید را از ۱ تا ۱۰۰۰۰ بفرستید."
                                )
                            count = s.supply(
                                int(arg),
                                (secrets.token_hex(16) for _ in range(int(text))),
                                capacity=True,
                            )
                        else:
                            try:
                                lines = [
                                    commerce.normalize_stock(kind, line)
                                    for line in text.splitlines()
                                    if line.strip()
                                ]
                            except ValueError:
                                return ask(
                                    step,
                                    "یکی از ردیف‌ها با روش فروش سازگار نیست. چیزی اضافه نشد.\n"
                                    + LOAD_HINTS[kind],
                                )
                            count = s.supply(int(arg), lines)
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
                    if alert and not p["active"] and task != "price":
                        s.save("pending-stock:" + str(p["id"]), s.method(p["id"]))
                    if alert and p["active"]:
                        product_alerts(
                            s,
                            s.one("select * from product where id=?", arg),
                            p["price"] if task == "price" else 0,
                            send,
                        )
                    action = "manage:" + arg
                elif task == "welcome":
                    if len(text) > 2000:
                        return ask(step, ui("t_alerts_4d830"))
                    s.run("delete from settings where k='ui:fa:welcome'")
                    s.save("welcome", text)
                    set_icons(s, "welcome", "fa", rich_fields(msg)[0][1])
                    action = "home"
        key, _, arg = action.partition(":")

        def delivery_kind(oid):
            f = s.fulfillment(oid)
            return f["kind"] if f else "legacy"

        def deliver(customer, oid):
            order = s.one("select * from orders where id=?", oid)
            fa = s.one("select lang from users where uid=?", customer)[0] == "fa"
            recipient = StoreUI(s, not fa)
            kind = delivery_kind(oid)
            if kind in commerce.MANUAL:
                send(
                    recipient("pending_work") + f" #{oid}",
                    [[button(recipient("orders"), "order:" + oid)]],
                    customer,
                    True,
                )
                send(
                    f"🛠 سفارش پرداخت‌شده #{oid} × {order['qty']}\n{commerce.METHODS[kind][0]}",
                    [[button(ui("ctrl_5b60855"), "inspect:" + oid)]],
                    self.admin,
                    True,
                )
                return results
            send(
                recipient(
                    "buy_ok" if order["pid"] else "credit_ok",
                    id=oid,
                    total=f"${order['total']/100:.2f}",
                ),
                [
                    [
                        button(recipient("delivered"), "order:" + oid),
                        button(recipient("returnhome"), "home"),
                    ]
                ],
                customer,
            )
            for code in s.delivery(customer, oid):
                send(commerce.format_delivery(kind, code, not fa), [], customer, True)
            if customer != self.admin:
                remaining = (
                    f" · انبار {s.available(order['pid'])}"
                    if order["pid"]
                    else " · شارژ کیف پول"
                )
                send(
                    f"✅ #{oid} · {customer} · ${order['total']/100:.2f}" + remaining,
                    [[button(ui("inspectbtn"), "inspect:" + oid)]],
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
                return send(ui("t_payment_under_r_26c52"))
            return deliver(uid, oid)
        if key == "identity":
            r = s.one("select state from identity where uid=?", uid)
            if r and r[0] == "review":
                return send(ui("t_under_review_7c5fe"))
            if r and r[0] == "verified":
                return send(ui("t_already_verifie_a8d73"))
            if not os.getenv("BANK_CARD") or not os.getenv("TOMAN_RATE"):
                raise ValueError
            return ask(
                "proof",
                ui("t_bank_09eb7"),
            )
        if not action and (step == "proof" or step.startswith("receipt:")):
            if not msg.get("photo"):
                if step == "proof":
                    return ask(step, ui("t_bank_09eb7"))
                raise ValueError
            img = msg["photo"][-1]
            if step == "proof":
                s.identify(uid, img["file_id"])
                send(
                    ui("t_bank_ec6a6") + f" · {uid}",
                    [
                        [button(ui("ctrl_d49ff50"), f"kyc:{uid}")],
                        [button(ui("b_bank_d381c"), "review")],
                    ],
                    self.admin,
                )
                return send(ui("t_bank_daba9"))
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
            send(
                "رسید جدید #" + oid,
                [[button(ui("b_bank_d381c"), "review")]],
                self.admin,
            )
            return send(ui("t_bank_2cc1e"))
        if owner and key == "review":
            rows = [
                [button(ui("kyc_button", uid=str(r[0])), "kyc:" + str(r[0]))]
                for r in s.run("select uid from identity where state='review' limit 40")
            ]
            rows += [
                [button(ui("receipt_button", id=r[0]), "see:" + r[0])]
                for r in s.run(
                    "select oid from receipts where proof is not null limit 40"
                )
            ]
            return send(ui("t_bank_5136c"), rows + [[panel]])
        if owner and key in ("kyc", "see"):
            if key == "kyc":
                r = s.one(
                    "select proof from identity where uid=? and state='review'", arg
                )
                if not r or not r[0]:
                    return send("درخواست فعالی وجود ندارد.", [[panel]])
                decision = arg + ":" + s.review_id(r[0])
                caption = (
                    "بررسی کارت · "
                    + arg
                    + "\nفقط نام و چهار رقم آخر باید مشخص باشد. در صورت نمایش اطلاعات حساس درخواست را رد کنید."
                )
                choices = [
                    button(ui("b_bank_3dd87"), "yes:" + decision),
                    button(ui("b_bank_a7196"), "no:" + decision, "danger"),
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
                    button(ui("b_bank_92148"), "bank:" + arg),
                    button(ui("b_bank_a7196"), "reject:" + arg, "danger"),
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
            customer, _, token = arg.partition(":")
            if (
                not customer.isdecimal()
                or not token.isascii()
                or not s.check_identity(int(customer), key == "yes", token)
            ):
                return send(
                    "این دکمه معتبر نیست. درخواست فعلی را از صف بررسی باز کنید.",
                    [[button(ui("b_bank_d381c"), "review")]],
                )
            customer = int(customer)
            recipient = for_user(s, customer)
            english = recipient.lang == "en"
            if key == "yes":
                send(
                    (
                        "Card approved. Reopen checkout to pay by bank transfer."
                        if english
                        else "✅ کارت شما تأیید شد. برای پرداخت ریالی دوباره وارد خرید یا شارژ کیف پول شوید."
                    ),
                    [
                        [
                            button(recipient("shop"), "shop"),
                            button(recipient("wallet"), "wallet"),
                        ]
                    ],
                    customer,
                )
            else:
                send(
                    (
                        "Card declined. You can submit a new masked photo."
                        if english
                        else "درخواست احراز رد شد. می‌توانید عکس پوشانده‌شدهٔ جدید بفرستید."
                    ),
                    [[button(recipient("b_verify_card_67be9"), "identity")]],
                    customer,
                )
            return send(ui("t_bank_ca486"), [[panel]])
        if owner and key == "reject":
            customer = s.reconcile(arg)
            send("رسید رد شد. #" + arg, target=customer)
            return send(ui("t_bank_80ac1"), [[panel]])
        if owner and key == "bank":
            return ask(
                action,
                ui("t_bank_1746c"),
            )
        if owner and not action and step.startswith("bank:"):
            if not re.fullmatch("[0-9]{6,40}", text):
                raise ValueError
            oid = step.split(":")[1]
            customer = s.reconcile(oid, text)
            send(ui("t_bank_de08f"), [[panel]])
            return deliver(customer, oid)

        def page(rows, route, number, last):
            number = int(number or 0)
            if number < 0:
                raise ValueError
            nav = []
            if number:
                nav.append(button(ui("prev"), f"{route}:{number-1}"))
            if len(rows) > (number + 1) * 16:
                nav.append(button(ui("next"), f"{route}:{number+1}"))
            return rows[number * 16 : number * 16 + 16] + ([nav] if nav else []) + last

        def money(c):
            rate = int(s.setting("toman", os.getenv("TOMAN_RATE") or "0"))
            return f"${c/100:.2f}" + (
                f" (≈ {c*rate//100:,} " + t("تومان", "IRT") + ")" if rate else ""
            )

        def quote(pid, qty, code="", email=""):
            kind = s.method(pid)
            if kind in commerce.NEEDS_EMAIL and not commerce.valid_emails(email, qty):
                if not 1 <= qty <= min(10, s.available(pid)):
                    return send(
                        t(
                            "تعداد از ظرفیت یا سقف ۱۰ ایمیل بیشتر است.",
                            "Quantity exceeds availability or the 10 email limit.",
                        )
                    )
                s.run(
                    "delete from drafts where uid=? and json_extract(data,'$[0]')=?",
                    uid,
                    pid,
                )
                if not s.one(
                    "select 1 from product where active and id=?", pid
                ) or not s.available(pid):
                    return send(ui("t_quote_expired_o_2e094"))
                return ask(
                    f"buyeremail:{pid}:{kind}:{qty}:" + json.dumps(code),
                    ui("ask_email")
                    + (
                        "\n"
                        + t(
                            f"{qty} ایمیل متفاوت، هر کدام در یک سطر",
                            f"{qty} distinct email addresses, one per line",
                        )
                        if qty > 1
                        else ""
                    ),
                )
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
                json.dumps(
                    [
                        pid,
                        qty,
                        total,
                        code,
                        stars,
                        kind,
                        s.box.encrypt(email.encode()).decode() if email else "",
                    ]
                ),
                int(time.time()) + 1200,
            )
            rows = []
            if pid:
                p = s.one("select * from product where id=?", pid)
                stock = s.available(pid)
                saving = qty * p["price"] - total
                body = ui(
                    "checkout",
                    title=Caption(p["name"], get_icons(s, "name", pid)),
                    stock=str(stock),
                    qty=str(qty),
                    price=f"${p['price']/100:.2f}",
                    savings=f"\n🏷 −{money(saving)}" if saving else "",
                    total=money(total),
                )
                body += "\n" + ui("method_" + kind)
                if email:
                    # An earlier payment button must not submit an email the buyer corrected.
                    s.run(
                        "delete from drafts where uid=? and token<>? and json_extract(data,'$[0]')=?",
                        uid,
                        token,
                        pid,
                    )
                    body += "\n📧 " + email
                    rows.append([button(ui("edit_email"), "editemail:" + token)])
                s.run(
                    "replace into abandoned values(?,?,?,?)",
                    uid,
                    pid,
                    qty,
                    int(time.time()),
                )
                if kind in commerce.NEEDS_EMAIL:
                    stock = min(stock, 10)
                if stock > 1:
                    rows.append(
                        [
                            button(ui("b_pay_f5ae7"), f"change:{token}:{max(1,qty-1)}"),
                            button(ui("quantity_btn", qty=str(qty)), f"custom:{token}"),
                            button(
                                ui("b_pay_f9073"), f"change:{token}:{min(stock,qty+1)}"
                            ),
                        ]
                    )
                    rows.append(
                        [
                            button(ui("b_custom_quantity_d1494"), "custom:" + token),
                            button(
                                ui("b_buy_all_5b865") + f" ({stock})",
                                f"change:{token}:{stock}",
                            ),
                        ]
                    )
                rows.append(
                    [
                        button(
                            ui("b_pay_from_wallet_7a265")
                            + f" (${user['balance']/100:.2f})",
                            "pay:wallet:" + token,
                        )
                    ]
                )
                rows.append([button(ui("b_promo_code_cdd24"), "promo:" + token)])
            else:
                body = ui("charge_quote", total=money(total))
            if stars:
                rows.append(
                    [
                        button(
                            ui("stars_btn", stars=str(stars)),
                            "pay:star:" + token,
                            "success",
                        )
                    ]
                )
            if os.getenv("BSC_ADDRESS"):
                rows.append([button(ui("b_pay_78fe6"), "pay:bsc:" + token)])
            if os.getenv("BANK_CARD") and os.getenv("TOMAN_RATE"):
                ok = s.verified(uid)
                rows.append(
                    [
                        button(
                            (
                                ui("b_bank_transfer_385df")
                                if ok
                                else ui("b_verify_card_67be9")
                            ),
                            "pay:card:" + token if ok else "identity",
                        )
                    ]
                )
            if not pid and not rows:
                body += ui("t_top_up_is_unava_b54e5")
            return send(
                body,
                rows + [[button(ui("b_back_4cbfa"), f"p:{pid}" if pid else "wallet")]],
                private=bool(email),
            )

        if not action and step.startswith("buyeremail:"):
            _, pid, kind, *rest = step.split(":", 4)
            qty, code = (int(rest[0]), json.loads(rest[1])) if rest else (1, "")
            if kind != s.method(pid):
                return send(ui("t_quote_expired_o_2e094"))
            return quote(int(pid), qty, code, text)
        if key == "qty":
            pid, price, qty = map(int, arg.split(":"))
            if s.one("select 1 from product where id=? and price=?", pid, price):
                return quote(pid, qty)
            raise ValueError
        if key == "topup":
            return ask(
                key,
                ui("t_amount_in_usd_m_84ea3"),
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
                    ui("t_enter_quantity_8ecc5")
                    if key == "custom"
                    else ui("t_enter_promo_cod_b892e")
                ),
            )
        if not action and step.startswith(("custom:", "promo:")):
            key, arg = step.split(":")
        if key in ("editemail", "change", "custom", "promo", "pay", "bsc", "card"):
            email = ""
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
                    return send(ui("t_quote_expired_o_2e094"))
                pid, qty, total, code, stars, *extra = json.loads(draft[0])
                kind, encrypted = extra or ("legacy", "")
                if kind != s.method(pid):
                    return send(ui("t_quote_expired_o_2e094"))
                email = s.box.decrypt(encrypted.encode()).decode() if encrypted else ""
                if key == "editemail" and kind in commerce.NEEDS_EMAIL:
                    s.run("delete from drafts where token=?", token)
                    return quote(pid, qty, code)
                if key == "promo":
                    try:
                        return quote(pid, qty, text.upper(), email)
                    except ValueError:
                        return ask(
                            step,
                            ui("t_invalid_or_expi_78c50"),
                        )
                if key == "change":
                    return quote(pid, int(arg.split(":")[1]), code, email)
                if key == "custom":
                    return quote(pid, int(text), code, email)
                method = arg.split(":")[0]
                s.run("delete from drafts where token=?", token)
            if method == "wallet" and (not pid or user["balance"] < total):
                return send(
                    ui("t_insufficient_cr_fa50a"),
                    [[button(ui("b_top_up_c506e"), "topup")], [home]],
                )
            if method == "card" and not (
                os.getenv("BANK_CARD") and os.getenv("TOMAN_RATE") and s.verified(uid)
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
                    ui("t_you_have_an_ope_49693"),
                    [
                        [
                            button(
                                ui("order_button", id=current[0]), "order:" + current[0]
                            )
                        ],
                        [home],
                    ],
                )
            oid = commerce.reserve(s, uid, pid, qty, total, code, email)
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
                    ui("t_pay_within_20_m_aefa0"),
                    [[button(ui("b_cancel_ca764"), "cancel:" + oid)], [home]],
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
            return send(ui("t_cancelled_conta_c737e"))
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
                    return send(ui("t_already_deliver_b025f"))
            except bsc.PaymentError as err:
                messages = {
                    "format": ui("t_send_a_bscscan__3ff12"),
                    "offline": ui("t_network_unavail_74740"),
                    "pending": ui("t_not_found_or_aw_cb97e"),
                    "failed": ui("t_transaction_fai_6ff79"),
                    "destination": ui("t_no_unique_bep20_a4bb9"),
                    "time": ui("t_transfer_outsid_a7b6a"),
                    "amount": ui("t_amount_mismatch_d4b73"),
                    "used": ui("t_transaction_alr_2b777"),
                    "expired": ui("t_invoice_closed__4d8de"),
                    "address": ui("t_incompatible_in_6e114"),
                }
                why = messages[str(err)] + "\n" + ui("t_do_not_pay_twic_b74b4")
                if str(err) in ("address", "expired"):
                    return send(
                        why, [[button(ui("b_support_7c56b"), "support")], [home]]
                    )
                return ask(step, why)
            except sqlite3.IntegrityError:
                return send(ui("t_transaction_alr_2b777"))
            return deliver(uid, oid)
        if owner:
            prompts = {
                "ratio": ui("t_admin_db9ec"),
                "toman": ui("t_admin_bb14f"),
                "dealer": ui("t_admin_4aa2b"),
                "voucher": ui("t_admin_34742"),
                "broadcast": ui("t_admin_f3945"),
                "rename": ui("t_admin_e97a6"),
                "details": ui("t_admin_71d0e"),
                "cost": ui("t_admin_b1a0d"),
                "tiers": ui("t_admin_96524"),
                "lookup": ui("t_admin_2d55e"),
                "label": ui("t_admin_87d99"),
                "replace": ui("t_admin_06614"),
            }
            if key in ("colors", "paint", "shade"):
                if key == "colors":
                    return send(
                        "رنگ کدام دکمه را تغییر می‌دهید؟",
                        [
                            [
                                styled(
                                    s,
                                    button(
                                        ui(a),
                                        "paint:" + a,
                                        {"lang": "success", "support": "danger"}.get(
                                            a, "primary"
                                        ),
                                    ),
                                    a,
                                )
                            ]
                            for a, title in labels.items()
                        ]
                        + [
                            [button(ui("ctrl_b5ba8db"), "tree:0")],
                            [button(ui("ctrl_0b6e2c1"), "options")],
                        ],
                    )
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
                    if target in HOME_IDS:
                        for lang in ("fa", "en"):
                            old = json.loads(
                                s.setting("ui:" + lang + ":" + target, "{}")
                            )
                            old.pop("style", None)
                            s.save("ui:" + lang + ":" + target, json.dumps(old))
                rows = []
                for code, name in COLORS.items():
                    choice = button(
                        ui("palette_" + code), f"shade:{target}:{code}", code
                    )
                    if code in ("default", "reset"):
                        choice.pop("style", None)
                    rows.append([choice])
                current = s.setting("color:" + target)
                return send(
                    "🎨 رنگ دکمه · "
                    + COLORS.get(current, "رنگ اولیه")
                    + "\nتغییر در نمایش بعدی دکمه اعمال می‌شود.",
                    rows + [[button(ui("ctrl_0b6e2c1"), back_to)]],
                )
            if key in ("banner", "bannerdel") or (not action and step.startswith("banner:")):
                route = action if action else step
                _, kind, item = route.split(":")
                table = {"c": "categories", "p": "product"}.get(kind)
                if not table or not item.isdigit() or not s.one(f"select 1 from {table} where id=?", item):
                    raise ValueError
                path = f"banner:{kind}:{item}"
                previous = "tree:" if kind == "c" else "manage:"
                back_to = [button(ui("b_back_4cbfa"), previous + item)]
                if key == "bannerdel":
                    s.run("delete from settings where k=?", path)
                    return send(ui("catalog_banner_saved"), [back_to])
                if action:
                    s.run("update users set step=? where uid=?", path, uid)
                    rows = []
                    if s.setting(path):
                        catalog_image(kind, item)
                        rows.append([button(ui("catalog_banner_remove"), f"bannerdel:{kind}:{item}")])
                    return send(ui("catalog_banner_prompt"), rows + [back_to])
                photos = msg.get("photo") or []
                if not photos or not photos[-1].get("file_id"):
                    return ask(path, ui("catalog_banner_prompt"))
                s.save(path, photos[-1]["file_id"])
                return send(ui("catalog_banner_saved"), [back_to])
            if key in ("tree", "addcat", "inproduct"):
                route, _, number = arg.partition(":")
                cid = int(route)
                node = (
                    s.one("select * from categories where id=?", cid) if cid else None
                )
                if cid and not node:
                    raise ValueError
                path = node["path"] if node else ""
                if key == "addcat":
                    return ask(
                        action,
                        (
                            "نام زیر‌دسته را بفرستید."
                            if cid
                            else "نام دسته اصلی را بفرستید."
                        ),
                    )
                if key == "inproduct":
                    if not cid:
                        raise ValueError
                    return ask(
                        action,
                        "📁 "
                        + path.replace("/", " › ")
                        + "\nنام محصول را با ایموجی دلخواه بفرستید.",
                    )
                rows = []
                for child in s.run(
                    "select id,path from categories where parent=? order by path collate nocase",
                    cid,
                ):
                    btn = button(
                        CategoryButton(s, child["id"]).current(None),
                        f"tree:{child['id']}",
                    )
                    rows.append([styled(s, btn, f"c{child['id']}")])
                if cid:
                    for item in s.run(
                        "select id,name,price,active from product where category=? order by id",
                        path,
                    ):
                        title = (
                            item["name"]
                            + f" · ${item['price']/100:.2f}"
                            + ("" if item["active"] else " · مخفی")
                        )
                        btn = rich_button(
                            title,
                            f"manage:{item['id']}",
                            get_icons(s, "name", item["id"]),
                        )
                        rows.append([styled(s, btn, f"p{item['id']}")])
                actions = [
                    [button(ui("subcategory" if cid else "rootcat"), f"addcat:{cid}")]
                ]
                if cid:
                    actions[0].append(
                        button(ui("b_admin_74538"), f"inproduct:{cid}", "success")
                    )
                    actions.append(
                        [
                            button(ui("category_edit"), f"designitem:fa:category{cid}"),
                            button(ui("b_admin_a1737"), f"paint:c{cid}"),
                        ]
                    )
                    actions.append([button(ui("catalog_banner"), f"banner:c:{cid}")])
                    actions.append(
                        [button(ui("b_admin_23e99"), f"tree:{node['parent']}"), panel]
                    )
                else:
                    actions.append([panel])
                return send(
                    (
                        category_caption(s, path.split("/"))
                        if path
                        else "📁 مدیریت دسته‌ها"
                    ),
                    page(rows, f"tree:{cid}", number, actions),
                )
            if key == "catalog":
                return send(
                    ui("t_admin_d5a21"),
                    [[button(ui("b_admin_e03eb"), "seed")], [panel]],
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
                    ui("t_admin_a54b0"),
                    [[button(ui("b_admin_eef86"), "inventory")], [panel]],
                )
            if key in ("methods", "choosemethod"):
                pid, _, selected = arg.partition(":")
                product = s.one("select name from product where id=?", pid)
                if not product:
                    raise ValueError
                current = s.method(pid)
                if key == "choosemethod":
                    had_stock = s.available(pid)
                    s.set_method(pid, selected)
                    if not had_stock and s.available(pid):
                        changed = s.one("select * from product where id=?", pid)
                        if changed["active"]:
                            product_alerts(s, changed, 0, send)
                    key, arg = "manage", pid
                else:
                    counts = dict(
                        s.run(
                            "select kind,count(*) from stock where pid=? and oid is null group by kind",
                            pid,
                        )
                    )
                    rows = [
                        [
                            button(
                                ("✓ " if k == current else "")
                                + ui("method_" + k)
                                + f" · {counts.get(k, 0)}",
                                f"choosemethod:{pid}:{k}",
                            )
                        ]
                        for k, names in commerce.METHODS.items()
                    ]
                    return send(
                        f"📦 #{pid} · {product[0]}\nروش فعلی · {commerce.METHODS[current][0]}\n\n"
                        "روش جدید را انتخاب کنید. عدد کنار هر روش، موجودی آزاد همان روش است. "
                        "موجودی قبلی محفوظ می‌ماند و سفارش‌های قبلی تغییر نمی‌کنند.",
                        rows + [[button(ui("ctrl_0b6e2c1"), "manage:" + pid)]],
                    )
            if key == "waiting":
                rows = [
                    [button(ui("pending_btn", id=r[0], title=r[1]), "inspect:" + r[0])]
                    for r in s.run(
                        "select f.oid,p.name from fulfillment f join orders o on o.id=f.oid join product p on p.id=o.pid where f.state='waiting' and o.status='paid' order by o.created"
                    )
                ]
                return send(
                    f"⏳ در انتظار انجام · {len(rows)}",
                    page(rows, "waiting", arg, [
                        [button(ui("completion_edit"), "designitem:" + ui.lang + ":completion_notice")],
                        [panel],
                    ]),
                )
            if key == "complete" or (not action and step.startswith("complete:")):
                oid = arg if action else step.split(":")[1]
                order = s.one(
                    """select f.kind,o.uid,o.qty,o.pid,sales.title,p.name
                    from fulfillment f join orders o on o.id=f.oid
                    join sales on sales.oid=o.id left join product p on p.id=o.pid
                    where f.oid=? and f.state='waiting' and o.status='paid'""",
                    oid,
                )
                if not order or order["kind"] not in commerce.MANUAL:
                    return send("این سفارش در صف نیست.", [[panel]])
                kind, qty = order["kind"], order["qty"]
                if action and kind == "self":
                    return ask(
                        action,
                        f"{qty} لینک HTTPS متفاوت برای فعال‌سازی روی سرویس اصلی بفرستید، هر کدام در یک سطر و به ترتیب ایمیل‌ها.",
                    )
                extra = "" if action else text
                if not action and (
                    not extra or len(extra) > 3500
                    or (kind == "self" and not commerce.valid_links(extra, qty))
                ):
                    return ask(step, "نتیجه نامعتبر است. حداکثر ۳۵۰۰ حرف و برای حساب شخصی فقط لینک HTTPS معتبر بفرستید.")
                recipient = for_user(s, order["uid"])
                icons = get_icons(s, "name", order["pid"]) if order["name"] == order["title"] else []
                notice = recipient(
                    "completion_notice", id=oid, qty=str(qty),
                    title=Caption(order["title"], icons),
                )
                result = commerce.format_delivery(kind, extra, recipient.lang == "en") if extra else ""
                # Bind confirmation to the exact preview, including its emoji entities.
                token = secrets.token_hex(6)
                snapshot = [token, oid, extra, str(notice), notice.icons, result]
                s.save(
                    "completion:" + str(uid),
                    s.box.encrypt(json.dumps(snapshot).encode()).decode(),
                )
                s.run("update users set step=? where uid=?", "complete:" + oid, uid)
                hint = "برای تغییر، لینک‌ها را دوباره بفرستید." if kind == "self" else "برای افزودن یا تغییر توضیح، متن دلخواهتان را بفرستید."
                send(f"پیش‌نمایش پیام مشتری · #{oid} · {order['title']} × {qty}\n{hint}", [], private=True)
                controls = [
                    [button(ui("ctrl_38ab683"), "finish:" + token, "success")],
                    [button(ui("ctrl_0b6e2c1"), "inspect:" + oid)],
                ]
                send(notice, [] if result else controls, private=True)
                if result:
                    send(result, controls, private=True)
                return results
            if key == "finish":
                saved = s.setting("completion:" + str(uid))
                snapshot = json.loads(s.box.decrypt(saved.encode())) if saved else []
                if len(snapshot) != 6 or arg != snapshot[0]:
                    return send("این پیش‌نمایش دیگر معتبر نیست.", [[panel]])
                _, oid, extra, notice, icons, result = snapshot
                customer = s.finish(oid, extra or notice)
                if not extra and icons:
                    set_icons(s, "completion", oid, icons)
                s.run("delete from settings where k=?", "completion:" + str(uid))
                recipient = for_user(s, customer)
                buttons = [[
                    button(recipient("order_button", id=oid), "order:" + oid),
                    button(recipient("b_report_issue_f1f31"), "issue:" + oid),
                ]]
                send(Caption(notice, icons), [] if result else buttons, customer, True)
                if result:
                    send(result, buttons, customer, True)
                return send(
                    "✅ سفارش تکمیل شد و پیام در صف ارسال قرار گرفت.",
                    [[button(ui("ctrl_83b8a0d"), "waiting")], [panel]],
                )
            if key == "allorders":
                rows = [
                    [
                        button(
                            ui("order_row", id=o[0], title=str(o[1]), status=str(o[2])),
                            "inspect:" + o[0],
                        )
                    ]
                    for o in s.run(
                        "select id,uid,status from orders order by created desc,rowid desc"
                    )
                ]
                return send(
                    ui("t_admin_359d0"), page(rows, "allorders", arg, [[panel]])
                )
            if key == "inspect":
                step = "lookup"
                text = arg
                action = ""
            if key == "options":
                return send(
                    ui("t_admin_a8287"),
                    [
                        [
                            button(ui("b_admin_6b0cd"), "ratio"),
                            button(ui("b_admin_10c14"), "toman"),
                        ],
                        [
                            button(ui("b_admin_7bf6a"), "dealer"),
                            button(ui("b_admin_f13a7"), "voucher"),
                        ],
                        [button(ui("wallet_code_admin"), "walletcodes")],
                        [
                            button(ui("b_admin_5444e"), "broadcast"),
                            button(ui("b_admin_d6cca"), "labels"),
                        ],
                        [button(ui("b_admin_a7d64"), "colors")],
                        [button(ui("b_admin_1fd9e"), "snapshot")],
                        [panel],
                    ],
                )
            if key == "labels":
                return send(
                    ui("t_admin_6560e"),
                    [[button(StoreUI(s)(a), "label:" + a)] for a, n in labels.items()]
                    + [[panel]],
                )
            if key == "snapshot":
                return send(
                    "نسخه رمزدار ذخیره شد · backups/" + commerce.snapshot(s), [[panel]]
                )
            if key in prompts:
                current = s.setting(key + (":" + arg if arg else ""))
                if key == "label" and arg in labels:
                    send("📄 متن پیش‌فرض", [])
                    send(labels[arg], [])
                    send("✏️ متن فعلی", [])
                    send(StoreUI(s)(arg), [])
                    s.run("update users set step=? where uid=?", action, uid)
                    return send(
                        prompts[key],
                        [
                            [
                                button(ui("ctrl_94af4ff"), "designfind:fa:" + arg),
                                button(ui("ctrl_9701a1e"), "designemoji:fa:" + arg),
                            ],
                            [panel],
                        ],
                    )
                if key == "cost" and current:
                    current = f"${int(current)/100:.2f}"
                if key == "tiers" and current:
                    current = ", ".join(
                        f"{n}={c/100:.2f}" for n, c in json.loads(current)
                    )
                if key in ("details", "rename"):
                    r = s.one("select name,details from product where id=?", arg)
                    if not r:
                        raise ValueError
                    field = "details" if key == "details" else "name"
                    product = ProductUI(s, field, arg)
                    send("📄 متن پیش‌فرض", [])
                    send(product.original() or "بدون متن", [])
                    send("✏️ متن فعلی در پیام بعدی است. " + prompts[key], [])
                    s.run("update users set step=? where uid=?", action, uid)
                    return send(
                        product.current(None) or "بدون متن",
                        [
                            [
                                button(
                                    ui("ctrl_94af4ff"),
                                    f"designfind:fa:{field}{arg}",
                                ),
                                button(
                                    ui("ctrl_9701a1e"), f"designemoji:fa:{field}{arg}"
                                ),
                            ],
                            [button(ui("ctrl_0b6e2c1"), "manage:" + arg)],
                        ],
                    )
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
                        text[:3500], [[button(ui("b_stock_a81d8"), "publish")], [panel]]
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
                    set_icons(
                        s,
                        "name" if k == "rename" else "details",
                        a,
                        rich_fields(msg)[0][1],
                    )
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
                        return ask(step, ui("t_stock_c5809"))
                    label = rich_button(text, a, rich_fields(msg)[0][1])
                    old = json.loads(s.setting("ui:fa:" + a, "{}"))
                    old.pop("text", None)
                    old.pop("icons", None)
                    s.save("ui:fa:" + a, json.dumps(old))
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
                                    ui("b_stock_13e72"),
                                    "unlock:" + s.setting("unlock"),
                                    "danger",
                                )
                            ]
                        )
                    f = s.fulfillment(oid)
                    if f and f["kind"] in commerce.MANUAL and o["status"] == "paid":
                        title = s.one("select title from sales where oid=?", oid)[0]
                        summary = f"#{oid} · {title} × {o['qty']}\n{commerce.METHODS[f['kind']][0]} · {money(o['total'])}\n👤 {o['uid']}"
                        if f["state"] == "waiting":
                            if f["email"]:
                                summary += "\n📧 " + s.box.decrypt(f["email"]).decode()
                            rows.append(
                                [
                                    button(
                                        ui("ctrl_da3e068"),
                                        "complete:" + oid,
                                        "success",
                                    )
                                ]
                            )
                        else:
                            summary += "\n✅ انجام شد"
                        return send(summary, rows + [[panel]], private=True)
                    if o["status"] == "paid" and o["pid"]:
                        s.save("replace_token", secrets.token_hex(5) + ":" + oid)
                        rows.append(
                            [
                                button(
                                    ui("b_stock_6faf4"),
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
                    ui("t_stock_bac8d"),
                    [
                        (
                            [button(ui("b_stock_a5a7e"), "manage:" + a)]
                            if k in ("cost", "details", "rename", "tiers")
                            else [panel]
                        )
                    ],
                )
            if key == "swap" and arg and arg == s.setting("replace_token"):
                oid = arg.split(":")[1]
                o = s.one("select * from orders where id=? and status='paid'", oid)
                r = s.one(
                    "select id,secret from stock where pid=? and kind=? and oid is null order by id limit 1",
                    o["pid"],
                    delivery_kind(oid),
                )
                if not r:
                    return send(ui("t_stock_56567"))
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
                    "🔁 #"
                    + oid
                    + "\n"
                    + commerce.format_delivery(
                        delivery_kind(oid),
                        s.box.decrypt(r[1]).decode(),
                        for_user(s, o["uid"]).lang == "en",
                    ),
                    [],
                    o["uid"],
                    True,
                )
                return send(ui("t_stock_d0a5a"), [[panel]])
            if key == "publish" and s.setting("draftnews"):
                for r in s.run("select uid from members where news=1"):
                    send(
                        s.setting("draftnews"),
                        [[button(for_user(s, r[0])("noticebtn"), "shop")]],
                        r[0],
                    )
                s.save("draftnews", "")
                return send(ui("t_stock_bec60"), [[panel]])
            if key == "stats":
                n, rev, cost = s.one(
                    "select count(*),coalesce(sum(total),0),coalesce(sum(cost),0) from orders left join sales on id=oid where status='paid' and pid is not null"
                )
                return send(
                    f"فروش موفق {n} · {money(rev)}\nهزینه ثبت‌شده {money(cost)}\nسود ناخالص برآوردی {money(rev-cost)}\nکاربران {s.one('select count(*) from users')[0]}\nموجودی آزاد {s.one('select count(*) from stock where oid is null')[0]}",
                    [[panel]],
                )
            if key == "stockpreview":
                product = s.one("select * from product where id=?", arg)
                if not product:
                    raise ValueError
                send("پیش‌نمایش خصوصی اعلان مشتری و هشدار مدیر", [])
                product_alerts(s, product, 0, send, preview_uid=uid)
                return send(
                    low_stock_caption(s, product, s.available(arg), ui),
                    [[button(ui("stock_manage"), "manage:" + arg)]],
                )
            if key == "alertsettings":
                return send(
                    "🔔 اعلان‌های محصول\nموجودی و تخفیف برای دنبال‌کننده‌ها و اعضای خبرنامه است. هشدار کمبود فقط برای مدیر است. برای آیکون پرمیوم، ایموجی دلخواه را از تلگرام بفرستید.",
                    [
                        [
                            button(
                                commerce.UI_TITLES[item] + " · " + lang.upper(),
                                f"designitem:{lang}:{item}",
                            )
                            for lang in ("fa", "en")
                        ]
                        for item in ("available", "drop", "alertbuy", "stock_warning", "stock_manage")
                    ]
                    + [[button(ui("b_admin_10c14"), "toman")], [panel]],
                )
            if key == "admin":
                return send(
                    ui("t_admin_9db85"),
                    [
                        [button(ui("ctrl_e0f6222"), "design", "success")],
                        [button(ui("alert_edit"), "alertsettings")],
                        [button(ui("ops"), "ops"), button(ui("work_queue"), "waiting")],
                        [button(ui("b_admin_8b8ce"), "tree:0")],
                        [
                            button(ui("b_admin_c893d"), "create"),
                            button(ui("b_admin_40eec"), "inventory"),
                        ],
                        [
                            button(ui("b_admin_5ce91"), "catalog"),
                            button(ui("b_admin_0a1ef"), "allorders"),
                        ],
                        [
                            button(ui("b_admin_599c3"), "inbox"),
                            button(ui("b_admin_1b4ab"), "welcome"),
                        ],
                        [
                            button(ui("b_admin_d4cc1"), "stats"),
                            button(ui("b_admin_d381c"), "review"),
                        ],
                        [
                            button(ui("b_admin_cd867"), "lookup"),
                            button(ui("b_admin_c9d49"), "options"),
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
                return send(ui("t_admin_4c1cd"), [[panel]])
            if key == "welcome":
                send("📄 متن پیش‌فرض", [])
                send(commerce.UI_ITEMS["welcome"][2], [])
                send("✏️ متن فعلی", [])
                send(StoreUI(s)("welcome"), [])
                s.run("update users set step='welcome' where uid=?", uid)
                return send(
                    "متن جدید را بفرستید یا بخش موردنظر را انتخاب کنید.",
                    [
                        [
                            button(ui("ctrl_94af4ff"), "designfind:fa:welcome"),
                            button(ui("ctrl_9701a1e"), "designemoji:fa:welcome"),
                        ],
                        [panel],
                    ],
                )
            if key == "create":
                return ask(
                    key,
                    "ایموجی پرمیوم را از کیبورد تلگرام انتخاب کنید.\nایموجی | نام محصول\nیا دسته | نام محصول\n\nثبت یک‌جا\nدسته | نام محصول | قیمت به دلار | توضیحات\nمثال\nهوش مصنوعی | 🤖 ChatGPT Plus | 15.01 | ضمانت یک ماهه",
                )
            if key == "inventory":
                rows = [
                    [
                        button(
                            category_caption(s, p["category"].split("/"), "/")
                            + " · "
                            + Caption(p["name"], get_icons(s, "name", p["id"])),
                            f"manage:{p['id']}",
                        )
                    ]
                    for p in s.run("select * from product order by id desc")
                ]
                return send(
                    ui("t_stock_32d56"), page(rows, "inventory", arg, [[panel]])
                )
            if key in ("number", "numkind", "load"):
                pid, _, selected = arg.partition(":")
                product = s.one("select name from product where id=?", pid)
                if not product:
                    raise ValueError
                kind = s.method(pid)
                if key == "numkind":
                    return capacity_prompt(pid, selected)
                if key == "number":
                    if kind in commerce.MANUAL:
                        return capacity_prompt(pid, kind)
                    return send(
                        f"🔢 {product[0]}\nبرای فعال‌سازی با موجودی عددی روش تحویل را انتخاب کنید. "
                        "برای تحویل خودکار، هر واحد به کد، لینک یا حساب جدا نیاز دارد.",
                        [
                            [button(ui("method_" + k), f"numkind:{pid}:{k}")]
                            for k in ("email", "self", "manual")
                        ]
                        + [[button(ui("ctrl_0b6e2c1"), "manage:" + pid)]],
                    )
                s.run("update users set step=? where uid=?", action, uid)
                return send(
                    LOAD_HINTS[kind] + f"\nموجودی قابل فروش فعلی {s.available(pid)}",
                    [
                        [button(ui("numeric_stock"), "number:" + pid)],
                        [button(ui("ctrl_0b6e2c1"), "manage:" + pid)],
                    ],
                )
            if key == "price":
                return ask(action, PRICE_HINT)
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
                            ui("t_stock_c56fa"),
                            [[button(ui("b_stock_a5a7e"), "manage:" + arg)]],
                        )
                    s.run("update product set active=1-active where id=?", arg)
                p = s.one("select * from product where id=?", arg)
                if not p:
                    raise ValueError
                if (
                    key == "toggle"
                    and p["active"]
                    and s.setting("pending-stock:" + arg)
                ):
                    if s.setting("pending-stock:" + arg) == s.method(
                        arg
                    ) and s.available(arg):
                        product_alerts(s, p, 0, send)
                    s.run("delete from settings where k=?", "pending-stock:" + arg)
                preview, icons = product_fields(s, p, f"#{arg} · ", details=True)
                cid = s.category_id(p["category"])
                kind = s.method(arg)
                available = s.available(arg)
                notice = ""
                if action.startswith("choosemethod:"):
                    notice = "\n✅ روش تحویل ذخیره شد."
                    if not available:
                        notice += (
                            " برای فروش، ظرفیت اضافه کنید."
                            if kind in commerce.MANUAL
                            else " موجودی این روش را اضافه کنید."
                        )
                return send(
                    Caption(preview, icons)
                    + f"\n💵 ${p['price']/100:.2f} · موجودی {available}\n"
                    + ui("method_" + kind)
                    + notice,
                    [
                        [button(ui("choose_delivery"), "methods:" + arg)],
                        [button(ui("numeric_stock"), "number:" + arg)],
                        [button(ui("policy"), "policy:" + arg)],
                        [button(ui("stock_preview"), "stockpreview:" + arg)],
                        [button(ui("catalog_banner"), "banner:p:" + arg)],
                        [
                            button(
                                (
                                    ui("add_capacity")
                                    if s.method(arg) in commerce.MANUAL
                                    else ui("b_stock_1da5d")
                                ),
                                "load:" + arg,
                            ),
                            button(ui("b_stock_bbc37"), "price:" + arg),
                        ],
                        [
                            button(ui("b_stock_4d27e"), "rename:" + arg),
                            button(ui("b_stock_bd271"), "details:" + arg),
                        ],
                        [
                            button(ui("b_stock_5732a"), "tiers:" + arg),
                            button(ui("b_stock_cb93b"), "cost:" + arg),
                        ],
                        [button(ui("b_stock_bdeec"), f"inproduct:{cid}")],
                        [
                            button(ui("b_stock_eb4cb"), "paint:p" + arg),
                            button(ui("b_stock_60cd3"), f"tree:{cid}"),
                        ],
                        *(
                            [[button(ui("b_stock_dd6ff"), "pull:" + arg)]]
                            if os.getenv("SUPPLIER_URL")
                            and s.method(arg) not in commerce.MANUAL
                            else []
                        ),
                        [
                            button(
                                ui("hide_product" if p["active"] else "show_product"),
                                "toggle:" + arg,
                            )
                        ],
                        [panel],
                    ],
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
                    rows.append(
                        [
                            styled(
                                s,
                                rich_button(
                                    label, f"p:{p['id']}", get_icons(s, "name", p["id"])
                                ),
                                f"p{p['id']}",
                            )
                        ]
                    )
            buttons = []
            for name, i in nodes.items():
                target = "/".join(path + [name])
                cid = s.category_id(target)
                btn = button(
                    CategoryButton(s, cid).current(None), f"browse:{i}:{len(path)+1}:0"
                )
                buttons.append(styled(s, btn, f"c{cid}"))
            rows = [buttons[i : i + 2] for i in range(0, len(buttons), 2)] + rows
            route = f"browse:{anchor}:{len(path)}" if path else "shop"
            parent = f"browse:{anchor}:{len(path)-1}:0" if path else "home"
            if path:
                catalog_image("c", s.category_id("/".join(path)))
            return send(
                category_caption(s, path) or ui("t_choose_a_catego_598ae"),
                page(
                    rows,
                    route,
                    number,
                    [
                        [
                            button(ui("b_search_039c3"), "search"),
                            button(ui("b_request_product_8cd58"), "request"),
                        ],
                        [
                            button(ui("b_refresh_ce0ee"), action),
                            button(ui("b_back_4cbfa"), parent),
                        ],
                    ],
                ),
            )
        if key == "search":
            return ask(key, ui("t_product_name_00b46"))
        if not action and step == "search":
            rows = [
                [
                    styled(
                        s,
                        rich_button(
                            p["name"], f"p:{p['id']}", get_icons(s, "name", p["id"])
                        ),
                        f"p{p['id']}",
                    )
                ]
                for p in s.run("select * from product where active")
                if text.casefold() in (p["category"] + " " + p["name"]).casefold()
            ]
            return send(ui("t_results_62914") + f" · {len(rows)}", rows[:90] + [[home]])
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
            kind = s.method(arg)
            tiers = "".join(
                f"\n🛍 {n}+ · {money(c)}"
                for n, c in json.loads(s.setting("tiers:" + arg, "[]"))
            )
            title, icons = product_fields(s, p, details=True)
            body = ui(
                "product",
                product=Caption(title, icons),
                stock=str(stock),
                price=money(p["price"]),
                tiers=tiers,
            )
            body += "\n" + ui("method_" + kind)
            days, warranty = json.loads(s.setting("term:" + arg, "[0,0]"))
            if days:
                body += "\n" + t(f"اشتراک {days} روزه", f"{days}-day subscription")
            if warranty:
                body += "\n" + t(f"گارانتی {warranty} روزه", f"{warranty}-day warranty")
            rows = []
            if stock and (
                user["balance"]
                or int(s.setting("ratio", "0"))
                or os.getenv("BSC_ADDRESS")
                or (os.getenv("BANK_CARD") and os.getenv("TOMAN_RATE"))
            ):
                rows.append(
                    [button(ui("b_buy_1b6d2"), f"qty:{arg}:{p['price']}:1", "success")]
                )
            rows += [
                [
                    button(
                        (
                            ui("b_unsubscribe_47429")
                            if watched
                            else ui("b_stock_and_price_c31bf")
                        ),
                        "watch:" + arg,
                    )
                ],
                [button(ui("b_back_4cbfa"), "cat:" + arg), home],
            ]
            if owner:
                rows.append([button(ui("choose_delivery"), "methods:" + arg)])
            catalog_image("p", arg)
            return send(body, rows)
        if key == "subscriptions":
            rows = []
            for item in s.run(
                "select t.oid,s.title,started+days*86400 as ends from terms t join sales s on t.oid=s.oid join orders o on o.id=t.oid where o.uid=? and days>0 and started is not null and status='paid' order by ends desc",
                uid,
            ):
                days = max(0, (item[2] - int(time.time()) + 86399) // 86400)
                label = t(
                    f"{days} روز" if days else "منقضی",
                    f"{days} days" if days else "Expired",
                )
                rows.append(
                    [
                        button(
                            ui(
                                "subscription_row",
                                status=label,
                                title=item[1][:33],
                                id=item[0],
                            ),
                            "order:" + item[0],
                        )
                    ]
                )
            return send(
                t("اشتراک‌های من", "My subscriptions"),
                page(
                    rows,
                    "subscriptions",
                    arg,
                    [[button(ui("orders"), "orders")], [home]],
                ),
            )
        if key == "orders":
            rows = [
                [
                    button(
                        ui("order_row", id=o[0], title=str(o[1]), status=str(o[2])),
                        "order:" + o[0],
                    )
                ]
                for o in s.run(
                    "select o.id,coalesce(name,'💳'),case when f.state='waiting' then '⏳' when f.state='done' then '✅' else status end from orders o left join product p on p.id=o.pid left join fulfillment f on f.oid=o.id where uid=? order by created desc,o.rowid desc",
                    uid,
                )
            ]
            return send(
                ui("t_orders_a8c43") + f" · {len(rows)}",
                page(
                    rows,
                    "orders",
                    arg,
                    [
                        [
                            button(
                                ui("subs_btn"),
                                "subscriptions",
                            )
                        ],
                        [home],
                    ],
                ),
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
                    if not s.verified(uid):
                        return send(
                            ui("b_verify_card_67be9"),
                            [[button(ui("b_verify_card_67be9"), "identity")], [home]],
                        )
                    return ask(
                        "receipt:" + arg,
                        f"#{arg} · {int(s.setting('rate:'+arg))*o['total']//100:,} تومان\nعکس رسید را بفرستید.",
                    )
            rows = []
            if o["status"] == "pending":
                rows.append([button(ui("b_cancel_ca764"), "cancel:" + arg)])
            delivery = s.fulfillment(arg)
            waiting = delivery and delivery["state"] == "waiting"
            if o["status"] == "paid" and o["pid"] and not waiting:
                rows.append(
                    [
                        button(ui("b_show_delivery_7cf21"), "codes:" + arg),
                        button(ui("b_buy_again_92752"), f"p:{o['pid']}"),
                    ]
                )
            rows += [
                [
                    button(ui("b_report_issue_f1f31"), "issue:" + arg),
                    button(ui("b_orders_72cf9"), "orders"),
                ],
                [home],
            ]
            status = (
                ui("state_" + o["status"])
                if "state_" + o["status"] in commerce.UI_ITEMS
                else o["status"]
            )
            if waiting:
                status = ui("pending_work")
            elif delivery and delivery["state"] == "done":
                status = ui("finished_msg")
            extra, buttons = terms_info(s, arg, en)
            rows = buttons + rows
            return send(
                ui(
                    "order_card",
                    id=arg,
                    title=o["title"],
                    qty=str(o["qty"] or 1),
                    status=status,
                    total=money(o["total"]),
                    date=time.strftime("%Y/%m/%d %H:%M UTC", time.gmtime(o["created"])),
                )
                + extra,
                rows,
            )
        if key == "codes":
            for line in s.delivery(uid, arg):
                send(
                    commerce.format_delivery(delivery_kind(arg), line, en),
                    [],
                    private=True,
                    icons=get_icons(s, "completion", arg),
                )
            return send("#" + arg, [[button(ui("b_back_4cbfa"), "order:" + arg)]])
        if owner and key == "walletcodes":
            codes = s.run("select * from wallet_codes order by id desc limit 15").fetchall()
            lines = []
            rows = [[button(ui("wallet_code_create"), "walletissue")]]
            for r in codes:
                state = (t("مصرف‌شده", "Claimed") if r["claimed_by"] is not None else
                         t("لغوشده", "Revoked") if r["revoked"] else
                         t("منقضی", "Expired") if r["expires"] <= time.time() else
                         t("فعال", "Active"))
                lines.append(f"#{r['id']} · {money(r['amount'])} · {state}")
                if not r["revoked"] and r["claimed_by"] is None and r["expires"] > time.time():
                    rows.append([button(ui("wallet_code_revoke", id=str(r["id"])), "walletrevoke:" + str(r["id"]))])
            return send(ui("wallet_code_list") + "\n" + "\n".join(lines), rows + [[panel]])
        if owner and key == "walletissue":
            return ask("walletissue", ui("wallet_code_create_prompt"))
        if owner and not action and step == "walletissue":
            try:
                amount, days = text.split("|")
                amount = dollars(amount)
                cid, code = commerce.issue_wallet_code(s, amount, int(days))
            except ValueError:
                return ask("walletissue", ui("wallet_code_create_prompt"))
            return send(ui("wallet_code_created", id=str(cid), total=money(amount)) + "\n" + code,
                        [[button(ui("wallet_code_admin"), "walletcodes")]], private=True)
        if owner and key == "walletrevoke":
            if not arg.isdigit() or not s.run("update wallet_codes set revoked=1 where id=? and claimed_by is null and revoked=0", int(arg)).rowcount:
                raise ValueError
            return send(ui("wallet_code_revoked"), [[button(ui("wallet_code_admin"), "walletcodes")]])
        if key == "walletredeem":
            return ask("walletredeem", ui("wallet_code_prompt"))
        if not action and step == "walletredeem":
            try:
                amount = commerce.redeem_wallet_code(s, uid, text)
            except ValueError:
                return ask("walletredeem", ui("wallet_code_invalid"))
            return send(ui("wallet_code_success", total=money(amount)), [[button(ui("wallet"), "wallet")]])
        if key == "wallet":
            return send(
                ui("wallet_text", balance=money(user["balance"])),
                [
                    [button(ui("b_top_up_cb09d"), "topup", "success")],
                    [button(ui("wallet_redeem"), "walletredeem")],
                    [button(ui("b_transactions_1dcf1"), "history")],
                    [home],
                ],
            )
        if key == "history":
            number = int(arg or 0)
            if not 0 <= number <= 100000:
                raise ValueError
            records = s.run(
                "select delta,reason,stamp from ledger where uid=? order by id desc limit 16 offset ?",
                uid, number * 15,
            ).fetchall()
            lines = [
                f"{'+' if r['delta'] >= 0 else '-'}{money(abs(r['delta']))} · {r['reason'][:80]}\n"
                + time.strftime("%Y/%m/%d %H:%M UTC", time.gmtime(r["stamp"]))
                for r in records[:15]
            ]
            nav = []
            if number:
                nav.append(button(ui("prev"), f"history:{number-1}"))
            if len(records) > 15:
                nav.append(button(ui("next"), f"history:{number+1}"))
            return send(ui("historytitle") + "\n" + ("\n\n".join(lines) if lines else ui("wallet_history_empty")),
                        ([nav] if nav else []) + [[button(ui("wallet"), "wallet")]])
        if key in ("profile", "news", "mutealerts"):
            if key == "mutealerts":
                s.save(f"mute:{uid}", "0" if s.setting(f"mute:{uid}") == "1" else "1")
            if key == "news":
                s.run("update members set news=1-news where uid=?", uid)
            news = s.one("select news from members where uid=?", uid)[0]
            n, spent = s.one(
                "select count(*),coalesce(sum(total),0) from orders where uid=? and status='paid' and pid is not null",
                uid,
            )
            return send(
                ui(
                    "profile_text",
                    uid=str(uid),
                    balance=money(user["balance"]),
                    count=str(n),
                    spent=money(spent),
                    discount=s.setting("dealer:" + str(uid), "0") + "%",
                ) + "\n" + ui("wallet_identity", status=(
                    {"verified": t("تأییدشده", "Verified"), "review": t("در انتظار بررسی", "Pending"), "rejected": t("ردشده", "Rejected")}.get(
                        (s.one("select state from identity where uid=?", uid) or [""])[0],
                        t("ثبت نشده", "Not submitted"))
                )),
                [
                    [
                        button(ui("b_orders_40424"), "orders"),
                        button(ui("b_wallet_a8503"), "wallet"),
                    ],
                    [
                        button(
                            (
                                ui("b_mute_news_fadcd")
                                if news
                                else ui("b_subscribe_to_ne_b1346")
                            ),
                            "news",
                        )
                    ],
                    [
                        button(
                            ui(
                                "mute_off"
                                if s.setting(f"mute:{uid}") == "1"
                                else "mute_on"
                            ),
                            "mutealerts",
                        )
                    ],
                    [home],
                ],
            )
        if key == "lang":
            return send(
                ui("t_main_bd2fa"),
                [
                    [
                        button(ui("b_main_d56a1"), "fa"),
                        button(ui("b_main_333d3"), "en"),
                    ],
                    [home],
                ],
            )
        if key in ("fa", "en"):
            s.run("update users set lang=? where uid=?", key, uid)
        rows = [
            [button(ui("shop"), "shop")],
            [
                button(ui("wallet"), "wallet"),
                button(ui("profile"), "profile"),
            ],
            [
                button(ui("support"), "support", "danger"),
                button(ui("orders"), "orders"),
            ],
            [button(ui("lang"), "lang", "success")],
        ]
        for row in rows:
            for btn in row:
                a = btn["callback_data"]
                if not en and "text" not in json.loads(s.setting(ui.key(a), "{}")):
                    icon = s.setting("icon:" + a)
                    if icon:
                        btn["icon_custom_emoji_id"] = icon
        if owner:
            rows.append([panel])
        else:
            if agent:
                rows.append([button(ui("ctrl_cd85219"), "inbox")])
            if analyst:
                rows.append([button(ui("ctrl_ee1baec"), "report")])
        return send(ui("welcome"), rows)


def for_user(s, uid):
    row = s.one("select lang from users where uid=?", uid)
    return StoreUI(s, bool(row and row[0] == "en"))


def maintenance(s):
    now = int(time.time())
    if int(s.setting("maintenance", "0")) > now - 45:
        return
    s.save("maintenance", str(now))

    def notify(uid, text, action):
        label = "stock_manage" if action.startswith("manage:") else "noticebtn"
        payload = dict(
            chat_id=uid,
            text=text,
            reply_markup={
                "inline_keyboard": [[button(for_user(s, uid)(label), action)]]
            },
        )
        if getattr(text, "icons", None):
            payload["entities"] = text.icons
        s.run(
            "insert into queue(method,payload) values('sendMessage',?)",
            s.box.encrypt(json.dumps(payload).encode()),
        )

    s.expire()
    scheduled(s, now, notify)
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
            for_user(s, r[0])("timeout", id=r[1]),
            "issue:" + r[1],
        )
    for r in s.run(
        "select uid from members where news=1 and reminded=0 and seen<? limit 40",
        now - 14 * 86400,
    ).fetchall():
        s.run("update members set reminded=1 where uid=?", r[0])
        notify(
            r[0],
            for_user(s, r[0])("reminder"),
            "shop",
        )


def enqueue(db, method, payload):
    return db.run(
        "insert into queue(method,payload) values(?,?)",
        method,
        db.box.encrypt(json.dumps(payload).encode()),
    ).lastrowid


def dispatch(token, db, job):
    method = job["method"]
    payload = json.loads(db.box.decrypt(job["payload"]))
    notice = payload.pop("_after_invoice", None)
    if method == "sendInvoice":
        order = db.one(
            "select status,expires from orders where id=? and uid=?",
            payload["payload"],
            payload["chat_id"],
        )
        if not order or order["status"] != "pending" or order["expires"] <= time.time():
            with db.db:
                db.run("delete from queue where id=?", job["id"])
            return True
    try:
        api(token, method, **payload)
    except urllib.error.HTTPError as error:
        if error.code == 429:
            return False
        if error.code not in (400, 403):
            raise
        if method == "sendMessage" and error.code == 400 and plain_fallback(payload):
            with db.db:
                db.run(
                    "update queue set payload=? where id=?",
                    db.box.encrypt(json.dumps(payload).encode()),
                    job["id"],
                )
            return True
        print("Telegram rejected", method, error.code)
        with db.db:
            if method == "sendInvoice":
                oid, buyer = payload["payload"], payload["chat_id"]
                if db.run(
                    "update orders set status='expired' where id=? and uid=? and status='pending'",
                    oid,
                    buyer,
                ).rowcount:
                    db.run("insert or ignore into notices values(?)", oid)
                    db.expire()
                    caption = for_user(db, buyer)("invoice_error", id=oid)
                    enqueue(
                        db,
                        "sendMessage",
                        dict(chat_id=buyer, text=caption, entities=caption.icons),
                    )
                    enqueue(
                        db,
                        "sendMessage",
                        dict(
                            chat_id=int(os.environ["ADMIN_ID"]),
                            text=f"⚠️ فاکتور Stars ارسال نشد · #{oid} · HTTP {error.code}",
                        ),
                    )
            db.run("delete from queue where id=?", job["id"])
        return True
    with db.db:
        if notice:
            enqueue(db, "sendMessage", notice)
        db.run("delete from queue where id=?", job["id"])
    return True


def queue_results(db, jobs):
    # Send the payment countdown only after Telegram accepts the invoice.
    if len(jobs) == 2 and jobs[0][0] == "sendInvoice" and jobs[1][0] == "sendMessage":
        jobs = [("sendInvoice", dict(jobs[0][1], _after_invoice=jobs[1][1]))]
    urgent = None
    for method, payload in jobs:
        job_id = enqueue(db, method, payload)
        if method == "answerPreCheckoutQuery":
            urgent = job_id
    return urgent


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
            started = time.monotonic()
            for job in db.run(
                "select * from queue order by (method='answerPreCheckoutQuery') desc,id limit 8"
            ).fetchall():
                if not dispatch(token, db, job):
                    time.sleep(1)
                    break
                if time.monotonic() - started > 1:
                    break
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
                    except OSError:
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
                                        text=for_user(db, m["chat"]["id"])("invalid"),
                                    ),
                                )
                            ]
                            if "chat" in m
                            else []
                        )
                    urgent = queue_results(db, jobs)
                    db.save("offset", str(u["update_id"] + 1))
                if urgent is not None:
                    dispatch(
                        token, db, db.one("select * from queue where id=?", urgent)
                    )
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
