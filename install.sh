#!/usr/bin/env bash
# ViperBot: central systemd manager (Debian 12+ / Ubuntu 24.04+).
set +x
set -Eeuo pipefail
umask 077
REPO=https://github.com/Th3St4R/viperbot.git
SELF=/usr/local/bin/viperbot
[[ $EUID -eq 0 ]] || { echo 'Run as root or with sudo.'; exit 1; }
[[ -f /etc/debian_version && -d /run/systemd/system ]] || { echo 'Debian/Ubuntu with systemd required.'; exit 1; }
exec 3</dev/tty
exec 8>/run/lock/viperbot.lock
flock -n 8 || { echo 'Another ViperBot manager is running.'; exit 1; }
TMP=$(mktemp -d)
trap 'rm -rf -- "$TMP"' EXIT
source_tree(){
  # Every management action must use a fresh checkout, including retries.
  # TMP is a private directory created by mktemp for this manager session.
  rm -rf -- "$TMP/repo" || return 1
  if ! command -v git >/dev/null; then
    apt-get update && apt-get install -y git ca-certificates || return 1
  fi
  git clone --quiet --depth 1 --branch main "$REPO" "$TMP/repo"
}
# BEGIN INSTANCE HELPERS
valid_instance(){ [[ "$1" =~ ^[a-z][a-z0-9-]{0,15}$ && "$1" != *- ]]; }
choose(){
  local instance="${2:-}"
  if [[ -n "$instance" ]] && ! valid_instance "$instance"; then return 1; fi
  case "$1" in
    1) svc=viper-cloud-manager; folder=cloud-manager; admin=ADMIN_IDS; token=TELEGRAM_BOT_TOKEN;;
    2) svc=viper-exchange; folder=exchange; admin=ADMIN_ID; token=BOT_TOKEN;;
    5) svc=viper-ai; folder=ai; admin=ADMIN_ID; token=BOT_TOKEN;;
    *) return 1;;
  esac
  base_id="$1"; instance_name="$instance"
  if [[ -n "$instance" ]]; then svc+="--$instance"; fi
  root=/opt/$svc; conf=/etc/$svc/bot.env; state=/var/lib/$svc
  unit=/etc/systemd/system/$svc.service
  disabled=/etc/$svc/disabled.service
}
installed(){ [[ -f "$unit" ]]; }
# Enumerate only safe managed names, including retained/partial installations.
instance_names(){
  local id="$1" prefix p name
  case "$id" in 1) prefix=viper-cloud-manager;; 2) prefix=viper-exchange;; 5) prefix=viper-ai;; *) return 1;; esac
  for p in /etc/"$prefix"--* /opt/"$prefix"--* /var/lib/"$prefix"--* /etc/systemd/system/"$prefix"--*.service; do
    [[ -e "$p" ]] || continue
    name="${p##*/}"; name="${name#"$prefix"--}"; name="${name%.service}"
    if valid_instance "$name"; then printf '%s\n' "$name"; fi
  done | sort -u
}
# Prevent duplicate Telegram bot IDs, even if a token has been regenerated.
# Token passed privately through the environment, never printed.
check_bot_identity(){
  VIPER_CHECK_TOKEN="$1" VIPER_CHECK_CONF="$2" python3 - <<'PY'
import os,pathlib,re,sys
bot_id=os.environ['VIPER_CHECK_TOKEN'].split(':',1)[0]
own=pathlib.Path(os.environ['VIPER_CHECK_CONF']).resolve()
for p in pathlib.Path('/etc').glob('viper-*/bot.env'):
    if p.resolve()==own:continue
    try:
        for line in p.read_text().splitlines():
            if re.match(r'^(BOT_TOKEN|TELEGRAM_BOT_TOKEN)=',line):
                if line.split('=',1)[1].strip().strip('"\'').split(':',1)[0]==bot_id:
                    print('Telegram bot ID already configured in '+p.parent.name+'. Use a different BotFather bot.',file=sys.stderr)
                    sys.exit(1)
    except OSError:
        print('Cannot check existing bot configuration.',file=sys.stderr);sys.exit(1)
PY
}
export -f check_bot_identity
allocate_exchange_port(){
  python3 - <<'PY'
import pathlib,socket,sys
used={8765}
for p in pathlib.Path('/etc').glob('viper-exchange*/bot.env'):
    for line in p.read_text().splitlines():
        if line.startswith('MINIAPP_PORT='):
            try:used.add(int(line.split('=',1)[1]))
            except ValueError:pass
for port in range(8766,9766):
    if port in used:continue
    with socket.socket() as sock:
        try:sock.bind(('127.0.0.1',port))
        except OSError:continue
        print(port);sys.exit(0)
sys.exit('No available Mini App port')
PY
}
# END INSTANCE HELPERS
cloud_idle(){
  [[ "$folder" == cloud-manager ]] || return 0
  python3 - "$conf" <<'PY'
import pathlib, sqlite3, sys
try:
    cfg = dict(line.split('=', 1) for line in pathlib.Path(sys.argv[1]).read_text().splitlines() if '=' in line and not line.startswith('#'))
    db = pathlib.Path(cfg.get('DB_PATH', '/var/lib/viper-cloud-manager/viper.sqlite3'))
    if db.exists():
        with sqlite3.connect(db.resolve().as_uri()+'?mode=ro', uri=True, timeout=5) as conn:
            table = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone()
            if table and conn.execute("SELECT 1 FROM jobs WHERE state='running' LIMIT 1").fetchone():
                print('A DNS operation is running or interrupted. Inspect its status before maintenance.')
                sys.exit(1)
except (OSError, sqlite3.Error):
    print('Could not inspect the database; maintenance aborted.')
    sys.exit(1)
PY
}
status_line(){
  if installed; then systemctl is-active "$svc" 2>/dev/null || true
  elif [[ -f "$disabled" ]]; then echo 'uninstalled / data preserved'
  elif [[ -e "$root" || -e "$conf" || -e "$state" ]]; then echo 'partial / existing files'
  else echo 'not installed'; fi
}
install_bot(){
  if installed; then echo 'Already installed; select Update.'; return 0; fi
  if [[ -f "$disabled" && -f "$conf" && -x "$root/.venv/bin/python" ]]; then
    read -r -p 'Restore previous service and settings? [y/N]: ' yes <&3
    [[ "$yes" =~ ^[Yy]$ ]] || return 0
    install -m 644 "$disabled" "$unit" && systemctl daemon-reload && systemctl enable --now "$svc" || return 1
    rm -f "$disabled"; return 0
  fi
  if [[ -e "$root" || -e "$conf" || -e "$state" ]]; then
    echo 'Existing source/config/data detected; refusing to overwrite. Inspect manually.'
    return 1
  fi
  source_tree || return 1
  local port=8765
  if [[ "$folder" == exchange && -n "$instance_name" ]]; then port=$(allocate_exchange_port) || return 1; fi
  VIPER_INSTANCE="$instance_name" VIPER_MINIAPP_PORT="$port" bash "$TMP/repo/bots/$folder/install.sh" <&3
}
backup_bot(){
  local archive
  install -d -m 700 "/var/backups/viperbot/$svc" || return 1
  archive=$(mktemp "/var/backups/viperbot/$svc/backup-XXXXXXXX.tar.gz") || return 1
  local -a paths=()
  [[ ! -d "/etc/$svc" ]] || paths+=("etc/$svc")
  [[ ! -d "$state" ]] || paths+=("var/lib/$svc")
  [[ ${#paths[@]} -gt 0 ]] || { rm -f "$archive"; return 1; }
  tar -czf "$archive" -C / "${paths[@]}" || { rm -f "$archive"; return 1; }
  chmod 600 "$archive" || return 1
  echo "Backup: $archive (contains private settings; never share)"
}
update_bot(){
  installed && [[ -f "$conf" && -x "$root/.venv/bin/python" ]] || { echo 'No complete installation.'; return 1; }
  cloud_idle || return 1
  source_tree || return 1
  local stage="$TMP/repo/bots/$folder" save="$TMP/old-$svc" testenv="$TMP/test-$svc" active=0 f ok=1
  local -a items
  if [[ "$folder" == cloud-manager ]]; then items=(app requirements.txt README.md)
  elif [[ "$folder" == ai ]]; then items=(suite bot.py agent.py documents.py providers.py configure.py requirements.txt README.md tests)
  else items=(bot.py engine.py renderer.py requirements.txt README.md tests manage.sh assets); fi
  rm -rf -- "$testenv" "$save"
  python3 -m venv "$testenv" || return 1
  "$testenv/bin/python" -m pip install --disable-pip-version-check -r "$stage/requirements.txt" || return 1
  if [[ "$folder" == cloud-manager ]]; then
    "$testenv/bin/python" -m pip install -r "$stage/requirements-dev.txt" || return 1
    (cd "$stage" && "$testenv/bin/python" -m pytest -q) || return 1
  else
    (cd "$stage" && "$testenv/bin/python" -m unittest discover -s tests) || return 1
  fi
  mkdir -p "$save" || return 1
  for f in "${items[@]}"; do
    [[ ! -e "$root/$f" ]] || cp -a "$root/$f" "$save/" || return 1
    [[ -e "$stage/$f" ]] || { echo "Missing file: $f"; return 1; }
  done
  cloud_idle || return 1
  systemctl is-active --quiet "$svc" && active=1 || true
  systemctl stop "$svc" || return 1
  if ! cloud_idle; then
    [[ $active == 0 ]] || systemctl start "$svc" || true
    return 1
  fi
  if ! backup_bot; then
    [[ $active == 0 ]] || systemctl start "$svc"
    return 1
  fi
  for f in "${items[@]}"; do
    if ! rm -rf -- "$root/$f" || ! cp -a "$stage/$f" "$root/" || ! chmod -R a+rX "$root/$f"; then ok=0; break; fi
  done
  # Preserve separately installed artwork until a replacement is shipped in the repo.
  if [[ $ok == 1 && "$folder" == exchange && -f "$save/assets/market-atlas.jpg" && ! -f "$root/assets/market-atlas.jpg" ]]; then
    install -m 0644 "$save/assets/market-atlas.jpg" "$root/assets/market-atlas.jpg" || ok=0
  fi
  if [[ $ok == 1 ]]; then
    (umask 022; "$root/.venv/bin/python" -m pip install --disable-pip-version-check -r "$root/requirements.txt") || ok=0
    chmod 0755 "$root" || ok=0
    chmod -R a+rX "$root/.venv" || ok=0
  fi
  if [[ $ok == 1 ]]; then
    systemctl daemon-reload && systemctl reset-failed "$svc" || ok=0
    if [[ $ok == 1 && $active == 1 ]]; then
      systemctl start "$svc" && sleep 8 && systemctl is-active --quiet "$svc" || ok=0
    fi
  fi
  if [[ $ok == 0 ]]; then
    echo 'Update failed. Restoring source and attempting dependency recovery.'
    systemctl stop "$svc" || true
    for f in "${items[@]}"; do
      rm -rf -- "$root/$f"
      [[ ! -e "$save/$f" ]] || cp -a "$save/$f" "$root/" || return 1
    done
    (umask 022; "$root/.venv/bin/python" -m pip install -r "$root/requirements.txt") || { echo 'Dependency recovery failed; service left stopped.'; return 1; }
    chmod 0755 "$root" && chmod -R a+rX "$root/.venv" || return 1
    for f in "${items[@]}"; do [[ ! -e "$root/$f" ]] || chmod -R a+rX "$root/$f" || return 1; done
    if [[ $active == 1 ]]; then systemctl reset-failed "$svc" && systemctl start "$svc" || true; fi
    show_logs
    return 1
  fi
  echo 'Updated; existing settings, database and previous service state retained.'
}
edit_config(){
  installed && [[ -f "$conf" ]] || return 1
  cloud_idle || return 1
  local tmp old active=0 rc=0
  tmp=$(mktemp "$(dirname "$conf")/.config-new.XXXXXXXX") || return 1
  python3 - "$folder" "$conf" "$tmp" <<'PY' || rc=$?
import getpass, json, pathlib, re, sys, urllib.request
folder, source, target = sys.argv[1:]
lines = pathlib.Path(source).read_text().splitlines()
cfg = dict(line.split('=',1) for line in lines if '=' in line and not line.startswith('#'))
if folder == 'cloud-manager':
    fields = [('TELEGRAM_BOT_TOKEN','Telegram bot token',True),
              ('CLOUDFLARE_API_TOKEN','Cloudflare API token',True),
              ('ADMIN_IDS','Admin numeric IDs (comma separated)',False),
              ('READ_ONLY_IDS','Read-only IDs (subset of admins; blank clears)',False),
              ('MONITOR_SECONDS','DNS monitoring interval (0 or >=300 seconds)',False),
              ('BACKUP_SECONDS','Backup interval (0 or >=3600 seconds)',False)]
elif folder == 'ai':
    fields = [('BOT_TOKEN','Telegram bot token',True),
              ('ADMIN_ID','Owner Telegram numeric ID (exclusive access)',False),
              ('AI_APP_URL','Mini App HTTPS URL (optional)',False)]
else:
    fields = [('BOT_TOKEN','Telegram bot token',True),
              ('ADMIN_ID','Admin numeric ID',False),
              ('COINGECKO_KEY','CoinGecko API key (optional; blank clears)',True),
              ('FX_KEY','ExchangeRate API key (optional; blank clears)',True)]
def valid(ok):
    if not ok:
        raise ValueError('invalid')
def ids(v):
    valid(not v or re.fullmatch(r'[1-9][0-9]*(,[1-9][0-9]*)*',v))
    return set(v.split(',')) if v else set()
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
def request(url, headers=None):
    with opener.open(urllib.request.Request(url,headers=headers or {}),timeout=20) as response:
        return json.load(response)
with open('/dev/tty','r') as inp, open('/dev/tty','w') as out:
    out.write('\n--- Credentials & settings ---\n\n')
    for n,(k,label,secret) in enumerate(fields,1):
        value = ('******** (configured)' if cfg.get(k) else '(empty)') if secret else cfg.get(k,'(empty)')
        out.write(f'  {n}  {label}: {value}\n')
    out.write('\n  0  Back\n\nChoose: '); out.flush()
    pick = inp.readline().strip()
    if pick not in [str(n) for n in range(1,len(fields)+1)]:
        sys.exit(2)
    k,label,secret = fields[int(pick)-1]
    if secret:
        value = getpass.getpass('New '+label+': ',stream=out)
    else:
        out.write('New '+label+': '); out.flush()
        value = inp.readline().strip().replace(' ','')
    cfg[k] = value
    try:
        valid(not any(c in value for c in '\r\n\x00'))
        tgkey = 'TELEGRAM_BOT_TOKEN' if folder == 'cloud-manager' else 'BOT_TOKEN'
        valid(re.fullmatch(r'[0-9]+:[A-Za-z0-9_-]+',cfg[tgkey]))
        if folder == 'cloud-manager':
            valid(re.fullmatch(r'[A-Za-z0-9_-]+',cfg['CLOUDFLARE_API_TOKEN']))
            admins = ids(cfg['ADMIN_IDS'])
            valid(admins and ids(cfg.get('READ_ONLY_IDS','')) <= admins)
            for name,minimum in [('MONITOR_SECONDS',300),('BACKUP_SECONDS',3600)]:
                seconds=int(cfg.get(name,'0'))
                valid(seconds==0 or seconds>=minimum)
        else:
            valid(re.fullmatch(r'[1-9][0-9]*',cfg['ADMIN_ID']))
            for name in ['COINGECKO_KEY','FX_KEY']:
                valid(re.fullmatch(r'[A-Za-z0-9_-]*',cfg.get(name,'')))
        if k == 'AI_APP_URL':
            valid(not value or re.fullmatch(r'https://[A-Za-z0-9._:/-]+',value))
        if k == tgkey:
            for p in pathlib.Path('/etc').glob('viper-*/bot.env'):
                if p.resolve()==pathlib.Path(source).resolve():continue
                for line in p.read_text().splitlines():
                    if re.match(r'^(BOT_TOKEN|TELEGRAM_BOT_TOKEN)=',line):
                        valid(line.split('=',1)[1].strip().strip('"\'').split(':',1)[0]!=value.split(':',1)[0])
            base = 'https://api.telegram.org/bot'+value+'/'
            valid(request(base+'getMe').get('ok'))
            hook = request(base+'getWebhookInfo')
            valid(hook.get('ok') and not hook['result'].get('url'))
        if k == 'CLOUDFLARE_API_TOKEN':
            base = 'https://api.cloudflare.com/client/v4/'
            headers = {'Authorization':'Bearer '+value}
            result = request(base+'user/tokens/verify',headers)
            valid(result.get('success') and result['result']['status']=='active')
            zones = request(base+'zones?per_page=1',headers)
            valid(zones.get('success') and zones['result'])
            valid(request(base+'zones/'+zones['result'][0]['id']+'/dns_records?per_page=1',headers).get('success'))
    except Exception:
        out.write('Invalid settings or API connection failed. No changes saved.\n')
        sys.exit(1)
    out.write('Save new value and restart if running? [y/N]: '); out.flush()
    if inp.readline().strip().lower()!='y':
        sys.exit(2)
    output=[]; seen=False
    for line in lines:
        if line.startswith(k+'='):
            if not seen: output.append(k+'='+value); seen=True
        else: output.append(line)
    if not seen: output.append(k+'='+value)
    pathlib.Path(target).write_text('\n'.join(output)+'\n')
PY
  if [[ $rc != 0 ]]; then
    rm -f "$tmp"
    if [[ $rc == 2 ]]; then return 0; else return 1; fi
  fi
  cloud_idle || { rm -f "$tmp"; return 1; }
  old=$(mktemp "$(dirname "$conf")/.config-old.XXXXXXXX") || { rm -f "$tmp"; return 1; }
  cp -p "$conf" "$old" || { rm -f "$old" "$tmp"; return 1; }
  if systemctl is-active --quiet "$svc"; then active=1; fi
  if [[ $active == 1 ]]; then
    systemctl stop "$svc" || { rm -f "$old" "$tmp"; return 1; }
  fi
  if ! cloud_idle || ! chmod 600 "$tmp" || ! mv -f "$tmp" "$conf"; then
    [[ $active == 0 ]] || systemctl start "$svc" || true
    rm -f "$tmp" "$old"; return 1
  fi
  if [[ $active == 1 ]] && ! { systemctl start "$svc" && sleep 8 && systemctl is-active --quiet "$svc"; }; then
    systemctl stop "$svc" || true
    mv -f "$old" "$conf" || { echo "Restore previous settings from $old"; return 1; }
    systemctl start "$svc" || true
    echo 'New configuration failed to start; previous settings restored.'
    return 1
  fi
  rm -f "$old"
  echo 'Settings saved. Secrets are hidden; previous service state preserved.'
}
uninstall_bot(){
  installed || return 1
  cloud_idle || return 1
  local yes
  echo 'Removes the service; keeps source, credentials and database. Install can restore it.'
  read -r -p "Type REMOVE to confirm $svc: " yes <&3
  [[ "$yes" == REMOVE ]] || return 0
  [[ -d "/etc/$svc" ]] || return 1
  systemctl disable --now "$svc" || return 1
  install -m 600 "$unit" "$disabled" && rm -f "$unit" && systemctl daemon-reload || return 1
  echo 'Service removed; data retained.'
}
# BEGIN MANAGER UI
# Use ANSI only on interactive terminals; plain ASCII works over any SSH session.
ui_init(){
  UI_RESET='' UI_GOLD='' UI_GREEN='' UI_RED='' UI_DIM='' UI_BLUE='' UI_BOLD='' UI_TEXT=''
  if [[ -t 1 && -z "${NO_COLOR+x}" && "${TERM:-dumb}" != dumb ]]; then
    UI_RESET=$'\033[0m'; UI_GOLD=$'\033[38;5;220m'; UI_GREEN=$'\033[32m'
    UI_RED=$'\033[31m'; UI_DIM==$'\033[36m'; UI_BOLD=$'\033[1m'
  fi
}
ui_rule(){ printf '%s%s%s\n' "$UI_GOLD" '  ==========================================================' "$UI_RESET"; }
ui_header(){
  printf '\n'; ui_rule
  printf '  %sVIPERTOOL%s  /  %s%s%s\n' "$UI_GOLD$UI_BOLD" "$UI_RESET" "$UI_BOLD$UI_TEXT" "$1" "$UI_RESET"
  printf '  %s%s%s\n' "$UI_DIM" "$2" "$UI_RESET"
  ui_rule
}
ui_section(){ printf '\n  %s%s%s\n' "$UI_GOLD$UI_BOLD" "$1" "$UI_RESET"; }
ui_item(){ printf '   %s%2s%s  %s%s%s\n' "$UI_GOLD" "$1" "$UI_RESET" "$UI_TEXT" "$2" "$UI_RESET"; }
ui_state(){
  local raw="$1" color="$UI_DIM" label="$1"
  case "$raw" in
    active) color="$UI_GREEN"; label='RUNNING';;
    inactive) color="$UI_DIM"; label='STOPPED';;
    failed) color="$UI_RED"; label='FAILED';;
    activating|deactivating|reloading) color="$UI_BLUE"; label="$raw";;
    'not installed') label='NOT INSTALLED';;
    'uninstalled / data preserved') color="$UI_BLUE";label='DATA PRESERVED';;
    'partial / existing files') color="$UI_RED";label='PARTIAL INSTALL';;
    *) color="$UI_RED";label="${raw:-UNKNOWN}";;
  esac
  printf '%s[%s]%s' "$color" "$label" "$UI_RESET"
}
ui_bot_row(){
  local id="$1" name="$2" raw="$3"
  printf '   %s%2s%s  %-24s %s\n' "$UI_GOLD" "$id" "$UI_RESET" "$name" "$(ui_state "$raw")"
}
monitor_status(){
  if [[ -f /etc/systemd/system/viper-monitor.service ]]; then
    systemctl is-active viper-monitor.service 2>/dev/null || true
  elif [[ -e /opt/viper-monitor || -e /etc/viper-monitor || -e /var/lib/viper-monitor ]]; then
    echo 'partial / existing files'
  else echo 'not installed'; fi
}
render_main_menu(){
  local cloud exchange ai running=0 total=0 raw
  choose 1; cloud=$(status_line)
  choose 2; exchange=$(status_line)
  choose 5; ai=$(status_line)
  for raw in "$cloud" "$exchange" "$ai"; do
    case "$raw" in active|inactive|failed|activating|deactivating|reloading|maintenance) total=$((total+1));; esac
    if [[ "$raw" == active ]]; then running=$((running+1)); fi
  done
  local id name extra=0
  for id in 1 2 5; do
    while IFS= read -r name; do
      [[ -n "$name" ]] || continue
      choose "$id" "$name"; extra=$((extra+1))
      if installed; then total=$((total+1)); fi
      if [[ $(status_line) == active ]]; then running=$((running+1)); fi
    done < <(instance_names "$id")
  done
  ui_header 'CONTROL CENTER' "Services running: $running / $total installed | Extra instances: $extra"
  printf '\n'
  ui_bot_row 1 'Cloud Manager' "$cloud"
  ui_bot_row 2 'Viper Exchange' "$exchange"
  ui_bot_row 3 'Viper AI' "$ai"
  ui_bot_row 4 'Viper Monitor' "$(monitor_status)"
  ui_item 5 'Manage bot instances'
  ui_item 6 'Service overview'
  ui_item 7 'Update all bots'
  ui_item 8 'Update manager'
  ui_item 0 'Exit'
  printf '\n'; ui_rule
}
render_bot_menu(){
  local raw
  raw=$(status_line)
  ui_header "$svc" "Service management"
  printf '  Status: %s\n' "$(ui_state "$raw")"
  ui_section '01 / INSTALL & UPDATE'
  ui_item 1 'Install / restore'
  ui_item 2 'Update bot'
  ui_section '02 / SERVICE'
  ui_item 3 'Start + enable auto-start'
  ui_item 4 'Stop'
  ui_item 5 'Restart'
  ui_item 6 'Detailed status'
  ui_item 7 'Recent logs'
  ui_section '03 / SETTINGS & MAINTENANCE'
  ui_item 8 'Change configuration'
  ui_item 9 'Backup data + configuration'
  ui_item 10 'Uninstall (keep data)'
  ui_item 11 'Repair / recover service'
  if [[ "$folder" == ai ]]; then ui_item 12 'AI providers / API keys'; fi
  printf '\n'; ui_item 0 'Back to control center'; ui_rule
}
# END MANAGER UI

show_overview(){
  local id raw enabled pid memory name entry
  local -a entries=(1 2 5)
  for id in 1 2 5; do while IFS= read -r name; do [[ -z "$name" ]] || entries+=("$id:$name"); done < <(instance_names "$id"); done
  ui_header 'SERVICE OVERVIEW' 'Read-only systemd information'
  for entry in "${entries[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"; raw=$(status_line)
    ui_section "$svc"; printf '  Status: %s\n' "$(ui_state "$raw")"
    if installed; then
      enabled=$(systemctl is-enabled "$svc" 2>/dev/null || true)
      pid=$(systemctl show "$svc" --property=MainPID --value 2>/dev/null || true)
      memory=$(systemctl show "$svc" --property=MemoryCurrent --value 2>/dev/null || true)
      if [[ "$memory" =~ ^[0-9]+$ && "${#memory}" -lt 19 ]]; then memory="$((memory/1024/1024)) MiB"; else memory='n/a'; fi
      printf '  Auto-start: %-14s PID: %-8s RAM: %s\n' "${enabled:-unknown}" "${pid:-n/a}" "$memory"
    fi
    printf '  Data: %s\n' "$state"
    if [[ -f "$conf" ]]; then printf '  Configuration: present (secrets hidden)\n'; else printf '  Configuration: not found\n'; fi
  done
  printf '\n'; ui_rule; pause_menu
}
update_all(){
  local id yes done_count=0 failed_count=0 name entry
  local -a selected=() entries=(1 2 5)
  for id in 1 2 5; do while IFS= read -r name; do [[ -z "$name" ]] || entries+=("$id:$name"); done < <(instance_names "$id"); done
  ui_header 'BATCH UPDATE' 'Each bot is tested and backed up before replacement'
  for entry in "${entries[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"
    if installed; then selected+=("$entry"); printf '  - %s\n' "$svc"; fi
  done
  if [[ "${#selected[@]}" == 0 ]]; then echo 'No installed bots.'; pause_menu; return 0; fi
  read -r -p 'Update these bots? [y/N]: ' yes <&3 || return 0
  [[ "$yes" =~ ^[Yy]$ ]] || return 0
  for entry in "${selected[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"; ui_section "Updating $svc"
    if update_bot; then done_count=$((done_count+1)); else
      failed_count=$((failed_count+1)); printf '  Update failed: %s (inspect the output above).\n' "$svc"
    fi
  done
  printf '\n  Updated: %s | Failed: %s\n' "$done_count" "$failed_count"
  pause_menu
}
instances_menu(){
  local type name selection entry i
  local -a entries=()
  while true; do
    ui_header 'BOT INSTANCES' 'Separate tokens, data, settings and service processes'
    entries=()
    for type in 1 2 5; do
      while IFS= read -r name; do
        [[ -n "$name" ]] || continue
        choose "$type" "$name"; entries+=("$type:$name")
        ui_bot_row "${#entries[@]}" "$svc" "$(status_line)"
      done < <(instance_names "$type")
    done
    if [[ "${#entries[@]}" == 0 ]]; then printf '  No additional instances yet.\n'; fi
    ui_item N 'New bot instance'
    ui_item 0 'Back'
    read -r -p '  Select option > ' selection <&3 || return
    case "$selection" in
      0) return;;
      n|N)
        ui_item 1 'Cloud Manager'; ui_item 2 'Viper Exchange'; ui_item 5 'Viper AI'
        read -r -p '  Bot type > ' type <&3 || continue
        [[ "$type" =~ ^(1|2|5)$ ]] || { echo 'Invalid type.'; pause_menu; continue; }
        read -r -p '  Unique name (lowercase, e.g. shop) > ' name <&3 || continue
        choose "$type" "$name" || { echo 'Invalid name (1-16 lowercase letters/digits/hyphens, starts with a letter, no trailing hyphen).'; pause_menu; continue; }
        [[ -n "$name" ]] || { echo 'A name is required.'; pause_menu; continue; }
        if [[ -e "$root" || -e "$conf" || -e "$state" || -e "$unit" || -e "$disabled" || -d "/etc/$svc" ]]; then
          echo 'Instance already exists. Select it from the list.'; pause_menu; continue
        fi
        install_bot || echo 'Install failed; inspect output. Existing instances were not modified.'
        pause_menu;;
      *)
        if [[ "$selection" =~ ^[1-9][0-9]{0,5}$ ]] && ((selection<=${#entries[@]})); then
          entry="${entries[selection-1]}"; choose "${entry%%:*}" "${entry#*:}"; bot_menu
        else echo 'Invalid option'; pause_menu; fi;;
    esac
  done
}
pause_menu(){
  read -r -p 'Press Enter to return to menu...' _ <&3 || true
}
show_logs(){
  printf '\n--- Recent logs: %s ---\n' "$svc"
  # Mask common token formats; review before sharing any output.
  journalctl -u "$svc.service" -n 100 --no-pager -o short-iso |
    sed -E 's/[0-9]{5,}:[A-Za-z0-9_-]{20,}/[REDACTED-TELEGRAM-TOKEN]/g; s/([Aa]uthorization:[[:space:]]*[Bb]earer[[:space:]]+)[A-Za-z0-9_-]+/\1[REDACTED]/g' ||
    echo 'Could not read service journal.'
  printf '\n'
  pause_menu
}
repair_bot(){
  installed && [[ -f "$conf" && -x "$root/.venv/bin/python" ]] || { echo 'No complete installation; no files changed.'; return 1; }
  cloud_idle || return 1
  echo 'Repairing application permissions and restarting service; configuration/database are untouched.'
  chmod 0755 "$root" || return 1
  chmod -R a+rX "$root/.venv" || return 1
  if [[ "$folder" == cloud-manager ]]; then
    chmod -R a+rX "$root/app" || return 1
  elif [[ "$folder" == ai ]]; then
    chmod -R a+rX "$root/suite" && chmod a+r "$root/"*.py || return 1
  else
    chmod a+r "$root/bot.py" "$root/engine.py" "$root/renderer.py" || return 1
  fi
  systemctl daemon-reload && systemctl reset-failed "$svc" && systemctl restart "$svc" || return 1
  sleep 8
  if systemctl is-active --quiet "$svc"; then echo 'Service is active.'; else echo 'Service is not active.'; fi
  show_logs
}
bot_menu(){
  local action was
  while true; do
    render_bot_menu
    read -r -p '  Select option > ' action <&3 || return
    if [[ "$action" =~ ^([2-9]|10|11|12)$ ]] && ! installed; then
      echo 'Install / restore this bot first (option 1).'; pause_menu; continue
    fi
    case "$action" in
      1) install_bot || echo 'Install failed; inspect output.'; pause_menu;;
      2) update_bot || echo 'Update failed; inspect output.'; pause_menu;;
      3) systemctl enable --now "$svc" && echo 'Service started.' || echo 'Start failed.'; pause_menu;;
      4) cloud_idle && systemctl stop "$svc" && echo 'Service stopped.' || echo 'Stop failed or blocked.'; pause_menu;;
      5) cloud_idle && systemctl restart "$svc" && echo 'Restart requested.' || echo 'Restart failed or blocked.'; pause_menu;;
      6) systemctl status "$svc" --no-pager || true; pause_menu;;
      7) show_logs;;
      8) edit_config || echo 'Configuration action failed.'; pause_menu;;
      9) if installed && cloud_idle; then
           was=0; systemctl is-active --quiet "$svc" && was=1 || true
           if systemctl stop "$svc"; then backup_bot || echo 'Backup failed'; fi
           [[ $was == 0 ]] || systemctl start "$svc" || true
         else echo 'Backup unavailable or blocked.'; fi; pause_menu;;
      10) uninstall_bot || echo 'Removal failed.'; pause_menu;;
      11) repair_bot || { echo 'Repair failed; check logs.'; pause_menu; };;
      12) if [[ "$folder" == ai ]] && installed; then
            VIPER_AI_CONFIG="/etc/$svc/providers.json" VIPER_AI_GROUP="$(if [[ -n "$instance_name" ]]; then printf 'vpai-%s' "$instance_name"; else printf 'viper-ai'; fi)" "$root/.venv/bin/python" "$root/configure.py" <&3 || echo 'Provider configuration failed.'
          else echo 'Option 12 is only for Viper AI.'; fi; pause_menu;;
      0) return;;
      *) echo 'Invalid option'; pause_menu;;
    esac
  done
}
if [[ "$(readlink -f "$0")" != "$SELF" ]]; then
  install -m 0755 "$0" "$SELF"
fi
# Keep the existing manager path stable; expose the new brand as an alias.
if [[ ! -e /usr/local/bin/vipertool && ! -L /usr/local/bin/vipertool ]]; then
  ln -s "$SELF" /usr/local/bin/vipertool
fi
monitor_menu(){
  local action
  while true; do
    ui_header 'VIPER MONITOR' 'Viper Ping  /  @viperping'
    printf '  Status: %s\n' "$(ui_state "$(monitor_status)")"
    ui_item 1 'Install / upgrade (HTTPS + Caddy)'
    ui_item 2 'Open local monitor manager'
    ui_item 3 'Check dashboard and Telegram services'
    ui_item 4 'Dashboard URL'
    ui_item 0 'Back'
    read -r -p '  Select option > ' action <&3 || return 0
    case "$action" in
      1) local yes
         printf 'Installation may add or reload Caddy HTTPS configuration. Check DNS and ports first.\n'
         read -r -p 'Continue with Monitor installation/upgrade? [y/N]: ' yes <&3 || return 0
         [[ "$yes" =~ ^[Yy]$ ]] || continue
         if source_tree && bash -n "$TMP/repo/viper-monitor/install.sh"; then
           bash "$TMP/repo/viper-monitor/install.sh" <&3 || echo 'Monitor installation failed. Review output.'
         else echo 'Could not load Viper Monitor.'; fi;;
      2) if [[ -x /usr/local/bin/viper-monitor ]]; then /usr/local/bin/viper-monitor <&3 || echo 'Check monitor installation.'; else echo 'Install Monitor first (option 1).'; fi;;
      3) systemctl --no-pager status viper-monitor.service viper-monitor-telegram-bot.service viper-monitor-collector.timer || true;;
      4) /usr/local/bin/viper-monitor url || echo 'Check monitor installation.';;
      0) return 0;;
      *) continue;;
    esac
    pause_menu
  done
}
ui_init
while true; do
  render_main_menu
  read -r -p '  Select option > ' n <&3 || break
  case "$n" in
    1|2) choose "$n"; bot_menu;;
    3) choose 5; bot_menu;;
    8) if source_tree && bash -n "$TMP/repo/install.sh"; then install -m 0755 "$TMP/repo/install.sh" "$SELF" && echo 'Manager updated. Run viperbot again.' && break; fi; echo 'Manager update failed.'; pause_menu;;
    5) instances_menu;;
    4|9) monitor_menu;;
    6) show_overview;;
    7) update_all;;
    0) break;;
    *) echo 'Invalid option'; pause_menu;;
  esac
done
\033[37m'; UI_TEXT==$'\033[36m'; UI_BOLD=$'\033[1m'
  fi
}
ui_rule(){ printf '%s%s%s\n' "$UI_GOLD" '  ==========================================================' "$UI_RESET"; }
ui_header(){
  printf '\n'; ui_rule
  printf '  %sVIPERTOOL%s  /  %s%s%s\n' "$UI_GOLD$UI_BOLD" "$UI_RESET" "$UI_BOLD" "$1" "$UI_RESET"
  printf '  %s%s%s\n' "$UI_DIM" "$2" "$UI_RESET"
  ui_rule
}
ui_section(){ printf '\n  %s%s%s\n' "$UI_GOLD$UI_BOLD" "$1" "$UI_RESET"; }
ui_item(){ printf '   %s%2s%s  %s\n' "$UI_GOLD" "$1" "$UI_RESET" "$2"; }
ui_state(){
  local raw="$1" color="$UI_DIM" label="$1"
  case "$raw" in
    active) color="$UI_GREEN"; label='RUNNING';;
    inactive) color="$UI_DIM"; label='STOPPED';;
    failed) color="$UI_RED"; label='FAILED';;
    activating|deactivating|reloading) color="$UI_BLUE"; label="$raw";;
    'not installed') label='NOT INSTALLED';;
    'uninstalled / data preserved') color="$UI_BLUE";label='DATA PRESERVED';;
    'partial / existing files') color="$UI_RED";label='PARTIAL INSTALL';;
    *) color="$UI_RED";label="${raw:-UNKNOWN}";;
  esac
  printf '%s[%s]%s' "$color" "$label" "$UI_RESET"
}
ui_bot_row(){
  local id="$1" name="$2" raw="$3"
  printf '   %s%2s%s  %-24s %s\n' "$UI_GOLD" "$id" "$UI_RESET" "$name" "$(ui_state "$raw")"
}
monitor_status(){
  if [[ -f /etc/systemd/system/viper-monitor.service ]]; then
    systemctl is-active viper-monitor.service 2>/dev/null || true
  elif [[ -e /opt/viper-monitor || -e /etc/viper-monitor || -e /var/lib/viper-monitor ]]; then
    echo 'partial / existing files'
  else echo 'not installed'; fi
}
render_main_menu(){
  local cloud exchange ai running=0 total=0 raw
  choose 1; cloud=$(status_line)
  choose 2; exchange=$(status_line)
  choose 5; ai=$(status_line)
  for raw in "$cloud" "$exchange" "$ai"; do
    case "$raw" in active|inactive|failed|activating|deactivating|reloading|maintenance) total=$((total+1));; esac
    if [[ "$raw" == active ]]; then running=$((running+1)); fi
  done
  local id name extra=0
  for id in 1 2 5; do
    while IFS= read -r name; do
      [[ -n "$name" ]] || continue
      choose "$id" "$name"; extra=$((extra+1))
      if installed; then total=$((total+1)); fi
      if [[ $(status_line) == active ]]; then running=$((running+1)); fi
    done < <(instance_names "$id")
  done
  ui_header 'CONTROL CENTER' "Services running: $running / $total installed | Extra instances: $extra"
  printf '\n'
  ui_bot_row 1 'Cloud Manager' "$cloud"
  ui_bot_row 2 'Viper Exchange' "$exchange"
  ui_bot_row 3 'Viper AI' "$ai"
  ui_bot_row 4 'Viper Monitor' "$(monitor_status)"
  ui_item 5 'Manage bot instances'
  ui_item 6 'Service overview'
  ui_item 7 'Update all bots'
  ui_item 8 'Update manager'
  ui_item 0 'Exit'
  printf '\n'; ui_rule
}
render_bot_menu(){
  local raw
  raw=$(status_line)
  ui_header "$svc" "Service management"
  printf '  Status: %s\n' "$(ui_state "$raw")"
  ui_section '01 / INSTALL & UPDATE'
  ui_item 1 'Install / restore'
  ui_item 2 'Update bot'
  ui_section '02 / SERVICE'
  ui_item 3 'Start + enable auto-start'
  ui_item 4 'Stop'
  ui_item 5 'Restart'
  ui_item 6 'Detailed status'
  ui_item 7 'Recent logs'
  ui_section '03 / SETTINGS & MAINTENANCE'
  ui_item 8 'Change configuration'
  ui_item 9 'Backup data + configuration'
  ui_item 10 'Uninstall (keep data)'
  ui_item 11 'Repair / recover service'
  if [[ "$folder" == ai ]]; then ui_item 12 'AI providers / API keys'; fi
  printf '\n'; ui_item 0 'Back to control center'; ui_rule
}
# END MANAGER UI

show_overview(){
  local id raw enabled pid memory name entry
  local -a entries=(1 2 5)
  for id in 1 2 5; do while IFS= read -r name; do [[ -z "$name" ]] || entries+=("$id:$name"); done < <(instance_names "$id"); done
  ui_header 'SERVICE OVERVIEW' 'Read-only systemd information'
  for entry in "${entries[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"; raw=$(status_line)
    ui_section "$svc"; printf '  Status: %s\n' "$(ui_state "$raw")"
    if installed; then
      enabled=$(systemctl is-enabled "$svc" 2>/dev/null || true)
      pid=$(systemctl show "$svc" --property=MainPID --value 2>/dev/null || true)
      memory=$(systemctl show "$svc" --property=MemoryCurrent --value 2>/dev/null || true)
      if [[ "$memory" =~ ^[0-9]+$ && "${#memory}" -lt 19 ]]; then memory="$((memory/1024/1024)) MiB"; else memory='n/a'; fi
      printf '  Auto-start: %-14s PID: %-8s RAM: %s\n' "${enabled:-unknown}" "${pid:-n/a}" "$memory"
    fi
    printf '  Data: %s\n' "$state"
    if [[ -f "$conf" ]]; then printf '  Configuration: present (secrets hidden)\n'; else printf '  Configuration: not found\n'; fi
  done
  printf '\n'; ui_rule; pause_menu
}
update_all(){
  local id yes done_count=0 failed_count=0 name entry
  local -a selected=() entries=(1 2 5)
  for id in 1 2 5; do while IFS= read -r name; do [[ -z "$name" ]] || entries+=("$id:$name"); done < <(instance_names "$id"); done
  ui_header 'BATCH UPDATE' 'Each bot is tested and backed up before replacement'
  for entry in "${entries[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"
    if installed; then selected+=("$entry"); printf '  - %s\n' "$svc"; fi
  done
  if [[ "${#selected[@]}" == 0 ]]; then echo 'No installed bots.'; pause_menu; return 0; fi
  read -r -p 'Update these bots? [y/N]: ' yes <&3 || return 0
  [[ "$yes" =~ ^[Yy]$ ]] || return 0
  for entry in "${selected[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"; ui_section "Updating $svc"
    if update_bot; then done_count=$((done_count+1)); else
      failed_count=$((failed_count+1)); printf '  Update failed: %s (inspect the output above).\n' "$svc"
    fi
  done
  printf '\n  Updated: %s | Failed: %s\n' "$done_count" "$failed_count"
  pause_menu
}
instances_menu(){
  local type name selection entry i
  local -a entries=()
  while true; do
    ui_header 'BOT INSTANCES' 'Separate tokens, data, settings and service processes'
    entries=()
    for type in 1 2 5; do
      while IFS= read -r name; do
        [[ -n "$name" ]] || continue
        choose "$type" "$name"; entries+=("$type:$name")
        ui_bot_row "${#entries[@]}" "$svc" "$(status_line)"
      done < <(instance_names "$type")
    done
    if [[ "${#entries[@]}" == 0 ]]; then printf '  No additional instances yet.\n'; fi
    ui_item N 'New bot instance'
    ui_item 0 'Back'
    read -r -p '  Select option > ' selection <&3 || return
    case "$selection" in
      0) return;;
      n|N)
        ui_item 1 'Cloud Manager'; ui_item 2 'Viper Exchange'; ui_item 5 'Viper AI'
        read -r -p '  Bot type > ' type <&3 || continue
        [[ "$type" =~ ^(1|2|5)$ ]] || { echo 'Invalid type.'; pause_menu; continue; }
        read -r -p '  Unique name (lowercase, e.g. shop) > ' name <&3 || continue
        choose "$type" "$name" || { echo 'Invalid name (1-16 lowercase letters/digits/hyphens, starts with a letter, no trailing hyphen).'; pause_menu; continue; }
        [[ -n "$name" ]] || { echo 'A name is required.'; pause_menu; continue; }
        if [[ -e "$root" || -e "$conf" || -e "$state" || -e "$unit" || -e "$disabled" || -d "/etc/$svc" ]]; then
          echo 'Instance already exists. Select it from the list.'; pause_menu; continue
        fi
        install_bot || echo 'Install failed; inspect output. Existing instances were not modified.'
        pause_menu;;
      *)
        if [[ "$selection" =~ ^[1-9][0-9]{0,5}$ ]] && ((selection<=${#entries[@]})); then
          entry="${entries[selection-1]}"; choose "${entry%%:*}" "${entry#*:}"; bot_menu
        else echo 'Invalid option'; pause_menu; fi;;
    esac
  done
}
pause_menu(){
  read -r -p 'Press Enter to return to menu...' _ <&3 || true
}
show_logs(){
  printf '\n--- Recent logs: %s ---\n' "$svc"
  # Mask common token formats; review before sharing any output.
  journalctl -u "$svc.service" -n 100 --no-pager -o short-iso |
    sed -E 's/[0-9]{5,}:[A-Za-z0-9_-]{20,}/[REDACTED-TELEGRAM-TOKEN]/g; s/([Aa]uthorization:[[:space:]]*[Bb]earer[[:space:]]+)[A-Za-z0-9_-]+/\1[REDACTED]/g' ||
    echo 'Could not read service journal.'
  printf '\n'
  pause_menu
}
repair_bot(){
  installed && [[ -f "$conf" && -x "$root/.venv/bin/python" ]] || { echo 'No complete installation; no files changed.'; return 1; }
  cloud_idle || return 1
  echo 'Repairing application permissions and restarting service; configuration/database are untouched.'
  chmod 0755 "$root" || return 1
  chmod -R a+rX "$root/.venv" || return 1
  if [[ "$folder" == cloud-manager ]]; then
    chmod -R a+rX "$root/app" || return 1
  elif [[ "$folder" == ai ]]; then
    chmod -R a+rX "$root/suite" && chmod a+r "$root/"*.py || return 1
  else
    chmod a+r "$root/bot.py" "$root/engine.py" "$root/renderer.py" || return 1
  fi
  systemctl daemon-reload && systemctl reset-failed "$svc" && systemctl restart "$svc" || return 1
  sleep 8
  if systemctl is-active --quiet "$svc"; then echo 'Service is active.'; else echo 'Service is not active.'; fi
  show_logs
}
bot_menu(){
  local action was
  while true; do
    render_bot_menu
    read -r -p '  Select option > ' action <&3 || return
    if [[ "$action" =~ ^([2-9]|10|11|12)$ ]] && ! installed; then
      echo 'Install / restore this bot first (option 1).'; pause_menu; continue
    fi
    case "$action" in
      1) install_bot || echo 'Install failed; inspect output.'; pause_menu;;
      2) update_bot || echo 'Update failed; inspect output.'; pause_menu;;
      3) systemctl enable --now "$svc" && echo 'Service started.' || echo 'Start failed.'; pause_menu;;
      4) cloud_idle && systemctl stop "$svc" && echo 'Service stopped.' || echo 'Stop failed or blocked.'; pause_menu;;
      5) cloud_idle && systemctl restart "$svc" && echo 'Restart requested.' || echo 'Restart failed or blocked.'; pause_menu;;
      6) systemctl status "$svc" --no-pager || true; pause_menu;;
      7) show_logs;;
      8) edit_config || echo 'Configuration action failed.'; pause_menu;;
      9) if installed && cloud_idle; then
           was=0; systemctl is-active --quiet "$svc" && was=1 || true
           if systemctl stop "$svc"; then backup_bot || echo 'Backup failed'; fi
           [[ $was == 0 ]] || systemctl start "$svc" || true
         else echo 'Backup unavailable or blocked.'; fi; pause_menu;;
      10) uninstall_bot || echo 'Removal failed.'; pause_menu;;
      11) repair_bot || { echo 'Repair failed; check logs.'; pause_menu; };;
      12) if [[ "$folder" == ai ]] && installed; then
            VIPER_AI_CONFIG="/etc/$svc/providers.json" VIPER_AI_GROUP="$(if [[ -n "$instance_name" ]]; then printf 'vpai-%s' "$instance_name"; else printf 'viper-ai'; fi)" "$root/.venv/bin/python" "$root/configure.py" <&3 || echo 'Provider configuration failed.'
          else echo 'Option 12 is only for Viper AI.'; fi; pause_menu;;
      0) return;;
      *) echo 'Invalid option'; pause_menu;;
    esac
  done
}
if [[ "$(readlink -f "$0")" != "$SELF" ]]; then
  install -m 0755 "$0" "$SELF"
fi
# Keep the existing manager path stable; expose the new brand as an alias.
if [[ ! -e /usr/local/bin/vipertool && ! -L /usr/local/bin/vipertool ]]; then
  ln -s "$SELF" /usr/local/bin/vipertool
fi
monitor_menu(){
  local action
  while true; do
    ui_header 'VIPER MONITOR' 'Viper Ping  /  @viperping'
    printf '  Status: %s\n' "$(ui_state "$(monitor_status)")"
    ui_item 1 'Install / upgrade (HTTPS + Caddy)'
    ui_item 2 'Open local monitor manager'
    ui_item 3 'Check dashboard and Telegram services'
    ui_item 4 'Dashboard URL'
    ui_item 0 'Back'
    read -r -p '  Select option > ' action <&3 || return 0
    case "$action" in
      1) local yes
         printf 'Installation may add or reload Caddy HTTPS configuration. Check DNS and ports first.\n'
         read -r -p 'Continue with Monitor installation/upgrade? [y/N]: ' yes <&3 || return 0
         [[ "$yes" =~ ^[Yy]$ ]] || continue
         if source_tree && bash -n "$TMP/repo/viper-monitor/install.sh"; then
           bash "$TMP/repo/viper-monitor/install.sh" <&3 || echo 'Monitor installation failed. Review output.'
         else echo 'Could not load Viper Monitor.'; fi;;
      2) if [[ -x /usr/local/bin/viper-monitor ]]; then /usr/local/bin/viper-monitor <&3 || echo 'Check monitor installation.'; else echo 'Install Monitor first (option 1).'; fi;;
      3) systemctl --no-pager status viper-monitor.service viper-monitor-telegram-bot.service viper-monitor-collector.timer || true;;
      4) /usr/local/bin/viper-monitor url || echo 'Check monitor installation.';;
      0) return 0;;
      *) continue;;
    esac
    pause_menu
  done
}
ui_init
while true; do
  render_main_menu
  read -r -p '  Select option > ' n <&3 || break
  case "$n" in
    1|2) choose "$n"; bot_menu;;
    3) choose 5; bot_menu;;
    8) if source_tree && bash -n "$TMP/repo/install.sh"; then install -m 0755 "$TMP/repo/install.sh" "$SELF" && echo 'Manager updated. Run viperbot again.' && break; fi; echo 'Manager update failed.'; pause_menu;;
    5) instances_menu;;
    4|9) monitor_menu;;
    6) show_overview;;
    7) update_all;;
    0) break;;
    *) echo 'Invalid option'; pause_menu;;
  esac
done
\033[97m'; UI_BLUE=$'\033[36m'; UI_BOLD=$'\033[1m'
  fi
}
ui_rule(){ printf '%s%s%s\n' "$UI_GOLD" '  ==========================================================' "$UI_RESET"; }
ui_header(){
  printf '\n'; ui_rule
  printf '  %sVIPERTOOL%s  /  %s%s%s\n' "$UI_GOLD$UI_BOLD" "$UI_RESET" "$UI_BOLD" "$1" "$UI_RESET"
  printf '  %s%s%s\n' "$UI_DIM" "$2" "$UI_RESET"
  ui_rule
}
ui_section(){ printf '\n  %s%s%s\n' "$UI_GOLD$UI_BOLD" "$1" "$UI_RESET"; }
ui_item(){ printf '   %s%2s%s  %s\n' "$UI_GOLD" "$1" "$UI_RESET" "$2"; }
ui_state(){
  local raw="$1" color="$UI_DIM" label="$1"
  case "$raw" in
    active) color="$UI_GREEN"; label='RUNNING';;
    inactive) color="$UI_DIM"; label='STOPPED';;
    failed) color="$UI_RED"; label='FAILED';;
    activating|deactivating|reloading) color="$UI_BLUE"; label="$raw";;
    'not installed') label='NOT INSTALLED';;
    'uninstalled / data preserved') color="$UI_BLUE";label='DATA PRESERVED';;
    'partial / existing files') color="$UI_RED";label='PARTIAL INSTALL';;
    *) color="$UI_RED";label="${raw:-UNKNOWN}";;
  esac
  printf '%s[%s]%s' "$color" "$label" "$UI_RESET"
}
ui_bot_row(){
  local id="$1" name="$2" raw="$3"
  printf '   %s%2s%s  %-24s %s\n' "$UI_GOLD" "$id" "$UI_RESET" "$name" "$(ui_state "$raw")"
}
monitor_status(){
  if [[ -f /etc/systemd/system/viper-monitor.service ]]; then
    systemctl is-active viper-monitor.service 2>/dev/null || true
  elif [[ -e /opt/viper-monitor || -e /etc/viper-monitor || -e /var/lib/viper-monitor ]]; then
    echo 'partial / existing files'
  else echo 'not installed'; fi
}
render_main_menu(){
  local cloud exchange ai running=0 total=0 raw
  choose 1; cloud=$(status_line)
  choose 2; exchange=$(status_line)
  choose 5; ai=$(status_line)
  for raw in "$cloud" "$exchange" "$ai"; do
    case "$raw" in active|inactive|failed|activating|deactivating|reloading|maintenance) total=$((total+1));; esac
    if [[ "$raw" == active ]]; then running=$((running+1)); fi
  done
  local id name extra=0
  for id in 1 2 5; do
    while IFS= read -r name; do
      [[ -n "$name" ]] || continue
      choose "$id" "$name"; extra=$((extra+1))
      if installed; then total=$((total+1)); fi
      if [[ $(status_line) == active ]]; then running=$((running+1)); fi
    done < <(instance_names "$id")
  done
  ui_header 'CONTROL CENTER' "Services running: $running / $total installed | Extra instances: $extra"
  printf '\n'
  ui_bot_row 1 'Cloud Manager' "$cloud"
  ui_bot_row 2 'Viper Exchange' "$exchange"
  ui_bot_row 3 'Viper AI' "$ai"
  ui_bot_row 4 'Viper Monitor' "$(monitor_status)"
  ui_item 5 'Manage bot instances'
  ui_item 6 'Service overview'
  ui_item 7 'Update all bots'
  ui_item 8 'Update manager'
  ui_item 0 'Exit'
  printf '\n'; ui_rule
}
render_bot_menu(){
  local raw
  raw=$(status_line)
  ui_header "$svc" "Service management"
  printf '  Status: %s\n' "$(ui_state "$raw")"
  ui_section '01 / INSTALL & UPDATE'
  ui_item 1 'Install / restore'
  ui_item 2 'Update bot'
  ui_section '02 / SERVICE'
  ui_item 3 'Start + enable auto-start'
  ui_item 4 'Stop'
  ui_item 5 'Restart'
  ui_item 6 'Detailed status'
  ui_item 7 'Recent logs'
  ui_section '03 / SETTINGS & MAINTENANCE'
  ui_item 8 'Change configuration'
  ui_item 9 'Backup data + configuration'
  ui_item 10 'Uninstall (keep data)'
  ui_item 11 'Repair / recover service'
  if [[ "$folder" == ai ]]; then ui_item 12 'AI providers / API keys'; fi
  printf '\n'; ui_item 0 'Back to control center'; ui_rule
}
# END MANAGER UI

show_overview(){
  local id raw enabled pid memory name entry
  local -a entries=(1 2 5)
  for id in 1 2 5; do while IFS= read -r name; do [[ -z "$name" ]] || entries+=("$id:$name"); done < <(instance_names "$id"); done
  ui_header 'SERVICE OVERVIEW' 'Read-only systemd information'
  for entry in "${entries[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"; raw=$(status_line)
    ui_section "$svc"; printf '  Status: %s\n' "$(ui_state "$raw")"
    if installed; then
      enabled=$(systemctl is-enabled "$svc" 2>/dev/null || true)
      pid=$(systemctl show "$svc" --property=MainPID --value 2>/dev/null || true)
      memory=$(systemctl show "$svc" --property=MemoryCurrent --value 2>/dev/null || true)
      if [[ "$memory" =~ ^[0-9]+$ && "${#memory}" -lt 19 ]]; then memory="$((memory/1024/1024)) MiB"; else memory='n/a'; fi
      printf '  Auto-start: %-14s PID: %-8s RAM: %s\n' "${enabled:-unknown}" "${pid:-n/a}" "$memory"
    fi
    printf '  Data: %s\n' "$state"
    if [[ -f "$conf" ]]; then printf '  Configuration: present (secrets hidden)\n'; else printf '  Configuration: not found\n'; fi
  done
  printf '\n'; ui_rule; pause_menu
}
update_all(){
  local id yes done_count=0 failed_count=0 name entry
  local -a selected=() entries=(1 2 5)
  for id in 1 2 5; do while IFS= read -r name; do [[ -z "$name" ]] || entries+=("$id:$name"); done < <(instance_names "$id"); done
  ui_header 'BATCH UPDATE' 'Each bot is tested and backed up before replacement'
  for entry in "${entries[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"
    if installed; then selected+=("$entry"); printf '  - %s\n' "$svc"; fi
  done
  if [[ "${#selected[@]}" == 0 ]]; then echo 'No installed bots.'; pause_menu; return 0; fi
  read -r -p 'Update these bots? [y/N]: ' yes <&3 || return 0
  [[ "$yes" =~ ^[Yy]$ ]] || return 0
  for entry in "${selected[@]}"; do
    id=${entry%%:*}; name=''; [[ "$entry" != *:* ]] || name=${entry#*:}
    choose "$id" "$name"; ui_section "Updating $svc"
    if update_bot; then done_count=$((done_count+1)); else
      failed_count=$((failed_count+1)); printf '  Update failed: %s (inspect the output above).\n' "$svc"
    fi
  done
  printf '\n  Updated: %s | Failed: %s\n' "$done_count" "$failed_count"
  pause_menu
}
instances_menu(){
  local type name selection entry i
  local -a entries=()
  while true; do
    ui_header 'BOT INSTANCES' 'Separate tokens, data, settings and service processes'
    entries=()
    for type in 1 2 5; do
      while IFS= read -r name; do
        [[ -n "$name" ]] || continue
        choose "$type" "$name"; entries+=("$type:$name")
        ui_bot_row "${#entries[@]}" "$svc" "$(status_line)"
      done < <(instance_names "$type")
    done
    if [[ "${#entries[@]}" == 0 ]]; then printf '  No additional instances yet.\n'; fi
    ui_item N 'New bot instance'
    ui_item 0 'Back'
    read -r -p '  Select option > ' selection <&3 || return
    case "$selection" in
      0) return;;
      n|N)
        ui_item 1 'Cloud Manager'; ui_item 2 'Viper Exchange'; ui_item 5 'Viper AI'
        read -r -p '  Bot type > ' type <&3 || continue
        [[ "$type" =~ ^(1|2|5)$ ]] || { echo 'Invalid type.'; pause_menu; continue; }
        read -r -p '  Unique name (lowercase, e.g. shop) > ' name <&3 || continue
        choose "$type" "$name" || { echo 'Invalid name (1-16 lowercase letters/digits/hyphens, starts with a letter, no trailing hyphen).'; pause_menu; continue; }
        [[ -n "$name" ]] || { echo 'A name is required.'; pause_menu; continue; }
        if [[ -e "$root" || -e "$conf" || -e "$state" || -e "$unit" || -e "$disabled" || -d "/etc/$svc" ]]; then
          echo 'Instance already exists. Select it from the list.'; pause_menu; continue
        fi
        install_bot || echo 'Install failed; inspect output. Existing instances were not modified.'
        pause_menu;;
      *)
        if [[ "$selection" =~ ^[1-9][0-9]{0,5}$ ]] && ((selection<=${#entries[@]})); then
          entry="${entries[selection-1]}"; choose "${entry%%:*}" "${entry#*:}"; bot_menu
        else echo 'Invalid option'; pause_menu; fi;;
    esac
  done
}
pause_menu(){
  read -r -p 'Press Enter to return to menu...' _ <&3 || true
}
show_logs(){
  printf '\n--- Recent logs: %s ---\n' "$svc"
  # Mask common token formats; review before sharing any output.
  journalctl -u "$svc.service" -n 100 --no-pager -o short-iso |
    sed -E 's/[0-9]{5,}:[A-Za-z0-9_-]{20,}/[REDACTED-TELEGRAM-TOKEN]/g; s/([Aa]uthorization:[[:space:]]*[Bb]earer[[:space:]]+)[A-Za-z0-9_-]+/\1[REDACTED]/g' ||
    echo 'Could not read service journal.'
  printf '\n'
  pause_menu
}
repair_bot(){
  installed && [[ -f "$conf" && -x "$root/.venv/bin/python" ]] || { echo 'No complete installation; no files changed.'; return 1; }
  cloud_idle || return 1
  echo 'Repairing application permissions and restarting service; configuration/database are untouched.'
  chmod 0755 "$root" || return 1
  chmod -R a+rX "$root/.venv" || return 1
  if [[ "$folder" == cloud-manager ]]; then
    chmod -R a+rX "$root/app" || return 1
  elif [[ "$folder" == ai ]]; then
    chmod -R a+rX "$root/suite" && chmod a+r "$root/"*.py || return 1
  else
    chmod a+r "$root/bot.py" "$root/engine.py" "$root/renderer.py" || return 1
  fi
  systemctl daemon-reload && systemctl reset-failed "$svc" && systemctl restart "$svc" || return 1
  sleep 8
  if systemctl is-active --quiet "$svc"; then echo 'Service is active.'; else echo 'Service is not active.'; fi
  show_logs
}
bot_menu(){
  local action was
  while true; do
    render_bot_menu
    read -r -p '  Select option > ' action <&3 || return
    if [[ "$action" =~ ^([2-9]|10|11|12)$ ]] && ! installed; then
      echo 'Install / restore this bot first (option 1).'; pause_menu; continue
    fi
    case "$action" in
      1) install_bot || echo 'Install failed; inspect output.'; pause_menu;;
      2) update_bot || echo 'Update failed; inspect output.'; pause_menu;;
      3) systemctl enable --now "$svc" && echo 'Service started.' || echo 'Start failed.'; pause_menu;;
      4) cloud_idle && systemctl stop "$svc" && echo 'Service stopped.' || echo 'Stop failed or blocked.'; pause_menu;;
      5) cloud_idle && systemctl restart "$svc" && echo 'Restart requested.' || echo 'Restart failed or blocked.'; pause_menu;;
      6) systemctl status "$svc" --no-pager || true; pause_menu;;
      7) show_logs;;
      8) edit_config || echo 'Configuration action failed.'; pause_menu;;
      9) if installed && cloud_idle; then
           was=0; systemctl is-active --quiet "$svc" && was=1 || true
           if systemctl stop "$svc"; then backup_bot || echo 'Backup failed'; fi
           [[ $was == 0 ]] || systemctl start "$svc" || true
         else echo 'Backup unavailable or blocked.'; fi; pause_menu;;
      10) uninstall_bot || echo 'Removal failed.'; pause_menu;;
      11) repair_bot || { echo 'Repair failed; check logs.'; pause_menu; };;
      12) if [[ "$folder" == ai ]] && installed; then
            VIPER_AI_CONFIG="/etc/$svc/providers.json" VIPER_AI_GROUP="$(if [[ -n "$instance_name" ]]; then printf 'vpai-%s' "$instance_name"; else printf 'viper-ai'; fi)" "$root/.venv/bin/python" "$root/configure.py" <&3 || echo 'Provider configuration failed.'
          else echo 'Option 12 is only for Viper AI.'; fi; pause_menu;;
      0) return;;
      *) echo 'Invalid option'; pause_menu;;
    esac
  done
}
if [[ "$(readlink -f "$0")" != "$SELF" ]]; then
  install -m 0755 "$0" "$SELF"
fi
# Keep the existing manager path stable; expose the new brand as an alias.
if [[ ! -e /usr/local/bin/vipertool && ! -L /usr/local/bin/vipertool ]]; then
  ln -s "$SELF" /usr/local/bin/vipertool
fi
monitor_menu(){
  local action
  while true; do
    ui_header 'VIPER MONITOR' 'Viper Ping  /  @viperping'
    printf '  Status: %s\n' "$(ui_state "$(monitor_status)")"
    ui_item 1 'Install / upgrade (HTTPS + Caddy)'
    ui_item 2 'Open local monitor manager'
    ui_item 3 'Check dashboard and Telegram services'
    ui_item 4 'Dashboard URL'
    ui_item 0 'Back'
    read -r -p '  Select option > ' action <&3 || return 0
    case "$action" in
      1) local yes
         printf 'Installation may add or reload Caddy HTTPS configuration. Check DNS and ports first.\n'
         read -r -p 'Continue with Monitor installation/upgrade? [y/N]: ' yes <&3 || return 0
         [[ "$yes" =~ ^[Yy]$ ]] || continue
         if source_tree && bash -n "$TMP/repo/viper-monitor/install.sh"; then
           bash "$TMP/repo/viper-monitor/install.sh" <&3 || echo 'Monitor installation failed. Review output.'
         else echo 'Could not load Viper Monitor.'; fi;;
      2) if [[ -x /usr/local/bin/viper-monitor ]]; then /usr/local/bin/viper-monitor <&3 || echo 'Check monitor installation.'; else echo 'Install Monitor first (option 1).'; fi;;
      3) systemctl --no-pager status viper-monitor.service viper-monitor-telegram-bot.service viper-monitor-collector.timer || true;;
      4) /usr/local/bin/viper-monitor url || echo 'Check monitor installation.';;
      0) return 0;;
      *) continue;;
    esac
    pause_menu
  done
}
ui_init
while true; do
  render_main_menu
  read -r -p '  Select option > ' n <&3 || break
  case "$n" in
    1|2) choose "$n"; bot_menu;;
    3) choose 5; bot_menu;;
    8) if source_tree && bash -n "$TMP/repo/install.sh"; then install -m 0755 "$TMP/repo/install.sh" "$SELF" && echo 'Manager updated. Run viperbot again.' && break; fi; echo 'Manager update failed.'; pause_menu;;
    5) instances_menu;;
    4|9) monitor_menu;;
    6) show_overview;;
    7) update_all;;
    0) break;;
    *) echo 'Invalid option'; pause_menu;;
  esac
done
