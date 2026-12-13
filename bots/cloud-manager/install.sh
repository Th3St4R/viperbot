#!/usr/bin/env bash
# Viper Cloud Manager — interactive installer for fresh Debian/Ubuntu systemd hosts.
set +x
set -Eeuo pipefail
umask 077
instance="${VIPER_INSTANCE:-}"
SERVICE=viper-cloud-manager
USER_NAME=viper-cloud
if [[ -n "$instance" ]]; then
  [[ "$instance" =~ ^[a-z][a-z0-9-]{0,15}$ && "$instance" != *- ]] || exit 1
  SERVICE+="--$instance"; USER_NAME="vpcl-$instance"
fi
APP=/opt/$SERVICE
CONF=/etc/$SERVICE
DATA=/var/lib/$SERVICE
UNIT=/etc/systemd/system/$SERVICE.service
CTL=/usr/local/bin/$SERVICE
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }
[[ $EUID -eq 0 ]] || fail 'Run as root or use sudo bash install.sh.'
[[ -r /etc/os-release ]] || fail 'Unsupported OS.'
. /etc/os-release
[[ ${ID:-} == debian || ${ID:-} == ubuntu ]] || fail 'Supported OS: Debian or Ubuntu.'
[[ -d /run/systemd/system ]] && command -v systemctl >/dev/null || fail 'A running systemd is required.'
for p in "$APP" "$CONF" "$DATA" "$UNIT" "$CTL"; do
  [[ ! -e $p && ! -L $p ]] || fail "Already exists: $p. Existing installation/data will not be overwritten."
done
[[ -r /dev/tty ]] || fail 'An interactive terminal is required.'
exec 3</dev/tty
printf '\n=========================================\n  VIPER CLOUD MANAGER | Automatic setup\n=========================================\n'
printf '%s\n' 'Tokens are visible while typing. Use a private terminal.'
while :; do
  read -r -p 'Telegram bot token (BotFather): ' TG <&3
  [[ $TG =~ ^[0-9]+:[A-Za-z0-9_-]+$ ]] && break
  printf 'Invalid token format. Try again.\n'
done
if declare -F check_bot_identity >/dev/null; then check_bot_identity "$TG" "$CONF/bot.env" || exit 1; fi
while :; do
  read -r -p 'Cloudflare API token (Zone Read + DNS Edit): ' CF <&3
  [[ $CF =~ ^[A-Za-z0-9_-]+$ ]] && break
  printf 'Invalid token format. Try again.\n'
done
while :; do
  read -r -p 'Numeric Telegram admin ID(s), comma separated: ' ADM <&3
  ADM=${ADM// /}
  [[ $ADM =~ ^[1-9][0-9]*(,[1-9][0-9]*)*$ ]] && break
  printf 'Enter positive numeric IDs, not usernames.\n'
done
read -r -p 'Enable DNS change monitoring every 5 minutes? [y/N]: ' MON <&3
read -r -p 'Enable daily DNS backups? [Y/n]: ' BAK <&3
MON_SEC=0; [[ $MON =~ ^[Yy]$ ]] && MON_SEC=300 || true
BAK_SEC=86400; [[ $BAK =~ ^[Nn]$ ]] && BAK_SEC=0 || true
printf '\n[1/5] Installing required packages...\n'
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y --no-install-recommends git ca-certificates python3 python3-venv
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' || fail 'Python 3.11+ is required (Debian 12+ / Ubuntu 24.04+ recommended).'
TMP=$(mktemp -d)
cleanup() {
  code=$?
  rm -rf -- "$TMP"
  if [[ $code -ne 0 && ! -e $CONF && ! -e $UNIT && -d $APP ]]; then rm -rf -- "$APP"; fi
  unset TG CF
}
trap cleanup EXIT
printf '\n[2/5] Downloading project and preparing Python...\n'
mkdir -p "$TMP/source"
cp -a "$(cd -- "$(dirname -- "$0")" && pwd)/." "$TMP/source/"
[[ -f $TMP/source/app/main.py && -f $TMP/source/requirements.txt ]] || fail 'Project files not found.'
# Install into final path: virtual environments are not relocatable.
install -d -m 0755 "$APP"
cp -a "$TMP/source/app" "$TMP/source/requirements.txt" "$APP/"
[[ ! -f $TMP/source/README.md ]] || cp "$TMP/source/README.md" "$APP/"
chmod -R a+rX "$APP"
python3 -m venv "$APP/.venv"
"$APP/.venv/bin/python" -m pip install --disable-pip-version-check -r "$APP/requirements.txt"
chmod -R a+rX "$APP/.venv"
printf '\n[3/5] Checking Telegram and Cloudflare access (read-only)...\n'
TELEGRAM_BOT_TOKEN="$TG" CLOUDFLARE_API_TOKEN="$CF" "$APP/.venv/bin/python" - <<'PY'
import os, sys, httpx
try:
    with httpx.Client(timeout=25, trust_env=False) as c:
        token = os.environ['TELEGRAM_BOT_TOKEN']
        base = 'https://api.telegram.org/bot' + token + '/'
        me = c.post(base+'getMe').json()
        if not me.get('ok'): raise RuntimeError('Telegram token is invalid.')
        hook = c.post(base+'getWebhookInfo').json()
        if not hook.get('ok'): raise RuntimeError('Could not check Telegram webhook.')
        if hook['result'].get('url'): raise RuntimeError('Bot already has a webhook. Remove it first; no webhook was changed.')
        print('Telegram OK: @'+me['result']['username'])
        h = {'Authorization': 'Bearer '+os.environ['CLOUDFLARE_API_TOKEN']}
        cf = 'https://api.cloudflare.com/client/v4/'
        verified = c.get(cf+'user/tokens/verify',headers=h).json()
        if not verified.get('success') or verified.get('result',{}).get('status')!='active': raise RuntimeError('Cloudflare token is not active or is invalid.')
        zones = c.get(cf+'zones',headers=h,params={'per_page':1}).json()
        if not zones.get('success') or not zones.get('result'): raise RuntimeError('No accessible zones. Check Zone Read permission and resource scope.')
        z=zones['result'][0]['id']
        records = c.get(cf+f'zones/{z}/dns_records',headers=h,params={'per_page':1}).json()
        if not records.get('success'): raise RuntimeError('DNS read access failed. Check token permissions.')
        print('Cloudflare token and DNS read access OK. DNS write access was not tested.')
except RuntimeError as e:
    print(str(e),file=sys.stderr); sys.exit(1)
except Exception:
    print('Connection check failed. Verify outbound HTTPS and credentials.',file=sys.stderr); sys.exit(1)
PY
printf '\n[4/5] Configuring restricted service and persistent database...\n'
if ! id "$USER_NAME" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$DATA" --no-create-home --shell /usr/sbin/nologin "$USER_NAME"
fi
install -d -o "$USER_NAME" -g "$USER_NAME" -m 0700 "$DATA"
install -d -o root -g root -m 0700 "$CONF"
{
  printf 'TELEGRAM_BOT_TOKEN=%s\n' "$TG"
  printf 'CLOUDFLARE_API_TOKEN=%s\n' "$CF"
  printf 'ADMIN_IDS=%s\n' "$ADM"
  printf 'READ_ONLY_IDS=\nMONITOR_SECONDS=%s\nBACKUP_SECONDS=%s\n' "$MON_SEC" "$BAK_SEC"
  printf 'DB_PATH=%s/viper.sqlite3\n' "$DATA"
} > "$CONF/bot.env"
chmod 0600 "$CONF/bot.env"
unset TG CF
cat > "$UNIT" <<UNITEOF
[Unit]
Description=Viper Cloud Manager Telegram Bot
After=network-online.target
Wants=network-online.target
[Service]
Type=simple
User=$USER_NAME
Group=$USER_NAME
WorkingDirectory=$APP
EnvironmentFile=$CONF/bot.env
Environment=PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
ExecStart=$APP/.venv/bin/python -m app.main
Restart=on-failure
RestartSec=10
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DATA
[Install]
WantedBy=multi-user.target
UNITEOF
chmod 0644 "$UNIT"
if [[ -z "$instance" ]]; then
cat > "$CTL" <<'CTLEOF'
#!/usr/bin/env bash
set -euo pipefail
case ${1:-status} in
  start|stop|restart|status) exec systemctl "${1:-status}" viper-cloud-manager.service ;;
  logs) exec journalctl -u viper-cloud-manager.service -n 60 -f --no-pager ;;
  config) echo 'Edit /etc/viper-cloud-manager/bot.env as root, then restart the service.' ;;
  *) echo 'Usage: viper-cloud-manager {start|stop|restart|status|logs|config}'; exit 2 ;;
esac
CTLEOF
chmod 0755 "$CTL"
fi
printf '\n[5/5] Starting service...\n'
systemctl daemon-reload
systemctl enable --now "$SERVICE.service"
sleep 3
systemctl is-active --quiet "$SERVICE.service" || fail 'Service did not stay active. Run: viper-cloud-manager logs'
printf '\nInstallation finished. Open your Telegram bot and send /start.\n'
printf 'Service: %s | Management: viperbot\nConfiguration: %s/bot.env\n' "$SERVICE" "$CONF"
