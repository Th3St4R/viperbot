#!/usr/bin/env bash
set +x
set -euo pipefail
umask 022
cd "$(dirname "$0")"
instance="${VIPER_INSTANCE:-}"
service=viper-ai
run_user=viper-ai
if [[ -n "$instance" ]]; then
  [[ "$instance" =~ ^[a-z][a-z0-9-]{0,15}$ && "$instance" != *- ]] || exit 1
  service+="--$instance"; run_user="vpai-$instance"
fi
app=/opt/$service
cfg=/etc/$service
state=/var/lib/$service
[[ $EUID == 0 && ! -e $app && ! -e $cfg && ! -e $state && ! -e /etc/systemd/system/$service.service ]] || exit 1
apt-get update
apt-get install -y python3 python3-venv ca-certificates tzdata
build=$(mktemp -d)
trap 'rm -rf -- "$build"' EXIT
python3 -m venv "$build/test"
"$build/test/bin/python" -m pip install -r requirements.txt
"$build/test/bin/python" -m unittest discover -s tests
rm -rf -- "$build"
trap - EXIT
if ! id "$run_user" >/dev/null 2>&1; then
  useradd --system --user-group --home-dir "$state" --shell /usr/sbin/nologin "$run_user"
fi
[[ "$(id -gn "$run_user")" == "$run_user" ]]
install -d -m 0750 -g "$run_user" "$cfg"
trap 'rm -f "$cfg/bot.env" "$cfg/providers.json"; rmdir "$cfg" || true' EXIT
VIPER_AI_CONFIG="$cfg/providers.json" VIPER_AI_GROUP="$run_user" python3 configure.py --initial
install -d -m 0755 "$app"
trap - EXIT
install -m 0644 bot.py agent.py documents.py providers.py configure.py README.md requirements.txt "$app/"
cp -r tests suite "$app/"
chmod -R a+rX "$app/suite"
python3 -m venv "$app/.venv"
"$app/.venv/bin/python" -m pip install -r "$app/requirements.txt"
cat >"/etc/systemd/system/$service.service" <<UNIT
[Unit]
Description=Viper AI Telegram assistant
After=network-online.target
Wants=network-online.target

[Service]
User=$run_user
Group=$run_user
WorkingDirectory=$app
EnvironmentFile=$cfg/bot.env
Environment=VIPER_AI_CONFIG=$cfg/providers.json VIPER_AI_STATE=$state VIPER_AI_GROUP=$run_user
ExecStart=$app/.venv/bin/python -Bu $app/bot.py
StateDirectory=$service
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
systemctl enable --now "$service"
sleep 3
systemctl is-active --quiet "$service"
echo 'Viper AI started.'
