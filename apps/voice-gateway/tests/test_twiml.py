"""The inbound webhook: signature check, tenant from the dialled number (database), kill switch and call caps."""

import pytest
from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from voice_gateway.config import Settings
from voice_gateway.main import create_app

TOKEN, HOST = "test-token", "voice.example.test"


@pytest.fixture
def client(dsn, backend):
    """A gateway on the test database; `backend` seeds tenants and their phone numbers first."""

    def make(**over):
        app = create_app(Settings(database_url=dsn, twilio_auth_token=TOKEN, public_host=HOST, **over))
        return TestClient(app)

    return make


def post(c, data, signed=True):
    sig = RequestValidator(TOKEN).compute_signature(f"https://{HOST}/twiml/inbound", data) if signed else "bad"
    return c.post("/twiml/inbound", data=data, headers={"X-Twilio-Signature": sig})


def test_health_reports_caps(client):
    with client(max_concurrent_calls=3) as c:
        body = c.get("/health").json()
    assert body["status"] == "ok" and body["max_concurrent_calls"] == 3 and body["active_calls"] == 0


def test_unsigned_request_is_rejected(client):
    with client() as c:
        assert post(c, {"To": "+15708322674"}, signed=False).status_code == 403


def test_tenant_comes_from_the_dialled_number_not_the_caller(client):
    # A caller-supplied "tenant" field must be ignored (CONSTRAINTS #1).
    with client() as c:
        r = post(c, {"To": "+15708322674", "From": "+15551234567", "tenant_id": "skyline"})
    assert r.status_code == 200 and "<Stream" in r.text
    assert 'value="platform"' in r.text and "skyline" not in r.text
    assert "+15551234567" not in r.text and "+15 ••••• 34567" in r.text  # only the masked caller leaves
    assert r.text.index("</Connect>") < r.text.index("<Say>")  # spoken if the stream ends with the caller on


def test_unknown_number_hangs_up(client):
    with client() as c:
        assert "not in service" in post(c, {"To": "+19999999999"}).text


def test_kill_switch(client):
    with client(calls_enabled=False) as c:
        r = post(c, {"To": "+15708322674"})
    assert "closed" in r.text and "<Stream" not in r.text


def test_concurrent_call_cap(client):
    with client(max_concurrent_calls=1) as c:
        c.app.state.active_calls = 1
        r = post(c, {"To": "+15708322674"})
    assert "busy" in r.text and "<Stream" not in r.text
