# FEATURE: GCP deployment (one free e2-micro VM)

2026-12-27 · decisions H-042, H-043 · undo: ROLLBACK.md "Hosting"

## Scope
Always-on public copy of all three apps for judges and testers, for **a day, a week at most** (owner, 2026-12-27).
Cost: everything is Free Tier except the in-use static IPv4, $0.005/h (≈₹10/day, ≈₹71/week); delete it all when
done (ROLLBACK.md "Remove everything"). Gmail app password: `infra/rotate-smtp-pass.sh` (hidden prompt).
Before it, every app ran on the laptop, with the phone number pointing at a tunnel whose host changed on restart.

## What runs where
| Item | Value |
|---|---|
| Project / VM | `travel-ai-519006` / `travel-voice`: e2-micro, `us-east1-b`, Ubuntu 24.04, 30 GB pd-standard, 2 GB swap |
| IP | static `travel-voice-ip` = 34.75.118.95; firewall `allow-web` (80, 443, tag `web`); SSH via OS Login |
| Hosts | `https://dora.34-75-118-95.sslip.io` (traveller :8020), `https://console.…` (:8765), `https://voice.…` (:8010) |
| Processes | Caddy (TLS, Let's Encrypt), Postgres 18 (localhost, small tuning), systemd units `travel-voice-gateway`, `travel-console`, `travel-traveller`, `travel-backup.timer` (03:00 IST, keeps 7) |
| Code | `/opt/travel-voice/releases/<sha>` from `git archive`; `current` → active release; `.env` → `shared/.env` (600) |
| Twilio | +15708322674 Voice webhook → `https://voice.34-75-118-95.sslip.io/twiml/inbound` (was an ngrok host) |
| Guards | 3 uptime checks on `/health` every 5 min + alert policy emailing the owner; budget `travel-voice-85inr` (50%, 100%) |

## Files
`infra/bootstrap.sh` (one-time VM setup), `infra/deploy.sh [ref]` (ship, sync, migrate, switch, health-check),
`infra/Caddyfile`, `infra/postgres-small.conf`, `infra/systemd/*`, `infra/backup.sh`, `infra/env.production.example`.

## Trace
1. Tag `deploy` → 276b423, pushed.
2. IP, firewall and VM created; `bootstrap.sh 34.75.118.95` ran clean (`caddy validate`: Valid configuration).
3. Production `.env` built from the local one with six keys changed (see `env.production.example`) and installed as
   600; local temp copy shredded.
4. `deploy.sh deploy`: install and `migrate` (001–006) succeeded. **Found:** traveller `/health` on 127.0.0.1
   returned 400 because `WEB_ALLOWED_HOSTS` named only the public host. **Fix:** added `127.0.0.1` (H-043); all
   three returned 200.
5. `travel-core migrate` again → `applied: nothing new`; `travel-core seed` → `demo data reset` (4 tenants, 15 trips,
   10 hotels, 11 cars).
6. The budget in USD was refused (INR billing account), so it was created as ₹85.

## Verified (2026-12-27)
- `systemctl is-active` → 5× `active`; `free -m`: 539 MB used, 413 MB available, swap 8 MB used.
- Public `/health` on all three hosts → 200, Let's Encrypt certificate (valid to 2027-03-27).
- Unsigned `POST https://voice…/twiml/inbound` → 403 (signature check works behind Caddy).
- Dora page renders over HTTPS in Chrome with no console errors.

## Not verified yet (owner)
- Email sign-in + a typed/spoken turn on the Dora page (needs the owner's email address).
- Console sign-in: first run `travel-core console-user add` on the VM (below).
- A real phone call to +15708322674.
- Billing report after 24 h: $0, or only the IPv4 SKU.

## Operating it
- Deploy a new version: `git tag -f deploy <commit> && git push -f origin deploy && infra/deploy.sh deploy`.
- Shell: `gcloud compute ssh travel-voice --zone us-east1-b --project travel-ai-519006`.
- Logs: `sudo journalctl -u travel-voice-gateway -f` (same for `travel-console`, `travel-traveller`, `caddy`).
- CLI on the VM: `sudo -u travel bash -c 'cd /opt/travel-voice/current && .venv/bin/travel-core <cmd>'`.
