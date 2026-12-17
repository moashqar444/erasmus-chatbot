#!/usr/bin/env bash
# Install or update the app on a Debian/Ubuntu host. Run as root from the repo root.
set -euo pipefail

APP_DIR=/opt/erasmus-chatbot
SRC_DIR="$(cd "$(dirname "$0")/.." && pwd)"

id erasmus >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin erasmus
mkdir -p "$APP_DIR"
if [ "$SRC_DIR" != "$APP_DIR" ]; then
  cp -r "$SRC_DIR"/app "$SRC_DIR"/static "$SRC_DIR"/deploy "$SRC_DIR"/requirements.txt "$APP_DIR"/
fi
[ -f "$APP_DIR/.env" ] || cp "$SRC_DIR/.env.example" "$APP_DIR/.env"
chmod 640 "$APP_DIR/.env"
chown -R root:erasmus "$APP_DIR"

python3 -m venv "$APP_DIR/.venv"
"$APP_DIR/.venv/bin/pip" install --quiet --upgrade pip
"$APP_DIR/.venv/bin/pip" install --quiet -r "$APP_DIR/requirements.txt"

install -m 644 "$APP_DIR/deploy/erasmus-bot.service" /etc/systemd/system/erasmus-bot.service
systemctl daemon-reload
systemctl enable --now erasmus-bot
systemctl restart erasmus-bot
echo "Installed. Edit $APP_DIR/.env (LLM_API_KEY) and run: systemctl restart erasmus-bot"
