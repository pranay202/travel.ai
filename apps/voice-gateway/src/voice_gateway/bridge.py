"""Twilio Media Streams <-> travel-core voice session (one Bridge per call).

Flow (FLOW.md "Inbound call"):
  Twilio `start` (+ signed custom params) -> stream_auth.verify -> ToolGateway.start_conversation (live call record)
  -> VoiceAgentSession.start (Deepgram Welcome / Settings / SettingsApplied)
  caller audio:  Twilio `media` (b64 mulaw) --decode--> session.send_audio   (dropped until the session is ready)
  agent audio:   Handlers.on_audio --b64--> Twilio `media`
  barge-in:      Handlers.on_barge_in -> Twilio `clear` (drops audio Twilio has buffered)
  tools, transcripts, latency: inside travel-core (session -> Conversation), never on this side
  hang-up / cap / failure -> session.close -> Conversation.close(failed=...) writes the call record

The audio path never waits on the database (CONSTRAINTS #5): tool calls and audit rows run as their own tasks in
travel-core, and the record is written after the call. The Twilio socket is reached through a tiny interface
(`TwilioSocket`) so tests can drive it without a network.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from travel_core.tools.gateway import ToolGateway
from travel_core.voice.session import Handlers, VoiceAgentError, VoiceAgentSession
from travel_core.voice.settings import build_settings

from . import stream_auth

log = logging.getLogger("voice_gateway.bridge")


class TwilioSocket(Protocol):
    async def receive_text(self) -> str: ...  # raises on disconnect
    async def send_text(self, data: str) -> None: ...


@dataclass(frozen=True)
class StreamStart:
    stream_sid: str
    conversation_id: uuid.UUID
    tenant_id: str
    call_sid: str | None
    caller_masked: str | None  # masked by the webhook; display only
    direction: str


class Bridge:
    def __init__(
        self,
        twilio: TwilioSocket,
        gateway: ToolGateway,
        deepgram_api_key: str,
        auth_secret: str,
        max_call_seconds: int = 300,
        deepgram_url: str | None = None,
    ) -> None:
        self.twilio = twilio
        self.gateway = gateway
        self.deepgram_api_key = deepgram_api_key
        self.auth_secret = auth_secret
        self.max_call_seconds = max_call_seconds
        self.deepgram_url = deepgram_url
        self.stream_sid: str | None = None
        self._ready = False  # set once Deepgram has applied Settings; caller audio is dropped before that
        self._twilio_lock = asyncio.Lock()  # agent audio and `clear` are written from different tasks

    # ---- Twilio side --------------------------------------------------------------------------------------
    async def _send_twilio(self, msg: dict[str, Any]) -> None:
        async with self._twilio_lock:
            await self.twilio.send_text(json.dumps(msg))

    async def _play(self, audio: bytes) -> None:
        await self._send_twilio(
            {"event": "media", "streamSid": self.stream_sid, "media": {"payload": base64.b64encode(audio).decode()}}
        )

    async def _clear(self) -> None:
        await self._send_twilio({"event": "clear", "streamSid": self.stream_sid})

    async def _wait_for_start(self) -> StreamStart | None:
        """Consume `connected` and `start`; verify the signed params. None means refuse the stream."""
        while True:
            msg = json.loads(await self.twilio.receive_text())
            if msg.get("event") == "stop":
                return None
            if msg.get("event") != "start":
                continue
            start = msg["start"]
            p = start.get("customParameters", {})
            cid, tid, token = p.get("conversation_id", ""), p.get("tenant_id", ""), p.get("token", "")
            if not stream_auth.verify(self.auth_secret, cid, tid, token):
                log.warning("rejecting stream: bad or expired token")
                return None
            try:
                conversation_id = uuid.UUID(hex=cid)
            except ValueError:
                log.warning("rejecting stream: malformed conversation id")
                return None
            direction = p.get("direction", "inbound")
            return StreamStart(
                start["streamSid"],
                conversation_id,
                tid,
                start.get("callSid") or None,
                p.get("caller") or None,
                direction if direction in ("inbound", "browser") else "inbound",
            )

    async def _pump_caller_audio(self, session: VoiceAgentSession) -> None:
        while True:
            msg = json.loads(await self.twilio.receive_text())
            event = msg.get("event")
            if event == "media":
                if self._ready:
                    await session.send_audio(base64.b64decode(msg["media"]["payload"]))
            elif event == "stop":
                return
            # `mark` and `dtmf` are not used yet

    # ---- lifecycle ----------------------------------------------------------------------------------------
    async def run(self) -> None:
        start = await self._wait_for_start()
        if start is None:
            return
        self.stream_sid = start.stream_sid
        conversation = await self.gateway.start_conversation(
            start.tenant_id, start.direction, conversation_id=start.conversation_id, call_sid=start.call_sid,
            caller_masked=start.caller_masked,
        )  # fmt: skip
        log.info("call %s (%s): stream verified, starting the agent", conversation.conversation_id, start.tenant_id)
        session = VoiceAgentSession(
            self.deepgram_api_key,
            build_settings(conversation.tenant, start.direction),
            conversation,
            Handlers(on_audio=self._play, on_barge_in=self._clear),
            **({"url": self.deepgram_url} if self.deepgram_url else {}),
        )
        failed = True  # until the call ends without a speech-service error
        try:
            await self._run_call(session)
            failed = False
        except VoiceAgentError:
            log.exception("call %s: voice agent failed", conversation.conversation_id)
        finally:
            await conversation.close(failed=failed)
            log.info("call %s: ended (failed=%s)", conversation.conversation_id, failed)

    async def _run_call(self, session: VoiceAgentSession) -> None:
        pump = asyncio.create_task(self._pump_caller_audio(session))
        starting = asyncio.create_task(session.start())
        running: asyncio.Task | None = None
        try:
            await asyncio.wait({pump, starting}, return_when=asyncio.FIRST_COMPLETED)
            if not starting.done():
                return  # the caller hung up while Deepgram was connecting
            starting.result()  # raises VoiceAgentError if Deepgram refused us
            self._ready = True
            running = asyncio.create_task(session.run())
            # The call ends when the caller hangs up (stop), Deepgram drops, or the hard cap hits.
            done, _ = await asyncio.wait({pump, running}, timeout=self.max_call_seconds,
                                         return_when=asyncio.FIRST_COMPLETED)  # fmt: skip
            if running in done:
                running.result()  # a mid-call VoiceAgentError propagates; a clean end returns
        finally:
            for task in (pump, starting):
                task.cancel()
            await session.close()
            # run() lets an in-flight write tool land before it returns (session._finish_calls).
            await asyncio.gather(pump, starting, *([running] if running else []), return_exceptions=True)
