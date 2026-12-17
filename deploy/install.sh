#!/usr/bin/env bash
# Install or update the chat site and the admin dashboard on a Debian/Ubuntu host.
# Run as root from the repo root.
set -euo pipefail

APP_DIR=/opt/erasmus-chatbot
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"
SERVICES=(erasmus-bot erasmus-admin)

id erasmus >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin erasmus
mkdir -p "$APP_DIR"
if [ "$SRC_DIR" != "$APP_DIR" ]; then
  cp -r "$SRC_DIR"/app "$SRC_DIR"/static "$SRC_DIR"/admin_static "$SRC_DIR"/deploy "$SRC_DIR"/requirements.txt "$APP_DIR"/
fi
if [ ! -f "$APP_DIR/.env" ]; then
  cp "$SRC_DIR/.env.example" "$APP_DIR/.env"
  sed -i "s|^IP_HASH_SALT=.*|IP_HASH_SALT=$(openssl rand -hex 16)|" "$APP_DIR/.env"
  sed -i "s|^ADMIN_PASSWORD=.*|ADMIN_PASSWORD=$(openssl rand -base64 18 | tr -d '/+=')|" "$APP_DIR/.env"
fi
chmod 640 "$APP_DIR/.env"
chown -R root:erasmus "$APP_DIR"

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$APP_DIR/.venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"

for svc in "${SERVICES[@]}"; do
  install -m 644 "$APP_DIR/deploy/$svc.service" "/etc/systemd/system/$svc.service"
done
systemctl daemon-reload
for svc in "${SERVICES[@]}"; do
  systemctl enable --now "$svc"
  systemctl restart "$svc"
done
echo "Installed. Chat: 127.0.0.1:8000, admin: 127.0.0.1:8001 (credentials in $APP_DIR/.env)."
