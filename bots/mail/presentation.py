"""Admin-editable Telegram presentation, safe plain-text defaults."""
import json, re, os, urllib.error

DEFAULT = {"welcome":"✉️ Viper Mail\nایمیل اختصاصی شما، همیشه در دسترس.\nسه ایمیل رایگان برای هر کاربر.\n@viperping",
           "new":"➕ ساخت ایمیل","inbox":"📬 صندوق دریافت","boxes":"📧 ایمیل‌های من","buy":"💎 خرید ظرفیت","web":"🌐 مینی اپ"}
COMMANDS={"new":"/new","inbox":"/inbox","boxes":"/boxes","buy":"/buy"}

def settings(store):
    with store.db(True) as c:
        c.execute("CREATE TABLE IF NOT EXISTS ui_settings(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        saved=dict(c.execute("SELECT key,value FROM ui_settings").fetchall())
    return saved

def set_setting(store,key,value):
    if key.startswith("emoji."):
        if key[6:] not in DEFAULT or not re.fullmatch(r"[0-9]{1,24}",value):
            raise ValueError("Invalid emoji ID or key")
    elif key not in DEFAULT or not 1<=len(value)<= (1500 if key=="welcome" else 60):
        raise ValueError("Invalid setting")
    settings(store)
    with store.db(True) as c:
        c.execute("INSERT INTO ui_settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",(key,value))

def label(saved,key):
    return saved.get(key,DEFAULT[key])

def start(tg,store,user,admin=False):
    s=settings(store)
    text=label(s,"welcome")
    rows=[]
    for group in (("new","inbox"),("boxes","buy")):
        row=[]
        for key in group:
            item={"text":label(s,key),"callback_data":"ui:"+key}
            if s.get("emoji."+key):
                item["icon_custom_emoji_id"]=s["emoji."+key]
            row.append(item)
        rows.append(row)
    url=os.getenv("WEBAPP_URL","")
    if url.startswith("https://"):
        item={"text":label(s,"web"),"web_app":{"url":url}}
        if s.get("emoji.web"):
            item["icon_custom_emoji_id"]=s["emoji.web"]
        rows.append([item])
    if admin: rows.append([{"text":"⚙️ پنل مدیریت","callback_data":"nav:admin"}])
    rows.append([{"text":"🎧 پشتیبانی","callback_data":"nav:support"}])
    payload={"chat_id":user,"text":text,"reply_markup":{"inline_keyboard":rows}}
    if s.get("emoji.welcome"):
        payload["text"]="⭐ "+text
        payload["entities"]=[{"type":"custom_emoji","offset":0,"length":1,"custom_emoji_id":s["emoji.welcome"]}]
    try:
        tg.api("sendMessage",**payload)
    except urllib.error.HTTPError as e:
        if e.code!=400: raise
        # Bots lacking Telegram custom-emoji eligibility still get a functional menu.
        payload.pop("entities",None)
        payload["text"]=text
        for row in rows:
            for item in row: item.pop("icon_custom_emoji_id",None)
        tg.api("sendMessage",**payload)
