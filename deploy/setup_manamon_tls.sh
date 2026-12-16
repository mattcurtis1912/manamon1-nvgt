#!/usr/bin/env bash
# Turns on encryption (TLS, wss://) for a Manamon 1 server installed with setup_manamon_server.sh,
# using a free Let's Encrypt certificate that renews automatically.
#
# Usage, as root:
#     bash setup_manamon_tls.sh DOMAIN [CHALLENGE_DIR]
#
# DOMAIN is the server's address, for example manamon.example.com (its DNS must point here).
# CHALLENGE_DIR is only needed when another web server on this machine already uses port 80:
# give the folder that web server serves at http://DOMAIN/.well-known/acme-challenge/ and the
# certificate check files are placed there; nothing else about that web server is changed.
# (AzuraCast: /var/lib/docker/volumes/azuracast_acme/_data/challenges)
# Without CHALLENGE_DIR, port 80 must be free: certbot briefly runs its own web server.
set -euo pipefail

DOMAIN="${1:?Usage: bash setup_manamon_tls.sh DOMAIN [CHALLENGE_DIR]}"
CHALLENGE_DIR="${2:-}"
DIR=/opt/manamon1-server
TLS="$DIR/tls"
HOOKS="$TLS/hooks"
USER_NAME=manamon

if [ "$(id -u)" -ne 0 ]; then
	echo "Please run this as root (or with sudo)." >&2
	exit 1
fi
if [ ! -f "$DIR/config.toml" ]; then
	echo "Install the server first with setup_manamon_server.sh." >&2
	exit 1
fi

echo "== Installing certbot"
apt-get install -y certbot >/dev/null
mkdir -p "$HOOKS"

# Copies the certificate where the Manamon server can read it, points the config at it, restarts.
cat > "$HOOKS/deploy.sh" <<EOF
#!/usr/bin/env bash
set -euo pipefail
LIVE=/etc/letsencrypt/live/$DOMAIN
install -o $USER_NAME -g $USER_NAME -m 644 "\$LIVE/fullchain.pem" "$TLS/fullchain.pem"
install -o $USER_NAME -g $USER_NAME -m 600 "\$LIVE/privkey.pem" "$TLS/privkey.pem"
python3 - "$DIR/config.toml" "$TLS/fullchain.pem" "$TLS/privkey.pem" <<'PY'
import sys
path, cert, key = sys.argv[1:4]
lines = open(path, encoding="utf-8").read().splitlines()
out, section = [], None
for line in lines:
    s = line.strip()
    if s.startswith("[") and s.endswith("]"):
        section = s
    if section == "[server]" and (s.startswith("ssl_cert") or s.startswith("ssl_key")):
        continue
    out.append(line)
    if s == "[server]":
        out.append(f'ssl_cert = "{cert}"')
        out.append(f'ssl_key = "{key}"')
open(path, "w", encoding="utf-8").write("\n".join(out) + "\n")
PY
chown $USER_NAME:$USER_NAME "$DIR/config.toml"
systemctl restart manamon1-server
EOF

if [ -n "$CHALLENGE_DIR" ]; then
	mkdir -p "$CHALLENGE_DIR"
	cat > "$HOOKS/auth.sh" <<EOF
#!/usr/bin/env bash
printf '%s' "\$CERTBOT_VALIDATION" > "$CHALLENGE_DIR/\$CERTBOT_TOKEN"
chmod 644 "$CHALLENGE_DIR/\$CERTBOT_TOKEN"
EOF
	cat > "$HOOKS/cleanup.sh" <<EOF
#!/usr/bin/env bash
rm -f "$CHALLENGE_DIR/\$CERTBOT_TOKEN"
EOF
	chmod 700 "$HOOKS"/*.sh
	echo "== Getting the certificate for $DOMAIN (check files in $CHALLENGE_DIR)"
	certbot certonly --manual --preferred-challenges http \
		--manual-auth-hook "$HOOKS/auth.sh" --manual-cleanup-hook "$HOOKS/cleanup.sh" \
		--deploy-hook "$HOOKS/deploy.sh" -d "$DOMAIN" \
		--non-interactive --agree-tos --register-unsafely-without-email --keep-until-expiring
else
	chmod 700 "$HOOKS"/*.sh
	echo "== Getting the certificate for $DOMAIN (port 80, certbot's own web server)"
	certbot certonly --standalone --preferred-challenges http \
		--deploy-hook "$HOOKS/deploy.sh" -d "$DOMAIN" \
		--non-interactive --agree-tos --register-unsafely-without-email --keep-until-expiring
fi

# first run: certbot only calls the deploy hook for a new certificate; make sure it ran
if ! grep -q '^ssl_cert' "$DIR/config.toml"; then
	RENEWED_LINEAGE="/etc/letsencrypt/live/$DOMAIN" bash "$HOOKS/deploy.sh"
fi

sleep 2
systemctl --no-pager --lines=4 status manamon1-server || true
echo
echo "Done: the server and its control service now use encryption (wss://)."
echo "The certificate renews automatically (systemctl list-timers certbot)."
