# Viper Mail — development preview

Receive-only Telegram mailbox service for dedicated domains. **Not production-ready.**
Three active free mailboxes per Telegram user, manual paid capacity grants (extra slots with expiration), random/custom addresses, random/paid custom subdomains, private inbox, message deletion, no address reassignment, 1 MiB per message / 100 messages / 10 MiB per mailbox, daily creation cap. SMTP accepts only registered active recipients; no relay. Notifications contain no message body; users choose when to view it. Telegram bot chats are not end-to-end encrypted.

## Local development
Python 3.11+:
```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests -v
export DB_PATH="$PWD/test.sqlite3" MAIL_DOMAINS=example.com
python smtp_receiver.py
```
In another shell set the same DB_PATH and MAIL_DOMAINS; securely set BOT_TOKEN and ADMIN_ID; run python bot.py. Never commit tokens or use a production domain in testing. Admin command: /grant TELEGRAM_ID EXTRA_SLOTS DAYS. This is manual credit, not a payment integration. Paid slot expiry rejects new messages and hides old content; renewal and retention policy require further work.

SMTP intentionally listens only on 127.0.0.1:2525; use local SMTP tests, not live MX. For production, put a hardened SMTP gateway in front (recipient validation, TLS, rate limits, spam filtering, queues, disk limits, monitoring) and use dedicated DNS-only MX records; review wildcard behavior and existing DNS records. Do not change existing MX automatically. Cloudflare API and systemd integration, verified payments (Stars), pricing settings, web app, attachments/HTML rendering, outgoing SMTP, production retention and backups are not part of this preview.

Privacy: raw mail is stored in SQLite; protect files, use encrypted storage/backups for production, and define a retention policy before onboarding users. Expired boxes cannot receive or expose messages. Deleting a mailbox permanently removes its messages but preserves the address reservation to prevent misdelivery. No public sign-up bypass or third-party access is supported.
