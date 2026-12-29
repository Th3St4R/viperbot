# 🐍 ViperBot

مدیریت مرکزی پنج ربات تلگرام روی Debian 12+ / Ubuntu 24.04+ با systemd.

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
- [VIPERDL](bots/viperdl/README.md) دانلودر ویدیو و MP3 در گزینه ۱۰

سورس‌های موجود از مخزن‌های اصلی کپی شده‌اند؛ نصاب‌های داخلی برای نصب از همین مخزن تغییر کرده‌اند. برای آپدیت از منوی `viperbot` استفاده کنید، نه ابزار آپدیت قدیمی. مخزن‌های اصلی حذف نشده‌اند.

آپدیت ابتدا تست‌های پروژه را در محیط جداگانه اجرا می‌کند و پیش از تغییر فایل‌ها بکاپ می‌گیرد. تست زنده نصب روی VPS و اتصال به API با توکن واقعی همچنان لازم است.

## Multiple independent installations
Run option 9 in the control center to update the manager. For Cloud Manager, Viper Exchange, Viper AI, Viper AI Store and VIPERDL, open the bot type and press 1 or N. The first install uses the menu title automatically. When another copy exists, the manager lists existing services, counts running copies and asks for a name. You can also use 6 > N, then choose the bot type. Each copy starts empty and needs a different BotFather bot token. Configure the reverse proxy for each Exchange port separately and avoid overlapping Cloud Manager DNS jobs.

Use 6 to select a specific copy, including the default. R changes its local display name without renaming the Telegram account, service or files. Names can include Persian or spaces (up to 48 characters). Short ASCII names such as shop2 become lowercase directory IDs. Other names receive a generated stable ID. A stopped or retained installation still counts. Use 1 on a removed installation to restore it.

### Server layout and transfer

The root-only directory `/srv/viperbot/<type>/<id>/` groups each installation. Types are `cloud-manager`, `exchange`, `ai` and `store`. For example, `store/_default` and `store/shop2` have independent storage. The manager indexes old installations on launch. Links to app, config, data, service and automatic backups preserve the existing Linux layout under /opt, /etc, /var/lib, /etc/systemd/system and /var/backups/viperbot.

For migration choose **9 inside the selected bot**. This briefly stops that service and attempts to restart it if previously active. Transfer the resulting private archive in `exports/` through a secure channel. Follow the printed location if the hub is unavailable. The archive includes configuration, keys, data and the service definition. Copying shortcuts alone will not move the data. Keep the archive private. It excludes Python environments, external reverse proxies and DNS. On the destination provision the same code and service identity, restore configuration and data while stopped, check service user ownership and permissions, then stop the source before starting the destination. Restore on a second VPS is manual.

## Compact manager menu
The main screen is a single numbered list: 1 Cloud Manager, 2 Viper Exchange, 3 Viper AI, 4 viperai Store, 5 Viper Monitor, 10 VIPERDL, 6 Manage bot instances, 7 Service overview, 8 Update all bots, 9 Update manager, 0 Exit. The combined installation action was removed. Individual service submenu numbers and existing installations are unchanged.

## Viper Monitor integration
The compact ViperTool menu includes Viper Monitor at option 5. Update the manager with option 9 (8 in the prior release) and reopen with `sudo viperbot` or `sudo vipertool`. The original viperbot path stays canonical and a vipertool alias is created if absent. Monitor installation is separate and requires confirmation; it may configure/reload Caddy and requires a DNS-resolved domain, available web ports and a compatible HTTPS setup. It is not part of unattended batch bot updates. Monitor is a single local-host installation, not a centralized multi-server agent or end-to-end subscription tester. See [Viper Monitor documentation](viper-monitor/README.md). Existing bots, named instances and data are untouched by this manager-only update. Live VPS deployment must be verified separately.
