"""One Deepgram Voice Agent connection: speech-to-text, LLM and text-to-speech for a single call.

The media bridge (voice-gateway bridge.py, or cli chat) owns the phone side. It pushes caller audio in with
send_audio and receives agent audio and barge-in signals through Handlers. Tool calls are answered here, off the
audio path, by the call's Conversation, which this session also feeds with transcripts and timing for the record.
"""

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, WebSocketException

from ..tools.definitions import TOOLS
from ..tools.gateway import TOOL_TIMEOUT_S, Conversation
from ..tools.text import redact

log = logging.getLogger(__name__)

DEEPGRAM_URL = "wss://agent.deepgram.com/v1/agent/converse"
START_TIMEOUT_S = 10.0
KEEPALIVE_S = 8.0
FILLER_AFTER_S = 0.3
FILLER = "One moment, let me check that."
WRITE = "write"  # task name for calls that must not be interrupted


class VoiceAgentError(Exception):
    """The speech service failed. The call needs a spoken apology and a person or callback."""


async def _ignore(*_args) -> None:
    pass


@dataclass(frozen=True)
class Handlers:
    on_audio: Callable[[bytes], Awaitable[None]] = _ignore
    # The caller started talking: drop any agent audio that is still queued (Twilio `clear`).
    on_barge_in: Callable[[], Awaitable[None]] = _ignore
    # role ("user" or "assistant") and text, already redacted for display and storage.
    on_transcript: Callable[[str, str], Awaitable[None]] = _ignore
    on_agent_done: Callable[[], Awaitable[None]] = _ignore


class VoiceAgentSession:
    def __init__(
        self,
        api_key: str,
        settings: dict,
        conversation: Conversation,
        handlers: Handlers | None = None,
        url: str = DEEPGRAM_URL,
    ):
        self._api_key = api_key
        self._settings = settings
        self._conversation = conversation
        self._handlers = handlers or Handlers()
        self._url = url
        self._ws: ClientConnection | None = None
        self._last_audio = 0.0
        self._calls: dict[str, asyncio.Task] = {}
        self._voided: set[str] = set()
        self._write_results: dict[str, dict] = {}

    async def start(self) -> None:
        """Connect and configure. Returns once Deepgram is ready for audio."""
        try:
            async with asyncio.timeout(START_TIMEOUT_S):
                self._ws = await connect(
                    self._url, additional_headers={"Authorization": f"Token {self._api_key}"}, max_size=None
                )
                await self._expect("Welcome")
                await self._send(self._settings)
                await self._expect("SettingsApplied")
        except (TimeoutError, OSError, WebSocketException) as e:
            await self.close()
            raise VoiceAgentError(f"could not start the voice agent: {type(e).__name__} {e}") from e
        except VoiceAgentError:
            await self.close()
            raise

    async def run(self) -> None:
        """Handle events until the call ends. Raises VoiceAgentError if Deepgram fails mid-call."""
        keepalive = asyncio.create_task(self._keep_alive())
        try:
            async for message in self._ws:
                if isinstance(message, bytes):
                    await self._handlers.on_audio(message)
                else:
                    await self._on_event(json.loads(message))
        except ConnectionClosed as e:
            raise VoiceAgentError(f"voice agent connection dropped: {e}") from e
        finally:
            keepalive.cancel()
            await self._finish_calls()

    async def send_audio(self, chunk: bytes) -> None:
        self._last_audio = time.monotonic()
        try:
            await self._ws.send(chunk)
        except ConnectionClosed:
            pass  # run() reports the drop

    async def send_text(self, text: str) -> None:
        """Say something as the caller, without audio. For text chat and tests."""
        await self._send({"type": "InjectUserMessage", "content": text})

    async def close(self) -> None:
        if self._ws:
            await self._ws.close()

    # --- events ---

    async def _on_event(self, event: dict) -> None:
        match event.get("type"):
            case "UserStartedSpeaking":
                self._conversation.caller_interrupted()
                await self._handlers.on_barge_in()
            case "AgentStartedSpeaking":
                self._conversation.agent_started_speaking(event.get("total_latency"))
            case "ConversationText":
                await self._on_text(event["role"], event["content"])
            case "FunctionCallRequest":
                for function in event["functions"]:
                    if function["client_side"]:
                        self._start_call(function)
            case "FunctionCallCancelled":
                for function in event["functions"]:
                    await self._void_call(function["id"], function["name"])
            case "AgentAudioDone":
                await self._handlers.on_agent_done()
            case "Error":
                raise VoiceAgentError(f"{event.get('code')}: {event.get('description')}")
            case "Warning":
                log.warning("deepgram warning %s: %s", event.get("code"), event.get("description"))

    async def _on_text(self, role: str, content: str) -> None:
        # The guard needs the raw words; everything else gets the redacted ones.
        if role == "user":
            self._conversation.heard_caller(content)
        elif content.strip() != FILLER:  # a filler line is not a read-back
            self._conversation.heard_agent(content)
        await self._handlers.on_transcript(role, redact(content))

    # --- function calls ---

    def _start_call(self, function: dict) -> None:
        name = WRITE if _irreversible(function["name"]) else None
        self._calls[function["id"]] = asyncio.create_task(self._answer(function), name=name)

    async def _answer(self, function: dict) -> None:
        call_id, name = function["id"], function["name"]
        filler = asyncio.create_task(self._say_filler())
        try:
            result = await self._conversation.call(name, function["arguments"])
        finally:
            filler.cancel()
        if _irreversible(name):
            self._write_results[call_id] = result
        if call_id in self._voided:
            await self._correct_model(result)
            return
        response = {"type": "FunctionCallResponse", "id": call_id, "name": name, "content": json.dumps(result)}
        if "thought_signature" in function:
            response["thought_signature"] = function["thought_signature"]
        await self._send(response)

    async def _void_call(self, call_id: str, name: str) -> None:
        """Deepgram dropped this call because the caller spoke again, and ignores any answer to it.

        Reads are simply stopped. A write runs to the end, and the model is told separately if it succeeded,
        so it never believes a completed change did not happen.
        """
        task = self._calls.get(call_id)
        if task is None:
            return
        self._voided.add(call_id)
        if not _irreversible(name):
            task.cancel()
        elif call_id in self._write_results:
            await self._correct_model(self._write_results[call_id])

    async def _correct_model(self, result: dict) -> None:
        if result.get("done"):
            fact = f"\nFact from the booking system: this is already done: {json.dumps(result)}"
            await self._send({"type": "UpdatePrompt", "prompt": fact})

    async def _say_filler(self) -> None:
        await asyncio.sleep(FILLER_AFTER_S)
        await self._send({"type": "InjectAgentMessage", "behavior": "queue", "message": FILLER})

    async def _finish_calls(self) -> None:
        """At hang-up, let a write in progress land and drop everything else."""
        writes = []
        for task in self._calls.values():
            if task.get_name() == WRITE:
                writes.append(task)
            else:
                task.cancel()
        if writes:
            await asyncio.wait(writes, timeout=TOOL_TIMEOUT_S + 1)

    # --- wire ---

    async def _send(self, message: dict) -> None:
        try:
            await self._ws.send(json.dumps(message))
        except ConnectionClosed:
            log.info("dropped %s: connection closed", message["type"])

    async def _expect(self, wanted: str) -> None:
        async for raw in self._ws:
            if isinstance(raw, bytes):
                continue
            event = json.loads(raw)
            if event["type"] == wanted:
                return
            if event["type"] == "Error":
                raise VoiceAgentError(f"{event.get('code')}: {event.get('description')}")
            if event["type"] == "Warning":
                log.warning("deepgram warning %s: %s", event.get("code"), event.get("description"))
        raise VoiceAgentError(f"connection closed while waiting for {wanted}")

    async def _keep_alive(self) -> None:
        while True:
            await asyncio.sleep(KEEPALIVE_S)
            if time.monotonic() - self._last_audio >= KEEPALIVE_S:
                await self._send({"type": "KeepAlive"})


def _irreversible(name: str) -> bool:
    return name in TOOLS and TOOLS[name].irreversible
