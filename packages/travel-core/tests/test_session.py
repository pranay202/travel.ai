"""The Deepgram client against a local server that speaks the documented Voice Agent protocol."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from websockets.asyncio.server import serve

from travel_core.db import tenant_tx
from travel_core.testing import FakeDeepgram
from travel_core.tools.gateway import ToolGateway
from travel_core.voice import session as vs
from travel_core.voice.session import Handlers, VoiceAgentError, VoiceAgentSession
from travel_core.voice.settings import build_settings

# Direct Skyline sales (test-only agent and bookings, travel_core.testing.skyline_direct).
pytestmark = pytest.mark.usefixtures("skyline_direct")


@asynccontextmanager
async def live_call(gateway, handlers=None):
    connected = asyncio.Queue()
    hang_up = asyncio.Event()

    async def handler(ws):
        dg = FakeDeepgram(ws)
        await dg.send("Welcome", request_id="r")
        dg.settings = await dg.receive()
        await dg.send("SettingsApplied")
        await connected.put(dg)
        await hang_up.wait()

    async with serve(handler, "127.0.0.1", 0) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        conversation = await gateway.start_conversation("skyline", "inbound")
        settings = build_settings(conversation.tenant, "inbound")
        session = VoiceAgentSession("key", settings, conversation, handlers, url)
        await session.start()
        running = asyncio.create_task(session.run())
        dg = await connected.get()
        dg.running = running
        try:
            yield session, dg
        finally:
            await session.close()
            hang_up.set()
            await asyncio.wait({running})
            await conversation.close()


async def prepare_agreed_change(dg):
    await dg.ask("find_booking", reference="QTX7M9", first_name="Daniel", last_name="D'Souza")
    options = (await dg.ask("search_rebooking_options"))["options"]
    held = await dg.ask("prepare_change", flight_id=options[0]["flight_id"])
    await dg.says("assistant", "That will be 6,000 rupees. Shall I go ahead?")
    await dg.says("user", "Yes please.")
    return held["confirmation_id"]


async def booked_flight(pool):
    async with tenant_tx(pool, "skyline") as conn:
        return await conn.fetchval("SELECT left(flight_id, 5) FROM travel_bookings WHERE reference = 'QTX7M9'")


async def test_handshake_and_full_change(gateway, pool):
    async with live_call(gateway) as (_, dg):
        assert dg.token == "Token key"
        assert dg.settings["type"] == "Settings"
        cid = await prepare_agreed_change(dg)
        assert (await dg.ask("commit_change", confirmation_id=cid))["done"]
    assert await booked_flight(pool) == "SK203"


async def test_audio_barge_in_and_redacted_transcripts(gateway):
    seen = []

    async def audio(chunk):
        seen.append(chunk)

    async def barge_in():
        seen.append("clear")

    async def transcript(role, text):
        seen.append((role, text))

    async with live_call(gateway, Handlers(audio, barge_in, transcript)) as (session, dg):
        await session.send_audio(b"caller")
        assert await dg.receive() == b"caller"
        await dg.ws.send(b"agent")
        await dg.send("UserStartedSpeaking")
        await dg.says("user", "my card is 4242 4242 4242 4242")
        await asyncio.sleep(0.05)
    assert seen == [b"agent", "clear", ("user", "my card is [redacted]")]


async def test_thought_signature_is_echoed_and_server_side_calls_ignored(gateway):
    async with live_call(gateway) as (_, dg):
        ours = {"id": "a", "name": "get_fare_rules", "arguments": "{}", "client_side": True, "thought_signature": "s"}
        theirs = {"id": "b", "name": "end_call", "arguments": "{}", "client_side": False}
        await dg.send("FunctionCallRequest", functions=[theirs, ours])
        response = await dg.receive()
        assert (response["id"], response["thought_signature"]) == ("a", "s")
        await dg.silent()


class SlowBackend:
    """Wraps the mock with a pause so tests can interrupt a call in progress."""

    def __init__(self, inner, slow_method, seconds):
        self._inner, self._slow, self._seconds = inner, slow_method, seconds

    def __getattr__(self, name):
        method = getattr(self._inner, name)

        async def paused(*args):
            await asyncio.sleep(self._seconds)
            return await method(*args)

        return paused if name == self._slow else method


async def test_slow_tool_gets_a_filler_that_is_not_a_read_back(pool, backend):
    gateway = ToolGateway(pool, SlowBackend(backend, "get_booking", 0.5))
    async with live_call(gateway) as (_, dg):
        await dg.request("find_booking", reference="QTX7M9", first_name="Daniel", last_name="D'Souza")
        filler = await dg.receive()
        assert (filler["type"], filler["behavior"]) == ("InjectAgentMessage", "queue")
        assert (await dg.receive())["type"] == "FunctionCallResponse"

    async with live_call(ToolGateway(pool, backend)) as (_, dg):
        await dg.ask("find_booking", reference="QTX7M9", first_name="Daniel", last_name="D'Souza")
        options = (await dg.ask("search_rebooking_options"))["options"]
        held = await dg.ask("prepare_change", flight_id=options[0]["flight_id"])
        await dg.says("assistant", vs.FILLER)
        await dg.says("user", "Yes.")
        result = await dg.ask("commit_change", confirmation_id=held["confirmation_id"])
        assert result["error"] == "not_confirmed"


async def test_cancelled_read_is_never_answered(pool, backend):
    async with live_call(ToolGateway(pool, SlowBackend(backend, "get_booking", 0.2))) as (_, dg):
        await dg.request("find_booking", reference="QTX7M9", first_name="Daniel", last_name="D'Souza")
        await asyncio.sleep(0.05)
        await dg.send("FunctionCallCancelled", functions=[{"id": "fc_1", "name": "find_booking"}])
        await dg.silent(0.4)


@pytest.mark.parametrize("cancel_after", [0.05, 0.25])
async def test_cancelled_write_finishes_and_the_model_learns_of_it(pool, backend, cancel_after):
    """Cancelled during the write (0.05 s) or just after it was answered (0.25 s): same outcome."""
    async with live_call(ToolGateway(pool, SlowBackend(backend, "execute", 0.15))) as (_, dg):
        cid = await prepare_agreed_change(dg)
        await dg.request("commit_change", "fc_w", confirmation_id=cid)
        await asyncio.sleep(cancel_after)
        await dg.send("FunctionCallCancelled", functions=[{"id": "fc_w", "name": "commit_change"}])
        message = await dg.receive()
        if message["type"] == "FunctionCallResponse":
            message = await dg.receive()
        assert message["type"] == "UpdatePrompt" and "SK203" in message["prompt"]
    assert await booked_flight(pool) == "SK203"


async def test_hang_up_during_a_write_still_completes_it(pool, backend):
    async with live_call(ToolGateway(pool, SlowBackend(backend, "execute", 0.2))) as (session, dg):
        cid = await prepare_agreed_change(dg)
        await dg.request("commit_change", confirmation_id=cid)
        await asyncio.sleep(0.05)
        await session.close()
    assert await booked_flight(pool) == "SK203"


async def test_keepalive_only_when_no_audio_flows(gateway, monkeypatch):
    monkeypatch.setattr(vs, "KEEPALIVE_S", 0.1)
    async with live_call(gateway) as (_, dg):
        assert (await dg.receive())["type"] == "KeepAlive"


async def test_deepgram_error_ends_the_session(gateway):
    async with live_call(gateway) as (_, dg):
        await dg.send("Error", code="FAILED_TO_THINK", description="no provider")
        with pytest.raises(VoiceAgentError, match="FAILED_TO_THINK"):
            await dg.running


async def test_dropped_connection_ends_the_session(gateway):
    async with live_call(gateway) as (_, dg):
        dg.ws.transport.abort()
        with pytest.raises(VoiceAgentError, match="dropped"):
            await dg.running


async def test_rejected_settings_fail_the_start(call):
    async def reject(ws):
        await ws.send('{"type": "Welcome"}')
        await ws.recv()
        await ws.send('{"type": "Error", "code": "INVALID_SETTINGS", "description": "bad"}')

    async with serve(reject, "127.0.0.1", 0) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        with pytest.raises(VoiceAgentError, match="INVALID_SETTINGS"):
            await VoiceAgentSession("key", {"type": "Settings"}, call, url=url).start()


async def test_unreachable_service_fails_the_start(call):
    with pytest.raises(VoiceAgentError, match="could not start"):
        await VoiceAgentSession("key", {}, call, url="ws://127.0.0.1:1").start()


async def test_settings_contents(call):
    settings = build_settings(call.tenant, "outbound")
    assert settings["audio"]["input"] == {"encoding": "mulaw", "sample_rate": 8000}
    agent = settings["agent"]
    # Before verification an outbound greeting must not reveal the disruption.
    assert "cancel" not in agent["greeting"].lower()
    for think in agent["think"]:
        assert len(think["prompt"]) < 25_000
        deferred = {f["name"] for f in think["functions"] if f.get("defer_until_eot")}
        assert deferred >= {"commit_change", "cancel_booking", "request_human"}
        assert all("endpoint" not in f for f in think["functions"])
