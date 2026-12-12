#!/usr/bin/env bash
set +x
set -euo pipefail
umask 022
cd "$(dirname "$0")"
app=/opt/viper-ai
cfg=/etc/viper-ai
[[ $EUID == 0 && ! -e $app && ! -e $cfg && ! -e /var/lib/viper-ai ]] || exit 1
apt-get update
apt-get install -y python3 python3-venv ca-certificates tzdata
build=$(mktemp -d)
trap 'rm -rf -- "$build"' EXIT
python3 -m venv "$build/test"
"$build/test/bin/python" -m pip install -r requirements.txt
"$build/test/bin/python" -m unittest discover -s tests
rm -rf -- "$build"
trap - EXIT
if ! id viper-ai >/dev/null 2>&1; then
  useradd --system --user-group --home-dir /var/lib/viper-ai --shell /usr/sbin/nologin viper-ai
fi
[[ "$(id -gn viper-ai)" == viper-ai ]]
install -d -m 0750 -g viper-ai "$cfg"
trap 'rm -f "$cfg/bot.env" "$cfg/providers.json"; rmdir "$cfg" || true' EXIT
python3 configure.py --initial
install -d -m 0755 "$app"
trap - EXIT
install -m 0644 bot.py agent.py documents.py providers.py configure.py README.md requirements.txt "$app/"
cp -r tests suite "$app/"
chmod -R a+rX "$app/suite"
python3 -m venv "$app/.venv"
"$app/.venv/bin/python" -m pip install -r "$app/requirements.txt"
cat >/etc/systemd/system/viper-ai.service <<'UNIT'
[Unit]
Description=Viper AI Telegram assistant
After=network-online.target
Wants=network-online.target

[Service]
User=viper-ai
Group=viper-ai
WorkingDirectory=/opt/viper-ai
EnvironmentFile=/etc/viper-ai/bot.env
ExecStart=/opt/viper-ai/.venv/bin/python -Bu /opt/viper-ai/bot.py
StateDirectory=viper-ai
StateDirectoryMode=0700
UMask=0077
Restart=always
RestartSec=5
NoNewPrivileges=yes
PrivateTmp=yes
ProtectHome=yes
ProtectSystem=strict

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now viper-ai
sleep 3
systemctl is-active --quiet viper-ai
echo 'Viper AI started.'
