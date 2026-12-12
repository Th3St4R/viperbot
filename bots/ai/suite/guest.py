"""Stateless, text-only private access. No bot session or owner tools."""
import json
import time
from providers import request, generate, Error, contains_credential
from suite.usage import call


def active(grant):
    return bool(grant and len(grant)==3 and (not grant[2] or time.time()<grant[2]))


def reply(bot, uid, text, grant):
    from bot import CONFIG, chunks
    def allowed():
        return active(grant) and bot.meter.get("guests",{}).get(str(uid))==grant
    if not allowed():
        return
    profiles=json.loads(CONFIG.read_text())
    if contains_credential(profiles,bot.token,text):
        return
    profile=next((v for v in profiles.values() if v["uid"]==grant[0]),None)
    if not profile:
        return
    try:
        answer=call(bot.meter,generate,profile,grant[1],[{"role":"user","content":text}],
                    "Answer concisely in the user's language. No memory, tools or account access.",guest=uid)
    except Error:
        answer="دریافت پاسخ ممکن نشد."
    for part in chunks(answer):
        if not allowed():
            return
        request(bot.api+"sendMessage",{"chat_id":uid,"text":part,
                                      "link_preview_options":{"is_disabled":True}})
