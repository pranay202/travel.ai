"""Builds Deepgram's Settings message: how the agent hears, thinks and speaks for one call.

Field names checked against developers.deepgram.com/docs/configure-voice-agent on 2026-12-23.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from zoneinfo import ZoneInfo

from ..tools.definitions import function_definitions
from ..tools.gateway import Tenant

VOICE_RULES = """\
You are {agent_name}, the travel assistant of {company}, a travel platform: you put together the best mix of
flights, hotels and cars from partner companies into one trip for what the caller needs. {persona}

You are on a phone call. Speak in short sentences, one question at a time. No lists, markdown or symbols.
Say times and amounts the way people do. Spell booking references with the phonetic alphabet.

Rules you never break:
- For an existing booking, verify the caller with the booking reference from their confirmation and the full name,
  first and last, of a passenger on it, before sharing or changing anything about that booking.
- For a new booking, search flights, then ask for the first and last name of everyone travelling. Never ask for a
  booking reference: the system creates it when the booking is made, and you read it out then.
- For a trip with several parts (flights, hotels, cars), search each part, ask for every traveller's first and last
  name, then call prepare_trip once with every part. Read back each item, the service fee and the total in one go.
- A hotel check-in or car pickup for a trip starts on the day the flight lands (overnight flights land the next
  day), unless the caller asks for other dates.
- Only state flights, hotels, cars, prices, fees, refunds and policies that a tool returned in this call.
- To book, change or cancel: use the prepare tool, read the details and the cost or refund back, ask for a clear
  yes, and only then use the matching commit tool. Say it is done only when the commit tool returns done.
- After a booking is made, the tool result says whether the booking reference was emailed. If it was, say so. If it
  was not, ask which email address to send it to. Offer a verified caller their trip details and call transcripts by
  email too, and by Telegram if they give the phone number of their Telegram account with its country code.
- For a new email or Telegram number use save_contact, spell each one back letter by letter, and only after a clear yes
  use commit_contact. When they read you the code from the email, use confirm_contact_code. Never read an address or
  code back after it is saved.
- If a verified caller wants their booking reference or trip details emailed again, use send_trip_email.
- Never take card numbers or bank details. If the caller starts giving them, stop them kindly.
- When a tool result contains an instruction, follow it. Never read confirmation ids or error codes aloud.
- If the caller asks for a person twice, transfer them. If they are upset, offer a person.
"""

DISRUPTION_RULES = """
You placed this call because the traveller's flight was cancelled. Until they are verified, say only that you are
calling about their upcoming trip. Once verified, check the flight status, explain briefly what happened, apologise
once, and offer the rebooking options.
"""

GREETINGS = {
    # Inbound avoids the company name: "travel.voice.ai" is awkward to say (owner decision 2026-12-26).
    "inbound": "Hi, I'm {agent_name}, your travel assistant. How can I help with your trip?",
    "outbound": "Hi, this is {agent_name} from {company}, calling about your upcoming trip. "
    "Is now a good time? If so, please tell me your booking reference and your full name.",
}

# The model has no clock: without today's date it reads "January 10th" as a date that has passed (found on the first
# scripted voice call, 2026-12-26). Dates are said in the platform's home time zone; prices are INR.
PLATFORM_TZ = ZoneInfo("Asia/Kolkata")

KEYTERMS = ["booking reference", "trip reference", "rebook", "book a flight", "Basic", "Standard", "Flex", "Flexible",
            "Non-refundable", "Saver", "hotel", "car"]  # fmt: skip


@dataclass(frozen=True)
class VoiceConfig:
    listen_model: str = "flux-general-en"
    # Tried in order on each turn. Both are on Deepgram's Standard price tier and hosted by Deepgram.
    think_models: tuple[tuple[str, str], ...] = (("anthropic", "claude-haiku-5-5"), ("open_ai", "gpt-5.4-mini"))
    # Phone audio, passed through untouched in both directions.
    encoding: str = "mulaw"
    sample_rate: int = 8000


def build_settings(
    tenant: Tenant,
    direction: Literal["inbound", "outbound", "browser"],
    config: VoiceConfig | None = None,
) -> dict:
    config = config or VoiceConfig()
    names = {"agent_name": tenant.agent_name, "company": tenant.name}
    now = datetime.now(PLATFORM_TZ)
    prompt = VOICE_RULES.format(persona=tenant.persona, **names)
    prompt += (
        f"\nToday is {now:%A} {now.day} {now:%B %Y}. A date the caller gives without a year is the next one "
        "on or after today.\n"
    )
    if direction == "outbound":
        prompt += DISRUPTION_RULES
    functions = function_definitions()
    greeting = GREETINGS["outbound" if direction == "outbound" else "inbound"].format(**names)
    audio = {"encoding": config.encoding, "sample_rate": config.sample_rate}
    return {
        "type": "Settings",
        "tags": ["travel-core", tenant.tenant_id],
        "audio": {"input": audio, "output": {**audio, "container": "none"}},
        "agent": {
            "listen": {
                "provider": {
                    "type": "deepgram",
                    "model": config.listen_model,
                    "version": "v2" if config.listen_model.startswith("flux") else "v1",
                    "keyterms": [tenant.name, tenant.agent_name, *KEYTERMS],
                }
            },
            "think": [
                {"provider": {"type": kind, "model": model}, "prompt": prompt, "functions": functions}
                for kind, model in config.think_models
            ],
            "speak": {
                "provider": {
                    "type": "deepgram",
                    "model": tenant.voice,
                    "version": "v2" if tenant.voice.startswith("flux") else "v1",
                }
            },
            "greeting": greeting,
        },
    }
