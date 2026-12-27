#!/usr/bin/env bash
# Replace SMTP_PASS in the VM's /opt/travel-voice/shared/.env and restart the two apps that send email
# (voice-gateway's courier and the traveller page). Run on the laptop: infra/rotate-smtp-pass.sh
# The password is read with a hidden prompt and sent over the SSH session's stdin, so it never appears in argv,
# the process list, shell history, this repository or the terminal.
# Make the new one first at https://myaccount.google.com/apppasswords and revoke the old one there.
set -euo pipefail
VM="${VM:-travel-voice}"; ZONE="${ZONE:-us-east1-b}"; PROJECT="${PROJECT:-travel-ai-519006}"

read -rsp "New Gmail app password (16 letters, spaces are fine): " P; echo
P="${P// /}"
[[ "$P" =~ ^[a-z]{16}$ ]] || { echo "expected 16 lowercase letters; nothing changed"; exit 1; }

printf '%s\n' "$P" | gcloud compute ssh "$VM" --zone "$ZONE" --project "$PROJECT" --quiet --command \
  'sudo bash -c "read -r P; f=/opt/travel-voice/shared/.env
   if grep -q ^SMTP_PASS= \$f; then sed -i \"s/^SMTP_PASS=.*/SMTP_PASS=\$P/\" \$f; else echo SMTP_PASS=\$P >> \$f; fi
   systemctl restart travel-voice-gateway travel-traveller && echo SMTP_PASS updated, gateway and traveller restarted"'
unset P
