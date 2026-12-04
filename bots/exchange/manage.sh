#!/usr/bin/env bash
set -Eeuo pipefail
[[ $EUID -eq 0 ]] || { echo 'Use sudo viperexchange'; exit 1; }
root=/opt/viper-exchange
svc=viper-exchange
backup(){
  install -d -m 700 /var/backups/viper-exchange
  systemctl stop "$svc"
  trap 'systemctl start "$svc"' RETURN
  tar -czf "/var/backups/viper-exchange/$(date +%Y%m%d-%H%M%S).tar.gz" -C / etc/viper-exchange var/lib/viper-exchange
  chmod 600 /var/backups/viper-exchange/*.tar.gz
  systemctl start "$svc"
  trap - RETURN
}
while true; do
  printf '\nVIPER EXCHANGE\n1 Start\n2 Stop\n3 Restart\n4 Status\n5 Logs\n6 Update\n7 Backup\n8 Edit configuration\n9 Uninstall (preserve data)\n0 Exit\n'
  read -rp 'Choose: ' n
  case "$n" in
    1) systemctl start "$svc";;
    2) systemctl stop "$svc";;
    3) systemctl restart "$svc";;
    4) systemctl status "$svc" --no-pager || true;;
    5) journalctl -u "$svc" -n 100 --no-pager;;
    6) backup; cd "$root"; old=$(git rev-parse HEAD); git pull --ff-only
       if ! (.venv/bin/pip install -r requirements.txt && .venv/bin/python -m unittest discover -s tests); then
          git reset --hard "$old"; .venv/bin/pip install -r requirements.txt; echo 'Update rolled back'
       fi
       install -m 755 manage.sh /usr/local/bin/viperexchange; systemctl restart "$svc";;
    7) backup; echo 'Backup saved under /var/backups/viper-exchange';;
    8) "${EDITOR:-nano}" /etc/viper-exchange/bot.env; systemctl restart "$svc";;
    9) read -rp 'Type REMOVE: ' yes; [[ "$yes" == REMOVE ]] || continue
       systemctl disable --now "$svc"; rm -f /etc/systemd/system/viper-exchange.service /usr/local/bin/viperexchange; systemctl daemon-reload; exit 0;;
    0) exit 0;;
  esac
done
