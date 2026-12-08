#!/usr/bin/env bash
# Run from a reviewed release with sudo: installs and starts the 15-minute health check.
set -euo pipefail
[[ $(id -u) == 0 ]] || { echo 'Run with sudo'; exit 2; }
source_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
install -d -o root -g root -m 755 /usr/local/lib/agentpay-cd
install -o root -g root -m 644 "$source_dir/health_check.py" /usr/local/lib/agentpay-cd/health_check.py
install -o root -g root -m 644 "$source_dir/agentpay-health.service" /etc/systemd/system/agentpay-health.service
install -o root -g root -m 644 "$source_dir/agentpay-health.timer" /etc/systemd/system/agentpay-health.timer
systemd-analyze verify /etc/systemd/system/agentpay-health.service /etc/systemd/system/agentpay-health.timer
systemctl daemon-reload
systemctl enable --now agentpay-health.timer
echo 'Health check installed: every 15 minutes, alerts go to Telegram once TELEGRAM_CHAT_ID is in production.env.'
