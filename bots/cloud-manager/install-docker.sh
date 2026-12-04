#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
command -v docker >/dev/null || { echo 'Install Docker Engine and Compose first.'; exit 1; }
docker compose version >/dev/null
if [[ ! -f .env ]]; then
  umask 077
  cp .env.example .env
  echo 'Fill .env with your Telegram and Cloudflare tokens and numeric admin ID; then run ./install.sh again.'
  exit 0
fi
chmod 600 .env
for key in TELEGRAM_BOT_TOKEN CLOUDFLARE_API_TOKEN ADMIN_IDS; do
  grep -Eq "^${key}=.+" .env || { echo "Missing $key in .env"; exit 1; }
done
docker compose up -d --build
docker compose ps
