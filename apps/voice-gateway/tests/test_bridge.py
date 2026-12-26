"""The bridge between a (fake) Twilio Media Stream and the travel-core session on a (fake) Deepgram."""

import asyncio
import base64
import json
import uuid

import pytest

from travel_core.db import tenant_tx
from travel_core.testing import fake_deepgram
from voice_gateway import stream_auth
from voice_gateway.bridge import Bridge

# Direct Skyline sales (test-only agent and bookings, travel_core.testing.skyline_direct).
pytestmark = pytest.mark.usefixtures("skyline_direct")

SECRET = "twilio-auth-token"


class FakeTwilio:
    """Tests push Media Stream events in; whatever the bridge sends to Twilio lands in `sent`."""

    def __init__(self):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []

    async def receive_text(self) -> str:
        msg = await self.inbox.get()
        if msg is None:
            raise ConnectionError("Twilio closed the socket")
        return json.dumps(msg)

    async def send_text(self, data: str) -> None:
        self.sent.append(json.loads(data))

    def push(self, event: str, **fields) -> None:
        self.inbox.put_nowait({"event": event, **fields})

    def start(self, tenant="skyline", token=None, cid=None):
        cid = cid or uuid.uuid4().hex
        params = {"conversation_id": cid, "tenant_id": tenant, "caller": "+15 ••••• 22674", "direction": "inbound",
                  "token": token if token is not None else stream_auth.sign(SECRET, cid, tenant)}  # fmt: skip
        self.push("connected")
        self.push("start", start={"streamSid": "MZ1", "callSid": "CA1", "customParameters": params})
        return uuid.UUID(hex=cid)

    def media(self, payload: bytes) -> None:
        self.push("media", media={"payload": base64.b64encode(payload).decode()})


async def until(predicate, seconds=2.0):
    for _ in range(int(seconds / 0.01)):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


async def record(pool, conversation_id, tenant="skyline"):
    async with tenant_tx(pool, tenant) as conn:
        return await conn.fetchrow("SELECT * FROM conversations WHERE conversation_id = $1", conversation_id)


def bridge(twilio, gateway, url, max_call_seconds=5):
    return Bridge(twilio, gateway, "dg-key", SECRET, max_call_seconds, deepgram_url=url)


async def test_full_call_audio_barge_in_tools_and_record(gateway, pool):
    async with fake_deepgram() as (url, connections):
        twilio = FakeTwilio()
        cid = twilio.start()
        running = asyncio.create_task(bridge(twilio, gateway, url).run())
        dg = await asyncio.wait_for(connections.get(), 2)
        assert dg.token == "Token dg-key"
        assert "I'm Test," in dg.settings["agent"]["greeting"]  # the (test-lent) Skyline agent from the signed stream
        assert (await record(pool, cid))["ended_at"] is None  # live in the console while the call runs

        twilio.media(b"caller-audio")
        assert await dg.receive() == b"caller-audio"
        await dg.ws.send(b"agent-audio")
        await until(lambda: any(m["event"] == "media" for m in twilio.sent))
        await dg.send("UserStartedSpeaking")
        await until(lambda: any(m["event"] == "clear" for m in twilio.sent))

        await dg.says("user", "It's Q T X 7 M 9, Daniel D'Souza.")
        found = await dg.ask("find_booking", reference="QTX7M9", first_name="Daniel", last_name="D'Souza")
        assert found["verified"]
        await dg.says("assistant", "Thanks Daniel, I have your booking.")

        twilio.push("stop")
        await asyncio.wait_for(running, 3)
    row = await record(pool, cid)
    assert (row["call_sid"], row["caller_masked"]) == ("CA1", "+15 ••••• 22674")
    assert row["ended_at"] is not None and row["barge_ins"] == 1 and row["booking_reference"] == "QTX7M9"
    assert row["intent"] == "status" and row["outcome"] == "abandoned"  # one exchange, then the caller hung up
    agent_media = next(m for m in twilio.sent if m["event"] == "media")
    assert base64.b64decode(agent_media["media"]["payload"]) == b"agent-audio"


@pytest.mark.parametrize("token", ["", "garbage", "1.deadbeef"])
async def test_forged_stream_is_refused_before_anything_opens(gateway, pool, token):
    async with fake_deepgram() as (url, connections):
        twilio = FakeTwilio()
        cid = twilio.start(token=token)
        await asyncio.wait_for(bridge(twilio, gateway, url).run(), 2)
        assert connections.empty()
    assert await record(pool, cid) is None


async def test_token_is_bound_to_the_tenant(gateway, pool):
    async with fake_deepgram() as (url, connections):
        twilio = FakeTwilio()
        cid = uuid.uuid4().hex
        twilio.start(tenant="platform", token=stream_auth.sign(SECRET, cid, "skyline"), cid=cid)
        await asyncio.wait_for(bridge(twilio, gateway, url).run(), 2)
        assert connections.empty()


async def test_hard_call_cap_ends_the_call(gateway, pool):
    async with fake_deepgram() as (url, connections):
        twilio = FakeTwilio()
        cid = twilio.start()
        running = asyncio.create_task(bridge(twilio, gateway, url, max_call_seconds=0.3).run())
        await asyncio.wait_for(connections.get(), 2)
        await asyncio.wait_for(running, 3)  # nobody hung up: the cap ended it
    assert (await record(pool, cid))["ended_at"] is not None


async def test_deepgram_refusing_settings_marks_the_call_failed(gateway, pool):
    async with fake_deepgram(accept=False) as (url, _):
        twilio = FakeTwilio()
        cid = twilio.start()
        await asyncio.wait_for(bridge(twilio, gateway, url).run(), 3)
    assert (await record(pool, cid))["outcome"] == "failed"


async def test_twilio_dropping_mid_call_still_closes_the_record(gateway, pool):
    async with fake_deepgram() as (url, connections):
        twilio = FakeTwilio()
        cid = twilio.start()
        running = asyncio.create_task(bridge(twilio, gateway, url).run())
        await asyncio.wait_for(connections.get(), 2)
        twilio.inbox.put_nowait(None)  # socket error instead of a clean `stop`
        await asyncio.wait_for(running, 3)
    assert (await record(pool, cid))["ended_at"] is not None
