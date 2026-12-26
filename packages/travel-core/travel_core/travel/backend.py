"""The contract every travel system must meet: the mock today, a GDS or booking engine later.

The tool gateway depends only on this module. Writes take the quote the caller agreed to plus an idempotency
key: an implementation must refuse if the price, seats or booking have moved since, and must return the first
result when the same key is sent again. New bookings get their reference from the implementation, never from the
caller or the model.
"""

from dataclasses import asdict, dataclass
from datetime import date, datetime
from typing import Any, Literal, Protocol

# Booking references and supplier confirmations: no 0/O or 1/I, so they survive being read aloud and typed back.
REFERENCE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class TravelError(Exception):
    """An expected refusal the agent can explain. `code` is stable, `message` is safe to say to the caller."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Flight:
    flight_id: str
    flight_number: str
    origin: str
    origin_city: str
    origin_tz: str
    destination: str
    destination_city: str
    destination_tz: str
    departs_at: datetime
    arrives_at: datetime
    status: Literal["scheduled", "delayed", "cancelled"]
    status_reason: str | None
    seats_left: int
    fare: int


@dataclass(frozen=True)
class FareRule:
    fare_class: str
    currency: str
    changeable: bool
    change_fee: int
    refundable: bool
    cancel_fee: int
    free_if_disrupted: bool
    baggage: str
    supplement: int  # added to a flight's base fare, per passenger, when booking this class


@dataclass(frozen=True)
class Passenger:
    first_name: str
    last_name: str


@dataclass(frozen=True)
class Booking:
    reference: str
    status: Literal["confirmed", "cancelled", "void"]  # void: unwound because its trip package failed at commit
    version: int
    fare_paid: int
    flight: Flight
    fare_rule: FareRule
    passengers: tuple[Passenger, ...]
    customer_id: str | None  # who booked; None only for bookings made before customers existed


@dataclass(frozen=True)
class Quote:
    """What a booking, change or cancellation costs. Amounts are totals for all passengers, in minor units.

    For "book", `reference` is None until execute() generates it, `new_flight_id` is the flight being booked, and
    the last four fields say who travels and who pays. They stay empty for changes and cancellations.
    """

    action: Literal["book", "change", "cancel"]
    reference: str | None
    booking_version: int
    new_flight_id: str | None
    currency: str
    fee: int
    fare_difference: int
    amount_due: int
    refund: int
    fare_class: str | None = None
    passengers: tuple[Passenger, ...] = ()
    email: str | None = None
    customer_id: str | None = None  # an existing customer (the verified caller) instead of a new one

    def to_payload(self) -> dict[str, Any]:
        """JSON-ready form, stored with the pending confirmation."""
        return asdict(self)

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "Quote":
        # JSON turns the passenger tuple into a list of dicts; rebuild it so quotes compare equal.
        return cls(**{**payload, "passengers": tuple(Passenger(**p) for p in payload.get("passengers", ()))})


ItemKind = Literal["flight", "hotel", "car"]
StayKind = Literal["hotel", "car"]


@dataclass(frozen=True)
class RatePlan:
    """A hotel or car rate plan. *_units are nights (hotel) or days (car) charged. cutoff_hours: hours before check-in
    or pickup after which the late rule applies; late_cancel_units None = cancelling after the cutoff is refused."""

    kind: StayKind
    plan: str
    price_pct: int
    changeable: bool
    change_fee: int
    refundable: bool
    cancel_fee_units: int
    cutoff_hours: int
    late_cancel_units: int | None


@dataclass(frozen=True)
class StayOffer:
    """One hotel for the asked dates. prices: total for the stay per rate plan."""

    hotel_id: str
    name: str
    city: str
    stars: int
    check_in: date
    nights: int
    prices: dict[str, int]


@dataclass(frozen=True)
class CarOffer:
    """One car category for the asked dates. prices: total for the rental per rate plan."""

    car_id: str
    brand: str
    city: str
    category: str
    pickup_date: date
    return_date: date
    prices: dict[str, int]


@dataclass(frozen=True)
class Reservation:
    """A hotel stay or car rental as the supplier holds it. start/end = check-in/check-out or pickup/return."""

    kind: StayKind
    confirmation: str
    item_id: str
    rate_plan: str
    start: date
    end: date
    names: tuple[str, ...]  # hotel guests, or the car's driver
    amount: int  # total paid
    status: Literal["confirmed", "cancelled", "void"]
    version: int
    seller_reference: str | None


@dataclass(frozen=True)
class ItemQuote:
    """What booking, changing or cancelling one hotel or car item costs, in minor units.

    book: confirmation None, version 0, amount_due = new_amount = the price. change: amount_due or refund is the
    difference to what was paid, plus the plan's change fee. cancel: fee and refund; new_amount 0.
    """

    action: Literal["book", "change", "cancel"]
    kind: StayKind
    confirmation: str | None
    version: int
    item_id: str
    rate_plan: str
    start: date
    end: date
    names: tuple[str, ...]
    amount_due: int
    fee: int
    refund: int
    new_amount: int

    def to_payload(self) -> dict[str, Any]:
        """JSON-ready form, stored with the pending confirmation."""
        return {**asdict(self), "start": self.start.isoformat(), "end": self.end.isoformat(), "names": list(self.names)}

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> "ItemQuote":
        return cls(**{**payload, "start": date.fromisoformat(payload["start"]),
                      "end": date.fromisoformat(payload["end"]), "names": tuple(payload["names"])})  # fmt: skip


@dataclass(frozen=True)
class TripItem:
    """One supplier reservation inside a seller's trip, as the seller records it. `summary` is the seller's copy of
    what was bought (for the read-back and the console); the supplier holds the real reservation."""

    position: int
    kind: ItemKind
    supplier_tenant_id: str
    supplier_confirmation: str
    summary: dict
    amount_paid: int
    status: Literal["confirmed", "changed", "cancelled"]


@dataclass(frozen=True)
class Trip:
    """A seller's trip: one reference, the travellers, one item per supplier reservation, and the service fee."""

    reference: str
    status: Literal["confirmed", "partly_cancelled", "cancelled"]
    version: int
    service_fee: int
    service_fee_refunded: bool
    travellers: tuple[Passenger, ...]
    items: tuple[TripItem, ...]
    customer_id: str | None


@dataclass(frozen=True)
class Policy:
    topic: str
    body: str


class TravelBackend(Protocol):
    """`seller` (keyword-only) is set only by tools/suppliers.py, when a seller acts in this supplier's tenant: the
    implementation checks the supplier's own grant for that seller first and limits bookings/reservations to the
    ones that seller sold. Direct sales leave it None."""

    # --- flights ---

    async def get_booking(self, tenant_id: str, reference: str, *, seller: str | None = None) -> Booking | None: ...

    async def find_flight(
        self, tenant_id: str, flight_number: str, on: date | None, *, seller: str | None = None
    ) -> Flight | None: ...

    async def search_flights(
        self,
        tenant_id: str,
        origin: str,
        destination: str,
        on: date | None,
        passengers: int,
        limit: int,
        *,
        seller: str | None = None,
    ) -> list[Flight]: ...

    async def fare_rules(self, tenant_id: str, *, seller: str | None = None) -> list[FareRule]: ...

    async def search_alternatives(
        self, tenant_id: str, reference: str, limit: int, *, seller: str | None = None
    ) -> list[Flight]: ...

    async def quote_booking(
        self,
        tenant_id: str,
        flight_id: str,
        fare_class: str,
        passengers: tuple[Passenger, ...],
        email: str | None,
        customer_id: str | None,
        *,
        seller: str | None = None,
    ) -> Quote: ...

    async def quote_change(
        self, tenant_id: str, reference: str, new_flight_id: str, *, seller: str | None = None
    ) -> Quote: ...

    async def quote_cancel(self, tenant_id: str, reference: str, *, seller: str | None = None) -> Quote: ...

    async def execute(
        self,
        tenant_id: str,
        quote: Quote,
        idempotency_key: str,
        *,
        seller: str | None = None,
        seller_reference: str | None = None,
    ) -> Booking: ...

    async def void_booking(
        self, tenant_id: str, reference: str, key_prefix: str, *, seller: str | None = None
    ) -> None: ...

    async def search_policies(
        self, tenant_id: str, question: str, *, seller: str | None = None, item_kind: "ItemKind | None" = None
    ) -> list[Policy]: ...

    # --- hotels and cars ---

    async def granted(self, supplier: str, seller: str, kind: ItemKind) -> bool: ...

    async def rate_plans(self, tenant_id: str, kind: StayKind, *, seller: str | None = None) -> list[RatePlan]: ...

    async def search_hotels(
        self, tenant_id: str, city: str, check_in: date, nights: int, guests: int, *, seller: str | None = None
    ) -> list[StayOffer]: ...

    async def search_cars(
        self, tenant_id: str, city: str, pickup: date, return_date: date, *, seller: str | None = None
    ) -> list[CarOffer]: ...

    async def get_reservation(
        self, tenant_id: str, kind: StayKind, confirmation: str, *, seller: str | None = None
    ) -> Reservation | None: ...

    async def quote_item(
        self,
        tenant_id: str,
        kind: StayKind,
        item_id: str,
        rate_plan: str,
        start: date,
        end: date,
        names: tuple[str, ...],
        *,
        seller: str | None = None,
    ) -> ItemQuote: ...

    async def quote_item_change(
        self,
        tenant_id: str,
        kind: StayKind,
        confirmation: str,
        start: date,
        end: date,
        *,
        item_id: str | None = None,
        rate_plan: str | None = None,
        seller: str | None = None,
        now: datetime | None = None,
    ) -> ItemQuote: ...

    async def quote_item_cancel(
        self, tenant_id: str, kind: StayKind, confirmation: str, *, seller: str | None = None,
        now: datetime | None = None,
    ) -> ItemQuote: ...  # fmt: skip

    async def execute_item(
        self,
        tenant_id: str,
        quote: ItemQuote,
        idempotency_key: str,
        *,
        seller: str | None = None,
        seller_reference: str | None = None,
    ) -> Reservation: ...

    async def void_item(
        self, tenant_id: str, kind: StayKind, confirmation: str, key_prefix: str, *, seller: str | None = None
    ) -> None: ...
