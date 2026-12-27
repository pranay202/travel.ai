#!/usr/bin/env bash
# Ship one git ref to the VM and switch to it (H-042/H-043). Run from anywhere inside the repository, on the laptop:
#   infra/deploy.sh [ref]        (default: the `deploy` tag)
#
# Flow: git archive <ref> → new folder releases/<sha> on the VM (no .git ever reaches it) → link shared/.env →
# uv sync from the lockfile → travel-core migrate → point `current` at the release → restart the three units →
# check each /health on 127.0.0.1. If anything fails before the switch, the running release is untouched.
# Rollback: infra/deploy.sh <older-ref>, or on the VM point `current` at the previous folder (see docs/ROLLBACK.md).
set -euo pipefail

REF="${1:-deploy}"
VM="${VM:-travel-voice}"
ZONE="${ZONE:-us-east1-b}"
PROJECT="${PROJECT:-travel-ai-519006}"
ROOT="$(git rev-parse --show-toplevel)"
SHA="$(git -C "$ROOT" rev-parse --short=12 "${REF}^{commit}")"
ssh_vm() { gcloud compute ssh "$VM" --zone "$ZONE" --project "$PROJECT" --quiet --command "$1"; }

echo "== shipping ${REF} (${SHA}) to ${VM}"
git -C "$ROOT" archive --format=tar.gz "$REF" \
  | ssh_vm "sudo -u travel bash -c 'set -e; d=/opt/travel-voice/releases/${SHA}; rm -rf \$d; mkdir -p \$d; tar -xz -C \$d'"

echo "== install and migrate on the VM"
ssh_vm "sudo bash -s" <<EOF
set -euo pipefail
R=/opt/travel-voice
D=\$R/releases/${SHA}
test -f \$R/shared/.env || { echo "missing \$R/shared/.env: copy the production .env first"; exit 1; }
sudo -u travel bash -c "set -e; cd \$D; ln -sfn \$R/shared/.env .env; echo ${SHA} > REVISION
  UV_CACHE_DIR=\$R/shared/uv-cache UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev --all-packages \
    --python /usr/bin/python3.12 --compile-bytecode -q
  .venv/bin/travel-core migrate"
# Atomic switch: a temp symlink renamed over the old one.
ln -sfn \$D \$R/current.next && mv -T \$R/current.next \$R/current
systemctl restart travel-voice-gateway travel-console travel-traveller
for port in 8010 8765 8020; do
  for i in \$(seq 1 30); do curl -fsS -o /dev/null http://127.0.0.1:\$port/health && break; sleep 1; done
  curl -fsS -o /dev/null http://127.0.0.1:\$port/health && echo "health :\$port ok" || { echo "health :\$port FAILED"; exit 1; }
done
# Keep the three newest releases (current plus two to roll back to).
ls -1dt \$R/releases/*/ | tail -n +4 | xargs -r rm -rf --
EOF
echo "== deployed ${SHA}"
