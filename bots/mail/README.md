# Viper Mail — staging preview
Receive-only private mailbox service. Three active free slots, random and custom names/subdomains, owner-bound inbox, no reallocation, SMTP recipient validation, manual capacity grants and optional Telegram Stars invoice prototype. Persian RTL black/gold Mini App, signed Telegram initData authentication, text-only rendering, admin-editable welcome/buttons/custom emoji IDs.

## Staging
Python 3.11+: pip install -r requirements.txt; python -m unittest discover -s tests -v.
Dedicated Debian/Ubuntu staging host: sudo bash install.sh. Prompts for token, admin ID, domains, optional HTTPS Mini App URL. Never share credentials or commit them. systemd manages bot, SMTP loopback :2525 and Web loopback :8785; settings at /etc/viper-mail/bot.env (0600). Existing installations are not overwritten. Reverse proxy to :8785 on a dedicated HTTPS hostname; configure Telegram Mini App URL. Do not expose internal listeners to the internet.
Admin: /admin, /grant USER EXTRA DAYS, /ui KEY VALUE, /emoji KEY ID, /emojiid as a reply to a custom emoji message. Emoji eligibility depends on Telegram bot/owner; fallback works without premium. Keys: welcome,new,inbox,boxes,buy,web.
Billing: PRICE_STARS=0 disables real invoices. PLAN_SLOTS and PLAN_DAYS configure a single package. Purchase sets a minimum paid capacity and extends existing paid expiry; it does not add slots. Idempotent charge recording. /paysupport. Keep disabled until end-to-end testing, refund/reconciliation workflows and commercial terms are ready. Manual grants remain supported.

## DNS
python cloudflare_dns.py example.com 192.0.2.10 is a dry run. Only use a dedicated active Cloudflare zone with scoped DNS edit and zone read token; --apply additionally asks for explicit confirmation. Adds DNS-only A and base/wildcard MX, refuses conflicting records; partial changes may remain after API failure, rerun dry run. Existing explicit subdomain DNS records can suppress wildcard synthesis. Never apply before a real SMTP gateway is ready.

## Production gates (NOT yet complete)
Hardened public SMTP gateway (TLS, queueing, recipient validation before accept, spam/rate controls), HTTPS reverse proxy and rate limits, integration testing from external mail providers, disk quotas, encryption and scheduled backups, retention and expired box renewal, payment reconciliation/refunds, multi-plan billing, admin/reseller panels, attachment safety and outbound mail. No public deployment or domain required for development. Mail is not end-to-end encrypted in Telegram; notify only, read text by explicit action. SQLite message bodies are sensitive. Use encrypted storage. Never deploy this preview as a public commercial service.

## Gateway and backup preview
The supervisor also runs the loopback Postfix socketmap on 8786. gateway.py validates actual recipients and configured domains; postfix-preview.cf is a configuration fragment for a dedicated receive-only Postfix host (not automatically applied). Caddyfile.example is a starting point for HTTPS. backup.py uses the SQLite backup API and checks the snapshot, but encryption, offsite scheduling, restore drills, and production Postfix/Caddy integration still require operator setup and validation. No outgoing relay is offered. Test against a real gateway and verify rejection of unknown recipients and external relay attempts before publishing MX.

## UI standard
Button-first user and admin navigation; no command typing after Telegram Start. Guided fields for custom names, admin values, and premium emoji. Existing commands retained for compatibility. All new button flows require staging tests.
