#!/usr/bin/env bash
# Exercise the read-only UI without needing root, systemd or a real TTY.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
source <(sed -n '/^# BEGIN MANAGER UI$/,/^# END MANAGER UI$/p' install.sh)
choose(){
  case "$1" in
    1) svc=viper-cloud-manager;folder=cloud-manager;;
    2) svc=viper-exchange;folder=exchange;;
    5) svc=viper-ai;folder=ai;;
  esac
}
instance_names(){ :; }
installed(){ [[ "$folder" != ai ]]; }
status_line(){
  case "$folder" in cloud-manager) echo active;; exchange) echo failed;; ai) echo 'not installed';; esac
}
NO_COLOR=1 ui_init
output=$(render_main_menu)
for expected in 'CONTROL CENTER' '1 / 2 installed' 'Cloud Manager' '[RUNNING]' 'Viper Exchange' '[FAILED]' 'Viper AI' '[NOT INSTALLED]' 'Update all installed bots'; do
  [[ "$output" == *"$expected"* ]] || { printf 'Missing %s\n' "$expected"; exit 1; }
done
[[ "$output" != *$'\033'* ]]
choose 5
output=$(render_bot_menu)
[[ "$output" == *'12  AI providers / API keys'* ]]
choose 2
output=$(render_bot_menu)
[[ "$output" == *' 2  Update bot'* && "$output" != *'AI providers / API keys'* ]]
source <(sed -n '/^# BEGIN INSTANCE HELPERS$/,/^# END INSTANCE HELPERS$/p' install.sh)
choose 2 shop
[[ "$svc" == viper-exchange--shop && "$state" == /var/lib/viper-exchange--shop && "$conf" == /etc/viper-exchange--shop/bot.env ]]
choose 1 test
[[ "$svc" == viper-cloud-manager--test && "$unit" == /etc/systemd/system/viper-cloud-manager--test.service ]]
choose 5 work
[[ "$folder" == ai && "$svc" == viper-ai--work ]]
choose 2
[[ "$svc" == viper-exchange && -z "$instance_name" ]]
for invalid in '../bad' 'UPPER' 'a-' 'a/b' '123' 'abcdefghijklmnopq'; do
  if choose 2 "$invalid"; then echo 'Invalid name accepted'; exit 1; fi
done
printf 'Manager UI and instance smoke tests passed.\n'

(
  cd viper-monitor
  bash -n install.sh
  bash -n scripts/viper-monitor-ops
  python3 -m compileall -q app scripts tests
  for f in static/*.js; do node --check "$f"; done
  grep -q 'NoNewPrivileges=true' systemd/viper-monitor.service
  grep -q 'Viper Ping' static/login.html
  grep -q 'chat != uid' scripts/viper-monitor-telegram-bot.py
  if grep -Eq 'NOPASSWD|enable --now viper-monitor-auto-reboot' install.sh; then exit 1; fi
)

if [[ "${GITHUB_ACTIONS:-}" == true ]]; then
  (
    cd viper-monitor
    python3 -m venv "$RUNNER_TEMP/monitor-tests"
    py="$RUNNER_TEMP/monitor-tests/bin/python"
    "$py" -m pip install -q -r requirements.txt pytest
    "$py" -m pytest -q tests/test_ctunnel_compat.py tests/test_telegram_bot.py tests/test_owner_control.py
  )
fi
