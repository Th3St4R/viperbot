# 🐍 ViperBot

مدیریت مرکزی چهار ربات تلگرام روی Debian 12+ / Ubuntu 24.04+ با systemd.

## نصب

```bash
curl -fsSL https://raw.githubusercontent.com/Th3St4R/viperbot/main/install.sh -o /tmp/viperbot-install.sh && sudo bash /tmp/viperbot-install.sh
```

ابتدا اسکریپت را بررسی کنید. در منو ربات موردنظر را انتخاب کنید. توکن‌ها روی سرور دریافت می‌شوند؛ برای هر ربات از توکن تلگرام جداگانه استفاده کنید. Cloudflare نیازمند Zone Read و DNS Edit است.

اجرای مجدد منو: `sudo viperbot`

مدیریت: نصب، وضعیت، شروع، توقف، ری‌استارت، لاگ، تنظیمات، بکاپ، آپدیت و حذف سرویس با حفظ داده‌ها. مسیرهای نصب قدیمی systemd حفظ شده‌اند. نصب‌های Docker به صورت خودکار مهاجرت نمی‌شوند. فایل‌های بکاپ شامل توکن‌ها هستند؛ آن‌ها را خصوصی نگه دارید.

## سورس‌ها
- `bots/cloud-manager`: مدیریت DNS و Quick IP Replace
- `bots/exchange`: ربات نرخ ارز و رمزارز
- [Viper AI](bots/ai/README.md) برای چت خصوصی با مدل دلخواه. در منوی فعلی گزینه ۳ و سپس نصب را انتخاب کنید.

- [viperai Store](bots/viperai/README.md) فروشگاه مستقل در گزینه ۴

سورس‌های موجود از مخزن‌های اصلی کپی شده‌اند؛ نصاب‌های داخلی برای نصب از همین مخزن تغییر کرده‌اند. برای آپدیت از منوی `viperbot` استفاده کنید، نه ابزار آپدیت قدیمی. مخزن‌های اصلی حذف نشده‌اند.

آپدیت ابتدا تست‌های پروژه را در محیط جداگانه اجرا می‌کند و پیش از تغییر فایل‌ها بکاپ می‌گیرد. تست زنده نصب روی VPS و اتصال به API با توکن واقعی همچنان لازم است.

## Multiple independent installations
Update the manager (option 9 in this release, 8 in the prior release), restart it, then choose 6 > N. Choose the bot type and a unique instance name (1–16 lowercase ASCII letters/digits/hyphens, beginning with a letter, no trailing hyphen). Each named instance uses its own `/opt/<service>--<name>`, `/etc/<service>--<name>`, `/var/lib/<service>--<name>`, systemd service, Linux account and backup directory. Existing unnamed installations and their option numbers stay unchanged. Named instances appear in the instance menu, fleet overview and batch update. Each requires a distinct BotFather bot token; duplicate Telegram bot IDs in managed configuration files are rejected. Exchange instances receive a separate available local Mini App port; configure HTTPS reverse proxies separately. This installs a new empty bot, not a clone of another bot's data. Do not configure two Cloud Manager instances to make conflicting changes to the same zones. Full live multi-instance installation has not been exercised on an actual VPS by CI; the smoke tests validate naming and menu mapping.

## Compact manager menu
The main screen is a single numbered list: 1 Cloud Manager, 2 Viper Exchange, 3 Viper AI, 4 viperai Store, 5 Viper Monitor, 6 Manage bot instances, 7 Service overview, 8 Update all bots, 9 Update manager, 0 Exit. The combined installation action was removed. Individual service submenu numbers and existing installations are unchanged.

## Viper Monitor integration
The compact ViperTool menu includes Viper Monitor at option 5. Update the manager with option 9 (8 in the prior release) and reopen with `sudo viperbot` or `sudo vipertool`. The original viperbot path stays canonical and a vipertool alias is created if absent. Monitor installation is separate and requires confirmation; it may configure/reload Caddy and requires a DNS-resolved domain, available web ports and a compatible HTTPS setup. It is not part of unattended batch bot updates. Monitor is a single local-host installation, not a centralized multi-server agent or end-to-end subscription tester. See [Viper Monitor documentation](viper-monitor/README.md). Existing bots, named instances and data are untouched by this manager-only update. Live VPS deployment must be verified separately.
