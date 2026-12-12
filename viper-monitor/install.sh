#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
VERSION="4.0.3"

INSTALL_DIR="/opt/viper-monitor"
CONFIG_DIR="/etc/viper-monitor"
STATE_DIR="/var/lib/viper-monitor"
LOG_DIR="/var/log/viper-monitor"
SERVICE="viper-monitor"

if [[ $EUID -ne 0 ]]; then echo "Run as root: sudo bash install.sh" >&2; exit 1; fi
# Support both a local extracted project and the documented remote `bash -c` bootstrap.
# BASH_SOURCE[0] can be empty in bash -c, so never expand it under `set -u` without a default.
SCRIPT_SOURCE="${BASH_SOURCE[0]-}"
SCRIPT_DIR=""
if [[ -n "$SCRIPT_SOURCE" && -f "$SCRIPT_SOURCE" ]]; then
  SCRIPT_DIR="$(cd -- "$(dirname -- "$SCRIPT_SOURCE")" && pwd)"
elif [[ -f "$PWD/app/main.py" && -f "$PWD/install.sh" ]]; then
  SCRIPT_DIR="$PWD"
fi
[[ -f "$SCRIPT_DIR/app/main.py" ]] || { echo "Install from vipertool > 4"; exit 1; }
EXISTING_INSTALL=0
if [[ -e "$INSTALL_DIR/current" || -L "$INSTALL_DIR/current" ]]; then
  EXISTING_INSTALL=1
  if [[ -f "$INSTALL_DIR/current/VERSION" && "$(cat "$INSTALL_DIR/current/VERSION")" == "$VERSION" ]]; then
    echo "This exact version is already installed. Use the updater or a newer release; refusing an in-place overwrite." >&2
    exit 1
  fi
  echo "Existing viper-monitor installation detected. Installing a new release while preserving config and state."
  # Create a protected rollback snapshot before touching code, packages or service settings.
  [[ -s "$CONFIG_DIR/config.json" && -s "$CONFIG_DIR/environment" && -s "$STATE_DIR/install-mode" ]] || {
    echo "Existing install metadata is incomplete; refusing upgrade before making changes." >&2; exit 1;
  }
  install -d -m 0700 /var/backups/viper-monitor
  UPGRADE_BACKUP="/var/backups/viper-monitor/viper-monitor-pre-v${VERSION}-$(date +%Y%m%d-%H%M%S).tar.gz"
  backup_items=()
  [[ -d "$CONFIG_DIR" ]] && backup_items+=("etc/viper-monitor")
  [[ -d "$STATE_DIR" ]] && backup_items+=("var/lib/viper-monitor")
  tar -czf "$UPGRADE_BACKUP" -C / "${backup_items[@]}" || { rm -f "$UPGRADE_BACKUP"; echo "Could not back up current config/state; refusing upgrade." >&2; exit 1; }
  chmod 0600 "$UPGRADE_BACKUP"
  echo "Protected pre-upgrade backup created: $UPGRADE_BACKUP"
fi

say(){ printf '\n\033[1;36m[viper-monitor]\033[0m %s\n' "$*"; }
fail(){ echo "ERROR: $*" >&2; exit 1; }
command -v apt-get >/dev/null || fail "This installer currently supports Debian/Ubuntu (apt)."
# Install the locally hosted Persian UI font (no runtime Google Fonts dependency).
apt-get update -qq || true
DEBIAN_FRONTEND=noninteractive apt-get install -y -qq fonts-vazirmatn >/dev/null 2>&1 || true

PUBLIC_IP=""
DOMAIN=""
APP_PORT=""
APP_BIND_HOST=""

if (( EXISTING_INSTALL )); then
  # Safe upgrade mode: refuse to guess any connection setting. Preserve the
  # existing transport, port, domain/IP, URL path, credentials and state.
  [[ -s "$CONFIG_DIR/config.json" ]] || fail "Existing install detected but config is missing; refusing unsafe upgrade."
  [[ -s "$CONFIG_DIR/environment" ]] || fail "Existing install detected but environment is missing; refusing to change the panel port."
  [[ -s "$STATE_DIR/install-mode" ]] || fail "Existing install detected but install-mode metadata is missing; refusing to guess HTTP/HTTPS settings."
  MODE="$(sed -n 's/^MODE=//p' "$STATE_DIR/install-mode" | head -n1)"
  APP_PORT="$(sed -n 's/^IDM_APP_PORT=//p' "$CONFIG_DIR/environment" | head -n1)"
  APP_BIND_HOST="$(sed -n 's/^IDM_BIND_HOST=//p' "$CONFIG_DIR/environment" | head -n1)"
  DOMAIN="$(sed -n 's/^DOMAIN=//p' "$STATE_DIR/install-mode" | head -n1)"
  PUBLIC_IP="$(sed -n 's/^PUBLIC_IP=//p' "$STATE_DIR/install-mode" | head -n1)"
  [[ "$MODE" == "http" || "$MODE" == "https" ]] || fail "Existing transport is unknown; no settings were changed."
  [[ "$APP_PORT" =~ ^[0-9]{1,5}$ ]] && (( APP_PORT >= 1 && APP_PORT <= 65535 )) || fail "Existing panel port is invalid; no settings were changed."
  [[ "$APP_BIND_HOST" == "0.0.0.0" || "$APP_BIND_HOST" == "127.0.0.1" ]] || fail "Existing bind address is unknown; no settings were changed."
  if [[ "$MODE" == "https" ]]; then
    [[ -n "$DOMAIN" && -s /etc/caddy/Caddyfile ]] || fail "Existing HTTPS configuration is incomplete; no settings were changed."
  else
    [[ -n "$PUBLIC_IP" ]] || PUBLIC_IP="$(hostname -I | awk '{print $1}')"
  fi
  [[ "$MODE" == https && "$APP_BIND_HOST" == 127.0.0.1 ]] || fail "Only loopback with TLS is supported."
  say "Safe upgrade: preserving ${MODE^^}, port ${APP_PORT}, bind ${APP_BIND_HOST}, domain/IP, credentials, URL path and state."
else
  MODE="https"
fi

if [[ "$MODE" == "https" && $EXISTING_INSTALL -eq 0 ]]; then
  if ! systemctl is-active --quiet caddy; then
    command -v ss >/dev/null || fail "Install iproute2 to verify listener availability."
    listeners="$(ss -H -ltn '( sport = :80 or sport = :443 )')" || fail "Cannot inspect web ports."
    [[ -z "$listeners" ]] || fail "Port 80 or 443 is already in use. Existing services left intact."
  fi
  read -r -p "Domain (e.g. monitor.example.com): " DOMAIN
  DOMAIN="${DOMAIN,,}"
  [[ "$DOMAIN" =~ ^[a-z0-9]([a-z0-9.-]*[a-z0-9])?$ ]] || fail "Invalid domain format."
  [[ "$DOMAIN" == *.* && "$DOMAIN" != *..* ]] || fail "Enter a fully qualified domain."
  say "Checking DNS A/AAAA records and public address..."
  PUBLIC_IP="$(curl -4fsS --max-time 5 https://api.ipify.org 2>/dev/null || true)"
  if [[ -z "$PUBLIC_IP" ]]; then PUBLIC_IP="$(curl -6fsS --max-time 5 https://api64.ipify.org 2>/dev/null || true)"; fi
  [[ -n "$PUBLIC_IP" ]] || fail "Could not detect public IP. Check outbound internet/DNS and retry."
  DNS_IPS="$(getent ahosts "$DOMAIN" 2>/dev/null | awk '{print $1}' | sort -u || true)"
  [[ -n "$DNS_IPS" ]] || fail "No DNS A/AAAA result for $DOMAIN. Configure DNS and retry."
  if ! grep -Fxq "$PUBLIC_IP" <<<"$DNS_IPS"; then
    echo "Domain DNS does not resolve to detected server IP ($PUBLIC_IP). Found:"; echo "$DNS_IPS"
    fail "Point the domain A/AAAA record to this server before requesting TLS."
  fi
  say "DNS check passed for $DOMAIN -> $PUBLIC_IP"
elif [[ "$MODE" == "http" && $EXISTING_INSTALL -eq 0 ]]; then
  PUBLIC_IP="$(curl -4fsS --max-time 5 https://api.ipify.org 2>/dev/null || true)"
  [[ -n "$PUBLIC_IP" ]] || PUBLIC_IP="$(hostname -I | awk '{print $1}')"
  [[ -n "$PUBLIC_IP" ]] || fail "Could not detect an IP address."
fi

say "Installing system dependencies"
export DEBIAN_FRONTEND=noninteractive
# Repair the Caddy repository key/source before apt update. Older installer versions
# could leave a source entry without signed-by, producing NO_PUBKEY ABA1F9B8875A6661.
if [[ "$MODE" == "https" && ! -x "$(command -v caddy 2>/dev/null || true)" ]]; then
  if [[ "$MODE" == "https" ]]; then
    apt-get install -y ca-certificates curl gnupg debian-keyring debian-archive-keyring apt-transport-https || fail "Could not install repository prerequisites."
    install -d -m 0755 /usr/share/keyrings /etc/apt/sources.list.d /etc/caddy
    key_file="$(mktemp)"
    trap 'rm -f -- "$key_file"' EXIT
    if curl -fsSL --retry 3 https://dl.cloudsmith.io/public/caddy/stable/gpg.key -o "$key_file"; then
      gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg "$key_file" || fail "Could not install Caddy repository key."
      chmod 0644 /usr/share/keyrings/caddy-stable-archive-keyring.gpg
      printf '%s\n' 'deb [signed-by=/usr/share/keyrings/caddy-stable-archive-keyring.gpg] https://dl.cloudsmith.io/public/caddy/stable/deb/debian any-version main' > /etc/apt/sources.list.d/caddy-stable.list
    else
      echo "WARNING: Could not retrieve Caddy signing key; will continue without changing other repositories."
    fi
  fi
fi
if ! apt-get update; then
  echo "WARNING: apt-get update failed. Checking whether required packages are already installed."
fi
apt-get install -y python3 python3-venv python3-pip curl ca-certificates openssl dnsutils sudo || fail "Required Python/system packages could not be installed."
if [[ "$MODE" == "https" ]] && ! command -v caddy >/dev/null 2>&1; then
  if ! apt-get install -y caddy; then
    echo "WARNING: Caddy installation failed. App files will still be installed, but the HTTPS proxy will be unavailable until Caddy is fixed."
  fi
fi

say "Preparing isolated service account and directories"
if ! id viper-monitor >/dev/null 2>&1; then useradd --system --home-dir /var/lib/viper-monitor --shell /usr/sbin/nologin viper-monitor; fi
install -d -o root -g root -m 0755 "$INSTALL_DIR" "$INSTALL_DIR/releases" "$INSTALL_DIR/releases/$VERSION"
install -d -o root -g viper-monitor -m 0750 "$CONFIG_DIR"
install -d -o viper-monitor -g viper-monitor -m 0750 "$STATE_DIR" "$LOG_DIR"
cp -a "$SCRIPT_DIR/." "$INSTALL_DIR/releases/$VERSION/"
chown -R root:root "$INSTALL_DIR/releases/$VERSION"
ln -s "$INSTALL_DIR/releases/$VERSION" "$INSTALL_DIR/current.new"
mv -Tf "$INSTALL_DIR/current.new" "$INSTALL_DIR/current"
if [[ -f /usr/share/fonts/truetype/vazirmatn/Vazirmatn-Regular.ttf ]]; then install -d -m 0755 "$INSTALL_DIR/current/static/fonts"; install -m 0644 /usr/share/fonts/truetype/vazirmatn/Vazirmatn-Regular.ttf "$INSTALL_DIR/current/static/fonts/Vazirmatn-Regular.ttf"; fi
python3 -m venv "$INSTALL_DIR/venv"
"$INSTALL_DIR/venv/bin/pip" install --disable-pip-version-check --no-cache-dir -r "$INSTALL_DIR/current/requirements.txt"
# The installer uses umask 077, so pip-created venv executables can otherwise
# become inaccessible to the unprivileged systemd service account. Normalize
# venv permissions explicitly while keeping the environment root-owned.
chown -R root:viper-monitor "$INSTALL_DIR/venv"
find "$INSTALL_DIR/venv" -type d -exec chmod 0750 {} +
find "$INSTALL_DIR/venv" -type f -perm /111 -exec chmod 0750 {} +
find "$INSTALL_DIR/venv" -type f ! -perm /111 -exec chmod 0640 {} +
# Confirm the service account can execute Python and Uvicorn before configuring systemd.
if ! runuser -u viper-monitor -- "$INSTALL_DIR/venv/bin/python" -c 'import fastapi, uvicorn' >/dev/null 2>&1; then
  echo "WARNING: venv dependency/permission check failed; attempting repair and reinstall."
  runuser -u viper-monitor -- "$INSTALL_DIR/venv/bin/python" -m pip install --disable-pip-version-check --no-cache-dir -r "$INSTALL_DIR/current/requirements.txt" || true
  chown -R root:viper-monitor "$INSTALL_DIR/venv"
  find "$INSTALL_DIR/venv" -type d -exec chmod 0750 {} +
  find "$INSTALL_DIR/venv" -type f -perm /111 -exec chmod 0750 {} +
  find "$INSTALL_DIR/venv" -type f ! -perm /111 -exec chmod 0640 {} +
fi
if ! runuser -u viper-monitor -- "$INSTALL_DIR/venv/bin/python" -c 'import fastapi, uvicorn' >/dev/null 2>&1; then
  echo "WARNING: Python dependencies still cannot be executed as viper-monitor; installation will continue with diagnostics."
fi

# Pick a random high port by testing an actual bind, then reserve it for localhost.
find_free_port() {
  python3 - "$1" <<'PYPORT'
import socket,sys,random
host=sys.argv[1]
ports=list(range(20000,45001)); random.shuffle(ports)
for p in ports:
    s=socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind((host,p)); print(p); break
    except OSError:
        pass
    finally:
        s.close()
else:
    raise SystemExit(1)
PYPORT
}
if (( EXISTING_INSTALL == 0 )); then
  if [[ "$MODE" == "http" ]]; then
    APP_PORT="$(find_free_port 0.0.0.0)" || fail "No free HTTP application port found in 20000-45000. Existing services were not stopped."
    APP_BIND_HOST="0.0.0.0"
  else
    APP_PORT="$(find_free_port 127.0.0.1)" || fail "No free local application port found in 20000-45000. Existing services were not stopped."
    APP_BIND_HOST="127.0.0.1"
  fi
fi
SESSION_SECRET="$(openssl rand -hex 48)"
HTTPS_COOKIE_VALUE="$([[ "$MODE" == "https" ]] && echo 1 || echo 0)"
if (( EXISTING_INSTALL )); then
  # Keep the existing cookie/security mode exactly as configured.
  existing_cookie="$(sed -n 's/^IDM_HTTPS_COOKIE=//p' "$CONFIG_DIR/environment" | head -n1)"
  [[ "$existing_cookie" == "0" || "$existing_cookie" == "1" ]] || fail "Existing cookie security setting is invalid; no settings were changed."
  HTTPS_COOKIE_VALUE="$existing_cookie"
fi
INITIAL_PASSWORD=""
INITIAL_USERNAME=""
if [[ -s "$CONFIG_DIR/config.json" ]]; then
  # Existing installation: preserve credentials and never print a newly generated fake password.
  ADMIN_HASH="$(python3 - "$CONFIG_DIR/config.json" <<'PY'
import json,sys
try:
    cfg=json.load(open(sys.argv[1]))
    print(cfg.get('admin_hash',''))
except Exception:
    print('')
PY
)"
  [[ -n "$ADMIN_HASH" ]] || fail "Existing config has no valid admin password hash; refusing to overwrite credentials. Back up /etc/viper-monitor/config.json and repair it first."
else
  # Fresh install: random five-digit account ID and 24-character mixed-class password.
  INITIAL_USERNAME="$(python3 - <<'PY'
import secrets
print(secrets.randbelow(90000) + 10000)
PY
)"
  INITIAL_PASSWORD="$(python3 - <<'PY'
import secrets
lower='abcdefghijkmnopqrstuvwxyz'; upper='ABCDEFGHJKLMNPQRSTUVWXYZ'; digits='23456789'; special='!@#$%^&*()-_=+[]{}.?'
chars=[secrets.choice(lower),secrets.choice(upper),secrets.choice(digits),secrets.choice(special)]
chars += [secrets.choice(lower+upper+digits+special) for _ in range(20)]
secrets.SystemRandom().shuffle(chars)
print(''.join(chars))
PY
)"
  ADMIN_HASH="$(python3 - 3<<<"$INITIAL_PASSWORD" <<'PY'
import hashlib,secrets,os
p=os.fdopen(3).read().rstrip("\n").encode(); salt=secrets.token_bytes(16); n=32768; r=8; parallel=1
d=hashlib.scrypt(p,salt=salt,n=n,r=r,p=parallel,dklen=32,maxmem=512*1024*1024)
print(f'scrypt${n}${r}${parallel}${salt.hex()}${d.hex()}')
PY
)"
fi

if [[ "$MODE" == "https" ]]; then HOSTS="\"$DOMAIN\",\"localhost\",\"127.0.0.1\""; else HOSTS="\"$PUBLIC_IP\",\"localhost\",\"127.0.0.1\""; fi
IDM_INITIAL_USERNAME="$INITIAL_USERNAME" python3 - "$CONFIG_DIR/config.json" "$VERSION" "$HOSTS" 3<<<"$SESSION_SECRET" 4<<<"$ADMIN_HASH" <<'PY'
import json,sys,os,tempfile
path,version,hosts=sys.argv[1:]
secret=os.fdopen(3).read().strip()
pwhash=os.fdopen(4).read().strip()
allowed=[x.strip().strip('"') for x in hosts.split(',')]
if os.path.exists(path):
    with open(path) as f: cfg=json.load(f)
    cfg['version']=version
    cfg['allowed_hosts']=sorted(set((cfg.get('allowed_hosts') or []) + allowed))
    cfg.setdefault('panel_path','/')
else:
    username=os.environ.get('IDM_INITIAL_USERNAME','')
    if not username: raise SystemExit('Initial admin username was not generated; refusing insecure default credentials.')
    cfg={"version":version,"session_secret":secret,"admin_user":username,"admin_hash":pwhash,"allowed_hosts":allowed,"panel_path":"/"}
fd,tmp=tempfile.mkstemp(prefix='.config-',dir=os.path.dirname(path))
with os.fdopen(fd,'w') as f:
    json.dump(cfg,f,indent=2); f.write('\n')
os.chmod(tmp,0o640); os.replace(tmp,path)
PY
chmod 0640 "$CONFIG_DIR/config.json"; chown root:viper-monitor "$CONFIG_DIR/config.json"
ENV_TMP="$(mktemp "$CONFIG_DIR/.environment.XXXXXX")"
{
  printf 'IDM_APP_PORT=%s\n' "$APP_PORT"
  printf 'IDM_BIND_HOST=%s\n' "$APP_BIND_HOST"
  printf 'IDM_HTTPS_COOKIE=%s\n' "$HTTPS_COOKIE_VALUE"
  printf 'VIPER_MONITOR_CONFIG=%s\n' "$CONFIG_DIR/config.json"
  # Retain any deployment-specific environment entries not managed by this installer.
  if (( EXISTING_INSTALL )) && [[ -r "$CONFIG_DIR/environment" ]]; then
    grep -Ev '^(IDM_APP_PORT|IDM_BIND_HOST|IDM_HTTPS_COOKIE|VIPER_MONITOR_CONFIG)=' "$CONFIG_DIR/environment" || true
  fi
} > "$ENV_TMP"
chmod 0640 "$ENV_TMP"; chown root:viper-monitor "$ENV_TMP"; mv "$ENV_TMP" "$CONFIG_DIR/environment"

CADDY_START_OK=1
if [[ "$MODE" == "https" ]]; then
  install -d -m 0755 /etc/caddy
  if ! command -v caddy >/dev/null 2>&1; then CADDY_START_OK=0; echo "WARNING: Caddy is unavailable; HTTPS proxy cannot be activated."; fi
  if (( EXISTING_INSTALL )); then
    # Keep the active reverse-proxy configuration byte-for-byte on upgrades.
    if ! command -v caddy >/dev/null 2>&1 || ! caddy validate --config /etc/caddy/Caddyfile; then
      CADDY_START_OK=0
      echo "WARNING: Existing Caddy config did not validate; it was not rewritten."
    fi
  elif [[ -s /etc/caddy/Caddyfile ]]; then
    CADDY_BACKUP="/etc/caddy/Caddyfile.viper-monitor-backup.$(date +%s)"
    cp -a /etc/caddy/Caddyfile "$CADDY_BACKUP"
    cat >> /etc/caddy/Caddyfile <<EOF

# viper-monitor v$VERSION
$DOMAIN {
    encode zstd gzip
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options "nosniff"
        Referrer-Policy "no-referrer"
        X-Frame-Options "DENY"
        -Server
    }
    reverse_proxy 127.0.0.1:$APP_PORT
}
EOF
  else
    cat > /etc/caddy/Caddyfile <<EOF
$DOMAIN {
    encode zstd gzip
    header {
        Strict-Transport-Security "max-age=31536000; includeSubDomains"
        X-Content-Type-Options "nosniff"
        Referrer-Policy "no-referrer"
        X-Frame-Options "DENY"
        -Server
    }
    reverse_proxy 127.0.0.1:$APP_PORT
}
EOF
  fi
  if ! command -v caddy >/dev/null 2>&1 || ! caddy validate --config /etc/caddy/Caddyfile; then
    CADDY_START_OK=0
    echo "WARNING: Caddy configuration validation failed. Continuing installation; see final diagnostics."
  fi
fi
# Ensure the unprivileged service account can traverse and read the app tree.
chmod 0755 "$INSTALL_DIR" "$INSTALL_DIR/releases" "$INSTALL_DIR/releases/$VERSION"
find "$INSTALL_DIR/releases/$VERSION" -type d -exec chmod 0755 {} +
find "$INSTALL_DIR/releases/$VERSION" -type f -exec chmod 0644 {} +
install -m 0644 "$INSTALL_DIR/current/systemd/viper-monitor.service" /etc/systemd/system/viper-monitor.service
install -m 0644 "$INSTALL_DIR/current/systemd/viper-monitor-telegram-bot.service" /etc/systemd/system/viper-monitor-telegram-bot.service
install -m 0644 "$INSTALL_DIR/current/systemd/viper-monitor-collector.service" /etc/systemd/system/viper-monitor-collector.service
install -m 0644 "$INSTALL_DIR/current/systemd/viper-monitor-collector.timer" /etc/systemd/system/viper-monitor-collector.timer
install -d -o viper-monitor -g viper-monitor -m 0700 "$STATE_DIR"
if [[ ! -e "$STATE_DIR/telegram-bot.json" ]]; then install -o viper-monitor -g viper-monitor -m 0600 /dev/null "$STATE_DIR/telegram-bot.json"; fi
# Install a fixed root-owned updater. The web process can invoke only the `apply` action.
install -o root -g root -m 0750 "$INSTALL_DIR/current/scripts/viper-monitor-update" /usr/local/sbin/viper-monitor-update

# Narrowly scoped helper for authenticated in-panel port changes. The web process
# may invoke only this root-owned script with one validated high-port argument.
cat > /usr/local/sbin/viper-monitor-set-port <<'PORTHELPER'
#!/usr/bin/env bash
set -Eeuo pipefail
[[ $# -eq 1 && "$1" =~ ^[0-9]{5}$ ]] || { echo "invalid port" >&2; exit 2; }
PORT="$1"
(( PORT >= 20000 && PORT <= 60000 )) || { echo "port out of range" >&2; exit 2; }
ENV_FILE="/etc/viper-monitor/environment"
[[ -f "$ENV_FILE" ]] || exit 3
OLD_PORT="$(sed -n 's/^IDM_APP_PORT=//p' "$ENV_FILE" | head -n1)"
[[ "$OLD_PORT" =~ ^[0-9]+$ ]] || exit 4
if [[ "$PORT" != "$OLD_PORT" ]] && ss -ltnH | awk '{print $4}' | grep -Eq "(:|\\.)${PORT}$"; then
  echo "port is already in use" >&2; exit 5
fi
TMP="$(mktemp /etc/viper-monitor/.environment.XXXXXX)"
awk -v p="$PORT" 'BEGIN{done=0} /^IDM_APP_PORT=/{print "IDM_APP_PORT=" p;done=1;next} {print} END{if(!done)print "IDM_APP_PORT=" p}' "$ENV_FILE" > "$TMP"
chown root:viper-monitor "$TMP"; chmod 0640 "$TMP"; mv "$TMP" "$ENV_FILE"
# If Caddy proxies to the previous local application port, update that upstream too.
if [[ -f /etc/caddy/Caddyfile && "$OLD_PORT" != "$PORT" ]]; then
  sed -i -E "s/(reverse_proxy[[:space:]]+127\\.0\\.0\\.1:)${OLD_PORT}([[:space:]]*)/\\1${PORT}\\2/g" /etc/caddy/Caddyfile
  if command -v caddy >/dev/null 2>&1 && caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1; then systemctl reload caddy || true; fi
fi
systemd-run --quiet --on-active=3s /usr/bin/systemctl restart viper-monitor
PORTHELPER
chmod 0750 /usr/local/sbin/viper-monitor-set-port
chown root:root /usr/local/sbin/viper-monitor-set-port
getent group viper-control >/dev/null || groupadd --system viper-control
install -o root -g root -m 0700 "$INSTALL_DIR/current/scripts/viper-monitor-ops" /usr/local/sbin/viper-monitor-ops
for control_unit in viper-monitor-control.socket viper-monitor-control@.service; do
  install -m 0644 "$INSTALL_DIR/current/systemd/$control_unit" "/etc/systemd/system/$control_unit"
done
if systemctl cat viper-monitor-auto-reboot.timer >/dev/null 2>&1; then
  systemctl disable --now viper-monitor-auto-reboot.timer
fi
systemctl daemon-reload
systemctl enable --now viper-monitor-control.socket || fail "Could not start control socket"
APP_START_OK=1
systemctl enable viper-monitor >/dev/null 2>&1 || APP_START_OK=0
systemctl enable viper-monitor-telegram-bot >/dev/null 2>&1 || APP_START_OK=0
systemctl enable --now viper-monitor-collector.timer >/dev/null 2>&1 || APP_START_OK=0
# Reboot watchdog deliberately not enabled.
systemctl restart viper-monitor-telegram-bot >/dev/null 2>&1 || APP_START_OK=0
systemctl restart viper-monitor >/dev/null 2>&1 || APP_START_OK=0
if [[ "$MODE" == "https" ]]; then
  systemctl enable caddy >/dev/null 2>&1 || CADDY_START_OK=0
  if ! systemctl reload caddy >/dev/null 2>&1; then systemctl restart caddy >/dev/null 2>&1 || CADDY_START_OK=0; fi
fi

say "Waiting for application health check (installation continues even if it fails)"
HEALTH_OK=0
for attempt in $(seq 1 30); do
  if curl -fsS --connect-timeout 1 --max-time 2 "http://127.0.0.1:$APP_PORT/healthz" >/dev/null 2>&1; then HEALTH_OK=1; break; fi
  sleep 1
  if (( attempt == 10 )); then systemctl restart viper-monitor >/dev/null 2>&1 || true; fi
done
if (( HEALTH_OK == 0 )); then
  APP_START_OK=0
  echo "WARNING: health check failed on port $APP_PORT. Continuing installation and collecting diagnostics at the end."
fi

if [[ "$MODE" == "http" ]]; then
  # HTTP mode serves Uvicorn directly on its preserved dedicated port.
  HTTP_PORT="$APP_PORT"
  CADDY_START_OK=1
  PANEL_URL="http://$PUBLIC_IP:$HTTP_PORT/"
  if (( EXISTING_INSTALL == 0 )); then
    printf 'MODE=http\nPUBLIC_IP=%s\nHTTP_PORT=%s\n' "$PUBLIC_IP" "$HTTP_PORT" > "$STATE_DIR/install-mode"
  fi
else
  PANEL_URL="https://$DOMAIN/"
  if (( EXISTING_INSTALL == 0 )); then
    printf 'MODE=https\nDOMAIN=%s\nPUBLIC_IP=%s\n' "$DOMAIN" "$PUBLIC_IP" > "$STATE_DIR/install-mode"
  fi
fi
chmod 0600 "$STATE_DIR/install-mode"; chown viper-monitor:viper-monitor "$STATE_DIR/install-mode"

cat > /usr/local/bin/viper-monitor <<'CLI'
#!/usr/bin/env bash
set -uo pipefail
CONFIG=/etc/viper-monitor/config.json
ENV_FILE=/etc/viper-monitor/environment
STATE=/var/lib/viper-monitor/install-mode
VERSION="4.0.3"

pause(){ read -r -p 'Press Enter to continue...' _ || true; }
line(){ printf '%s\n' '------------------------------------------------------------'; }
update_check(){
  local cache=/var/lib/viper-monitor/latest-version-cache latest cached_at now
  now=$(date +%s); cached_at=0; latest=''
  if [[ -r "$cache" ]]; then read -r cached_at latest < "$cache" || true; fi
  if [[ ! "$cached_at" =~ ^[0-9]+$ ]] || (( now-cached_at > 900 )) || [[ ! "$latest" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
    latest=$(curl -fsSL --connect-timeout 2 --max-time 4 -H 'Accept: application/vnd.github+json' -H 'User-Agent: viper-monitor-CLI/4.0.3' "https://api.github.com/repos/Th3St4R/viperbot/releases/latest" 2>/dev/null | python3 -c 'import json,sys; print(str(json.load(sys.stdin).get("tag_name", "")).lstrip("v"))' 2>/dev/null || true)
    if [[ "$latest" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then printf '%s %s\n' "$now" "$latest" > "$cache" 2>/dev/null || true; else latest=''; fi
  fi
  if [[ "$latest" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]] && [[ "$(printf '%s\n%s\n' "$VERSION" "$latest" | sort -V | tail -1)" == "$latest" ]] && [[ "$latest" != "$VERSION" ]]; then
    printf '\033[1;33m  Update available: current v%s → latest v%s\033[0m\n' "$VERSION" "$latest"
  elif [[ -n "$latest" ]]; then printf '  Version status: v%s is up to date\n' "$VERSION"; fi
}
banner(){
  clear 2>/dev/null || true
  printf '\033[1;35m'
  cat <<'ART'
  ██╗██████╗  ██████╗ ███╗   ██╗████████╗
  ██║██╔══██╗██╔═══██╗████╗  ██║╚══██╔══╝
  ██║██║  ██║██║   ██║██╔██╗ ██║   ██║
  ██║██║  ██║██║   ██║██║╚██╗██║   ██║
  ██║██████╔╝╚██████╔╝██║ ╚████║   ██║
  ╚═╝╚═════╝  ╚═════╝ ╚═╝  ╚═══╝   ╚═╝
ART
  printf '\033[0m'
  echo "  Viper Ping | Viper Monitor v${VERSION}"
  update_check
  line
}
get_url(){
  if [[ -r "$STATE" ]]; then
    # This file is installer-owned and root-owned; source it only as root.
    . "$STATE"
    if [[ "${MODE:-}" == https && -n "${DOMAIN:-}" ]]; then echo "https://${DOMAIN}/"
    elif [[ -n "${PUBLIC_IP:-}" && "${HTTP_PORT:-0}" != "0" ]]; then echo "http://${PUBLIC_IP}:${HTTP_PORT}/"
    else echo "Panel URL is not configured"; fi
  else echo "Install metadata unavailable"; fi
}
svc_status(){
  systemctl is-active --quiet viper-monitor && echo "Web application: ACTIVE" || echo "Web application: INACTIVE"
  systemctl is-enabled --quiet viper-monitor && echo "Autostart: enabled" || echo "Autostart: disabled"
  [[ -r "$ENV_FILE" ]] && grep -E '^IDM_(BIND_HOST|APP_PORT)=' "$ENV_FILE" || true
  if [[ -r "$STATE" ]] && grep -q '^MODE=https$' "$STATE"; then
    systemctl is-active --quiet caddy && echo "HTTPS proxy: ACTIVE" || echo "HTTPS proxy: INACTIVE"
  fi
  if command -v free >/dev/null; then free -h | head -2; fi
  if command -v df >/dev/null; then df -h / | tail -1; fi
}
traffic(){
  echo "Network byte counters (since boot):"
  if [[ -r /proc/net/dev ]]; then
    awk -F'[: ]+' 'NR>2 {gsub(/^[ \t]+|[ \t]+$/,"",$1); if($1!="" && $1!="lo") printf "%-16s RX %12s bytes | TX %12s bytes\n",$1,$2,$10}' /proc/net/dev
  fi
}
threats(){
  echo "Recent authentication/security-related application events:"
  if command -v journalctl >/dev/null; then
    journalctl -u viper-monitor --since '24 hours ago' --no-pager 2>/dev/null | grep -iE 'invalid credentials|unauthor|rate.limit|login|security|denied' | tail -30 || echo "No matching events found in the last 24 hours."
  fi
  echo
  echo "Note: this is a log filter, not a full threat-detection engine."
}
network_diag(){
  echo "Hostname: $(hostname 2>/dev/null || echo unknown)"
  echo "Default route:"
  ip route 2>/dev/null | head -5 || true
  echo
  echo "Listening TCP ports (first 25):"
  ss -lnt 2>/dev/null | head -26 || true
  echo
  echo "Panel health:"
  if [[ -r "$ENV_FILE" ]]; then
    local p
    p="$(sed -n 's/^IDM_APP_PORT=//p' "$ENV_FILE" | head -1)"
    if [[ "$p" =~ ^[0-9]+$ ]] && curl -fsS --connect-timeout 2 "http://127.0.0.1:${p}/healthz" >/dev/null 2>&1; then
      echo "Local health check: OK (127.0.0.1:${p})"
    else echo "Local health check: FAILED"; fi
  else echo "Environment file unavailable"; fi
}
reset_panel_password(){
  if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
    echo "Password reset requires root. Run: sudo viper-monitor"
    pause; return
  fi
  [[ -s "$CONFIG" ]] || { echo "Config not found: $CONFIG"; pause; return; }
  echo "This will replace the web-panel admin password."
  read -r -p 'Type RESET to continue: ' confirm
  [[ "$confirm" == "RESET" ]] || { echo "Cancelled."; pause; return; }
  local backup generated account_backup="" account_state="/var/lib/viper-monitor/account.json"
  backup="/etc/viper-monitor/config.json.backup-$(date +%Y%m%d-%H%M%S)"
  cp -p "$CONFIG" "$backup" || { echo "Could not create backup; no changes made."; pause; return; }
  chmod 0600 "$backup"
  if [[ -s "$account_state" ]]; then
    account_backup="/etc/viper-monitor/account.json.backup-$(date +%Y%m%d-%H%M%S)"
    cp -p "$account_state" "$account_backup" || { echo "Could not back up account state; no changes made."; pause; return; }
    chmod 0600 "$account_backup"
  fi
  generated="$(python3 - <<'PY'
import secrets
lower='abcdefghijkmnopqrstuvwxyz'; upper='ABCDEFGHJKLMNPQRSTUVWXYZ'; digits='23456789'; special='!@#$%^&*()-_=+[]{}.?'
chars=[secrets.choice(lower),secrets.choice(upper),secrets.choice(digits),secrets.choice(special)]
chars += [secrets.choice(lower+upper+digits+special) for _ in range(20)]
secrets.SystemRandom().shuffle(chars)
print(''.join(chars))
PY
)" || { echo "Password generation failed."; pause; return; }
  if ! python3 - "$CONFIG" 3<<<"$generated" <<'PY'
import hashlib,json,os,secrets,sys,tempfile
path=sys.argv[1]; password=os.fdopen(3).read().rstrip("\n")
with open(path,encoding="utf-8") as f:
    cfg=json.load(f)
if cfg.get("admin_user", "admin") == "admin": cfg["admin_user"] = str(secrets.randbelow(90000) + 10000)
salt=secrets.token_bytes(16)
n,r,p=32768,8,1
digest=hashlib.scrypt(password.encode(),salt=salt,n=n,r=r,p=p,dklen=32,maxmem=512*1024*1024)
cfg["admin_hash"]=f"scrypt${n}${r}${p}${salt.hex()}${digest.hex()}"
fd,tmp=tempfile.mkstemp(prefix=".config-reset-",dir=os.path.dirname(path))
try:
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        json.dump(cfg,f,indent=2); f.write("\n")
    os.chmod(tmp,0o640)
    try:
        import grp
        os.chown(tmp,0,grp.getgrnam("viper-monitor").gr_gid)
    except (KeyError,PermissionError):
        pass
    os.replace(tmp,path)
except Exception:
    try: os.unlink(tmp)
    except OSError: pass
    raise
PY
  then
    cp -p "$backup" "$CONFIG"
    echo "Password reset failed; original config restored."
    pause; return
  fi
  # Config now contains the new credentials. Remove the overriding runtime account state
  # so the application reads the reset credentials on its next start.
  rm -f -- "$account_state"
  if systemctl restart viper-monitor; then
    echo
    echo "Password reset successful."
    current_username="$(python3 - "$CONFIG" <<'PY'
import json,sys
print(json.load(open(sys.argv[1], encoding='utf-8')).get('admin_user',''))
PY
)"
    echo "Username: $current_username"
    echo "New password (shown once): $generated"
    echo "Backup: $backup"
    echo "Save this password securely; it is not stored in plaintext."
  else
    cp -p "$backup" "$CONFIG"
    if [[ -n "$account_backup" && -s "$account_backup" ]]; then install -o viper-monitor -g viper-monitor -m 0600 "$account_backup" "$account_state"; fi
    systemctl restart viper-monitor >/dev/null 2>&1 || true
    echo "Service restart failed; previous credentials were restored."
  fi
  pause
}
panel_menu(){
  while true; do
    banner
    echo "WEB PANEL"
    echo "  Current URL: $(get_url)"
    echo
    echo "  1) Open/show Panel Link"
    echo "  2) Show current bind host and port"
    echo "  3) Restart Web Panel"
    echo "  4) Recent Web Panel logs"
    echo "  5) Change panel port (guided)"
    echo "  6) Change entry IP/domain metadata"
    echo "  7) Manage URL path / HTTPS / access control"
    echo "  8) Reset web-panel password"
    echo "  9) Check GitHub for updates"
    echo "  0) Back"
    read -r -p 'Select: ' c || return
    case "$c" in
      1) get_url; pause;;
      2) grep -E '^IDM_(BIND_HOST|APP_PORT)=' "$ENV_FILE" 2>/dev/null || echo "Config unavailable"; pause;;
      3) systemctl restart viper-monitor && echo "Restart completed." || echo "Restart failed."; pause;;
      4) journalctl -u viper-monitor -n 100 --no-pager; pause;;
      5) echo "Port changes require updating the service environment and, for HTTPS, the reverse-proxy config."; echo "This release intentionally does not apply a partial port change from CLI."; echo "Use the verified installer/upgrade workflow after a config backup."; pause;;
      6) echo "Entry IP/domain is installer metadata. Changing it does not change DNS or firewall rules."; echo "For HTTPS, use a domain with valid DNS and the Caddy TLS workflow."; pause;;
      7) echo "Custom URL paths, SSL toggling, and access-control management are not implemented in v4.0.3."; echo "No configuration was changed."; pause;;
      8) reset_panel_password;;
      9) update_check; echo "To install a verified update, run: sudo viper-monitor update"; pause;;
      0) return;;
      *) echo "Invalid option"; sleep 1;;
    esac
  done
}
vps_menu(){
  while true; do
    banner; echo "VPS MANAGEMENT"; echo "  1) Restart viper-monitor service"; echo "  2) Enable service autostart"; echo "  3) Disable service autostart"; echo "  0) Back"
    read -r -p 'Select: ' c || return
    case "$c" in
      1) systemctl restart viper-monitor && echo "Service restarted." || echo "Restart failed."; pause;;
      2) systemctl enable viper-monitor && echo "Autostart enabled."; pause;;
      3) systemctl disable viper-monitor && echo "Autostart disabled."; pause;;
      0) return;; *) echo "Invalid option"; sleep 1;;
    esac
  done
}
backup_menu(){
  local d="/var/lib/viper-monitor/backups"
  while true; do
    banner; echo "BACKUP & RESTORE"; echo "  1) Create protected config backup"; echo "  2) List backups"; echo "  0) Back"
    read -r -p 'Select: ' c || return
    case "$c" in
      1) install -d -m 0700 "$d"; local f="$d/viper-monitor-config-$(date +%Y%m%d-%H%M%S).tar.gz"; tar -czf "$f" /etc/viper-monitor /var/lib/viper-monitor/install-mode 2>/dev/null && chmod 0600 "$f" && echo "Backup created: $f" || echo "Backup failed."; pause;;
      2) if [[ -d "$d" ]]; then find "$d" -maxdepth 1 -type f -printf '%f (%s bytes)\n'; else echo "No backups yet."; fi; pause;;
      0) return;; *) echo "Invalid option"; sleep 1;;
    esac
  done
}
case "${1:-menu}" in
  status) svc_status; systemctl --no-pager --full status viper-monitor 2>/dev/null || true;;
  url) get_url;;
  logs) journalctl -u viper-monitor -n "${2:-100}" --no-pager;;
  restart) systemctl restart viper-monitor && echo "Restarted.";;
  update-check) update_check;;
  update)
    if [[ $EUID -ne 0 ]]; then echo "Run: sudo viper-monitor update"; exit 1; fi
    if [[ ! -x /usr/local/sbin/viper-monitor-update ]]; then echo "Update helper is missing. Upgrade with the official installer first."; exit 2; fi
    echo "Checking GitHub release and installing the verified update on this VPS..."
    exec /usr/local/sbin/viper-monitor-update apply;;
  update-main)
    if [[ $EUID -ne 0 ]]; then echo "Run: sudo viper-monitor update-main"; exit 1; fi
    if [[ ! -x /usr/local/sbin/viper-monitor-update ]]; then echo "Update helper is missing. Upgrade with the official installer first."; exit 2; fi
    echo "Checking the GitHub main branch and installing a newer version if available..."
    exec /usr/local/sbin/viper-monitor-update apply-main;;
  menu)
    while true; do
      banner
      echo "  1) Server Status"
      echo "  2) VPS Management"
      echo "  3) Traffic Monitor"
      echo "  4) Threat Monitor"
      echo "  5) Network Diagnostics"
      echo "  6) Telegram Bot"
      echo "  7) Web Panel"
      echo "  8) Backup & Restore"
      echo "  9) Update"
      echo " 10) Uninstall"
      echo "  0) Exit"
      read -r -p 'Select: ' choice || exit 0
      case "$choice" in
        1) banner; svc_status; systemctl --no-pager --full status viper-monitor 2>/dev/null || true; pause;;
        2) vps_menu;;
        3) banner; traffic; pause;;
        4) banner; threats; pause;;
        5) banner; network_diag; pause;;
        6) banner; echo "Telegram Bot integration is not configured in this release."; echo "No bot settings were found or changed."; pause;;
        7) panel_menu;;
        8) backup_menu;;
        9) banner; echo "Update from the latest stable GitHub Release?"; read -r -p 'Type UPDATE to continue: ' confirm; if [[ "$confirm" == UPDATE ]]; then sudo /usr/local/sbin/viper-monitor-update apply; else echo "Cancelled; no files were changed."; fi; pause;;
        10) banner; echo "Uninstall removes services and application files and may be destructive."; read -r -p 'Type UNINSTALL to continue: ' confirm; if [[ "$confirm" == UNINSTALL ]]; then echo "Automatic uninstall is not implemented in this release; nothing was removed."; else echo "Cancelled."; fi; pause;;
        0) exit 0;;
        *) echo "Invalid option"; sleep 1;;
      esac
    done;;
  *) echo "Usage: viper-monitor [status|url|logs [N]|restart|update|update-main|update-check]"; exit 2;;
esac
CLI
chmod 0755 /usr/local/bin/viper-monitor

printf '\n\033[1;35m============================================================\033[0m\n'
printf '\033[1;36m                    VIPER PING · Viper Monitor\033[0m\n'
printf '\033[1;35m============================================================\033[0m\n'
printf 'Version       : %s\nPanel URL     : %s\n' "$VERSION" "$PANEL_URL"
INSTALLED_USERNAME="$(python3 - "$CONFIG_DIR/config.json" <<'PYUSER'
import json,sys
try:
    print(json.load(open(sys.argv[1], encoding="utf-8")).get("admin_user", "unknown"))
except Exception:
    print("unknown")
PYUSER
)"
printf 'Admin username: %s\n' "$INSTALLED_USERNAME"
if [[ -z "$INITIAL_USERNAME" ]]; then printf 'Existing credentials were preserved; password was not changed or displayed.\n'; fi
if [[ -n "$INITIAL_PASSWORD" ]]; then
  printf 'Initial password: %s\n' "$INITIAL_PASSWORD"
  printf '\nIMPORTANT: Save this one-time password now. Only its hash is stored.\n'
else
  printf '\nExisting credentials preserved. The installer did not change or reveal your password.\n'
fi
if [[ "$MODE" == "http" ]]; then printf '\033[1;31mWARNING: HTTP is unencrypted and remote sign-in is blocked by the security policy. Configure HTTPS before remote login.\033[0m\n'; else printf 'TLS: Caddy will obtain and renew the certificate automatically if DNS and ports 80/443 are reachable.\n'; fi
printf 'CLI: viper-monitor | Status: viper-monitor status | URL: viper-monitor url\n'
printf '\nInstaller finished.\n'
if (( HEALTH_OK == 1 )); then printf 'Application health: OK (127.0.0.1:%s)\n' "$APP_PORT"; else printf '\033[1;31mApplication health: FAILED (port %s)\033[0m\n' "$APP_PORT"; printf 'Check: journalctl -u viper-monitor -n 100 --no-pager\n'; systemctl status viper-monitor --no-pager -l || true; journalctl -u viper-monitor -n 40 --no-pager || true; fi
if (( CADDY_START_OK == 0 )); then printf '\033[1;33mProxy/TLS did not start or reload. Check: journalctl -u caddy -n 100 --no-pager\n'; systemctl status caddy --no-pager -l || true; fi
if [[ "$MODE" == "https" ]]; then printf 'TLS certificate issuance requires valid DNS and inbound ports 80/443.\n'; fi
printf 'No unrelated service was intentionally stopped.\n' 

(( HEALTH_OK && CADDY_START_OK && APP_START_OK )) || exit 1
