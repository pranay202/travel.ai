"""Twilio webhooks. Called by Twilio when a call arrives; returns TwiML that opens a Media Stream to /media.

Security: every request must carry a valid X-Twilio-Signature (else 403). The tenant comes ONLY from the dialled
`To` number, looked up in the database's tenant_numbers (CONSTRAINTS #1), never from anything the caller said.
"""

from __future__ import annotations

import uuid
from xml.sax.saxutils import escape, quoteattr

from fastapi import APIRouter, HTTPException, Request, Response
from twilio.request_validator import RequestValidator

from travel_core.db import resolve_tenant
from travel_core.tools.text import mask_phone

from . import stream_auth

router = APIRouter()

# Twilio runs the verbs after <Connect> once the stream closes. A caller who hung up never hears it; one whose call
# hit the time cap, or whose agent failed, hears this instead of dead air.
STREAM_ENDED = "Sorry, this call has to end now. Please call again if you need more help."


def build_stream_twiml(host: str, conversation_id: str, tenant_id: str, secret: str = "", caller: str = "") -> str:
    # Custom <Parameter>s arrive in the Media Streams `start` message; the bridge reads them, not the caller.
    # `token` lets the bridge prove they came from this signed webhook (stream_auth.py).
    token = stream_auth.sign(secret, conversation_id, tenant_id)
    return (
        '<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
        f"<Stream url={quoteattr(f'wss://{host}/media')}>"
        f'<Parameter name="conversation_id" value={quoteattr(conversation_id)}/>'
        f'<Parameter name="tenant_id" value={quoteattr(tenant_id)}/>'
        f'<Parameter name="token" value={quoteattr(token)}/>'
        # Display-only, for the console's call record: masked here so the full number never leaves the webhook.
        f'<Parameter name="caller" value={quoteattr(mask_phone(caller) or "")}/>'
        f'<Parameter name="direction" value="{"browser" if caller.startswith("client:") else "inbound"}"/>'
        f"</Stream></Connect><Say>{escape(STREAM_ENDED)}</Say></Response>"
    )


def _say_and_hangup(text: str) -> Response:
    twiml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Say>{escape(text)}</Say><Hangup/></Response>'
    return Response(twiml, media_type="text/xml")


@router.post("/twiml/inbound")
async def inbound(request: Request) -> Response:
    settings, state = request.app.state.settings, request.app.state
    form = dict(await request.form())
    sig = request.headers.get("X-Twilio-Signature", "")
    url = f"https://{settings.public_host}{request.url.path}"
    if not RequestValidator(settings.twilio_auth_token).validate(url, form, sig):
        raise HTTPException(status_code=403, detail="bad signature")

    if not settings.calls_enabled:  # kill switch
        return _say_and_hangup("Sorry, this line is closed right now.")
    if state.active_calls >= settings.max_concurrent_calls:
        return _say_and_hangup("Sorry, all our lines are busy. Please try again in a few minutes.")
    tenant_id = await resolve_tenant(state.pool, str(form.get("To", "")))
    if tenant_id is None:
        return _say_and_hangup("Sorry, this number is not in service.")
    twiml = build_stream_twiml(
        settings.public_host, uuid.uuid4().hex, tenant_id, settings.twilio_auth_token, caller=str(form.get("From", ""))
    )
    return Response(twiml, media_type="text/xml")
