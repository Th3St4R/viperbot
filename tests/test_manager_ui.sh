#!/usr/bin/env bash
# Exercise the read-only UI without needing root, systemd or a real TTY.
set -Eeuo pipefail
cd "$(dirname "$0")/.."
source <(sed -n '/^# BEGIN MANAGER UI$/,/^# END MANAGER UI$/p' install.sh)
choose(){
  case "$1" in
    1) svc=viper-cloud-manager;folder=cloud-manager;;
    2) svc=viper-exchange;folder=exchange;;
    10) svc=viper-dl;folder=viperdl;;
    4) svc=viper-store;folder=viperai;;
    3) svc=viper-ai;folder=ai;;
  esac
}
instance_names(){ :; }
installed(){ [[ "$folder" != ai ]]; }
status_line(){
  case "$folder" in cloud-manager) echo active;; exchange) echo failed;; ai|viperai|viperdl) echo 'not installed';; esac
}
monitor_status(){ echo "${monitor_mock:-not installed}"; }
NO_COLOR=1 ui_init
output=$(render_main_menu)
for expected in '10  VIPERDL' '4  Viper AI Store' 'CONTROL CENTER' 'Running 1/2' 'Cloud Manager' '[RUNNING]' 'Viper Exchange' '[FAILED]' 'Viper AI' '[NOT INSTALLED]' 'Update all bots' ' 3  Viper AI' ' 9  Update manager' ' 6  Manage bot instances' ' 7  Service overview' ' 8  Update all bots' ' 5  Viper Monitor'; do
  [[ "$output" == *"$expected"* ]] || { printf 'Missing %s\n' "$expected"; exit 1; }
done
[[ "$output" != *$'\033'* ]]
for removed in 'YOUR BOTS' 'QUICK ACTIONS' '03 - MANAGER' 'Install Cloud Manager + Exchange'; do
  [[ "$output" != *"$removed"* ]] || { printf 'Obsolete menu entry: %s\n' "$removed"; exit 1; }
done
# Verify all six service rows align, including on narrow terminals.
for cols in 40 80; do
  sample=$(COLUMNS=$cols monitor_mock=active render_main_menu)
  [[ "$sample" == *'Running 2/3'* ]]
  awk -v cols="$cols" '
    length > cols {exit 1}
    /SERVICE +STATUS/ {col=index($0,"STATUS"); start=NR}
    /^ +([1-5]|10)  / {if (index($0,"[")!=col || NR!=start+($1==10?6:$1)) exit 1; count++}
    END {if (count!=6) exit 1}
  ' <<<"$sample"
  [[ $(awk '/^ +[0-9]+  /{print $1}' <<<"$sample" | paste -sd, -) == 1,2,3,4,5,10,6,7,8,9,0 ]]
done
# Ensure the visible menu maps to the real dispatcher, without running systemd.
grep -Fq '3) choose 3; bot_menu;;' install.sh
grep -Fq '4) choose 4; bot_menu;;' install.sh
grep -Fq '6) instances_menu;;' install.sh
grep -Fq '5) monitor_menu;;' install.sh
grep -Fq '9) if source_tree' install.sh
[[ "$output" == *'Cloud Manager'*'Viper Exchange'*'Viper AI'*'Viper AI Store'*'Viper Monitor'*'Manage bot instances'*'Service overview'*'Update all bots'*'Update manager'* ]]
grep -Fq 'bash "$TMP/repo/viper-monitor/install.sh"' install.sh
source <(sed -n '/^# BEGIN INSTANCE HELPERS$/,/^# END INSTANCE HELPERS$/p' install.sh)
installed(){ [[ "$folder" != ai ]]; }
choose 3
output=$(render_bot_menu)
[[ "$output" == *'12  AI providers - API keys'* ]]
choose 2
output=$(render_bot_menu)
[[ "$output" == *' 2  Update bot'* && "$output" != *'AI providers - API keys'* ]]
[[ "$output" != *" / "* ]]
[[ "$output" == *"1  Install another bot"*'11  Repair - recover service'* ]]
# Verify visible numbers are sequential without changing action IDs.
[[ $(printf '%s\n' "$output" | awk '/^ +[0-9]+ +[A-Za-z]/{print $1}' | paste -sd, -) == '1,2,3,4,5,6,7,8,9,10,11,0' ]]
[[ "$output" == *'01 - INSTALL & UPDATE'*'02 - SERVICE'*'03 - SETTINGS & MAINTENANCE'* ]]
[[ "$output" != *$'\033'* ]]
grep -Fq '10) uninstall_bot' install.sh
grep -Fq '11) repair_bot' install.sh
source <(sed -n '/^# BEGIN INSTANCE HELPERS$/,/^# END INSTANCE HELPERS$/p' install.sh)
choose 2 shop
[[ "$svc" == viper-exchange--shop && "$state" == /var/lib/viper-exchange--shop && "$conf" == /etc/viper-exchange--shop/bot.env ]]
choose 1 test
[[ "$svc" == viper-cloud-manager--test && "$unit" == /etc/systemd/system/viper-cloud-manager--test.service ]]
choose 4 shop
[[ "$folder" == viperai && "$svc" == viper-store--shop ]]
choose 3 work
[[ "$folder" == ai && "$svc" == viper-ai--work ]]
choose 2
[[ "$svc" == viper-exchange && -z "$instance_name" ]]
for invalid in '../bad' 'UPPER' 'a-' 'a/b' '123' 'abcdefghijklmnopq'; do
  if choose 2 "$invalid"; then echo 'Invalid name accepted'; exit 1; fi
done
printf 'Manager UI and instance smoke tests passed.\n'

# Test self-update and restart with a fake manager; never touch real services.
(
  sandbox=$(mktemp -d)
  trap 'rm -rf -- "$sandbox"' EXIT
  source <(sed -n '/^# BEGIN MANAGER RESTART$/,/^# END MANAGER RESTART$/p' install.sh)
  SELF="$sandbox/viperbot"
  TMP="$sandbox/checkout"
  mkdir -p "$TMP/repo"
  printf '%s\n' 'old manager' > "$SELF"
  cat > "$TMP/repo/install.sh" <<'SCRIPT'
#!/usr/bin/env bash
set -eu
[[ ! -e "$TEST_CHECKOUT" ]]
flock -n "$TEST_LOCK" -c true
printf 'manager restarted\n'
SCRIPT
  bash -n "$TMP/repo/install.sh"
  replace_manager
  [[ -x "$SELF" ]]
  export TEST_CHECKOUT="$TMP" TEST_LOCK="$sandbox/lock"
  result=$(
    exec 3</dev/null
    exec 8>"$TEST_LOCK"
    flock -n 8
    restart_manager
  )
  [[ "$result" == 'manager restarted' ]]
  [[ ! -e "$TMP" ]]
)
printf 'Manager self-update restart smoke test passed.\n'

# Check the same isolated file set copied by the store updater.
(
  stage=$(mktemp -d)
  trap 'rm -rf -- "$stage"' EXIT
  grep -Fq 'VIPER_INSTANCE="$instance_name" VIPER_MINIAPP_PORT=' install.sh
  grep -Fq 'items=(bot.py store.py bsc.py requirements.txt README.md tests)' install.sh
  cp -R bots/viperai/{bot.py,store.py,bsc.py,requirements.txt,README.md,tests} "$stage/"
  python3 -m compileall -q "$stage"
  grep -Fq "if [[ ! -v VIPER_INSTANCE ]]; then" bots/viperai/install.sh
)
echo 'Store manager entry and update layout passed.'

# Run the real menu loop in a pseudo-terminal, without any service actions.
(
  fixture=$(mktemp)
  trap 'rm -f -- "$fixture"' EXIT
  {
    echo 'set -Eeuo pipefail'
    sed -n '/^# BEGIN MANAGER UI$/,/^# END MANAGER UI$/p' install.sh
    sed -n '/^pause_menu(){/,/^}/p; /^bot_menu(){/,/^}/p' install.sh
    # Load the dispatcher after the test doubles and simulated input.
    declare -f choose display_name status_line instance_names installed monitor_status
    cat <<'STUB'
clear(){ printf '<clear>'; }
exec 3<&0
STUB
    sed -n '/^ui_init$/,$p' install.sh
  } > "$fixture"
  keys=$'1\ninvalid\n\n0\n0'
  output=$(TERM=xterm NO_COLOR=1 script -qec "bash '$fixture'" /dev/null <<<"$keys")
  [[ "$output" == *'<clear>'*'CONTROL CENTER'*'<clear>'*'Service management'*'Invalid option'*'Press Enter'*'<clear>'*'Service management'*'<clear>'*'CONTROL CENTER'* ]]
  [[ $(grep -o '<clear>' <<<"$output" | wc -l) == 4 ]]
  output=$(TERM=dumb script -qec "bash '$fixture'" /dev/null <<<"$keys")
  [[ "$output" != *'<clear>'* ]]
  output=$(TERM=xterm bash "$fixture" <<<"$keys")
  [[ "$output" != *'<clear>'* ]]
)
echo 'Menu redraw and terminal checks passed.'

# Execute the actual naming, discovery, hub and archive code against a temporary
# filesystem. No root access, network calls or live service changes.
(
  sandbox=$(mktemp -d)
  trap 'rm -rf -- "$sandbox"' EXIT
  mkdir -p "$sandbox"/{srv,etc/systemd/system}
  source <(sed -n '/^# BEGIN INSTANCE HELPERS$/,/^# END INSTANCE HELPERS$/p; /^backup_bot(){/,/^}/p; /^instances_menu(){/,/^}/p; /^bot_menu(){/,/^}/p; /^pause_menu(){/,/^}/p' install.sh |
    sed -E "s@/(etc|opt|srv|var)/@$sandbox/\\1/@g; s@-C / @-C $sandbox @")
  status_line(){ if installed; then echo active; else echo 'not installed'; fi; }
  install_bot(){
    ! bot_present || return 1
    mkdir -p "$root" "${conf%/*}" "$state"
    echo "$svc" > "$conf"
    echo "$svc" > "$state/db"
    touch "$unit"
  }
  choose 4
  output=$(bot_menu 3<<<$'1\n\n1\nShop2\n\n0')
  [[ "$output" == *'Installing Viper AI Store'*'1 running, 1 existing'*'Installing Shop2'* ]]
  [[ $(display_name) == 'Viper AI Store' && "$svc" == viper-store ]]
  [[ $(cat "$hub/data/db") == viper-store ]]
  choose 4 shop2
  [[ $(display_name) == Shop2 && $(cat "$hub/config/bot.env") == viper-store--shop2 ]]
  [[ $(cat "$hub/data/db") == viper-store--shop2 && -f "$hub/service" ]]
  if create_bot 4 3<<<shop2; then exit 1; fi
  if create_bot 4 3<<<../bad; then exit 1; fi
  if rename_bot 3<<<'Viper AI Store'; then exit 1; fi
  rename_bot 3<<<'فروشگاه دوم'
  [[ $(display_name) == 'فروشگاه دوم' ]]
  output=$(instances_menu 3<<<$'N\n4\nفروشگاه سوم\n\n0')
  [[ "$output" == *'فروشگاه دوم'*'2 running, 2 existing'*'فروشگاه سوم'* ]]
  [[ $(instance_names 4 | wc -l) == 2 ]]
  index_bots
  backup_bot export
  file=$(find "$hub/exports" -name '*.tar.gz')
  [[ $(stat -c %a "$file") == 600 ]]
  [[ $(tar -xOf "$file" "var/lib/$svc/db") == "$svc" ]]
  [[ $(tar -xOf "$file" "etc/$svc/display-name") == 'فروشگاه دوم' ]]
  tar -tzf "$file" "etc/systemd/system/$svc.service"
  if tar -tzf "$file" | grep -q 'viper-store/'; then exit 1; fi
  for type in 1 2 3 10; do
    create_bot "$type" 3</dev/null
    choose "$type"
    [[ -d "$hub/app" && -d "$hub/config" && -d "$hub/data" ]]
  done
  rm "$hub/app"
  ln -s /dev/null "$hub/app"
  if link_hub; then exit 1; fi
  [[ $(readlink "$hub/app") == /dev/null ]]
)
echo 'Bot naming, file isolation and private export checks passed.'

grep -Fq '10) choose 10; bot_menu;;' install.sh
choose 10 video
[[ "$svc" == viper-dl--video && "$folder" == viperdl && "$bot_title" == VIPERDL ]]
