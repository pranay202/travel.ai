"""HMAC token binding (conversation_id, tenant_id) to a Media Stream.

Why: /media is a public WebSocket. Anyone could connect and claim `tenant_id=...` in the `start` message. The
signature-checked webhook (twiml.py) is the only place tenant identity is decided (CONSTRAINTS #1), so it signs the
pair into the TwiML <Parameter>s and the bridge refuses any stream whose token does not verify.
Keyed with the Twilio auth token (already a server-only secret); tokens expire so a leaked one is short-lived.
"""

from __future__ import annotations

import hashlib
import hmac
import time

TOKEN_TTL_SECONDS = 120  # Twilio opens the stream within seconds of the webhook response


def _mac(secret: str, conversation_id: str, tenant_id: str, expires: int) -> str:
    msg = f"{conversation_id}|{tenant_id}|{expires}".encode()
    return hmac.new(secret.encode(), msg, hashlib.sha256).hexdigest()


def sign(secret: str, conversation_id: str, tenant_id: str, now: float | None = None) -> str:
    expires = int((now if now is not None else time.time()) + TOKEN_TTL_SECONDS)
    return f"{expires}.{_mac(secret, conversation_id, tenant_id, expires)}"


def verify(secret: str, conversation_id: str, tenant_id: str, token: str, now: float | None = None) -> bool:
    try:
        expires_s, mac = token.split(".", 1)
        expires = int(expires_s)
    except ValueError:
        return False
    if (now if now is not None else time.time()) > expires:
        return False
    return hmac.compare_digest(mac, _mac(secret, conversation_id, tenant_id, expires))
