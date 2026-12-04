import asyncio, logging, os, re
from .core import Cloudflare, Store
from .bot import Bot, Telegram

def ids(name):
    return {int(x.strip()) for x in os.environ.get(name,'').split(',') if x.strip()}

async def main():
    token=os.environ.get('TELEGRAM_BOT_TOKEN',''); cf=os.environ.get('CLOUDFLARE_API_TOKEN',''); admins=ids('ADMIN_IDS'); readonly=ids('READ_ONLY_IDS')
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]+',token) or not cf or not admins: raise SystemExit('Configure TELEGRAM_BOT_TOKEN, CLOUDFLARE_API_TOKEN, ADMIN_IDS')
    if not readonly<=admins: raise SystemExit('READ_ONLY_IDS must be a subset of ADMIN_IDS')
    interval=int(os.getenv('MONITOR_SECONDS','0'))
    if interval and interval<300: raise SystemExit('MONITOR_SECONDS must be 0 or >=300')
    backup=int(os.getenv('BACKUP_SECONDS','0'))
    if backup and backup<3600: raise SystemExit('BACKUP_SECONDS must be 0 or >=3600')
    os.umask(0o077)
    tg=Telegram(token); client=Cloudflare(cf); store=Store(os.getenv('DB_PATH','data/viper.sqlite3'))
    try:
        await tg.call('getMe')
        await Bot(tg,client,store,admins,readonly,interval,backup).poll()
    finally:
        await tg.http.aclose(); await client.http.aclose(); store.db.close()

if __name__=='__main__':
    logging.basicConfig(level=logging.WARNING,format='%(asctime)s %(levelname)s %(message)s')
    logging.getLogger('httpx').setLevel(logging.CRITICAL); logging.getLogger('httpcore').setLevel(logging.CRITICAL)
    asyncio.run(main())
