"""What the page shows next to Dora's words: a card for each tool result worth seeing.

Called by talk.py after every tool call. Each card is built field by field from the result, never by passing the result
through, because results also carry things meant only for the model (confirmation ids, instructions, offer ids).
Contact tools have no card: an address being saved is read back by voice, not put on screen.

Shapes the page (static/js/app.js) knows:
  options  {title, items: [{title, details: [str], choices: [{label, amount, say}]}]}   `say` is sent when clicked
  quote    {title, lines: [str], amounts: [[label, amount]], note}                       nothing has happened yet
  trip     {title, reference, status, travellers: [str], lines: [{text, status}], amounts, emailed: bool}
  flight   {title, details: [str], status}
"""

from typing import Any

Card = dict[str, Any]

_AMOUNTS = (
    ("price_per_person", "Price per person"),
    ("service_fee", "Service fee"),
    ("change_fee", "Change fee"),
    ("fare_difference", "Fare difference"),
    ("cancellation_fee", "Cancellation fee"),
    ("cancellation_fees", "Cancellation fees"),
    ("service_fee_refund", "Service fee refund"),
    ("total_to_pay", "Total to pay"),
    ("charged", "Charged"),
    ("refund", "Refund"),
)
_QUOTES = {
    "prepare_booking": "Ready to book",
    "prepare_trip": "Ready to book",
    "prepare_change": "Ready to change",
    "prepare_hotel_change": "Ready to change",
    "prepare_car_change": "Ready to change",
    "prepare_cancellation": "Ready to cancel",
}
_DONE = {"commit_booking": "You're booked", "commit_change": "Change made", "cancel_booking": "Cancelled"}

# Shown while a tool runs. Anything not listed shows "One moment".
WORKING = {
    "find_booking": "Finding your booking",
    "search_flights": "Searching flights",
    "search_hotels": "Searching hotels",
    "search_cars": "Searching cars",
    "search_rebooking_options": "Looking for other flights",
    "get_flight_status": "Checking the flight",
    "commit_booking": "Booking your trip",
    "commit_change": "Making the change",
    "cancel_booking": "Cancelling",
    "send_trip_email": "Sending the email",
}


def card_for(tool: str, result: dict) -> Card | None:
    """The card for one tool result, or None when there is nothing to show (errors are explained by Dora)."""
    if "error" in result:
        return None
    if tool in _QUOTES:
        return _quote(_QUOTES[tool], result)
    if tool in _DONE:
        return _booked(_DONE[tool], result) if result.get("done") else None
    match tool:
        case "find_booking":
            return _booked("Your trip", result)
        case "search_flights":
            return _options("Flights", [_flight_option(f, f["price_per_person"]) for f in result["flights"]])
        case "search_rebooking_options":
            return _options("Other flights", [_flight_option(f, None) for f in result["options"]])
        case "search_hotels":
            return _options("Hotels", [_hotel(h) for h in result["hotels"]])
        case "search_cars":
            return _options("Cars", [_car(c) for c in result["cars"]])
        case "get_flight_status":
            f = result["flight"]
            return {"kind": "flight", "title": _flight_title(f), "details": _flight_times(f), "status": f["status"]}
    return None


def _options(title: str, items: list[dict]) -> Card | None:
    return {"kind": "options", "title": title, "items": items} if items else None


def _flight_title(f: dict) -> str:
    return f"{f['from']} to {f['to']}"


def _flight_times(f: dict) -> list[str]:
    times = [f"Flight {f['flight_number']}", f"Departs {f['departs']}", f"Arrives {f['arrives']}"]
    return times + ([f["reason"].capitalize()] if f.get("reason") else [])


def _flight_option(f: dict, fares: dict | None) -> dict:
    which = f"flight {f['flight_number']} departing {f['departs']}"
    if fares is None:  # a rebooking option has one price: what the move costs
        choices = [{"label": "To change", "amount": _rupees(f["cost_to_change"]), "say": f"I'd like {which}."}]
    else:
        choices = [
            {"label": fare, "amount": _rupees(price), "say": f"I'd like {which}, {fare} fare."}
            for fare, price in fares.items()
        ]
    return {"title": _flight_title(f), "details": _flight_times(f), "choices": choices}


def _hotel(h: dict) -> dict:
    nights = f"{h['nights']} night{'' if h['nights'] == 1 else 's'} from {h['check_in']}"
    return {
        "title": h["name"],
        "details": [f"{h['stars']}-star, {h['city']}", nights],
        "choices": _rates(h["total_per_rate"], f"{h['name']} in {h['city']}"),
    }


def _car(c: dict) -> dict:
    return {
        "title": f"{c['company']} {c['category']}",
        "details": [c["city"], f"{c['pickup']} to {c['return']}"],
        "choices": _rates(c["total_per_rate"], f"the {c['category']} car from {c['company']}"),
    }


def _rates(prices: dict, what: str) -> list[dict]:
    return [
        {"label": rate, "amount": _rupees(total), "say": f"I'd like {what}, {rate} rate."}
        for rate, total in prices.items()
    ]


def _quote(title: str, r: dict) -> Card:
    lines = [str(line) for line in r.get("items", ())]
    if "flight" in r:
        lines.append(_flight_line(r["flight"]) + (f", {r['fare']} fare" if r.get("fare") else ""))
    if "cancelling" in r:
        lines.append(_flight_line(r["cancelling"]))
    if "from" in r and "to" in r:
        lines += [f"From: {_flight_line(r['from'])}", f"To: {_flight_line(r['to'])}"]
    names = r.get("travellers") or r.get("passengers")
    if isinstance(names, list):
        lines.append(f"For {', '.join(names)}")
    return {
        "kind": "quote",
        "title": title,
        "lines": [_rupees(line) for line in lines],
        "amounts": _amounts(r),
        "note": "Nothing has changed yet. Say or type “yes” when Dora asks, and she will go ahead.",
    }


def _booked(title: str, r: dict) -> Card | None:
    if trip := r.get("trip"):
        lines = [{"text": _rupees(i["details"]), "status": i["status"]} for i in trip["items"]]
        return {"kind": "trip", "title": title, "reference": trip["reference"], "status": trip["status"],
                "travellers": trip["travellers"], "lines": lines, "amounts": _amounts(r),
                "emailed": r.get("confirmation_email") == "sent"}  # fmt: skip
    if b := r.get("booking"):
        lines = [{"text": f"{_flight_line(b['flight'])}, {b['fare']} fare", "status": b["flight"]["status"]}]
        return {"kind": "trip", "title": title, "reference": b["reference"], "status": b["status"],
                "travellers": b["passengers"], "lines": lines, "amounts": _amounts(r)}  # fmt: skip
    return None


def _flight_line(f: dict | str) -> str:
    """A flight in one line. Trip tools already send a finished line for hotels and cars."""
    if isinstance(f, str):
        return f
    return f"Flight {f['flight_number']} {f['from']} to {f['to']}, departing {f['departs']}"


def _amounts(r: dict) -> list[list[str]]:
    """Amounts in reading order. Zero lines are dropped, except the one that answers "what will I pay?"."""
    return [
        [label, _rupees(r[key])]
        for key, label in _AMOUNTS
        if key in r and (key == "total_to_pay" or not r[key].startswith("0 "))
    ]


def _rupees(text: str) -> str:
    """'… Flex fare: 77,000 INR' -> '… Flex fare: ₹77,000'. Every tenant prices in INR (H-026)."""
    words = text.split(" ")
    out: list[str] = []
    for word in words:
        if word.rstrip(",.;") == "INR" and out and out[-1][:1].isdigit():
            out[-1] = f"₹{out[-1]}{word[3:]}"
        else:
            out.append(word)
    return " ".join(out)
