"""Pytest plugin shared by every test suite in the workspace (loaded from the root conftest.py).

Tests run on a real, throwaway Postgres (initdb on PATH), or on TEST_DATABASE_URL, an existing empty database.
Fixtures: dsn, pool (migrated), backend (seeded fresh per test), gateway, call (an inbound platform call, agent
Dora), skyline_call (a test-only direct Skyline call: suppliers have no agent, so the fixture lends Skyline one).
FakeDeepgram / fake_deepgram: a local server speaking the documented Voice Agent protocol, for session and bridge
tests. Nothing here costs Deepgram or Twilio credit.
"""

import asyncio
import json
import os
import shutil
import socket
import subprocess
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import pytest
from websockets.asyncio.server import serve

from .db import create_pool, migrate, tenant_tx
from .tools.gateway import ToolGateway
from .travel.mock import MockTravelBackend, _flight_id


@pytest.fixture(scope="session")
def dsn(tmp_path_factory):
    if url := os.environ.get("TEST_DATABASE_URL"):
        yield url
        return
    if not shutil.which("initdb"):
        pytest.exit("Install Postgres (initdb on PATH) or set TEST_DATABASE_URL.")
    data = tmp_path_factory.mktemp("pg") / "data"
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    subprocess.run(
        ["initdb", "-D", data, "-U", "postgres", "-A", "trust", "--no-sync"], check=True, capture_output=True
    )
    options = f"-c listen_addresses=127.0.0.1 -c port={port} -c unix_socket_directories='' -c fsync=off"
    subprocess.run(["pg_ctl", "-D", data, "-o", options, "-l", data / "log", "-w", "start"], check=True,
                   stdout=subprocess.DEVNULL)  # fmt: skip
    yield f"postgresql://postgres@127.0.0.1:{port}/postgres"
    subprocess.run(["pg_ctl", "-D", data, "-m", "immediate", "stop"], check=True, stdout=subprocess.DEVNULL)


@pytest.fixture(scope="session")
async def pool(dsn):
    async with await create_pool(dsn) as pool:
        await migrate(pool)
        yield pool


@pytest.fixture
async def backend(pool):
    backend = MockTravelBackend(pool)
    await backend.seed()
    return backend


@pytest.fixture
def gateway(pool, backend):
    return ToolGateway(pool, backend)


@pytest.fixture
async def call(gateway):
    """An inbound call to the platform (travel.voice.ai), the seller that owns the real number and sells trips."""
    conversation = await gateway.start_conversation("platform", "inbound")
    yield conversation
    await conversation.close()


# Direct Skyline sales, test data only (no longer in seed.json: no live call reaches a supplier). They exercise the
# flight backend's direct-sale path that the supplier hop reuses. Days are relative to the seed day.
DIRECT_BOOKINGS = [
    {"reference": "BRV4K2", "flight": ("SK101", 3), "fare_class": "Basic", "passengers": [("Ananya", "Sharma")]},
    {"reference": "QTX7M9", "flight": ("SK201", 6), "fare_class": "Standard",
     "passengers": [("Daniel", "D'Souza"), ("Leela", "D'Souza")]},
    {"reference": "NVR6P3", "flight": ("SK201", 2), "fare_class": "Standard", "passengers": [("Priya", "Nair")],
     "email": "priya.nair@example.com"},
    {"reference": "KJW8T5", "flight": ("SK301", 4), "fare_class": "Basic", "passengers": [("Rahul", "Verma")],
     "email": "rahul.verma@example.com"},
    {"reference": "ZHT5N8", "flight": ("SK205", 9), "fare_class": "Basic", "passengers": [("Kavya", "Iyer")],
     "email": "kavya.iyer@example.com"},
    {"reference": "DPT2W7", "flight": ("SK101", -1), "fare_class": "Flex", "passengers": [("Arjun", "Mehta")]},
    {"reference": "CXL9P4", "flight": ("SK103", 4), "fare_class": "Flex", "passengers": [("Neha", "Kapoor")],
     "status": "cancelled"},
]  # fmt: skip


async def _lend_skyline_an_agent(pool) -> None:
    """Suppliers have no agent (the gateway refuses them). Tests of the direct-sale path lend Skyline one; the next
    seed (every test) clears it again."""
    async with tenant_tx(pool, "skyline") as conn:
        await conn.execute(
            "UPDATE tenants SET agent_name = 'Test', persona = 'Test agent.', voice = 'aura-2-thalia-en'"
        )


@pytest.fixture
async def skyline_direct(backend, pool):
    """Skyline with a test agent and the DIRECT_BOOKINGS, written in Skyline's own transaction."""
    await _lend_skyline_an_agent(pool)
    today = datetime.now(UTC).date()
    async with tenant_tx(pool, "skyline") as conn:
        for b in DIRECT_BOOKINGS:
            first, last = b["passengers"][0]
            customer_id = await conn.fetchval(
                """INSERT INTO travel_customers (tenant_id, first_name, last_name, email)
                   VALUES ('skyline', $1, $2, $3) RETURNING customer_id""",
                first, last, b.get("email"),
            )  # fmt: skip
            number, day = b["flight"]
            flight_id = _flight_id(number, today + timedelta(days=day))
            supplement = await conn.fetchval("SELECT supplement FROM travel_fare_rules WHERE fare_class = $1",
                                             b["fare_class"])  # fmt: skip
            await conn.execute(
                """INSERT INTO travel_bookings (tenant_id, reference, flight_id, fare_class, fare_paid, customer_id,
                       status)
                   SELECT 'skyline', $1, flight_id, $2, fare + $3, $4, $5 FROM travel_flights WHERE flight_id = $6""",
                b["reference"], b["fare_class"], supplement, customer_id, b.get("status", "confirmed"), flight_id,
            )  # fmt: skip
            await conn.executemany(
                "INSERT INTO travel_passengers VALUES ('skyline', $1, $2, $3, $4)",
                [(b["reference"], i, f, la) for i, (f, la) in enumerate(b["passengers"])],
            )
    return backend


@pytest.fixture
async def skyline_call(gateway, skyline_direct):
    """A direct call to Skyline Airways selling its own flights (flight-only, no service fee), test-only."""
    conversation = await gateway.start_conversation("skyline", "inbound")
    yield conversation
    await conversation.close()


class FakeDeepgram:
    """One connection. Tests drive it with send(...) and read what the client sent with receive()."""

    def __init__(self, ws):
        self.ws = ws
        self.token = ws.request.headers["Authorization"]
        self.settings: dict | None = None

    async def send(self, type_, **fields):
        await self.ws.send(json.dumps({"type": type_, **fields}))

    async def receive(self, seconds=2):
        message = await asyncio.wait_for(self.ws.recv(), seconds)
        return message if isinstance(message, bytes) else json.loads(message)

    async def silent(self, seconds=0.15):
        with pytest.raises(TimeoutError):
            await self.receive(seconds)

    async def request(self, name, call_id="fc_1", **arguments):
        function = {"id": call_id, "name": name, "arguments": json.dumps(arguments), "client_side": True}
        await self.send("FunctionCallRequest", functions=[function])

    async def ask(self, name, **arguments):
        await self.request(name, **arguments)
        response = await self.receive()
        assert response["type"] == "FunctionCallResponse"
        return json.loads(response["content"])

    async def says(self, role, content):
        await self.send("ConversationText", role=role, content=content)


@asynccontextmanager
async def fake_deepgram(accept: bool = True):
    """Start a fake Deepgram. Yields (url, connections): each client that connects and finishes the handshake is
    put on the `connections` queue as a FakeDeepgram. accept=False answers Settings with an Error instead."""
    connections: asyncio.Queue[FakeDeepgram] = asyncio.Queue()
    hang_up = asyncio.Event()

    async def handler(ws):
        dg = FakeDeepgram(ws)
        await dg.send("Welcome", request_id="r")
        dg.settings = await dg.receive()
        if not accept:
            await dg.send("Error", code="INVALID_SETTINGS", description="rejected by the test")
            return
        await dg.send("SettingsApplied")
        await connections.put(dg)
        await hang_up.wait()

    async with serve(handler, "127.0.0.1", 0) as server:
        try:
            yield f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}", connections
        finally:
            hang_up.set()


# --- console users (RBAC) ---

PASSWORD = "correct horse battery staple"  # test-only; 12+ characters as access.check_password_strength requires


async def ensure_user(pool, email: str, role: str, tenant_id: str, active: bool = True) -> str:
    """A console user with the shared test PASSWORD, created once per database and reset (unlocked, active,
    password restored) on every call so tests never inherit another test's lockout."""
    from . import access

    async with access.auth_tx(pool) as conn:
        await conn.execute(
            """INSERT INTO console_users (email, password_hash, role, tenant_id, active)
               VALUES ($1, $2, $3, $4, $5)
               ON CONFLICT (email) DO UPDATE SET password_hash = excluded.password_hash, role = excluded.role,
                   tenant_id = excluded.tenant_id, active = excluded.active, failed_logins = 0, locked_until = NULL""",
            email, access.hash_password(PASSWORD), role, tenant_id, active,
        )  # fmt: skip
    return email


def login_as(client, email: str, password: str = PASSWORD):
    """Sign a TestClient in through the real login route; its cookie jar then carries the session."""
    res = client.post("/admin/api/auth/login", json={"email": email, "password": password}, headers={"X-Console": "1"})
    assert res.status_code == 200, res.text
    return res
