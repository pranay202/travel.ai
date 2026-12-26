"""Money rules (BUSINESS.md "Platform money rules", owner decision 2026-12-26): one place, pure functions."""

from datetime import date

from travel_core import billing


def test_constants_are_the_owner_prices():
    assert (billing.PLAN_FEE_MONTHLY, billing.MINUTE_FEE, billing.USD_INR) == (99900, 1200, 85)


def test_voice_cost_converts_usd_at_85():
    assert billing.voice_cost(0.0875) == 744  # paise: $0.0875 x 85 = Rs 7.4375


def test_minute_charge_is_prorated_by_the_second():
    assert billing.minute_charge(90) == 1800  # 1.5 min x Rs 12
    assert billing.minute_charge(61) == 1220


def test_minute_charge_splits_evenly_and_only_when_something_was_written():
    assert billing.minute_shares(120, ["lumen", "skyline"]) == {"lumen": 1200, "skyline": 1200}
    assert billing.minute_shares(100, ["skyline", "lumen", "roadway"]) == {"lumen": 667, "roadway": 667,
                                                                           "skyline": 667}  # fmt: skip
    assert billing.minute_shares(300, []) == {}  # nothing booked: nobody is charged, the platform carries the cost


def test_plan_fee_accrues_daily():
    assert billing.plan_fee_for_day(date(2026, 12, 26)) == 99900 / 31
    assert billing.plan_fee_for_day(date(2027, 2, 1)) == 99900 / 28


def test_billable_actions_are_writes():
    assert billing.is_billable({"search", "quote", "book"}) and billing.is_billable({"cancel"})
    assert not billing.is_billable({"search", "quote", "void", "policy"})


async def test_change_writes_record_the_suppliers_fee(call, pool):
    """Tenant income counts change fees, so each write result keeps the fee the supplier charged."""
    import json

    from travel_core.db import tenant_tx

    async def use(tool, **args):
        return await call.call(tool, json.dumps(args))

    await use("find_booking", reference="NVR6P3", first_name="Priya", last_name="Nair")
    options = (await use("search_rebooking_options", item=1))["options"]
    held = await use("prepare_change", item=1, flight_id=options[0]["flight_id"])
    call.heard_agent("Shall I change it?")
    call.heard_caller("Yes.")
    assert (await use("commit_change", confirmation_id=held["confirmation_id"]))["done"]
    async with tenant_tx(pool, "skyline") as conn:
        result = await conn.fetchval("SELECT result FROM travel_writes WHERE result ->> 'action' = 'change'")
    assert result["fee"] == 400000  # Standard change fee, Rs 4,000
