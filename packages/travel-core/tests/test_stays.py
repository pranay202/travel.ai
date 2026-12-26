"""Mock hotel (Lumen) and car (Roadway) suppliers: pricing, availability per night/day, rate-plan rules, the
supplier's own grant check, idempotent writes and the free void of a failed package (BUSINESS trip rules 5-8).

Dates are relative to the seed's "today" (UTC), like seed.json. Seeded trip reservations used here:
LHNR8K2A (ROM-4 Non-refundable, Farah Khan), RHSV3C9A (PAR-MID Saver car, days 25-28, Kabir Malhotra).
"""

import json
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pytest

from travel_core.db import tenant_tx
from travel_core.travel.backend import ItemQuote, TravelError
from travel_core.travel.stays import price_rental, price_stay

TODAY = datetime.now(UTC).date()
PARIS = ZoneInfo("Europe/Paris")


def check_in_at(day: date) -> datetime:
    return datetime.combine(day, time(15), PARIS)  # Lumen check-in is 15:00 local


async def book(backend, hotel_id, check_in, nights, plan="Flexible", key=None, names=("Asha Rao",), **kw):
    quote = await backend.quote_item("lumen", "hotel", hotel_id, plan, check_in, check_in + timedelta(nights), names,
                                     **kw)  # fmt: skip
    return await backend.execute_item("lumen", quote, key or f"test:{hotel_id}:{check_in}:{nights}:{names}", **kw)


def test_price_stay_and_rental():
    assert price_stay(1900000, 5, 100) == 9500000
    assert price_stay(1700000, 12, 85) == 17340000
    assert price_rental(560000, date(2027, 1, 15), date(2027, 1, 20), 90) == 2520000
    assert price_rental(380000, date(2027, 1, 15), date(2027, 1, 15), 100) == 380000  # same day = one day


async def test_search_hotels_offers_three_stars_with_both_plans(backend):
    offers = await backend.search_hotels("lumen", "Paris", TODAY + timedelta(20), 5, 2, seller="platform")
    assert [o.stars for o in offers] == [3, 4, 5]
    assert offers[1].prices == {"Flexible": 9500000, "Non-refundable": 8075000}
    assert (offers[1].hotel_id, offers[1].nights, offers[1].check_in) == ("PAR-4", 5, TODAY + timedelta(20))


async def test_search_cars_prices_both_plans(backend):
    offers = await backend.search_cars("roadway", "rome", TODAY + timedelta(26), TODAY + timedelta(38),
                                       seller="platform")  # fmt: skip
    assert [o.category for o in offers] == ["Economy", "Midsize", "SUV"]
    assert offers[1].prices == {"Flexible": 520000 * 12, "Saver": 520000 * 12 * 90 // 100}


async def test_ungranted_seller_is_refused(backend):
    with pytest.raises(TravelError) as e:
        await backend.search_hotels("lumen", "Paris", TODAY + timedelta(20), 5, 2, seller="skyline")
    assert e.value.code == "supplier_not_granted"
    assert await backend.granted("lumen", "platform", "hotel")
    assert not await backend.granted("lumen", "platform", "car")


async def test_stay_across_month_end_counts_each_night(backend):
    month_end = (TODAY + timedelta(40)).replace(day=1) - timedelta(1)  # last day of the month 9-40 days out
    check_in = month_end - timedelta(1)  # 4 nights: two in this month, two in the next
    for guest in ("A One", "B Two"):  # PAR-5 has 2 rooms
        await book(backend, "PAR-5", check_in, 4, names=(guest,))

    async def par5_offered(day, nights):
        offers = await backend.search_hotels("lumen", "Paris", day, nights, 1)
        return "PAR-5" in {o.hotel_id for o in offers}

    assert not await par5_offered(month_end + timedelta(1), 1)  # first night of the new month: full
    assert not await par5_offered(check_in + timedelta(3), 1)  # the last night: full
    assert await par5_offered(check_in + timedelta(4), 2)  # the day they check out: free again
    assert await par5_offered(check_in - timedelta(2), 2)  # leaves the morning they arrive: free


async def test_flexible_hotel_cancel_free_before_48h_first_night_after(backend):
    stay = await book(backend, "PAR-4", TODAY + timedelta(10), 3)
    early = await backend.quote_item_cancel("lumen", "hotel", stay.confirmation)
    assert (early.fee, early.refund) == (0, stay.amount)
    late = await backend.quote_item_cancel("lumen", "hotel", stay.confirmation,
                                           now=check_in_at(stay.start) - timedelta(hours=24))  # fmt: skip
    assert (late.fee, late.refund) == (1900000, stay.amount - 1900000)  # the first night
    with pytest.raises(TravelError) as e:
        await backend.quote_item_change("lumen", "hotel", stay.confirmation, stay.start, stay.end + timedelta(1),
                                        now=check_in_at(stay.start) - timedelta(hours=24))  # fmt: skip
    assert e.value.code == "too_late_to_change"


async def test_flexible_hotel_change_charges_or_refunds_the_difference(backend):
    stay = await book(backend, "PAR-4", TODAY + timedelta(10), 3)
    longer = await backend.quote_item_change("lumen", "hotel", stay.confirmation, stay.start, stay.end + timedelta(1))
    assert (longer.fee, longer.amount_due, longer.refund, longer.new_amount) == (0, 1900000, 0, 4 * 1900000)
    shorter = await backend.quote_item_change("lumen", "hotel", stay.confirmation, stay.start, stay.end - timedelta(1))
    assert (shorter.amount_due, shorter.refund) == (0, 1900000)
    changed = await backend.execute_item("lumen", longer, "test:change:1")
    assert (changed.end, changed.amount, changed.version) == (stay.end + timedelta(1), 4 * 1900000, 2)


async def test_non_refundable_hotel_change_refused_cancel_refund_zero(backend):
    stay = await backend.get_reservation("lumen", "hotel", "LHNR8K2A", seller="platform")
    assert (stay.rate_plan, stay.names, stay.seller_reference) == ("Non-refundable", ("Farah Khan",), "HNR8K2")
    with pytest.raises(TravelError) as e:
        await backend.quote_item_change("lumen", "hotel", "LHNR8K2A", stay.start + timedelta(1), stay.end,
                                        seller="platform")  # fmt: skip
    assert e.value.code == "not_changeable"
    cancel = await backend.quote_item_cancel("lumen", "hotel", "LHNR8K2A", seller="platform")
    assert (cancel.fee, cancel.refund) == (0, 0)


async def test_saver_car_cancel_costs_one_day_change_fee_2000(backend):
    car = await backend.get_reservation("roadway", "car", "RHSV3C9A", seller="platform")
    assert car.amount == 560000 * 3 * 90 // 100
    cancel = await backend.quote_item_cancel("roadway", "car", "RHSV3C9A", seller="platform")
    assert (cancel.fee, cancel.refund) == (504000, car.amount - 504000)
    change = await backend.quote_item_change("roadway", "car", "RHSV3C9A", car.start, car.end + timedelta(1),
                                             seller="platform")  # fmt: skip
    assert (change.fee, change.new_amount, change.amount_due) == (200000, 2016000, 200000 + 2016000 - car.amount)
    suv = await backend.quote_item_change("roadway", "car", "RHSV3C9A", car.start, car.end, item_id="PAR-SUV",
                                          seller="platform")  # fmt: skip
    assert suv.item_id == "PAR-SUV" and suv.new_amount == 890000 * 3 * 90 // 100
    with pytest.raises(TravelError) as e:  # a category change stays in the same city
        await backend.quote_item_change("roadway", "car", "RHSV3C9A", car.start, car.end, item_id="ROM-SUV",
                                        seller="platform")  # fmt: skip
    assert e.value.code == "item_not_offered"


async def test_no_change_or_cancel_after_start(backend):
    car = await backend.get_reservation("roadway", "car", "RHSV3C9A", seller="platform")
    after_pickup = datetime.combine(car.start, time(11), PARIS)
    for attempt in (
        backend.quote_item_cancel("roadway", "car", "RHSV3C9A", now=after_pickup),
        backend.quote_item_change("roadway", "car", "RHSV3C9A", car.start, car.end + timedelta(1), now=after_pickup),
    ):
        with pytest.raises(TravelError) as e:
            await attempt
        assert e.value.code == "item_started"


async def test_execute_item_is_idempotent_and_refuses_sold_out(backend):
    day = TODAY + timedelta(45)
    first = await book(backend, "PAR-5", day, 2, key="k:1")
    assert (await book(backend, "PAR-5", day, 2, key="k:1")).confirmation == first.confirmation
    assert first.confirmation.startswith("L") and len(first.confirmation) == 8
    last_room = await backend.quote_item("lumen", "hotel", "PAR-5", "Flexible", day, day + timedelta(2), ("C",))
    await book(backend, "PAR-5", day, 2, key="k:2", names=("Someone Else",))  # takes the last room
    with pytest.raises(TravelError) as e:
        await backend.execute_item("lumen", last_room, "k:3")
    assert e.value.code == "sold_out"
    with pytest.raises(TravelError) as e:
        await backend.quote_item("lumen", "hotel", "PAR-5", "Flexible", day, day + timedelta(2), ("C",))
    assert e.value.code == "sold_out"


async def test_price_change_after_the_quote_is_refused(backend, pool):
    day = TODAY + timedelta(45)
    quote = await backend.quote_item("lumen", "hotel", "ROM-3", "Flexible", day, day + timedelta(2), ("C",))
    async with tenant_tx(pool, "lumen") as conn:
        await conn.execute("UPDATE travel_hotels SET nightly_rate = nightly_rate + 100 WHERE hotel_id = 'ROM-3'")
    with pytest.raises(TravelError) as e:
        await backend.execute_item("lumen", quote, "k:price")
    assert e.value.code == "price_changed"


async def test_void_only_within_30_minutes_same_key_prefix(backend, pool):
    day = TODAY + timedelta(46)
    mine = await book(backend, "PAR-3", day, 2, key="conv:conf:0", names=("A",))
    other = await book(backend, "PAR-3", day, 2, key="conv:other:0", names=("B",))
    old = await book(backend, "PAR-3", day, 2, key="conv:conf:1", names=("C",))
    async with tenant_tx(pool, "lumen") as conn:
        await conn.execute(
            "UPDATE travel_hotel_stays SET created_at = now() - interval '31 minutes' WHERE confirmation = $1",
            old.confirmation,
        )
    await backend.void_item("lumen", "hotel", mine.confirmation, "conv:conf")
    assert (await backend.get_reservation("lumen", "hotel", mine.confirmation)).status == "void"
    for reservation in (other, old):
        with pytest.raises(TravelError) as e:
            await backend.void_item("lumen", "hotel", reservation.confirmation, "conv:conf")
        assert e.value.code == "void_refused"


async def test_a_seller_only_sees_reservations_it_sold(backend):
    direct = await book(backend, "ROM-5", TODAY + timedelta(47), 1)
    assert await backend.get_reservation("lumen", "hotel", direct.confirmation, seller="platform") is None
    assert await backend.get_reservation("lumen", "hotel", "LHNR8K2A", seller="platform") is not None


async def test_three_guests_refused(backend):
    for attempt in (
        backend.search_hotels("lumen", "Rome", TODAY + timedelta(20), 2, 3),
        backend.quote_item(
            "lumen", "hotel", "ROM-3", "Flexible", TODAY + timedelta(20), TODAY + timedelta(22), ("A", "B", "C")
        ),  # fmt: skip
    ):
        with pytest.raises(TravelError) as e:
            await attempt
        assert e.value.code == "too_many_guests"


def test_item_quote_survives_the_pending_confirmation_round_trip():
    quote = ItemQuote("change", "car", "RX", 2, "PAR-MID", "Saver", TODAY, TODAY + timedelta(3), ("Kabir Malhotra",),
                      704000, 200000, 0, 2016000)  # fmt: skip
    assert ItemQuote.from_payload(json.loads(json.dumps(quote.to_payload()))) == quote
