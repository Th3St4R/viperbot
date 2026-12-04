#!/usr/bin/env bash
set -Eeuo pipefail
export DEBIAN_FRONTEND=noninteractive
[[ $EUID -eq 0 ]] || { echo "Run as root: sudo bash install.sh"; exit 1; }
ROOT=/opt/viper-exchange
CONF=/etc/viper-exchange
STATE=/var/lib/viper-exchange
REPO=https://github.com/Th3St4R/viper-exchange.git
SERVICE=viper-exchange
[[ -f /etc/debian_version ]] || { echo "Ubuntu/Debian required"; exit 1; }
command -v systemctl >/dev/null
apt-get update
apt-get install -y git python3 python3-venv python3-pip fonts-dejavu-core ca-certificates curl
id viperexchange >/dev/null 2>&1 || useradd --system --user-group --home-dir "$STATE" --shell /usr/sbin/nologin viperexchange
install -d -m 750 "$CONF" "$STATE"
chown viperexchange:viperexchange "$STATE"
[[ ! -e "$ROOT" ]] || { echo "Existing source directory; refusing overwrite."; exit 1; }
SOURCE=$(cd -- "$(dirname -- "$0")" && pwd)
install -d -m 0755 "$ROOT"
cp -a "$SOURCE/." "$ROOT/"
chmod -R a+rX "$ROOT"
cd "$ROOT"
(umask 022; python3 -m venv .venv
.venv/bin/pip install --disable-pip-version-check -r requirements.txt)
chmod -R a+rX .venv
.venv/bin/python -m unittest discover -s tests
if [[ ! -f "$CONF/bot.env" ]]; then
  read -rsp 'Telegram Bot Token: ' TOKEN </dev/tty; echo
  [[ "$TOKEN" =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] || { echo 'Invalid token format'; exit 1; }
  read -rp 'Telegram Admin numeric ID: ' ADMIN </dev/tty
  [[ "$ADMIN" =~ ^[0-9]+$ ]] || { echo 'Invalid admin ID'; exit 1; }
  read -rsp 'CoinGecko demo API key (optional): ' CG </dev/tty; echo
  read -rsp 'ExchangeRate-API key (optional): ' FX </dev/tty; echo
  [[ "$CG" =~ ^[A-Za-z0-9_-]*$ && "$FX" =~ ^[A-Za-z0-9_-]*$ ]] || { echo 'Invalid key format'; exit 1; }
  umask 077
  printf 'BOT_TOKEN=%s\nADMIN_ID=%s\nCOINGECKO_KEY=%s\nFX_KEY=%s\nDATA_DIR=%s\n' "$TOKEN" "$ADMIN" "$CG" "$FX" "$STATE" > "$CONF/bot.env"
  unset TOKEN CG FX
fi
chmod 600 "$CONF/bot.env"
cat > /etc/systemd/system/viper-exchange.service <<'UNIT'
[Unit]
Description=Viper Exchange Telegram Bot
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=viperexchange
Group=viperexchange
WorkingDirectory=/opt/viper-exchange
EnvironmentFile=/etc/viper-exchange/bot.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/viper-exchange/.venv/bin/python /opt/viper-exchange/bot.py
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=/var/lib/viper-exchange
UMask=0077
[Install]
WantedBy=multi-user.target
UNIT
printf '#!/usr/bin/env bash\nexec /usr/local/bin/viperbot "$@"\n' > /usr/local/bin/viperexchange
chmod 0755 /usr/local/bin/viperexchange
systemctl daemon-reload
systemctl enable --now "$SERVICE"
systemctl restart "$SERVICE"
sleep 3
systemctl is-active --quiet "$SERVICE" || { journalctl -u "$SERVICE" -n 20 --no-pager; exit 1; }
echo 'VIPER EXCHANGE installed. Management: viperexchange'
echo 'Check /health in Telegram; enable inline and disable group privacy via BotFather if needed.'
