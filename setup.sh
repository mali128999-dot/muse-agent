#!/usr/bin/env bash
# One-command installer for Ubuntu 22.04 / 24.04 (x86 or ARM, e.g. Oracle Free).
# Usage:  sudo bash setup.sh
set -euo pipefail

APP_DIR=/opt/muse-agent
SRC="$(cd "$(dirname "$0")" && pwd)"
[ "$(id -u)" -eq 0 ] || { echo "Please run: sudo bash setup.sh"; exit 1; }

echo "==> Installing system packages"
apt-get update -y
DEBIAN_FRONTEND=noninteractive apt-get install -y \
  python3 python3-venv python3-pip xvfb x11vnc fluxbox novnc websockify

echo "==> Creating user and copying files"
id muse &>/dev/null || useradd -m -s /bin/bash muse
mkdir -p "$APP_DIR" /etc/muse-agent
if [ "$SRC" != "$APP_DIR" ]; then cp -r "$SRC"/. "$APP_DIR"/; fi
[ -f "$APP_DIR/.env" ] || cp "$APP_DIR/.env.example" "$APP_DIR/.env"

echo "==> Python packages and Chromium"
python3 -m venv "$APP_DIR/venv"
"$APP_DIR/venv/bin/pip" install -q -U pip
"$APP_DIR/venv/bin/pip" install -q -r "$APP_DIR/requirements.txt"
"$APP_DIR/venv/bin/python" -m playwright install-deps chromium
PLAYWRIGHT_BROWSERS_PATH="$APP_DIR/pw-browsers" "$APP_DIR/venv/bin/python" -m playwright install chromium
chown -R muse:muse "$APP_DIR"

if [ ! -f /etc/muse-agent/vncpass ]; then
  if [ -z "${VNCPASS:-}" ]; then
    echo "==> Choose a password for the live view (you'll type it on your phone)"
    read -rsp "Live view password: " VNCPASS; echo
  fi
  x11vnc -storepasswd "$VNCPASS" /etc/muse-agent/vncpass >/dev/null
  chown muse:muse /etc/muse-agent/vncpass
fi

IP=$(curl -s https://api.ipify.org || echo YOUR_SERVER_IP)
sed -i "s|YOUR_SERVER_IP|$IP|" "$APP_DIR/.env"
chown muse:muse "$APP_DIR/.env"
chmod 600 "$APP_DIR/.env"

# Oracle Ubuntu images block ports with iptables: open the live view port
if command -v iptables >/dev/null; then
  iptables -C INPUT -p tcp --dport 6080 -j ACCEPT 2>/dev/null || iptables -I INPUT 1 -p tcp --dport 6080 -j ACCEPT
  command -v netfilter-persistent >/dev/null && netfilter-persistent save || true
fi

echo "==> Creating services"
cat > /etc/systemd/system/muse-xvfb.service <<EOF
[Unit]
Description=Muse virtual screen
[Service]
User=muse
ExecStart=/usr/bin/Xvfb :99 -screen 0 1280x900x24
Restart=always
[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/muse-wm.service <<EOF
[Unit]
Description=Muse window manager
After=muse-xvfb.service
Requires=muse-xvfb.service
[Service]
User=muse
Environment=DISPLAY=:99
ExecStart=/usr/bin/fluxbox
Restart=always
[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/muse-vnc.service <<EOF
[Unit]
Description=Muse VNC server
After=muse-xvfb.service
Requires=muse-xvfb.service
[Service]
User=muse
ExecStart=/usr/bin/x11vnc -display :99 -forever -shared -localhost -rfbauth /etc/muse-agent/vncpass
Restart=always
[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/muse-novnc.service <<EOF
[Unit]
Description=Muse live view (noVNC)
After=muse-vnc.service
[Service]
User=muse
ExecStart=/usr/bin/websockify --web /usr/share/novnc 6080 localhost:5900
Restart=always
[Install]
WantedBy=multi-user.target
EOF

cat > /etc/systemd/system/muse-agent.service <<EOF
[Unit]
Description=Muse job agent
After=network-online.target muse-xvfb.service muse-wm.service
Requires=muse-xvfb.service
[Service]
User=muse
WorkingDirectory=$APP_DIR
Environment=DISPLAY=:99
Environment=PLAYWRIGHT_BROWSERS_PATH=$APP_DIR/pw-browsers
ExecStart=$APP_DIR/venv/bin/python bot.py
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable --now muse-xvfb muse-wm muse-vnc muse-novnc muse-agent

if command -v ufw >/dev/null && ufw status | grep -q active; then ufw allow 6080/tcp; fi

cat <<EOF

✅ Installed.

Next:
 1. Edit settings:    sudo nano $APP_DIR/.env
      - TELEGRAM_TOKEN, LLM_API_KEY
      - LIVE_VIEW_URL=http://$IP:6080/vnc.html?autoconnect=1&resize=scale
 2. Edit your data:   sudo nano $APP_DIR/profile.json   (replace every FILL_ME)
 3. Restart:          sudo systemctl restart muse-agent
 4. Send /start to your bot, put the chat ID in .env as ALLOWED_CHAT_ID, restart again.
 5. Send your CV PDF to the bot, then send job links.

Logs:  sudo journalctl -u muse-agent -f
Oracle Cloud: also open port 6080 in the VCN Security List.
EOF
