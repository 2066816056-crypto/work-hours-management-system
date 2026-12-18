#!/usr/bin/env bash
set -euo pipefail

APP_ROOT=/opt/daily_report_system/customer
DATA_ROOT=/opt/daily_report_system/customer-data
SERVICE_NAME=daily-report-customer.service
SERVICE_FILE=/etc/systemd/system/$SERVICE_NAME
ENV_FILE=/etc/daily-report-customer.env
NGINX_FILE=/etc/nginx/conf.d/daily-report-customer.conf

if sudo ss -ltnp | grep -q ':8769'; then
  echo 'ERROR: 8769 已被占用，已停止部署' >&2
  exit 1
fi

for target in "$APP_ROOT" "$DATA_ROOT" "$SERVICE_FILE" "$ENV_FILE" "$NGINX_FILE"; do
  if [ -e "$target" ]; then
    echo "ERROR: 目标已存在：$target" >&2
    exit 1
  fi
done

STAMP=$(date +%Y%m%d_%H%M%S)
BACKUP_DIR=/opt/daily_report_system/backups/pre-customer-$STAMP
sudo mkdir -p "$BACKUP_DIR"
sudo cp -a /etc/systemd/system/daily-report-system.service "$BACKUP_DIR/"

sudo git clone --depth 1 https://github.com/2066816056-crypto/work-hours-management-system.git "$APP_ROOT"
sudo chown -R ubuntu:ubuntu "$APP_ROOT"

python3 -m venv "$APP_ROOT/.venv"
"$APP_ROOT/.venv/bin/pip" install --disable-pip-version-check -r "$APP_ROOT/requirements.txt"

sudo mkdir -p "$DATA_ROOT"
sudo chown -R ubuntu:ubuntu "$DATA_ROOT"

CUSTOMER_TEMP_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')

sudo tee "$ENV_FILE" >/dev/null <<EOF
DATA_DIR=$DATA_ROOT
HOST=127.0.0.1
PORT=8769
AUTH_ENABLED=1
AUTH_USERNAME=customer_admin
AUTH_PASSWORD=$CUSTOMER_TEMP_PASSWORD
AUTH_VIEWER_USERNAME=
AUTH_VIEWER_PASSWORD=
AUTH_FORCE_PASSWORD_CHANGE=1
AUTH_SECURE_COOKIE=0
AUTH_TTL_SECONDS=28800
EOF
sudo chmod 600 "$ENV_FILE"

sudo tee "$SERVICE_FILE" >/dev/null <<EOF
[Unit]
Description=Daily Report Customer Test Instance
After=network.target

[Service]
Type=simple
User=ubuntu
Group=ubuntu
WorkingDirectory=$APP_ROOT
EnvironmentFile=$ENV_FILE
ExecStart=$APP_ROOT/.venv/bin/python $APP_ROOT/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo tee "$NGINX_FILE" >/dev/null <<'EOF'
server {
    listen 8081;
    server_name _;

    client_max_body_size 25m;

    location / {
        proxy_pass http://127.0.0.1:8769;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }
}
EOF

sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
sudo systemctl start "$SERVICE_NAME"
sleep 3

sudo nginx -t
sudo systemctl reload nginx

echo '--- customer service ---'
sudo systemctl is-active "$SERVICE_NAME"

echo '--- local test ---'
curl -sS -o /dev/null -w 'customer app HTTP status: %{http_code}\n' http://127.0.0.1:8769/login
curl -sS -o /dev/null -w 'nginx HTTP status: %{http_code}\n' http://127.0.0.1:8081/login

echo '--- test credentials ---'
echo 'username: customer_admin'
echo "temporary password: $CUSTOMER_TEMP_PASSWORD"
echo 'test URL: http://106.54.37.212:8081/login'
