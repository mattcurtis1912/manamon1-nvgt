#!/usr/bin/env bash
# Installs (or updates) the Manamon 1 community server on a Debian/Ubuntu VPS and runs it as a
# systemd service.  Usage, as root, next to manamon1-server.tar.gz:
#     bash setup_manamon_server.sh [port] [control port]     (defaults 9589 and 9590)
# The service is the control service (manamon_server.control): it runs the game server and lets
# the Manamon Server Manager start, stop, restart and configure it with the control key.
# Re-running it updates the server code and keeps config.toml and the database.
set -euo pipefail

PORT="${1:-9589}"
CONTROL_PORT="${2:-9590}"
DIR=/opt/manamon1-server
USER_NAME=manamon

if [ "$(id -u)" -ne 0 ]; then
	echo "Please run this as root (or with sudo)." >&2
	exit 1
fi
if [ ! -f manamon1-server.tar.gz ]; then
	echo "manamon1-server.tar.gz must be in the current folder." >&2
	exit 1
fi

echo "== Installing Python"
apt-get update -y
apt-get install -y python3 python3-venv

echo "== Creating the service account and folder"
id "$USER_NAME" >/dev/null 2>&1 || useradd --system --home "$DIR" --shell /usr/sbin/nologin "$USER_NAME"
mkdir -p "$DIR"
tar -xzf manamon1-server.tar.gz -C "$DIR"

echo "== Installing the server's Python packages"
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install --quiet --upgrade pip
"$DIR/.venv/bin/pip" install --quiet websockets argon2-cffi
if ! python3 -c 'import tomllib' 2>/dev/null; then
	"$DIR/.venv/bin/pip" install --quiet tomli
fi

if [ ! -f "$DIR/config.toml" ]; then
	echo "== Writing config.toml (port $PORT)"
	cat > "$DIR/config.toml" <<EOF
[server]
name = "Manamon 1 server"
motd = "Welcome!"
bind_ip = "0.0.0.0"
port = $PORT
database = "$DIR/manamon1.db"
allow_registration = true
auto_approve_new_accounts = true
EOF
else
	echo "== Keeping the existing config.toml"
fi
if ! grep -q '^\[control\]' "$DIR/config.toml"; then
	echo "== Adding the control service settings (port $CONTROL_PORT)"
	cat >> "$DIR/config.toml" <<EOF

[control]
bind_ip = "0.0.0.0"
port = $CONTROL_PORT
token_file = "control_token"
EOF
fi
CONTROL_PORT=$(awk '/^\[control\]/{c=1} c && /^port/{gsub(/[^0-9]/,"",$0); print; exit}' "$DIR/config.toml")
if [ ! -s "$DIR/control_token" ]; then
	echo "== Creating the control key"
	python3 -c 'import secrets; print(secrets.token_urlsafe(32))' > "$DIR/control_token"
fi
chown -R "$USER_NAME:$USER_NAME" "$DIR"
chmod 600 "$DIR/control_token"

echo "== Installing the systemd service"
cat > /etc/systemd/system/manamon1-server.service <<EOF
[Unit]
Description=Manamon 1 community server
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$DIR
ExecStart=$DIR/.venv/bin/python -m manamon_server.control --config $DIR/config.toml
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable manamon1-server >/dev/null
systemctl restart manamon1-server

if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
	echo "== Opening TCP ports $PORT (game) and $CONTROL_PORT (control) in ufw"
	ufw allow "$PORT/tcp"
	ufw allow "$CONTROL_PORT/tcp"
fi

sleep 2
echo
systemctl --no-pager --lines=5 status manamon1-server || true
echo
echo "Done. Players add the server with port $PORT."
echo
echo "Manamon Server Manager > Host tab > Remote server:"
echo "    control port: $CONTROL_PORT"
echo "    control key:  $(cat "$DIR/control_token")"
echo "Keep the control key secret: it lets someone start, stop and change this server."
echo "The first account created becomes the owner, so create yours first."
echo "Logs:     journalctl -u manamon1-server -f"
echo "Settings: $DIR/config.toml   (then: systemctl restart manamon1-server)"
