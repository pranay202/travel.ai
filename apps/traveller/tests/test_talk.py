"""A traveller's conversation between a (fake) browser and the travel-core session on a (fake) Deepgram."""

import asyncio
import json

import pytest

from travel_core import travellers
from travel_core.db import tenant_tx
from travel_core.testing import fake_deepgram
from travel_core.travellers import Account
from traveller_web.talk import MAX_TEXT, Talk


class FakeBrowser:
    """Tests push frames in as the page would; whatever the server sends lands in `sent` (JSON) and `audio`."""

    def __init__(self):
        self.inbox: asyncio.Queue = asyncio.Queue()
        self.sent: list[dict] = []
        self.audio: list[bytes] = []
        self.closed = False

    async def receive(self) -> dict:
        return await self.inbox.get()

    async def send_text(self, data: str) -> None:
        if self.closed:
            raise RuntimeError("the tab is closed")
        self.sent.append(json.loads(data))

    async def send_bytes(self, data: bytes) -> None:
        if self.closed:
            raise RuntimeError("the tab is closed")
        self.audio.append(data)

    def push(self, message: dict | bytes | str) -> None:
        if isinstance(message, bytes):
            frame = {"bytes": message}
        else:
            frame = {"text": message if isinstance(message, str) else json.dumps(message)}
        self.inbox.put_nowait({"type": "websocket.receive", **frame})

    def close_tab(self) -> None:
        self.closed = True
        self.inbox.put_nowait({"type": "websocket.disconnect"})

    def of(self, type_: str) -> list[dict]:
        return [m for m in self.sent if m["type"] == type_]


async def until(predicate, seconds=2.0):
    for _ in range(int(seconds / 0.01)):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("condition not reached")


async def last_record(pool):
    async with tenant_tx(pool, "platform") as conn:
        return await conn.fetchrow("SELECT * FROM conversations ORDER BY started_at DESC LIMIT 1")


@pytest.fixture(autouse=True)
async def asha(pool, backend) -> Account:
    """The signed-in traveller every conversation here belongs to."""
    global ASHA
    async with tenant_tx(pool, "platform") as conn:
        customer = str(await conn.fetchval("""INSERT INTO travel_customers (tenant_id, first_name, last_name, email)
            VALUES ('platform', 'Asha', 'Rao', 'asha@example.com') RETURNING customer_id"""))  # fmt: skip
        await conn.execute("""INSERT INTO traveller_contacts (tenant_id, customer_id, channel, address, status,
            verified_at) VALUES ('platform', $1, 'email', 'asha@example.com', 'verified', now())""",
            customer)  # fmt: skip
    ASHA = Account("a1", "asha@example.com", "Asha", "Rao", (customer,))
    return ASHA


ASHA: Account


def talk(browser, gateway, url, max_seconds=5.0, trips=()):
    return Talk(browser, gateway, "platform", ASHA, list(trips), "dg-key", url, max_seconds)


async def begin(browser, gateway, url, connections, **over):
    running = asyncio.create_task(talk(browser, gateway, url, **over).run())
    dg = await asyncio.wait_for(connections.get(), 2)
    await until(lambda: browser.of("ready"))
    return running, dg


async def test_voice_text_barge_in_cards_and_record(gateway, pool):
    async with fake_deepgram() as (url, connections):
        browser = FakeBrowser()
        running, dg = await begin(browser, gateway, url, connections)
        audio = dg.settings["audio"]
        assert audio["input"] == {"encoding": "linear16", "sample_rate": 24000}
        assert audio["output"]["sample_rate"] == 24000
        prompts = [t["prompt"] for t in dg.settings["agent"]["think"]]
        assert all("website, not a phone call" in p and "only then use the matching commit tool" in p for p in prompts)
        assert all("signed in as Asha Rao" in p and "no trips booked yet" in p for p in prompts)
        assert dg.settings["agent"]["greeting"].startswith("Hi Asha, I'm Dora")
        assert "asha@example.com" not in json.dumps(dg.settings)  # the speech service has no need for it
        live = await last_record(pool)  # shown in the console while they talk, with their name
        assert live["ended_at"] is None and str(live["customer_id"]) == ASHA.customer_ids[0]

        browser.push(b"\x01\x02" * 480)
        assert await dg.receive() == b"\x01\x02" * 480
        await dg.ws.send(b"dora-audio")
        await until(lambda: browser.audio == [b"dora-audio"])
        await dg.send("UserStartedSpeaking")
        await until(lambda: browser.of("interrupt"))

        browser.push({"type": "text", "text": "  Where is my flight?  "})
        assert await dg.receive() == {"type": "InjectUserMessage", "content": "Where is my flight?"}
        await dg.says("user", "Where is my flight? Mail me at a@example.com")
        await until(lambda: browser.of("say"))
        assert browser.of("say")[0] == {
            "type": "say",
            "role": "user",
            "text": "Where is my flight? Mail me at [redacted]",
        }

        found = await dg.ask("find_booking", reference="ZHT5N8", first_name="Kavya", last_name="Iyer")
        assert found["verified"]  # Dora gets the full result; the page gets a card
        await until(lambda: browser.of("card"))
        assert browser.of("card")[0]["card"]["reference"] == "ZHT5N8"
        assert [m["label"] for m in browser.of("working")] == ["Finding your booking", None]

        browser.push({"type": "end"})
        await asyncio.wait_for(running, 3)
    assert browser.sent[-1] == {"type": "ended", "reason": "left"}
    row = await last_record(pool)
    assert (row["direction"], row["caller_masked"], row["call_sid"]) == ("browser", "Browser caller", None)
    assert row["ended_at"] and row["booking_reference"] == "ZHT5N8" and row["barge_ins"] == 1


async def test_nothing_is_booked_without_the_travellers_yes(gateway, pool):
    """The consent rule lives in travel-core; this proves the page's wrapper does not get around it."""
    async with fake_deepgram() as (url, connections):
        browser = FakeBrowser()
        running, dg = await begin(browser, gateway, url, connections)
        found = await dg.ask("search_flights", origin="New York", destination="Paris")
        held = await dg.ask("prepare_trip", flights=[{"flight_id": found["flights"][0]["flight_id"]}],
                            travellers=[{"first_name": "Asha", "last_name": "Rao"}])  # fmt: skip
        assert (await dg.ask("commit_booking", confirmation_id=held["confirmation_id"]))["error"] == "not_confirmed"
        await dg.says("assistant", "That is the total. Shall I book it?")
        await dg.says("user", "yes")  # how a typed yes comes back from Deepgram
        assert (await dg.ask("commit_booking", confirmation_id=held["confirmation_id"]))["done"]
        await until(lambda: len(browser.of("card")) == 3)
        assert [m["card"]["kind"] for m in browser.of("card")] == ["options", "quote", "trip"]
        booked = browser.of("card")[-1]["card"]
        assert booked["emailed"] is True
        browser.push({"type": "end"})
        await asyncio.wait_for(running, 3)
    assert (await last_record(pool))["outcome"] == "booked"
    async with tenant_tx(pool, "platform") as conn:
        mail = await conn.fetch("SELECT kind, subject FROM traveller_messages")
    assert [tuple(m) for m in mail] == [("booking_confirmation", f"Booking confirmed {booked['reference']}")]
    trips = await travellers.trips(pool, "platform", ASHA)
    async with fake_deepgram() as (url, connections):  # next time Dora knows about it
        browser = FakeBrowser()
        running, dg = await begin(browser, gateway, url, connections, trips=trips)
        prompt = dg.settings["agent"]["think"][0]["prompt"]
        assert f"- {booked['reference']}, confirmed: flight " in prompt and "None" not in prompt.split("Their own")[1]
        browser.push({"type": "end"})
        await asyncio.wait_for(running, 3)


async def test_malformed_frames_are_ignored_and_text_is_capped(gateway):
    async with fake_deepgram() as (url, connections):
        browser = FakeBrowser()
        running, dg = await begin(browser, gateway, url, connections)
        for junk in ("not json", "[]", "null", b"odd", {"type": "text"}, {"type": "text", "text": 5},
                     {"type": "text", "text": "  "}, {"type": "Settings", "agent": {}}):  # fmt: skip
            browser.push(junk)
        browser.push({"type": "text", "text": "x" * 2000})
        assert await dg.receive() == {
            "type": "InjectUserMessage",
            "content": "x" * MAX_TEXT,
        }  # the first to get through
        browser.push({"type": "end"})
        await asyncio.wait_for(running, 3)


async def test_time_cap_ends_the_conversation(gateway, pool):
    async with fake_deepgram() as (url, connections):
        browser = FakeBrowser()
        running, _ = await begin(browser, gateway, url, connections, max_seconds=0.2)
        await asyncio.wait_for(running, 3)
    assert browser.sent[-1]["reason"] == "time"
    assert (await last_record(pool))["ended_at"] is not None


async def test_closed_tab_still_closes_the_record(gateway, pool):
    async with fake_deepgram() as (url, connections):
        browser = FakeBrowser()
        running, dg = await begin(browser, gateway, url, connections)
        browser.close_tab()
        await dg.ws.send(b"audio nobody hears")
        await asyncio.wait_for(running, 3)
    row = await last_record(pool)
    assert row["ended_at"] is not None and row["outcome"] != "failed"


@pytest.mark.parametrize("when", ["at start", "mid-call"])
async def test_deepgram_failing_is_told_to_the_page(gateway, pool, when):
    async with fake_deepgram(accept=when != "at start") as (url, connections):
        browser = FakeBrowser()
        running = asyncio.create_task(talk(browser, gateway, url).run())
        if when == "mid-call":
            dg = await asyncio.wait_for(connections.get(), 2)
            await dg.send("Error", code="FAILED_TO_THINK", description="secret detail")
        await asyncio.wait_for(running, 3)
    assert browser.sent[-1] == {"type": "ended", "reason": "error"}
    assert "secret detail" not in json.dumps(browser.sent)
    assert (await last_record(pool))["outcome"] == "failed"
