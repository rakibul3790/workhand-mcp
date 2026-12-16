#!/usr/bin/env bash
# One-time install of the Workhand Relay on an Ubuntu VPS (run as root):
#   curl -fsSL https://raw.githubusercontent.com/rakibul3790/workhand-mcp/installer/relay/install-relay.sh | sudo bash
# Re-running it is safe: it updates the relay and keeps registered devices.
set -euo pipefail

DOMAIN="${RELAY_DOMAIN:-relay.pebion.com}"
PORT="${RELAY_PORT:-8792}"
BRANCH="${RELAY_BRANCH:-installer}"
DIR=/opt/workhand-relay
RAW="https://raw.githubusercontent.com/rakibul3790/workhand-mcp/${BRANCH}/relay/relay_server.py"

[ "$(id -u)" = 0 ] || { echo "Run as root (sudo)."; exit 1; }
echo "==> Installing Workhand Relay for ${DOMAIN} on 127.0.0.1:${PORT}"

id workhand-relay >/dev/null 2>&1 || useradd --system --home "$DIR" --shell /usr/sbin/nologin workhand-relay
mkdir -p "$DIR/data"
[ -f "$DIR/relay_server.py" ] && cp "$DIR/relay_server.py" "$DIR/relay_server.py.bak-$(date +%Y%m%d%H%M%S)"
curl -fsSL "$RAW" -o "$DIR/relay_server.py"
[ -d "$DIR/venv" ] || python3 -m venv "$DIR/venv"
"$DIR/venv/bin/pip" install -q --upgrade pip "starlette>=0.37" "uvicorn[standard]>=0.30"
chown -R workhand-relay:workhand-relay "$DIR"

cat > /etc/systemd/system/workhand-relay.service <<EOF
[Unit]
Description=Workhand Relay (permanent MCP addresses for Workhand PCs)
After=network.target

[Service]
User=workhand-relay
WorkingDirectory=$DIR
Environment=RELAY_PUBLIC_BASE=https://$DOMAIN
Environment=RELAY_DATA=$DIR/data
ExecStart=$DIR/venv/bin/uvicorn relay_server:app --host 127.0.0.1 --port $PORT --ws-ping-interval 20 --ws-ping-timeout 30 --proxy-headers --forwarded-allow-ips 127.0.0.1
Restart=always
RestartSec=3
NoNewPrivileges=true
ProtectSystem=strict
ProtectHome=true
ReadWritePaths=$DIR/data
PrivateTmp=true
MemoryMax=512M

[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now workhand-relay
systemctl restart workhand-relay

# TLS certificate (reuses an existing one if create_subdomain already made it)
if [ ! -f "/etc/letsencrypt/live/$DOMAIN/fullchain.pem" ]; then
  certbot certonly --nginx -d "$DOMAIN" --non-interactive --agree-tos --register-unsafely-without-email
fi

SITE=/etc/nginx/sites-available/$DOMAIN
[ -f "$SITE" ] && cp "$SITE" "/root/nginx-$DOMAIN.bak-$(date +%Y%m%d%H%M%S)"
cat > "$SITE" <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $DOMAIN;
    location ^~ /.well-known/acme-challenge/ { root /var/www/letsencrypt; }
    location / { return 301 https://\$host\$request_uri; }
}
server {
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name $DOMAIN;
    ssl_certificate /etc/letsencrypt/live/$DOMAIN/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/$DOMAIN/privkey.pem;
    client_max_body_size 5m;
    location / {
        proxy_pass http://127.0.0.1:$PORT;
        proxy_http_version 1.1;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 400s;
        proxy_send_timeout 400s;
        proxy_buffering off;
    }
}
EOF
ln -sf "$SITE" "/etc/nginx/sites-enabled/$DOMAIN"
nginx -t
systemctl reload nginx
sleep 1
curl -fsS "http://127.0.0.1:$PORT/health" && echo
echo "==> Done. Relay is live at https://$DOMAIN"
