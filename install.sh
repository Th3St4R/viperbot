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
  [[ -d "$TMP/repo/.git" ]] && return 0
  if ! command -v git >/dev/null; then
    apt-get update && apt-get install -y git ca-certificates || return 1
  fi
  git clone --quiet --depth 1 --branch main "$REPO" "$TMP/repo"
}
choose(){
  case "$1" in
    1) svc=viper-cloud-manager; folder=cloud-manager; admin=ADMIN_IDS; token=TELEGRAM_BOT_TOKEN;;
    2) svc=viper-exchange; folder=exchange; admin=ADMIN_ID; token=BOT_TOKEN;;
    *) return 1;;
  esac
  root=/opt/$svc; conf=/etc/$svc/bot.env; state=/var/lib/$svc
  unit=/etc/systemd/system/$svc.service
  disabled=/etc/$svc/disabled.service
}
installed(){ [[ -f "$unit" ]]; }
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
  bash "$TMP/repo/bots/$folder/install.sh" <&3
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
  source_tree || return 1
  local stage="$TMP/repo/bots/$folder" save="$TMP/old-$svc" testenv="$TMP/test-$svc" active=0 f ok=1
  local -a items
  if [[ "$folder" == cloud-manager ]]; then items=(app requirements.txt README.md)
  else items=(bot.py engine.py renderer.py requirements.txt README.md tests manage.sh); fi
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
  systemctl is-active --quiet "$svc" && active=1 || true
  systemctl stop "$svc" || return 1
  if ! backup_bot; then
    [[ $active == 0 ]] || systemctl start "$svc"
    return 1
  fi
  for f in "${items[@]}"; do
    if ! rm -rf -- "$root/$f" || ! cp -a "$stage/$f" "$root/" || ! chmod -R a+rX "$root/$f"; then ok=0; break; fi
  done
  if [[ $ok == 1 ]]; then
    (umask 022; "$root/.venv/bin/python" -m pip install --disable-pip-version-check -r "$root/requirements.txt") || ok=0
    chmod 0755 "$root" || ok=0
    chmod -R a+rX "$root/.venv" || ok=0
  fi
  if [[ $ok == 1 ]]; then
    systemctl daemon-reload && systemctl reset-failed "$svc" && systemctl start "$svc" && sleep 8 && systemctl is-active --quiet "$svc" || ok=0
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
  echo 'Updated and started; existing settings and database retained.'
}
edit_config(){
  installed && [[ -f "$conf" ]] || return 1
  local value key pattern opt
  printf '1 Telegram token\n2 Admin ID\n3 Other settings (local editor)\n'
  read -r -p 'Choose: ' opt <&3
  case "$opt" in
    1) key=$token; pattern='^[0-9]+:[A-Za-z0-9_-]+$'; read -rs -p 'New token: ' value <&3; echo;;
    2) key=$admin; pattern='^[1-9][0-9]*$'
       [[ "$folder" != cloud-manager ]] || pattern='^[1-9][0-9]*(,[1-9][0-9]*)*$'
       read -r -p 'New numeric ID(s): ' value <&3;;
    3) "${EDITOR:-nano}" "$conf" <&3 || return 1; chmod 600 "$conf"; systemctl restart "$svc"; return;;
    *) return 0;;
  esac
  [[ "$value" =~ $pattern ]] || { echo 'Invalid format.'; return 1; }
  printf '%s\n' "$value" | python3 -c 'import sys,os,tempfile
p,k=sys.argv[1:]; v=sys.stdin.readline().rstrip("\n")
with open(p) as f: lines=f.read().splitlines()
lines=[s for s in lines if s.split("=",1)[0].strip()!=k]
fd,t=tempfile.mkstemp(dir=os.path.dirname(p))
with os.fdopen(fd,"w") as f: f.write("\n".join(lines+[k+"="+v])+"\n")
os.chmod(t,0o600); os.replace(t,p)' "$conf" "$key" || return 1
  unset value
  systemctl restart "$svc"
}
uninstall_bot(){
  installed || return 1
  local yes
  echo 'Removes the service; keeps source, credentials and database. Install can restore it.'
  read -r -p "Type REMOVE to confirm $svc: " yes <&3
  [[ "$yes" == REMOVE ]] || return 0
  [[ -d "/etc/$svc" ]] || return 1
  systemctl disable --now "$svc" || return 1
  install -m 600 "$unit" "$disabled" && rm -f "$unit" && systemctl daemon-reload || return 1
  echo 'Service removed; data retained.'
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
  echo 'Repairing application permissions and restarting service; configuration/database are untouched.'
  chmod 0755 "$root" || return 1
  chmod -R a+rX "$root/.venv" || return 1
  if [[ "$folder" == cloud-manager ]]; then
    chmod -R a+rX "$root/app" || return 1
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
    printf '\n--- %s | %s ---\n' "$svc" "$(status_line)"
    printf '1 Install / restore\n2 Update\n3 Start\n4 Stop\n5 Restart\n6 Status\n7 Logs\n8 Change configuration\n9 Backup\n10 Uninstall (keep data)\n11 Repair / recover service\n0 Back\n'
    read -r -p 'Choose: ' action <&3 || return
    case "$action" in
      1) install_bot || echo 'Install failed; inspect output.';;
      2) update_bot || echo 'Update failed; inspect output.';;
      3) systemctl enable --now "$svc" || true;;
      4) systemctl stop "$svc" || true;;
      5) systemctl restart "$svc" || true;;
      6) systemctl status "$svc" --no-pager || true; pause_menu;;
      7) show_logs;;
      8) edit_config || echo 'Configuration action failed.';;
      9) if installed; then
           was=0; systemctl is-active --quiet "$svc" && was=1 || true
           if systemctl stop "$svc"; then backup_bot || echo 'Backup failed'; fi
           [[ $was == 0 ]] || systemctl start "$svc" || true
         else echo 'Not installed'; fi;;
      10) uninstall_bot || echo 'Removal failed.';;
      11) repair_bot || { echo 'Repair failed; check logs.'; pause_menu; };;
      0) return;;
      *) echo 'Invalid option';;
    esac
  done
}
if [[ "$(readlink -f "$0")" != "$SELF" ]]; then
  install -m 0755 "$0" "$SELF"
fi
while true; do
  printf '\n========================================\n          VIPERBOT | BOT MANAGER\n========================================\n'
  choose 1; printf '1) Cloud Manager  [%s]\n' "$(status_line)"
  choose 2; printf '2) Viper Exchange [%s]\n' "$(status_line)"
  printf '3) Install both (separate bot tokens)\n4) Update manager menu\n0) Exit\n'
  read -r -p 'Choose: ' n <&3 || break
  case "$n" in
    1|2) choose "$n"; bot_menu;;
    3) for b in 1 2; do choose "$b"; install_bot || echo "Installation failed: $svc"; done;;
    4) if source_tree && bash -n "$TMP/repo/install.sh"; then install -m 0755 "$TMP/repo/install.sh" "$SELF"; echo 'Manager updated. Run viperbot again.'; break; fi;;
    0) break;;
    *) echo 'Invalid option';;
  esac
done
