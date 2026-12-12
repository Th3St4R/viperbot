"""Run by the manager as root. The service can only read this file."""
import getpass
import json
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path

from providers import DEFAULTS, base_url, model_id, request

CONFIG = Path(os.getenv('VIPER_AI_CONFIG','/etc/viper-ai/providers.json'))


def write(path, content):
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as out:
        out.write(content)
    if path == CONFIG:
        import grp
        os.chown(out.name, 0, grp.getgrnam(os.getenv('VIPER_AI_GROUP','viper-ai')).gr_gid)
        os.chmod(out.name, 0o640)
    os.replace(out.name, path)


def telegram():
    token = getpass.getpass("Telegram bot token: ").strip()
    admin = input("Admin numeric ID: ").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token) or not re.fullmatch("[1-9][0-9]*", admin):
        raise ValueError
    # Also validate uniqueness on direct AI setup, without printing tokens.
    for p in Path('/etc').glob('viper-*/bot.env'):
        if p.resolve()==CONFIG.with_name('bot.env').resolve():
            continue
        for line in p.read_text().splitlines():
            if re.match(r'^(BOT_TOKEN|TELEGRAM_BOT_TOKEN)=',line) and line.split('=',1)[1].strip().strip('"\'').split(':',1)[0]==token.split(':',1)[0]:
                sys.exit('This Telegram bot ID is already configured. Use a separate bot.')
    api = "https://api.telegram.org/bot" + token + "/"
    me = request(api + "getMe", timeout=15)["result"]
    if request(api + "getWebhookInfo", timeout=15)["result"]["url"]:
        sys.exit("This token has a webhook. Use a separate bot.")
    print("Telegram bot @" + me["username"])
    return f"BOT_TOKEN={token}\nADMIN_ID={admin}\n"


def read_key(kind):
    key = getpass.getpass("AI API key (hidden): ").strip()
    if not re.fullmatch(r"[!-~]{1,2048}", key) and not (not key and kind in ("chat", "responses")):
        raise ValueError
    return key


def configure(initial=False):
    env = telegram() if initial else None
    profiles = {} if initial else json.loads(CONFIG.read_text())
    for name, p in profiles.items():
        print(name, p["kind"], p["base"], p["model"], p.get("source","unspecified"))
    name = input("Provider nickname to add/replace (e.g. Work): ").strip()
    if not re.fullmatch(r"[\w.-]{1,32}", name):
        sys.exit("Enter a short nickname without spaces.")
    if name in profiles:
        action = input("1 Replace account / 2 Remove / 3 Rotate key for same account / Enter Cancel: ")
        if action == "2":
            if len(profiles) == 1:
                sys.exit("Add another provider before removing the last one.")
            del profiles[name]
            write(CONFIG, json.dumps(profiles))
            return
        if action == "3":
            profile = profiles[name]
            print("Keep this customer's workspace, guest permissions and scheduled jobs.")
            print("New requests will still go to", profile["base"])
            if input("Same customer and API account? Type YES to continue: ") != "YES":
                return
            key = read_key(profile["kind"])
            if not key:
                sys.exit("Empty replacement key. Current key unchanged.")
            profile["key"] = key
            profile["revision"] = secrets.token_hex(8)
            write(CONFIG, json.dumps(profiles))
            return
        if action != "1":
            return
    print("1 OpenAI Chat / compatible gateway   2 OpenAI Responses")
    print("3 Anthropic Messages                4 Google Gemini")
    choice = input("API format [1]: ") or "1"
    if choice not in ("1", "2", "3", "4"):
        raise ValueError
    kind = list(DEFAULTS)[int(choice) - 1]
    base = base_url(kind, input(f"API base URL [{DEFAULTS[kind]}]: ").strip())
    model = model_id(kind, input("Default model ID: ").strip())
    print("Requests will go to", base)
    source = input("Account source: 1 Customer API / 2 Purchased from Viper [1]: ").strip() or "1"
    if source not in ("1","2"):
        raise ValueError
    key = read_key(kind)
    profiles[name] = dict(kind=kind, base=base, model=model, key=key, uid=secrets.token_hex(8),
                          source="customer" if source=="1" else "viper")
    write(CONFIG, json.dumps(profiles))
    if initial:
        write(CONFIG.with_name("bot.env"), env)
    print("Saved. Open the bot in Telegram.")


if __name__ == "__main__":
    try:
        configure("--initial" in sys.argv)
    except Exception:
        sys.exit("Check the credentials, model ID, URL and Telegram connectivity.")
