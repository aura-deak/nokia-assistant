#!/bin/sh
set -e

CONF_DIR="${CONFIG_DIR:-/app/config.d}"
DATA_DIR="${DATA_DIR:-/app/data}"
mkdir -p "$CONF_DIR" "$DATA_DIR/novels"

if [ ! -f "$CONF_DIR/config.json" ]; then
    cp /app/config.example.json "$CONF_DIR/config.json"
fi
if [ ! -f "$DATA_DIR/api_keys.json" ]; then
    cp /app/api_keys.example.json "$DATA_DIR/api_keys.json"
    chmod 600 "$DATA_DIR/api_keys.json"
fi
if [ ! -f "$CONF_DIR/secret.key" ]; then
    python -c "import secrets; print(secrets.token_hex(32))" > "$CONF_DIR/secret.key"
    chmod 600 "$CONF_DIR/secret.key"
fi

if [ -n "$GATUS_URL" ]; then
    python - "$CONF_DIR/config.json" "$GATUS_URL" <<'PY'
import json
import sys

path, gatus_url = sys.argv[1], sys.argv[2].strip().rstrip("/")
with open(path, encoding="utf-8") as f:
    cfg = json.load(f)
if not isinstance(cfg, dict):
    cfg = {}
cfg["gatus_url"] = gatus_url
with open(path, "w", encoding="utf-8") as f:
    json.dump(cfg, f, ensure_ascii=False, indent=2)
    f.write("\n")
PY
fi

ln -sfn "$CONF_DIR/config.json" /app/config.json
ln -sfn "$CONF_DIR/secret.key" /app/secret.key
if [ -f "$CONF_DIR/api_keys.json" ]; then
    ln -sfn "$CONF_DIR/api_keys.json" "$DATA_DIR/api_keys.json"
fi

APP_UID="${PUID:-1000}"
APP_GID="${PGID:-1000}"
chown -R "$APP_UID:$APP_GID" "$CONF_DIR" "$DATA_DIR" /home/app 2>/dev/null || true
export HOME=/home/app
exec setpriv --reuid="$APP_UID" --regid="$APP_GID" --clear-groups "$@"
