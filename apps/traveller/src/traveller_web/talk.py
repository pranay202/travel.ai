"""One traveller's conversation: a browser WebSocket <-> a travel-core voice session (one Talk per connection).

Flow:
  page opens /talk (main.py checks origin, sign-in and limits)
  -> ToolGateway.start_conversation("browser", customer_ids=the account's) (live call record)
  -> VoiceAgentSession.start (Deepgram) -> {"type": "ready"}
  microphone:   binary frames, 16-bit little-endian mono PCM at 24 kHz -> session.send_audio
  typing:       {"type": "text", "text": ...}                          -> session.send_text
  Dora's voice: Handlers.on_audio     -> binary frames, same format
  barge-in:     Handlers.on_barge_in  -> {"type": "interrupt"} (the page drops audio it has queued)
  transcript:   Handlers.on_transcript -> {"type": "say", role, text}, already redacted
  tools:        _Watched.call         -> {"type": "working", label} and {"type": "card", card} (cards.py)
  end:          {"type": "end"}, a closed tab, the time cap or a failure -> Conversation.close writes the record

The phone's twin is voice-gateway's Bridge. Both only move audio: verification, consent, tenant isolation and records
live in travel-core and are the same for a phone call and for this page.
"""

import asyncio
import json
import logging
from typing import Any, Protocol

from travel_core.tools.gateway import Conversation, ToolGateway
from travel_core.tools.text import mask_phone
from travel_core.travel.backend import Trip
from travel_core.travellers import Account
from travel_core.voice.session import Handlers, VoiceAgentError, VoiceAgentSession
from travel_core.voice.settings import VoiceConfig, build_settings

from .cards import WORKING, card_for

log = logging.getLogger("traveller_web.talk")

AUDIO = VoiceConfig(encoding="linear16", sample_rate=24000)  # both directions; the page resamples its microphone
MAX_TEXT = 500  # characters in one typed message

# Added to the shared prompt for this page only, so phone calls keep exactly the prompt they have.
WEB_RULES = """
This conversation is on the travel.voice.ai website, not a phone call. The traveller hears you, reads your words, and
sees a card with every search result, quote and booking. They may type instead of speaking. Do not read out every
option on a card: mention the best one or two and ask which they prefer. Before booking, changing or cancelling, still
say the details and the total and ask for a clear yes.

The traveller is signed in as {name}. Ask who is travelling; if it is only them, use that name. Never ask for their
email: booking references go to the email they signed in with, automatically.
{trips}"""
TRIPS_IN_PROMPT = 5


class BrowserSocket(Protocol):
    """The part of Starlette's WebSocket this module uses, so tests can drive it without a network."""

    async def receive(self) -> dict[str, Any]: ...
    async def send_text(self, data: str) -> None: ...
    async def send_bytes(self, data: bytes) -> None: ...


class _Watched:
    """The call's Conversation, as the voice session sees it, with every tool call also reported to the page."""

    def __init__(self, conversation: Conversation, talk: "Talk"):
        self._conversation = conversation
        self._talk = talk

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conversation, name)

    async def call(self, name: str, arguments: str) -> dict:
        await self._talk.send({"type": "working", "label": WORKING.get(name, "One moment")})
        try:
            result = await self._conversation.call(name, arguments)
        finally:
            await self._talk.send({"type": "working", "label": None})
        try:
            card = card_for(name, result)
        except Exception:  # a card is a nicety: Dora must still get her answer
            log.exception("no card for %s", name)
            card = None
        if card:
            await self._talk.send({"type": "card", "card": card})
        return result


class Talk:
    def __init__(
        self,
        browser: BrowserSocket,
        gateway: ToolGateway,
        tenant_id: str,
        account: Account,
        trips: list[Trip],
        deepgram_api_key: str,
        deepgram_url: str,
        max_seconds: float,
    ):
        """tenant_id and account come from the server (the platform's id, the session cookie), never from what the
        page sends (CONSTRAINTS #1)."""
        self._browser = browser
        self._gateway = gateway
        self._tenant_id = tenant_id
        self._account = account
        self._trips = trips
        self._api_key = deepgram_api_key
        self._url = deepgram_url
        self._max_seconds = max_seconds
        self._lock = asyncio.Lock()  # audio, transcript and cards are sent from different tasks
        self._gone = False
        self._ready = False  # set once Deepgram has applied Settings; anything sent before that is dropped

    # --- to the page ---

    async def send(self, message: dict[str, Any] | bytes) -> None:
        """Send one frame. A closed tab is not an error here: _listen notices it and ends the conversation."""
        if self._gone:
            return
        try:
            async with self._lock:
                if isinstance(message, bytes):
                    await self._browser.send_bytes(message)
                else:
                    await self._browser.send_text(json.dumps(message))
        except Exception:
            self._gone = True

    async def _interrupt(self) -> None:
        await self.send({"type": "interrupt"})

    async def _transcript(self, role: str, text: str) -> None:
        await self.send({"type": "say", "role": role, "text": text})

    # --- from the page ---

    async def _listen(self, session: VoiceAgentSession) -> None:
        """Pass on what the traveller says or types until they leave."""
        while True:
            frame = await self._browser.receive()
            if frame["type"] == "websocket.disconnect":
                self._gone = True
                return
            if audio := frame.get("bytes"):
                if self._ready and len(audio) % 2 == 0:
                    await session.send_audio(audio)
                continue
            try:
                message = json.loads(frame.get("text") or "")
                kind = message.get("type")
            except (ValueError, AttributeError):
                continue
            if kind == "end":
                return
            text = message.get("text")
            if kind == "text" and self._ready and isinstance(text, str) and text.strip():
                await session.send_text(text.strip()[:MAX_TEXT])

    # --- lifecycle ---

    async def run(self) -> None:
        conversation = await self._gateway.start_conversation(
            self._tenant_id,
            "browser",
            caller_masked=mask_phone("client:web"),
            customer_ids=self._account.customer_ids,
        )
        log.info("web conversation %s: starting the agent", conversation.conversation_id)
        session = VoiceAgentSession(
            self._api_key,
            _settings(conversation, self._account, self._trips),
            _Watched(conversation, self),
            Handlers(on_audio=self.send, on_barge_in=self._interrupt, on_transcript=self._transcript),
            url=self._url,
        )
        reason = "error"  # until the conversation ends without a speech-service error
        try:
            reason = await self._converse(session)
        except VoiceAgentError:
            log.exception("web conversation %s: voice agent failed", conversation.conversation_id)
        finally:
            await conversation.close(failed=reason == "error")
            log.info("web conversation %s: ended (%s)", conversation.conversation_id, reason)
        await self.send({"type": "ended", "reason": reason})

    async def _converse(self, session: VoiceAgentSession) -> str:
        """Run until someone or something ends it. Returns why: "left" or "time"."""
        listening = asyncio.create_task(self._listen(session))
        starting = asyncio.create_task(session.start())
        running: asyncio.Task | None = None
        try:
            await asyncio.wait({listening, starting}, return_when=asyncio.FIRST_COMPLETED)
            if not starting.done():
                return "left"  # closed the page while Deepgram was connecting
            starting.result()  # raises VoiceAgentError if Deepgram refused us
            self._ready = True
            await self.send({"type": "ready", "max_seconds": self._max_seconds})
            running = asyncio.create_task(session.run())
            done, _ = await asyncio.wait({listening, running}, timeout=self._max_seconds,
                                         return_when=asyncio.FIRST_COMPLETED)  # fmt: skip
            if running in done:
                running.result()  # a mid-call VoiceAgentError propagates
            return "left" if done else "time"
        finally:
            for task in (listening, starting):
                task.cancel()
            await session.close()
            # run() lets an in-flight write tool land before it returns (session._finish_calls).
            await asyncio.gather(listening, starting, *([running] if running else []), return_exceptions=True)


def _settings(conversation: Conversation, account: Account, trips: list[Trip]) -> dict:
    """The phone agent's settings with browser audio, this page's extra rules, and who is signed in."""
    settings = build_settings(conversation.tenant, "browser", AUDIO)
    rules = WEB_RULES.format(name=account.name, trips=_trips_rule(trips))
    for think in settings["agent"]["think"]:
        think["prompt"] += rules
    settings["agent"]["greeting"] = (
        f"Hi {account.first_name}, I'm {conversation.tenant.agent_name}, your travel assistant. "
        "How can I help with your trip?"
    )
    return settings


def _trips_rule(trips: list[Trip]) -> str:
    if not trips:
        return "They have no trips booked yet.\n"
    lines = [
        f"- {t.reference}, {t.status.replace('_', ' ')}: {_places(t)}" for t in trips[:TRIPS_IN_PROMPT]
    ]  # newest first
    return (
        "Their own trips, newest first. When they ask about one, call find_booking with its reference and their name "
        "straight away: do not ask them for a reference or a name.\n" + "\n".join(lines) + "\n"
    )


def _places(trip: Trip) -> str:
    """Enough to tell trips apart; find_booking gives the details."""
    parts = []
    for i in trip.items:
        s = i.summary
        parts.append(f"flight {s.get('from')} to {s.get('to')}" if i.kind == "flight"
                     else f"{i.kind} in {s.get('city')}")  # fmt: skip
    return ", ".join(parts)
