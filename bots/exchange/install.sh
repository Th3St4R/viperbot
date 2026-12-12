#!/usr/bin/env bash
set -Eeuo pipefail
export DEBIAN_FRONTEND=noninteractive
[[ $EUID -eq 0 ]] || { echo "Run as root: sudo bash install.sh"; exit 1; }
instance="${VIPER_INSTANCE:-}"
SERVICE=viper-exchange
RUN_USER=viperexchange
if [[ -n "$instance" ]]; then
  [[ "$instance" =~ ^[a-z][a-z0-9-]{0,15}$ && "$instance" != *- ]] || exit 1
  SERVICE+="--$instance"; RUN_USER="vpex-$instance"
fi
ROOT=/opt/$SERVICE
CONF=/etc/$SERVICE
STATE=/var/lib/$SERVICE
PORT="${VIPER_MINIAPP_PORT:-8765}"
[[ "$PORT" =~ ^[0-9]{4,5}$ ]] && ((10#$PORT>=1024 && 10#$PORT<=65535)) || exit 1
[[ ! -e "$ROOT" && ! -e "$CONF" && ! -e "$STATE" && ! -e "/etc/systemd/system/$SERVICE.service" ]] || { echo 'Existing installation; refusing overwrite.'; exit 1; }
[[ -f /etc/debian_version ]] || { echo "Ubuntu/Debian required"; exit 1; }
command -v systemctl >/dev/null
apt-get update
apt-get install -y git python3 python3-venv python3-pip fonts-dejavu-core ca-certificates curl
id "$RUN_USER" >/dev/null 2>&1 || useradd --system --user-group --home-dir "$STATE" --shell /usr/sbin/nologin "$RUN_USER"
install -d -m 750 "$CONF" "$STATE"
chown "$RUN_USER:$RUN_USER" "$STATE"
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
  if declare -F check_bot_identity >/dev/null; then check_bot_identity "$TOKEN" "$CONF/bot.env" || exit 1; fi
  read -rp 'Telegram Admin numeric ID: ' ADMIN </dev/tty
  [[ "$ADMIN" =~ ^[0-9]+$ ]] || { echo 'Invalid admin ID'; exit 1; }
  read -rsp 'CoinGecko demo API key (optional): ' CG </dev/tty; echo
  read -rsp 'ExchangeRate-API key (optional): ' FX </dev/tty; echo
  [[ "$CG" =~ ^[A-Za-z0-9_-]*$ && "$FX" =~ ^[A-Za-z0-9_-]*$ ]] || { echo 'Invalid key format'; exit 1; }
  umask 077
  printf 'BOT_TOKEN=%s\nADMIN_ID=%s\nCOINGECKO_KEY=%s\nFX_KEY=%s\nDATA_DIR=%s\nMINIAPP_PORT=%s\n' "$TOKEN" "$ADMIN" "$CG" "$FX" "$STATE" "$PORT" > "$CONF/bot.env"
  unset TOKEN CG FX
fi
chmod 600 "$CONF/bot.env"
cat > "/etc/systemd/system/$SERVICE.service" <<UNIT
[Unit]
Description=Viper Exchange Telegram Bot
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=$RUN_USER
Group=$RUN_USER
WorkingDirectory=$ROOT
EnvironmentFile=$CONF/bot.env
Environment=PYTHONUNBUFFERED=1
ExecStart=$ROOT/.venv/bin/python $ROOT/bot.py
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$STATE
UMask=0077
[Install]
WantedBy=multi-user.target
UNIT
if [[ -z "$instance" ]]; then
  printf '#!/usr/bin/env bash\nexec /usr/local/bin/viperbot "$@"\n' > /usr/local/bin/viperexchange
  chmod 0755 /usr/local/bin/viperexchange
fi
systemctl daemon-reload
systemctl enable --now "$SERVICE"
systemctl restart "$SERVICE"
sleep 3
systemctl is-active --quiet "$SERVICE" || { journalctl -u "$SERVICE" -n 20 --no-pager; exit 1; }
echo "VIPER EXCHANGE installed: $SERVICE | Mini App local port: $PORT | Management: viperbot"
echo 'Check /health in Telegram; enable inline and disable group privacy via BotFather if needed.'
