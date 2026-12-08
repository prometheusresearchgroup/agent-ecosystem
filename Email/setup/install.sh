#!/bin/bash
# =============================================================
# Stalwart Mail Server Install Script — Wiggleworm Media
# Multi-domain: wiggleworm.media, dengjen.com,
#               timeledgertheory.com, prometheusresearch.tech
# Run as root on Hetzner VPX11 (dedicated email server)
# Updated: 2026-03-29
# =============================================================
set -euo pipefail

INSTALL_DIR="/opt/stalwart-mail"
CONFIG_FILE="$INSTALL_DIR/etc/stalwart.toml"
DATA_DIR="$INSTALL_DIR/data"
ETC_DIR="$INSTALL_DIR/etc"
MAIL_HOST="mail.wiggleworm.media"

DOMAINS=("wiggleworm.media" "dengjen.com" "timeledgertheory.com" "prometheusresearch.tech")

echo "======================================================"
echo "Installing Stalwart Mail Server (multi-domain)"
echo "Primary host: $MAIL_HOST"
echo "Domains: ${DOMAINS[*]}"
echo "======================================================"

# ---- 1. System dependencies ----
echo "[1/8] Installing system dependencies..."
apt-get update -q
apt-get install -y -q curl wget certbot openssl ufw

# ---- 2. Download Stalwart ----
echo "[2/8] Downloading Stalwart Mail Server..."
STALWART_VERSION="0.10.0"
ARCH=$(uname -m)
case $ARCH in
    x86_64) BINARY="stalwart-mail-x86_64-unknown-linux-musl" ;;
    aarch64) BINARY="stalwart-mail-aarch64-unknown-linux-musl" ;;
    *) echo "Unsupported arch: $ARCH"; exit 1 ;;
esac

mkdir -p "$INSTALL_DIR" "$DATA_DIR/blobs" "$ETC_DIR"

if [ ! -f "$INSTALL_DIR/stalwart-mail" ]; then
    wget -q "https://github.com/stalwartlabs/mail-server/releases/download/v${STALWART_VERSION}/${BINARY}.tar.gz" \
        -O /tmp/stalwart.tar.gz
    tar -xzf /tmp/stalwart.tar.gz -C "$INSTALL_DIR"
    chmod +x "$INSTALL_DIR/stalwart-mail"
    ln -sf "$INSTALL_DIR/stalwart-mail" /usr/local/bin/stalwart-mail
    rm -f /tmp/stalwart.tar.gz
    echo "  Stalwart v${STALWART_VERSION} installed."
else
    echo "  Stalwart binary already exists, skipping download."
fi

# ---- 3. Generate DKIM keys (one per domain) ----
echo "[3/8] Generating 2048-bit DKIM RSA keys..."
echo ""
for DOMAIN in "${DOMAINS[@]}"; do
    DKIM_KEY="$ETC_DIR/dkim_${DOMAIN}.pem"
    if [ ! -f "$DKIM_KEY" ]; then
        openssl genrsa -out "$DKIM_KEY" 2048 2>/dev/null
        chmod 600 "$DKIM_KEY"
        echo "  Generated: $DKIM_KEY"
    else
        echo "  Already exists: $DKIM_KEY"
    fi

    DKIM_DNS=$(openssl rsa -in "$DKIM_KEY" -pubout -outform PEM 2>/dev/null | \
        grep -v "BEGIN\|END" | tr -d '\n')
    echo ""
    echo "  *** DNS TXT for $DOMAIN ***"
    echo "  Name:  mail2026._domainkey.$DOMAIN"
    echo "  Value: v=DKIM1; k=rsa; p=$DKIM_DNS"
    echo ""
done

# ---- 4. TLS via Let's Encrypt ----
echo "[4/8] Obtaining TLS certificate for $MAIL_HOST..."
echo "  Ensure A record $MAIL_HOST -> VPS IP is set before proceeding."
read -p "  Is the A record configured? (y/N) " -n 1 -r
echo
if [[ $REPLY =~ ^[Yy]$ ]]; then
    certbot certonly --standalone \
        -d "$MAIL_HOST" \
        --email "admin@yourdomain.com" \
        --agree-tos --no-eff-email -q
    echo "  TLS certificate obtained for $MAIL_HOST."
else
    echo "  Skipping TLS cert. Run manually:"
    echo "    certbot certonly --standalone -d $MAIL_HOST --email admin@yourdomain.com --agree-tos --no-eff-email"
fi

# ---- 5. Copy config ----
echo "[5/8] Installing configuration..."
# Copy stalwart.toml from repo to install dir
REPO_CONFIG="/root/rhetroiluso/Wiggle Worm Media/Productivity Tools/Email/stalwart/etc/stalwart.toml"
if [ -f "$REPO_CONFIG" ]; then
    cp "$REPO_CONFIG" "$CONFIG_FILE"
    echo "  Config installed to $CONFIG_FILE"
else
    echo "  WARNING: Config not found at $REPO_CONFIG"
    echo "  Copy stalwart.toml to $CONFIG_FILE manually."
fi

# ---- 6. Create entity mailboxes ----
echo "[6/8] Creating mailboxes..."
echo ""
echo "  Starting Stalwart temporarily for account creation..."
"$INSTALL_DIR/stalwart-mail" --config "$CONFIG_FILE" &
STALWART_PID=$!
sleep 3

# Function to create account with quota
create_account() {
    local username="$1"
    local email="$2"
    local display="$3"
    local quota_bytes="$4"
    local password
    password=$(openssl rand -base64 16 | tr -dc 'A-Za-z0-9' | head -c 20)

    stalwart-mail account create \
        --config "$CONFIG_FILE" \
        --name "$username" \
        --email "$email" \
        --password "$password" \
        --type "individual" \
        --quota "$quota_bytes" 2>/dev/null || echo "  Account $username may already exist."

    echo "  CREATED: $email"
    echo "    Username: $username"
    echo "    Password: $password"
    echo "    Quota:    $(( quota_bytes / 1073741824 )) GB"
    echo "    *** SAVE THIS PASSWORD ***"
    echo ""
}

QUOTA_2GB=2147483648    # 2 GB in bytes
QUOTA_8GB=8589934592    # 8 GB in bytes

# wiggleworm.media — info@ (2GB) + jonathan@ (8GB)
create_account "ww-info"     "info@wiggleworm.media"         "Wiggleworm Media Info"        $QUOTA_2GB
create_account "ww-jonathan" "admin@yourdomain.com"      "Jonathan Shelton (WW)"        $QUOTA_8GB

# prometheusresearch.tech — info@ (2GB) + jonathan@ (8GB)
create_account "pr-info"     "info@prometheusresearch.tech"   "Prometheus Research Info"     $QUOTA_2GB
create_account "pr-jonathan" "jonathan@prometheusresearch.tech" "Jonathan Shelton (Prometheus)" $QUOTA_8GB

# dengjen.com — info@ (2GB)
create_account "dj-info"     "info@dengjen.com"               "DengJen Entertainment Info"   $QUOTA_2GB

# timeledgertheory.com — info@ (2GB)
create_account "tlt-info"    "info@timeledgertheory.com"      "Time Ledger Theory Info"      $QUOTA_2GB

# Stop temporary Stalwart instance
kill $STALWART_PID 2>/dev/null || true
wait $STALWART_PID 2>/dev/null || true
echo "  Account creation complete."

# ---- 7. Generate admin API token ----
echo "[7/8] Generating admin API token..."
ADMIN_TOKEN=$(openssl rand -hex 32)
echo ""
echo "  *** STALWART ADMIN TOKEN ***"
echo "  STALWART_ADMIN_TOKEN=$ADMIN_TOKEN"
echo "  Add this to /etc/ww-productivity.env on the main server."
echo ""

# ---- 8. Systemd service + firewall ----
echo "[8/8] Creating systemd service and firewall rules..."

cat > /etc/systemd/system/stalwart-mail.service << EOF
[Unit]
Description=Stalwart Mail Server
After=network.target

[Service]
Type=simple
User=root
WorkingDirectory=$INSTALL_DIR
ExecStart=$INSTALL_DIR/stalwart-mail --config $CONFIG_FILE
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable stalwart-mail
systemctl start stalwart-mail

# Firewall
ufw allow 22/tcp comment "SSH"
ufw allow 25/tcp comment "SMTP"
ufw allow 465/tcp comment "SMTPS"
ufw allow 587/tcp comment "SMTP Submission"
ufw allow 143/tcp comment "IMAP"
ufw allow 993/tcp comment "IMAPS"
ufw allow 8093/tcp comment "Stalwart JMAP API"
ufw allow 80/tcp comment "HTTP (certbot renewal)"
ufw --force enable
echo "  Firewall configured."

echo ""
echo "======================================================"
echo "INSTALLATION COMPLETE"
echo "======================================================"
echo ""
echo "MAILBOXES CREATED:"
echo "  info@wiggleworm.media         (2 GB)"
echo "  admin@yourdomain.com     (8 GB)"
echo "  info@prometheusresearch.tech  (2 GB)"
echo "  jonathan@prometheusresearch.tech (8 GB)"
echo "  info@dengjen.com              (2 GB)"
echo "  info@timeledgertheory.com     (2 GB)"
echo "  TOTAL: 6 accounts, 24 GB allocated"
echo ""
echo "REQUIRED DNS RECORDS:"
echo ""
echo "SHARED (one time):"
echo "  A:   mail.wiggleworm.media -> <THIS SERVER'S IP>"
echo "  PTR: <THIS SERVER'S IP> -> mail.wiggleworm.media (Hetzner Cloud Console)"
echo ""
for DOMAIN in "${DOMAINS[@]}"; do
    echo "  --- $DOMAIN ---"
    echo "  MX:    $DOMAIN           -> mail.wiggleworm.media (priority 10)"
    echo "  TXT:   $DOMAIN           -> v=spf1 a mx ip4:<THIS_IP> ~all"
    echo "  TXT:   _dmarc.$DOMAIN    -> v=DMARC1; p=quarantine; rua=mailto:info@$DOMAIN"
    echo "  TXT:   mail2026._domainkey.$DOMAIN -> (see DKIM output above)"
    echo ""
done
echo "PTR RECORD:"
echo "  Hetzner Cloud Console -> Networking -> Primary IPs -> Edit Reverse DNS"
echo "  Set to: mail.wiggleworm.media"
echo ""
echo "TEST: https://mail-tester.com (target >= 9/10)"
echo ""
echo "CERTBOT AUTO-RENEWAL:"
echo "  Cron already installed by certbot. Verify: systemctl status certbot.timer"
