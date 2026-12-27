#!/usr/bin/env bash
# Nightly database dump on the VM (installed as /usr/local/bin/travel-backup, run by travel-backup.timer as `travel`).
# Custom-format dump, restorable with: pg_restore --clean --if-exists -d travel_voice <file>
# Keeps the newest 7. Dumps hold traveller contacts (CONSTRAINTS #4, #14): they stay on the VM, mode 600.
set -euo pipefail
DIR=/opt/travel-voice/shared/backups
umask 077
pg_dump -Fc -d travel_voice -f "$DIR/travel_voice-$(date -u +%Y%m%dT%H%M%SZ).dump"
ls -1t "$DIR"/travel_voice-*.dump | tail -n +8 | xargs -r rm --
