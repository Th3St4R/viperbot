# Viper Exchange
Sponsored by [Viper Ping](https://t.me/viperping).

## Install on Ubuntu/Debian
```bash
curl -fsSL https://raw.githubusercontent.com/Th3St4R/viper-exchange/main/install.sh -o /tmp/viper-exchange-install.sh && sudo bash /tmp/viper-exchange-install.sh
```
Review installer first. Enter bot token, numeric admin ID and optional CoinGecko demo / ExchangeRate-API keys locally. Manage with `sudo viperexchange`.

Telegram: /start, /admin, /health. BotFather: /setinline for inline mode, /setprivacy to disable group privacy, then re-add bot. Only one polling instance per token.

Features: Persian/English conversion, Nobitex crypto markets, CoinGecko/Kraken USD rates, ExchangeRate-API reference fiat rates, PNG cards, real historical charts where available, sponsor settings, custom emoji IDs with fallback, textual inline results, SQLite statistics and systemd service. Iranian fiat rates are USDT cross estimates, not independent cash-market quotes. Forex freshness depends on provider. Unsupported rates return unavailable. No fabricated charts.

Admin commands: /setbrand, /setsponsor, /setad, /setemoji coin|money|time ID, /emojiid (reply to custom emoji), /health. Premium emoji depends on Telegram eligibility.

Initial release: no Redis, WebSocket streaming, alerts, photographic inline mode, or full interactive admin dashboard yet. Live connectivity must be validated on target server.

Data: /var/lib/viper-exchange. Secrets: /etc/viper-exchange/bot.env. Backup archives contain secrets; keep private. Exchange rates by https://www.exchangerate-api.com .
