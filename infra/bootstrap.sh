#!/usr/bin/env bash
# One-time setup of the travel.voice.ai VM (Ubuntu 24.04, Google Cloud e2-micro, H-042/H-043).
#
# Run as root on the VM, from the folder holding the infra/ files (scp'd there by the operator):
#   sudo bash bootstrap.sh <external-ip>
# Safe to run again: every step checks before it changes anything.
#
# What it leaves behind:
#   - 2 GB swap (1 GB RAM must hold Postgres + three Python apps + Caddy)
#   - OS user `travel` that owns /opt/travel-voice/{releases,shared} and runs the three apps
#   - Postgres 18 (PGDG, same major as local dev), localhost only, tuned small; database travel_voice owned by the
#     DB role `travel`, reached over the unix socket with peer auth (no password exists anywhere)
#   - Caddy (Ubuntu package) with the Caddyfile for <ip>.sslip.io, systemd units for the apps and the nightly backup
#   - uv pinned to the version the lockfile was made with
# It does NOT ship code or secrets: deploy.sh ships code, the operator copies shared/.env.
set -euo pipefail

IP="${1:?usage: bootstrap.sh <external-ip>}"
SSLIP="${IP//./-}.sslip.io"
HERE="$(cd "$(dirname "$0")" && pwd)"
UV_VERSION="0.12.23"
PG_MAJOR="18"
export DEBIAN_FRONTEND=noninteractive

echo "== swap"
if ! swapon --show | grep -q /swapfile; then
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
# Prefer RAM; swap is the safety net for uv sync and spikes, not working memory.
sysctl -q vm.swappiness=10
echo 'vm.swappiness=10' > /etc/sysctl.d/90-travel-swappiness.conf

echo "== packages"
apt-get update -q
apt-get install -y -q ca-certificates curl gnupg postgresql-common unattended-upgrades python3.12 caddy
# PGDG repository so the server major matches local development (the test suite runs on 18).
if [ ! -f /etc/apt/sources.list.d/pgdg.list ] && ! ls /etc/apt/sources.list.d/ | grep -q pgdg; then
  /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y
fi
apt-get install -y -q "postgresql-${PG_MAJOR}"
dpkg-reconfigure -f noninteractive unattended-upgrades

echo "== uv ${UV_VERSION}"
if ! command -v uv >/dev/null || [ "$(uv --version | awk '{print $2}')" != "${UV_VERSION}" ]; then
  curl -LsSf "https://astral.sh/uv/${UV_VERSION}/install.sh" | env UV_INSTALL_DIR=/usr/local/bin UV_NO_MODIFY_PATH=1 sh
fi

echo "== user and folders"
id travel >/dev/null 2>&1 || useradd --system --create-home --home-dir /home/travel --shell /bin/bash travel
install -d -o travel -g travel -m 755 /opt/travel-voice /opt/travel-voice/releases
install -d -o travel -g travel -m 750 /opt/travel-voice/shared /opt/travel-voice/shared/backups /opt/travel-voice/shared/uv-cache

echo "== postgres"
install -m 644 "$HERE/postgres-small.conf" "/etc/postgresql/${PG_MAJOR}/main/conf.d/90-travel-small.conf"
systemctl restart "postgresql@${PG_MAJOR}-main"
# DB role `travel` is a superuser, as the local dev login is: migration 004 sets session_replication_role and every
# migration creates NOLOGIN roles it then grants to current_user. It can only log in over the unix socket as the OS
# user `travel` (peer auth, Ubuntu's default pg_hba `local all all peer`); Postgres listens on localhost only.
# Application queries still run as travel_app / console_auth / traveller_auth via SET LOCAL ROLE (db.tenant_tx).
sudo -u postgres psql -v ON_ERROR_STOP=1 -q <<'SQL'
SELECT 'CREATE ROLE travel LOGIN SUPERUSER' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'travel')\gexec
SELECT 'CREATE DATABASE travel_voice OWNER travel' WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'travel_voice')\gexec
SQL

echo "== caddy (${SSLIP})"
sed "s/__SSLIP__/${SSLIP}/g" "$HERE/Caddyfile" > /etc/caddy/Caddyfile
caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
systemctl enable caddy
systemctl reload-or-restart caddy

echo "== systemd units"
install -m 644 "$HERE"/systemd/*.service "$HERE"/systemd/*.timer /etc/systemd/system/
install -m 755 "$HERE/backup.sh" /usr/local/bin/travel-backup
systemctl daemon-reload
# The app units are enabled now but only started by deploy.sh, once /opt/travel-voice/current exists.
systemctl enable travel-voice-gateway travel-console travel-traveller
systemctl enable --now travel-backup.timer

echo "bootstrap done: hosts dora.${SSLIP} console.${SSLIP} voice.${SSLIP}"
