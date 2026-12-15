#!/usr/bin/env bash
set -euo pipefail

# One-shot setup for Aaradhya BI System on an Oracle Cloud Always Free Ubuntu VM.
# Usage:
#   AARADHYA_DOMAIN=bi.yourdomain.com bash deploy/oracle/setup_oracle_vm.sh
# Or without a custom domain (uses nip.io automatic HTTPS from your VM's public IP):
#   bash deploy/oracle/setup_oracle_vm.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "[1/4] Installing Docker & Docker Compose plugin..."
if ! command -v docker >/dev/null 2>&1; then
  sudo apt-get update -y
  sudo apt-get install -y ca-certificates curl gnupg
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER" || true
fi

echo "[2/4] Opening ports 80 and 443 in OS firewall (iptables/ufw)..."
if command -v ufw >/dev/null 2>&1 && sudo ufw status | grep -q "Status: active"; then
  sudo ufw allow 80/tcp
  sudo ufw allow 443/tcp
fi
# Oracle Cloud Ubuntu images often include a default REJECT rule in iptables
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 80 -j ACCEPT 2>/dev/null || true
sudo iptables -I INPUT 6 -m state --state NEW -p tcp --dport 443 -j ACCEPT 2>/dev/null || true
if command -v netfilter-persistent >/dev/null 2>&1; then
  sudo netfilter-persistent save || true
fi

echo "[3/4] Resolving HTTPS domain..."
if [ -z "${AARADHYA_DOMAIN:-}" ]; then
  PUBLIC_IP="$(curl -fsSL https://api.ipify.org || true)"
  if [ -n "$PUBLIC_IP" ]; then
    AARADHYA_DOMAIN="${PUBLIC_IP}.sslip.io"
    echo "No AARADHYA_DOMAIN provided; using automatic HTTPS domain: https://${AARADHYA_DOMAIN}"
  else
    AARADHYA_DOMAIN=":80"
    echo "Could not detect public IP; falling back to HTTP :80"
  fi
fi
export AARADHYA_DOMAIN

echo "[4/4] Building and starting Aaradhya BI + Caddy HTTPS..."
cd "$SCRIPT_DIR"
sudo AARADHYA_DOMAIN="$AARADHYA_DOMAIN" docker compose up -d --build

echo ""
echo "Deployment complete!"
if [ "$AARADHYA_DOMAIN" = ":80" ]; then
  echo "App URL: http://<VM-PUBLIC-IP>/"
else
  echo "Live HTTPS URL: https://${AARADHYA_DOMAIN}/"
  echo "Android Live Server URL: https://${AARADHYA_DOMAIN}"
fi
