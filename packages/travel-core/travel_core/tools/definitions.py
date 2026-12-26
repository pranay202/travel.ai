"""The tools the LLM sees. Pydantic models validate arguments and generate the JSON schemas.

Read by: gateway.Conversation.call (validation, dispatch to `_<name>`), voice.settings (the function list sent to
Deepgram) and voice.session (which tools must not be interrupted).
"""

from dataclasses import dataclass
from datetime import date
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class NoArgs(Args):
    pass


class FullName(Args):
    first_name: str = Field(min_length=1, max_length=80, description="Given name, as the caller said it.")
    last_name: str = Field(min_length=1, max_length=80, description="Family name, as the caller said it.")


class FindBooking(FullName):
    reference: str = Field(
        min_length=1, max_length=80, description="Booking reference from the caller's confirmation, as they read it."
    )


class SearchFlights(Args):
    origin: str = Field(min_length=2, max_length=60, description="Where from: a city name or airport code.")
    destination: str = Field(min_length=2, max_length=60, description="Where to: a city name or airport code.")
    departure_date: date | None = Field(
        default=None, description="Departure date as YYYY-MM-DD, if the caller gave one."
    )
    passengers: int = Field(default=1, ge=1, le=9, description="How many people are travelling.")


class ItemArg(Args):
    item: int | None = Field(
        default=None,
        ge=1,
        le=20,
        description="On a verified trip: the item number from find_booking. Leave out for a single booking, or to "
        "cancel a whole trip.",
    )


class FlightStatus(Args):
    flight_number: str = Field(
        default="", max_length=40, description="Flight number such as SK101. Leave empty for the verified booking."
    )
    item: int | None = Field(default=None, ge=1, le=20, description="On a trip: the item number find_booking returned.")
    departure_date: date | None = Field(
        default=None, description="Departure date as YYYY-MM-DD. Leave out for the next departure."
    )


class PrepareBooking(Args):
    flight_id: str = Field(max_length=40, description="flight_id returned by search_flights.")
    passengers: list[FullName] = Field(
        min_length=1,
        max_length=9,
        description="Everyone travelling, the caller first. Ask each person's first and last name.",
    )
    fare_class: str = Field(
        default="", max_length=40, description="The fare the caller chose, such as Saver or Flex. Empty = cheapest."
    )
    email: str | None = Field(
        default=None,
        max_length=120,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        description="Email for the confirmation, only if the caller offers one.",
    )


class SearchHotels(Args):
    city: str = Field(min_length=2, max_length=60, description="City to stay in, such as Paris or Rome.")
    check_in: date = Field(description="Check-in date as YYYY-MM-DD.")
    nights: int = Field(ge=1, le=30, description="How many nights.")
    guests: int = Field(default=1, ge=1, le=9, description="Guests sharing one room (a room takes at most two).")


class SearchCars(Args):
    city: str = Field(min_length=2, max_length=60, description="City where the car is collected.")
    pickup_date: date = Field(description="Pickup date as YYYY-MM-DD.")
    return_date: date = Field(description="Return date as YYYY-MM-DD.")


class TripFlight(Args):
    flight_id: str = Field(max_length=40, description="flight_id returned by search_flights.")
    fare_class: str = Field(default="", max_length=40, description="Basic, Standard or Flex. Empty = cheapest.")


class TripHotel(Args):
    offer_id: str = Field(max_length=120, description="offer_id returned by search_hotels.")
    rate_plan: str = Field(max_length=40, description="The rate the caller chose, such as Flexible.")


class TripCar(Args):
    offer_id: str = Field(max_length=120, description="offer_id returned by search_cars.")
    rate_plan: str = Field(max_length=40, description="The rate the caller chose, such as Saver.")


class PrepareTrip(Args):
    flights: list[TripFlight] = Field(default=[], max_length=4, description="Every flight in the trip, in order.")
    hotels: list[TripHotel] = Field(default=[], max_length=3, description="Every hotel stay in the trip.")
    cars: list[TripCar] = Field(default=[], max_length=3, description="Every car rental in the trip.")
    travellers: list[FullName] = Field(
        min_length=1, max_length=9, description="Everyone travelling, the caller first. First and last names."
    )
    email: str | None = Field(
        default=None,
        max_length=120,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        description="Email for the confirmation, only if the caller offers one.",
    )


class PrepareChange(Args):
    flight_id: str = Field(max_length=40, description="flight_id returned by search_rebooking_options.")
    item: int | None = Field(default=None, ge=1, le=20, description="On a trip: the item number find_booking returned.")


class PrepareHotelChange(Args):
    item: int = Field(ge=1, le=20, description="The hotel's item number from find_booking.")
    check_in: date | None = Field(default=None, description="New check-in date as YYYY-MM-DD, if it changes.")
    nights: int | None = Field(default=None, ge=1, le=30, description="New number of nights, if it changes.")
    rate_plan: str | None = Field(default=None, max_length=40, description="New rate, if it changes.")


class PrepareCarChange(Args):
    item: int = Field(ge=1, le=20, description="The car's item number from find_booking.")
    pickup_date: date | None = Field(default=None, description="New pickup date as YYYY-MM-DD, if it changes.")
    return_date: date | None = Field(default=None, description="New return date as YYYY-MM-DD, if it changes.")
    category: str | None = Field(
        default=None, max_length=40, description="New car category (Economy, Midsize, SUV), same company and city."
    )


class Confirm(Args):
    confirmation_id: str = Field(max_length=40, description="confirmation_id returned by the prepare tool.")


class SaveContact(Args):
    email: str | None = Field(
        default=None, max_length=254,
        description="The caller's email written as an address, e.g. 'john dot smith at gmail dot com' becomes "
        "john.smith@gmail.com. Leave out if they gave none.",
    )  # fmt: skip
    telegram_phone: str | None = Field(
        default=None, max_length=32,
        description="The phone number of the caller's Telegram account with its country code, e.g. +919876543210. "
        "Leave out if they gave none.",
    )  # fmt: skip


class ContactCode(Args):
    code: str = Field(min_length=1, max_length=60, description="The code from the email, as the caller read it.")


class Question(Args):
    question: str = Field(min_length=1, max_length=300, description="The caller's question in a few words.")


class RequestHuman(Args):
    reason: str = Field(max_length=200, description="Why the caller needs a person.")
    summary: str = Field(
        max_length=500, description="One sentence for the colleague: who is calling, what they need, what was done."
    )


@dataclass(frozen=True)
class Tool:
    description: str
    args: type[Args]
    # Hold the call until the caller has definitely finished speaking. Deepgram otherwise sends function
    # calls speculatively, before the turn is confirmed.
    defer_until_eot: bool = False
    # Once started it must run to the end, even if Deepgram cancels the call.
    irreversible: bool = False


TOOLS: dict[str, Tool] = {
    "find_booking": Tool(
        "Call this to verify the caller and load their existing booking. Needs the booking reference from their "
        "confirmation and the full name, first and last, of a passenger on it. Must succeed before any other tool "
        "about an existing booking.",
        FindBooking,
    ),
    "search_flights": Tool(
        "Call this to find flights the caller can book between two places, optionally on one date. Returns the "
        "price per person for each fare class. Use it before offering any new booking.",
        SearchFlights,
    ),
    "get_flight_status": Tool("Call this to look up whether a flight is on time, delayed or cancelled.", FlightStatus),
    "search_rebooking_options": Tool(
        "Call this to retrieve the best alternative flights for the verified booking (on a trip, for the flight "
        "item named), before offering any.",
        ItemArg,
    ),
    "get_fare_rules": Tool(
        "Call this to retrieve change fees, refund rules and baggage for the verified booking (on a trip, for the "
        "flight item named). Never state a fee from memory.",
        ItemArg,
    ),
    "prepare_booking": Tool(
        "Call this once the caller has picked a flight and fare and given every traveller's first and last name. "
        "Books nothing yet: it returns the details and total price to read back. Never ask the caller for a "
        "booking reference: the system creates one when the booking is made.",
        PrepareBooking,
        defer_until_eot=True,
    ),
    "search_hotels": Tool(
        "Call this to find hotel rooms in a city for given dates. Returns offers, each with an offer_id, stars and "
        "the total for the stay on each rate (Flexible or Non-refundable) with its terms.",
        SearchHotels,
    ),
    "search_cars": Tool(
        "Call this to find rental cars in a city for given dates. Returns offers, each with an offer_id, category "
        "and the total for the rental on each rate (Flexible or Saver) with its terms.",
        SearchCars,
    ),
    "prepare_trip": Tool(
        "Call this once the caller has chosen every part of a trip (flights with fares, hotel and car offers with "
        "rates) and given every traveller's first and last name. Books nothing yet: it returns one itemised read-back "
        "with the service fee and the total to pay. When a trip is already verified on this call, it adds the parts "
        "to that trip instead, with no service fee. Never ask for a trip reference: the system creates it.",
        PrepareTrip,
        defer_until_eot=True,
    ),
    "commit_booking": Tool(
        "Call this only after you read the prepared booking or trip back and the caller said yes. Makes it and "
        "returns its new reference, which you then read to the caller.",
        Confirm,
        defer_until_eot=True,
        irreversible=True,
    ),
    "prepare_change": Tool(
        "Call this once the caller has picked a flight (on a trip, give the flight's item number). Changes nothing "
        "yet: it returns the details and cost to read back.",
        PrepareChange,
        defer_until_eot=True,
    ),
    "prepare_hotel_change": Tool(
        "Call this on a verified trip when the caller wants new dates, a different length of stay or another rate "
        "for a hotel item. Same hotel only. Changes nothing yet: it returns the cost or refund to read back.",
        PrepareHotelChange,
        defer_until_eot=True,
    ),
    "prepare_car_change": Tool(
        "Call this on a verified trip when the caller wants new dates or another category for a car item. Same "
        "company and city only. Changes nothing yet: it returns the cost or refund to read back.",
        PrepareCarChange,
        defer_until_eot=True,
    ),
    "commit_change": Tool(
        "Call this only after you read the prepared change back and the caller said yes. Makes the change.",
        Confirm,
        defer_until_eot=True,
        irreversible=True,
    ),
    "prepare_cancellation": Tool(
        "Call this when the caller wants to cancel the booking, one trip item, or a whole trip (leave the item "
        "out). Cancels nothing yet: it returns the fees and refund to read back.",
        ItemArg,
        defer_until_eot=True,
    ),
    "cancel_booking": Tool(
        "Call this only after you read the prepared cancellation back and the caller said yes. Cancels the booking.",
        Confirm,
        defer_until_eot=True,
        irreversible=True,
    ),
    "save_contact": Tool(
        "Call this after the caller is verified or has just booked, when they want their trip details and call "
        "transcripts by email and/or Telegram. Saves nothing yet: it returns each address spelled out to read back.",
        SaveContact,
        defer_until_eot=True,
    ),
    "commit_contact": Tool(
        "Call this only after you spelled the contact details back and the caller said yes. Saves them and emails a "
        "short code that the caller reads back to you to confirm the email.",
        Confirm,
        defer_until_eot=True,
        irreversible=True,
    ),
    "confirm_contact_code": Tool(
        "Call this when the caller reads you the code from the confirmation email (on this call or a later one, "
        "after verification).",
        ContactCode,
        defer_until_eot=True,
    ),
    "send_trip_email": Tool(
        "Call this when the caller asks for their booking reference or trip details by email, once their trip is "
        "verified or just booked. Sends the trip to the email they already confirmed.",
        NoArgs,
        defer_until_eot=True,
    ),
    "lookup_policy": Tool(
        "Call this to retrieve company policy on baggage, check-in, pets, children, disruption and similar.", Question
    ),
    "request_human": Tool(
        "Call this to transfer the caller to a person, when they ask for one or when a tool result tells you to "
        "offer one and they accept.",
        RequestHuman,
        defer_until_eot=True,
        irreversible=True,
    ),
}

# Keys of a JSON schema node that the LLM needs. Titles, defaults and pydantic's internals are dropped.
_KEEP = ("type", "format", "description", "items", "properties", "required", "minItems", "maxItems", "minimum",
         "maximum")  # fmt: skip


def _plain(node: dict[str, Any], defs: dict[str, Any]) -> dict[str, Any]:
    """One schema node with $refs inlined and optional values shown as their own type rather than a union."""
    if "$ref" in node:
        node = defs[node["$ref"].rsplit("/", 1)[-1]]
    if "anyOf" in node:
        node = {**node, **next(o for o in node["anyOf"] if o.get("type") != "null")}
        node.pop("anyOf")
    out = {k: v for k, v in node.items() if k in _KEEP}
    if "items" in out:
        out["items"] = _plain(out["items"], defs)
    if "properties" in out:
        out["properties"] = {name: _plain(prop, defs) for name, prop in out["properties"].items()}
    return out


def parameters_schema(args: type[Args]) -> dict:
    schema = args.model_json_schema()
    plain = _plain(schema, schema.get("$defs", {}))
    return {"type": "object", "properties": plain.get("properties", {}), "required": plain.get("required", [])}


def function_definitions() -> list[dict]:
    """The `agent.think.functions` list for Deepgram's Settings message."""
    functions = []
    for name, tool in TOOLS.items():
        function = {"name": name, "description": tool.description, "parameters": parameters_schema(tool.args)}
        if tool.defer_until_eot:
            function["defer_until_eot"] = True
        functions.append(function)
    return functions
