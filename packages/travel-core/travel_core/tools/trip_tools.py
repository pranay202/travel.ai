"""Trip tools: the parts of a Conversation that sell a trip made of several suppliers' reservations.

TripTools is a mixin on gateway.Conversation, which owns the state used here (set in Conversation.__init__):
  self._hop             SupplierHop for this call's tenant (the seller); the only way into a supplier's tenant
  self._trips           TripStore, the seller's own trip rows
  self._offered         flights search_flights returned on this call, by flight_id
  self._flight_supplier which supplier each offered flight came from
  self._offered_stays / self._offered_cars   offers search_hotels / search_cars returned, by offer_id
  self._verified_trip   the trip the caller proved is theirs (find_booking), or None
and the consent guard (_hold / _commit, which dispatches a held {"trip": ...} payload to _commit_trip).

Ids the model passes back (flight_id, offer_id) are looked up in what this call was shown; an unknown id is refused,
so the model can neither invent an offer nor name a supplier. Supplier ids always come from those remembered offers,
which came from the seller's own supplier list.
"""

import logging
from datetime import date, timedelta

from ..travel.backend import (
    CarOffer,
    FareRule,
    ItemQuote,
    Passenger,
    Quote,
    RatePlan,
    StayOffer,
    TravelError,
    Trip,
    TripItem,
)
from ..travel.trips import flight_summary, rental_summary, stay_summary
from . import definitions as d
from .text import money, normalize_name

log = logging.getLogger(__name__)

SEARCH_OFFERS = 3  # per supplier, so a read-out stays short
CURRENCY = "INR"  # every tenant prices in INR (H-026)


class TripTools:
    # --- search ---

    async def _search_hotels(self, args: d.SearchHotels) -> dict:
        return await self._search_stays("hotel", args.city, args.check_in, args)

    async def _search_cars(self, args: d.SearchCars) -> dict:
        return await self._search_stays("car", args.city, args.pickup_date, args)

    async def _search_stays(self, kind: str, city: str, start: date, args) -> dict:
        """Offers from every supplier of this kind the seller may sell, each with both rates' totals and terms."""
        offers, terms = [], {}
        for supplier in await self._hop.suppliers(kind):
            if kind == "hotel":
                found = await self._hop.call(supplier, kind, "search", "search_hotels", city, start, args.nights,
                                             args.guests)  # fmt: skip
            else:
                found = await self._hop.call(supplier, kind, "search", "search_cars", city, start, args.return_date)
            plans = await self._hop.call(supplier, kind, "search", "rate_plans", kind)
            terms.update({p.plan: _plan_terms(p) for p in plans})
            for offer in found[:SEARCH_OFFERS]:
                offer_id = _offer_id(supplier, offer)
                (self._offered_stays if kind == "hotel" else self._offered_cars)[offer_id] = (supplier, offer)
                offers.append(_offer(offer_id, offer))
        key = "hotels" if kind == "hotel" else "cars"
        if not offers:
            return {key: [], "instruction": "Nothing is free for those dates. Offer other dates."}
        return {
            key: offers,
            "rates": terms,
            "instruction": "Offer these briefly with the cheapest total, then ask which one and which rate.",
        }

    # --- prepare and commit a trip ---

    async def _prepare_trip(self, args: d.PrepareTrip) -> dict:
        """Quote every part at its supplier and hold one itemised read-back with the service fee and total."""
        if not (args.flights or args.hotels or args.cars):
            raise TravelError("nothing_to_book", "Choose at least one flight, hotel or car first.")
        travellers = tuple(Passenger(t.first_name, t.last_name) for t in args.travellers)
        names = tuple(f"{t.first_name} {t.last_name}" for t in travellers)
        items = []
        for chosen in args.flights:
            flight = self._offered.get(chosen.flight_id)
            supplier = self._flight_supplier.get(chosen.flight_id)
            if flight is None or supplier is None:
                raise TravelError("offer_not_offered", "Only a flight from search_flights can be booked. Search first.")
            rule = pick_fare(await self._hop.call(supplier, "flight", "quote", "fare_rules"), chosen.fare_class)
            quote = await self._hop.call(supplier, "flight", "quote", "quote_booking", flight.flight_id,
                                         rule.fare_class, travellers, None, None)  # fmt: skip
            items.append(_held("flight", supplier, quote, flight_summary(flight, rule.fare_class, len(travellers))))
        for chosen, kind in [(h, "hotel") for h in args.hotels] + [(c, "car") for c in args.cars]:
            offered = (self._offered_stays if kind == "hotel" else self._offered_cars).get(chosen.offer_id)
            if offered is None:
                raise TravelError(
                    "offer_not_offered", f"Only an offer from search_{kind}s can be booked. Search first."
                )
            supplier, offer = offered
            if kind == "hotel":
                start, end, who = offer.check_in, offer.check_in + timedelta(days=offer.nights), names
                item_id = offer.hotel_id
            else:
                start, end, who, item_id = offer.pickup_date, offer.return_date, names[:1], offer.car_id
            quote = await self._hop.call(supplier, kind, "quote", "quote_item", kind, item_id, chosen.rate_plan,
                                         start, end, who)  # fmt: skip
            if kind == "hotel":
                summary = stay_summary(item_id, offer.name, offer.city, start, offer.nights, quote.rate_plan, len(who))
            else:
                summary = rental_summary(item_id, offer.brand, offer.category, offer.city, start, end, quote.rate_plan)
            items.append(_held(kind, supplier, quote, summary))
        adding_to = self._verified_trip
        if adding_to and (await self._trips.get_trip(self.tenant.tenant_id, adding_to)).status == "cancelled":
            adding_to = None  # nothing to add to: a booking after a cancelled trip is a new trip, with its fee
        # BUSINESS trip rule 10: once per new trip, per traveller; never when adding to an existing trip.
        fee = 0 if adding_to else await self._trips.service_fee_per_traveller(self.tenant.tenant_id) * len(travellers)
        total = sum(i["amount"] for i in items) + fee
        # A new trip's reference is reserved now, so every commit attempt (a retry after a timeout) stamps the
        # same reference on each supplier reservation. It is not read back until the trip is booked.
        reference = adding_to or await self._trips.new_reference(self.tenant.tenant_id)
        held = {
            "reference": reference,
            "adding": bool(adding_to),
            "items": items,
            "email": args.email,  # kept at the seller; suppliers never get it
            "service_fee": fee,
            "travellers": [[t.first_name, t.last_name] for t in travellers],
        }
        details = {
            "items": [_item_line(i["kind"], i["summary"], i["amount"]) for i in items],
            "travellers": list(names),
            "service_fee": money(fee, CURRENCY),
            "total_to_pay": money(total, CURRENCY),
        }
        if adding_to:
            details["adding_to"] = adding_to
        return await self._hold("book", {"trip": held}, details)

    async def _commit_trip(self, held: dict, key: str) -> tuple[Trip, int]:
        """Book every item at its supplier, then write the seller's trip. Returns the trip and the amount charged.

        Order (decided in the plan; the spec leaves it to the builder): supplier items first, each keyed
        `{key}:{position}`, then the seller trip keyed `{key}`. A retry with the same key (after a timeout) resumes:
        items already made return their first result and the trip is written once. If a supplier refuses an item
        (sold out, price moved), the items already made under this key are voided free of charge (BUSINESS trip
        rule 8) and no trip is written, so no partial trip is left behind. Other failures (timeouts, outages) void
        nothing: the caller's retry finishes the job.
        """
        seller = self.tenant.tenant_id
        charged = sum(i["amount"] for i in held["items"]) + held["service_fee"]
        if (existing := await self._trips.trip_for_key(seller, key)) is not None:
            return existing, charged
        reference = held["reference"]
        done: list[TripItem] = []
        for position, item in enumerate(held["items"]):
            try:
                confirmation, amount = await self._book_item(item, f"{key}:{position}", reference)
            except TravelError as e:
                await self._void(done, key)
                raise TravelError(
                    e.code,
                    f"{_describe(item['kind'], item['summary'])} is no longer available ({e.message}) Nothing was "
                    "booked. Tell the caller, search that part again and prepare the trip again.",
                ) from e
            done.append(TripItem(position, item["kind"], item["supplier"], confirmation, item["summary"], amount,
                                 "confirmed"))  # fmt: skip
        if held["adding"]:
            trip = await self._trips.get_trip(seller, reference)
            have = {i.supplier_confirmation for i in trip.items}  # a retry must not add the same items twice
            new = [i for i in done if i.supplier_confirmation not in have]
            trip = await self._trips.add_items(seller, reference, new) if new else trip
        else:
            travellers = tuple(Passenger(*t) for t in held["travellers"])
            trip = await self._trips.create_trip(seller, reference, travellers, held["email"], self._customer_id,
                                                 held["service_fee"], done, key)  # fmt: skip
        return trip, charged

    async def _book_item(self, item: dict, key: str, reference: str) -> tuple[str, int]:
        supplier, kind = item["supplier"], item["kind"]
        if kind == "flight":
            booking = await self._hop.call(supplier, kind, "book", "execute", Quote.from_payload(item["quote"]), key,
                                           seller_reference=reference)  # fmt: skip
            return booking.reference, booking.fare_paid * len(booking.passengers)
        quote = ItemQuote.from_payload(item["quote"])
        reservation = await self._hop.call(supplier, kind, "book", "execute_item", quote, key,
                                           seller_reference=reference)  # fmt: skip
        return reservation.confirmation, reservation.amount

    async def _void(self, done: list[TripItem], key: str) -> None:
        """Best effort: each void is audited by the hop; one that fails is logged and the others still run."""
        for item in done:
            try:
                if item.kind == "flight":
                    await self._hop.call(item.supplier_tenant_id, "flight", "void", "void_booking",
                                         item.supplier_confirmation, key)  # fmt: skip
                else:
                    await self._hop.call(item.supplier_tenant_id, item.kind, "void", "void_item", item.kind,
                                         item.supplier_confirmation, key)  # fmt: skip
            except Exception:
                log.exception("could not void %s %s after a failed package", item.kind, item.supplier_confirmation)

    # --- change and cancel one item, or the whole trip ---

    async def _trip_item(self, number: int | None, kind: str | None = None) -> tuple[Trip, TripItem]:
        """The verified trip and one of its open items, by the 1-based number find_booking showed."""
        if number is None:
            raise TravelError(
                "item_required", "This is a trip: say which item, using the item number from find_booking."
            )
        trip = await self._trips.get_trip(self.tenant.tenant_id, self._verified_trip)
        if trip is None:
            raise TravelError("booking_not_found", "That trip no longer exists. Apologise and offer a person.")
        item = next((i for i in trip.items if i.position == number - 1), None)
        if item is None:
            raise TravelError("item_not_found", f"The trip has items 1 to {len(trip.items)}. Check which one.")
        if kind and item.kind != kind:
            raise TravelError("wrong_item_kind", f"Item {number} is a {item.kind}, not a {kind}.")
        if item.status == "cancelled":
            raise TravelError("booking_cancelled", f"Item {number} is already cancelled.")
        return trip, item

    def _trip_item_payload(self, item: TripItem, quote, summary: dict | None) -> dict:
        """A held change or cancellation of one item: the supplier's exact quote plus the seller's new summary."""
        return {"trip_item": {"reference": self._verified_trip, "position": item.position, "kind": item.kind,
                              "supplier": item.supplier_tenant_id, "confirmation": item.supplier_confirmation,
                              "paid": item.amount_paid, "quote": quote.to_payload(), "summary": summary}}  # fmt: skip

    async def _prepare_hotel_change(self, args: d.PrepareHotelChange) -> dict:
        _, item = await self._trip_item(args.item, "hotel")
        if args.check_in is None and args.nights is None and args.rate_plan is None:
            raise TravelError("nothing_to_change", "Ask what should change: the dates, the nights or the rate.")
        stay = await self._reservation(item)
        start = args.check_in or stay.start
        nights = args.nights or (stay.end - stay.start).days
        quote = await self._hop.call(item.supplier_tenant_id, "hotel", "quote", "quote_item_change", "hotel",
                                     item.supplier_confirmation, start, start + timedelta(days=nights),
                                     rate_plan=args.rate_plan)  # fmt: skip
        summary = {**item.summary, "check_in": start.isoformat(), "nights": nights, "rate_plan": quote.rate_plan}
        return await self._hold_item_change(args.item, item, quote, summary)

    async def _prepare_car_change(self, args: d.PrepareCarChange) -> dict:
        _, item = await self._trip_item(args.item, "car")
        if args.pickup_date is None and args.return_date is None and args.category is None:
            raise TravelError("nothing_to_change", "Ask what should change: the dates or the car category.")
        rental = await self._reservation(item)
        pickup, back = args.pickup_date or rental.start, args.return_date or rental.end
        summary, car_id = dict(item.summary), None
        if args.category and args.category.casefold() != summary["category"].casefold():
            # Another category = another car of the same company in the same city (spec: no change of company).
            offers = await self._hop.call(item.supplier_tenant_id, "car", "search", "search_cars", summary["city"],
                                          pickup, back)  # fmt: skip
            match = next((o for o in offers if o.category.casefold() == args.category.casefold()), None)
            if match is None:
                raise TravelError("item_not_offered", f"No {args.category} car is free in {summary['city']} then.")
            car_id = match.car_id
            summary.update(car_id=match.car_id, brand=match.brand, category=match.category)
        quote = await self._hop.call(item.supplier_tenant_id, "car", "quote", "quote_item_change", "car",
                                     item.supplier_confirmation, pickup, back, item_id=car_id)  # fmt: skip
        summary.update(pickup_date=pickup.isoformat(), return_date=back.isoformat(), rate_plan=quote.rate_plan)
        return await self._hold_item_change(args.item, item, quote, summary)

    async def _hold_item_change(self, number: int, item: TripItem, quote: ItemQuote, summary: dict) -> dict:
        return await self._hold("change", self._trip_item_payload(item, quote, summary), {
            "item": number,
            "from": _item_line(item.kind, item.summary, item.amount_paid),
            "to": _item_line(item.kind, summary, quote.new_amount),
            "change_fee": money(quote.fee, CURRENCY),
            "total_to_pay": money(quote.amount_due, CURRENCY),
            "refund": money(quote.refund, CURRENCY),
        })  # fmt: skip

    async def _reservation(self, item: TripItem):
        found = await self._hop.call(item.supplier_tenant_id, item.kind, "read", "get_reservation", item.kind,
                                     item.supplier_confirmation)  # fmt: skip
        if found is None:
            raise TravelError("booking_not_found", "That reservation no longer exists. Apologise and offer a person.")
        return found

    async def _quote_cancel_item(self, item: TripItem):
        """The item's supplier prices its cancellation by its own rules (BUSINESS trip rule 3)."""
        if item.kind == "flight":
            return await self._hop.call(item.supplier_tenant_id, "flight", "quote", "quote_cancel",
                                        item.supplier_confirmation)  # fmt: skip
        return await self._hop.call(item.supplier_tenant_id, item.kind, "quote", "quote_item_cancel", item.kind,
                                    item.supplier_confirmation)  # fmt: skip

    async def _prepare_trip_cancellation(self, number: int | None) -> dict:
        if number is not None:
            _, item = await self._trip_item(number)
            quote = await self._quote_cancel_item(item)
            return await self._hold("cancel", self._trip_item_payload(item, quote, None), {
                "item": number,
                "cancelling": _item_line(item.kind, item.summary, item.amount_paid),
                "cancellation_fee": money(quote.fee, CURRENCY),
                "refund": money(quote.refund, CURRENCY),
            })  # fmt: skip
        trip = await self._trips.get_trip(self.tenant.tenant_id, self._verified_trip)
        if trip is None or trip.status == "cancelled":
            raise TravelError("booking_cancelled", "That trip is already cancelled.")
        held, lines, airline_cancelled = [], [], False
        for item in (i for i in trip.items if i.status != "cancelled"):
            try:
                quote = await self._quote_cancel_item(item)
            except TravelError as e:
                raise TravelError(
                    e.code,
                    f"Item {item.position + 1}, {_describe(item.kind, item.summary)}, cannot be cancelled: {e.message} "
                    "So the whole trip cannot be cancelled in one go. Offer to cancel the other items one by one, "
                    "or a person.",
                ) from e
            if item.kind == "flight":
                leg = await self._hop.call(item.supplier_tenant_id, "flight", "read", "get_booking",
                                           item.supplier_confirmation)  # fmt: skip
                airline_cancelled |= leg is not None and leg.flight.status == "cancelled"
            held.append(self._trip_item_payload(item, quote, None)["trip_item"])
            lines.append(f"Item {item.position + 1}, {_describe(item.kind, item.summary)}: fee "
                         f"{money(quote.fee, CURRENCY)}, refund {money(quote.refund, CURRENCY)}")  # fmt: skip
        # BUSINESS trip rule 10: the service fee comes back only when an airline cancelled a flight on the trip.
        fee_back = trip.service_fee if airline_cancelled and not trip.service_fee_refunded else 0
        refund = sum(i["quote"]["refund"] for i in held) + fee_back
        return await self._hold("cancel", {"trip_cancel": {"reference": trip.reference, "items": held,
                                                           "service_fee_refund": fee_back}}, {  # fmt: skip
            "cancelling_trip": trip.reference,
            "items": lines,
            "cancellation_fees": money(sum(i["quote"]["fee"] for i in held), CURRENCY),
            "service_fee_refund": money(fee_back, CURRENCY),
            "refund": money(refund, CURRENCY),
        })  # fmt: skip

    async def _commit_trip_change(self, payload: dict, key: str, action: str) -> tuple[dict, str, str | None]:
        """Execute a held item change/cancel, or every item of a whole-trip cancel, at each item's own supplier,
        then bring the seller's copy up to date. Keys are per item, so a retry replays what was already done."""
        seller = self.tenant.tenant_id
        if "trip_item" in payload:
            held = [payload["trip_item"]]
            fee_back = 0
        else:
            held = payload["trip_cancel"]["items"]
            fee_back = payload["trip_cancel"]["service_fee_refund"]
        charged = refund = 0
        for one in held:
            due, back = await self._execute_held_item(one, key if len(held) == 1 else f"{key}:{one['position']}",
                                                      action)  # fmt: skip
            charged, refund = charged + due, refund + back
            # What the seller has taken for this item, net: grows by what was charged, shrinks by what went back.
            trip = await self._trips.update_item(
                seller, one["reference"], one["position"],
                status="changed" if action == "change" else "cancelled",
                summary=one["summary"], amount_paid=one["paid"] + due - back,
            )  # fmt: skip
        reference = held[0]["reference"]
        if fee_back:
            trip = await self._trips.refund_service_fee(seller, reference)
            refund += fee_back
        self._outcome = "changed" if action == "change" else "cancelled"
        what = f"item {held[0]['position'] + 1}" if "trip_item" in payload else "the whole trip"
        self._summary = f"{'Changed' if action == 'change' else 'Cancelled'} {what} of trip {reference}"
        result = {"done": True, "trip": trip_dict(trip)}
        if action == "change":
            result["charged"] = money(charged, CURRENCY)
            result["refund"] = money(refund, CURRENCY)
        else:
            result["refund"] = money(refund, CURRENCY)
        return result, reference, self._customer_id

    async def _execute_held_item(self, one: dict, key: str, action: str) -> tuple[int, int]:
        if one["kind"] == "flight":
            quote = Quote.from_payload(one["quote"])
            await self._hop.call(one["supplier"], "flight", action, "execute", quote, key)
        else:
            quote = ItemQuote.from_payload(one["quote"])
            await self._hop.call(one["supplier"], one["kind"], action, "execute_item", quote, key)
        return quote.amount_due, quote.refund


# --- shapes the model sees ---


def _offer_id(supplier: str, offer: StayOffer | CarOffer) -> str:
    """Stable within a call; the supplier part is only ever read back from this call's own offers."""
    if isinstance(offer, StayOffer):
        return f"{supplier}:{offer.hotel_id}:{offer.check_in}:{offer.check_in + timedelta(days=offer.nights)}"
    return f"{supplier}:{offer.car_id}:{offer.pickup_date}:{offer.return_date}"


def _offer(offer_id: str, offer: StayOffer | CarOffer) -> dict:
    prices = {plan: money(total, CURRENCY) for plan, total in offer.prices.items()}
    if isinstance(offer, StayOffer):
        return {"offer_id": offer_id, "name": offer.name, "stars": offer.stars, "city": offer.city,
                "check_in": _day(offer.check_in), "nights": offer.nights, "total_per_rate": prices}  # fmt: skip
    return {"offer_id": offer_id, "company": offer.brand, "category": offer.category, "city": offer.city,
            "pickup": _day(offer.pickup_date), "return": _day(offer.return_date), "total_per_rate": prices}  # fmt: skip


def _plan_terms(plan: RatePlan) -> dict:
    """A rate plan's rules in words, from the supplier's own numbers (the agent never states a fee from memory)."""
    unit = "night" if plan.kind == "hotel" else "day"
    start = "check-in" if plan.kind == "hotel" else "pickup"
    until = f"until {plan.cutoff_hours} hours before {start}" if plan.cutoff_hours else f"until {start}"
    if not plan.changeable:
        changes = "not allowed"
    else:
        fee = "free" if not plan.change_fee else f"{money(plan.change_fee, CURRENCY)} fee plus any price difference"
        changes = f"{fee}, {until}"
    if not plan.refundable:
        cancellation = "not refundable"
    else:
        charged = "free" if not plan.cancel_fee_units else f"{plan.cancel_fee_units} {unit}'s rate charged"
        cancellation = f"{charged}, {until}"
        if plan.cutoff_hours and plan.late_cancel_units:
            cancellation += f"; after that {plan.late_cancel_units} {unit}'s rate is charged"
    return {"price": f"{plan.price_pct}% of the full rate", "changes": changes, "cancellation": cancellation}


def _held(kind: str, supplier: str, quote, summary: dict) -> dict:
    return {"kind": kind, "supplier": supplier, "quote": quote.to_payload(), "summary": summary,
            "amount": quote.amount_due}  # fmt: skip


def _day(value: date | str) -> str:
    day = date.fromisoformat(value) if isinstance(value, str) else value
    return day.strftime("%A %-d %B")


def _describe(kind: str, s: dict) -> str:
    if kind == "flight":
        return f"Flight {s['flight_number']} from {s['from']} to {s['to']}"
    if kind == "hotel":
        return f"{s['name']} in {s['city']}"
    return f"The {s['category']} car in {s['city']}"


def _item_line(kind: str, s: dict, amount: int) -> str:
    """One read-back line: what, when, plan, price."""
    price = money(amount, CURRENCY)
    if kind == "flight":
        return (f"Flight {s['flight_number']} {s['from']} to {s['to']}, departing {s['departs']}, {s['fare']} fare "
                f"for {s['travellers']}: {price}")  # fmt: skip
    if kind == "hotel":
        return (
            f"{s['name']}, {s['city']}, {s['nights']} nights from {_day(s['check_in'])}, {s['rate_plan']} rate: {price}"
        )
    return (f"{s['brand']} {s['category']} car in {s['city']}, {_day(s['pickup_date'])} to {_day(s['return_date'])}, "
            f"{s['rate_plan']} rate: {price}")  # fmt: skip


def trip_dict(trip: Trip) -> dict:
    """What find_booking and commit_booking return for a trip. `item` numbers are what change tools take."""
    return {
        "reference": trip.reference,
        "status": trip.status,
        "travellers": [f"{t.first_name} {t.last_name}" for t in trip.travellers],
        "service_fee": money(trip.service_fee, CURRENCY),
        "items": [
            {
                "item": i.position + 1,
                "kind": i.kind,
                "status": i.status,
                "details": _item_line(i.kind, i.summary, i.amount_paid),
            }
            for i in trip.items
        ],  # fmt: skip
    }


def pick_fare(rules: list[FareRule], wanted: str) -> FareRule:
    """The fare class the caller named (any case), or the cheapest when they named none."""
    if not wanted:
        return min(rules, key=lambda r: r.supplement)
    match = next((r for r in rules if normalize_name(r.fare_class) == normalize_name(wanted)), None)
    if match is None:
        offered = ", ".join(r.fare_class for r in rules)
        raise TravelError("unknown_fare", f"There is no {wanted} fare. Offer one of: {offered}.")
    return match
