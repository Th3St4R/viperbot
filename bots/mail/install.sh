#!/usr/bin/env bash
# Staging installation only. Does not publish SMTP, modify firewall or DNS.
set -Eeuo pipefail
set +x
umask 077
[[ $EUID -eq 0 ]] || { echo "Run with sudo"; exit 1; }
[[ -d /run/systemd/system ]] || { echo "systemd required"; exit 1; }
root=/opt/viper-mail; conf=/etc/viper-mail; state=/var/lib/viper-mail
unit=/etc/systemd/system/viper-mail.service
for p in "$root" "$conf" "$state" "$unit"; do [[ ! -e "$p" ]] || { echo "Existing installation; refusing overwrite: $p"; exit 1; }; done
src=$(cd "$(dirname "$0")" && pwd)
apt-get update
apt-get install -y python3 python3-venv ca-certificates
read -r -s -p 'Telegram bot token: ' token </dev/tty; echo
read -r -p 'Admin numeric ID: ' admin </dev/tty
read -r -p 'Dedicated domains, comma-separated: ' domains </dev/tty
read -r -p 'Mini App HTTPS URL (optional, root URL): ' web </dev/tty
[[ "$token" =~ ^[0-9]+:[A-Za-z0-9_-]+$ && "$admin" =~ ^[1-9][0-9]*$ && "$domains" =~ ^[A-Za-z0-9.,-]+$ && ( -z "$web" || "$web" =~ ^https://[A-Za-z0-9.-]+/?$ ) ]] || { echo 'Invalid configuration'; exit 1; }
id viper-mail >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin viper-mail
install -d -m 755 "$root"
install -d -m 700 "$conf"
install -d -m 700 -o viper-mail -g viper-mail "$state"
cp -a "$src/." "$root/"
chmod -R a+rX "$root"
python3 -m venv "$root/.venv"
"$root/.venv/bin/python" -m pip install --disable-pip-version-check -r "$root/requirements.txt"
(cd "$root" && "$root/.venv/bin/python" -m unittest discover -s tests -v)
chmod -R a+rX "$root/.venv"
printf 'BOT_TOKEN=%s\nADMIN_ID=%s\nMAIL_DOMAINS=%s\nWEBAPP_URL=%s\nDB_PATH=%s/mail.sqlite3\nPRICE_STARS=0\n' "$token" "$admin" "$domains" "$web" "$state" > "$conf/bot.env"
chmod 600 "$conf/bot.env"
unset token
cat > "$unit" <<'UNIT'
[Unit]
Description=Viper Mail (staging)
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=viper-mail
Group=viper-mail
WorkingDirectory=/opt/viper-mail
EnvironmentFile=/etc/viper-mail/bot.env
ExecStart=/opt/viper-mail/.venv/bin/python /opt/viper-mail/run.py
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/viper-mail
[Install]
WantedBy=multi-user.target
UNIT
chmod 644 "$unit"
systemctl daemon-reload
systemctl enable --now viper-mail
echo 'Staging installed. SMTP 127.0.0.1:2525; Web 127.0.0.1:8785. Configure a reviewed gateway and HTTPS before public use.'
