#!/usr/bin/env bash
set +x
set -euo pipefail
umask 077
cd "$(dirname "$0")"
name=${VIPER_INSTANCE:-}
[[ -z $name || ( $name =~ ^[a-z][a-z0-9-]{0,15}$ && $name != *- ) ]] || exit 1
svc=viper-dl${name:+--$name}
app=/opt/$svc
cfg=/etc/$svc
unit=/etc/systemd/system/$svc.service
for path in "$app" "$cfg" "$unit" "/var/lib/$svc"; do
  [[ ! -e $path && ! -L $path ]] || { echo "Already exists: $path"; exit 1; }
done
read -r -p 'VIPERDL BotFather token: ' token
read -r -p 'Admin Telegram numeric ID: ' admin
[[ $token =~ ^[0-9]+:[a-zA-Z0-9_-]+$ && $admin =~ ^[1-9][0-9]*$ ]] || { echo 'Invalid credentials format'; exit 1; }
read -r -s -p 'AudD token for song recognition (optional, Enter skips): ' audd
echo
[[ $audd =~ ^[A-Za-z0-9._-]{0,256}$ ]] || { echo 'Invalid AudD token format'; exit 1; }
check_bot_identity "$token" "$cfg/bot.env"
apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y python3-venv ffmpeg ca-certificates
BOT_TOKEN="$token" python3 - <<'PY'
import os, json, urllib.request
try:
    for method in ('getMe','getWebhookInfo'):
        with urllib.request.urlopen('https://api.telegram.org/bot'+os.environ['BOT_TOKEN']+'/'+method, timeout=15) as response:
            result = json.load(response)
            if not result['ok'] or result['result'].get('url'):
                raise ValueError()
except Exception:
    raise SystemExit('Check Telegram connectivity, bot token and existing webhook.')
PY
mkdir -m 755 "$app"
cleanup(){
  systemctl disable --now "$svc" >/dev/null 2>&1 || true
  rm -f "$unit"
  rm -rf -- "$app" "$cfg"
  systemctl daemon-reload || true
}
trap cleanup ERR
cp -r bot.py tests requirements.txt README.md "$app/"
(
  umask 022
  cd "$app"
  python3 -m venv .venv
  .venv/bin/python -m pip install -r requirements.txt
  PATH="$app/.venv/bin:$PATH" .venv/bin/python -m unittest discover -s tests
  .venv/bin/yt-dlp --version
  .venv/bin/yt-dlp --ignore-config --js-runtimes node --list-extractors >/dev/null
  .venv/bin/node --version
)
chmod -R a+rX "$app"
mkdir -m 700 "$cfg"
printf 'BOT_TOKEN=%s\nADMIN_ID=%s\n' "$token" "$admin" > "$cfg/bot.env"
printf 'AUDD_TOKEN=%s\n' "$audd" >> "$cfg/bot.env"
cat > "$unit" <<UNIT
[Unit]
Description=VIPERDL Telegram downloader
After=network-online.target
Wants=network-online.target

[Service]
DynamicUser=yes
WorkingDirectory=$app
EnvironmentFile=$cfg/bot.env
Environment=PATH=$app/.venv/bin:/usr/bin:/bin
ExecStart=$app/.venv/bin/python -B bot.py
Restart=on-failure
RestartSec=10
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=yes
NoNewPrivileges=yes
UMask=0077
MemoryMax=1G
TasksMax=128
LimitFSIZE=128M
IPAddressDeny=localhost link-local 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 fc00::/7
IPAddressAllow=127.0.0.53/32 127.0.0.54/32

[Install]
WantedBy=multi-user.target
UNIT
chmod 644 "$unit"
systemctl daemon-reload
systemctl enable --now "$svc"
sleep 4
systemctl is-active --quiet "$svc"
trap - ERR
echo "VIPERDL active: $svc"
