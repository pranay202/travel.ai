"""The only path from the agent to travel systems, and the owner of each call's record.

One ToolGateway serves the process; one Conversation exists per call and holds what the model must not be
trusted with: which tenant this is, which booking the caller proved is theirs, which flights were offered, and
whether they said yes.

Who calls what:
  voice-gateway /media (or cli chat) -> ToolGateway.start_conversation()   inserts the live `conversations` row
  voice.session                      -> Conversation.call(name, args)       one tool, always a JSON-ready dict
                                     -> Conversation.heard_* / caller_interrupted / agent_started_speaking
  the call's owner, at hang-up       -> Conversation.close()               writes the call record (calls.py)
"""

import asyncio
import logging
import secrets
import time
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID

import asyncpg
from pydantic import ValidationError

from .. import billing
from ..calls import CallRecord, excerpt_for
from ..db import tenant_tx
from ..delivery import contacts as contact_rules
from ..delivery import store as delivery
from ..travel.backend import Booking, FareRule, Flight, Passenger, Quote, TravelBackend, TravelError, TripItem
from ..travel.trips import TripStore, flight_summary
from . import definitions as d
from .suppliers import SupplierHop
from .text import is_clear_yes, local_time, money, normalize_name, normalize_reference, redact
from .trip_tools import TripTools, pick_fare, trip_dict

log = logging.getLogger(__name__)

TOOL_TIMEOUT_S = 5.0
CONFIRMATION_TTL = timedelta(minutes=10)
MAX_VERIFICATION_FAILURES = 2  # BUSINESS.md rule 5
MAX_TOOL_FAILURES = 2  # BUSINESS.md rule 5
REBOOKING_OPTIONS = 2
SEARCH_RESULTS = 3
# The transcript of the caller's "yes" can land just after the function call it triggered.
CALLER_TURN_WAIT_S = 1.5
# tool_calls.status values that mean the system failed, as opposed to a refusal the agent explains (not_verified,
# not_confirmed, ...). The console counts these as errors.
FAULT_STATUSES = ("tool_failed", "invalid_arguments", "unknown_tool")

OFFER_HUMAN = "Apologise briefly and offer to transfer the caller to a person."

Direction = Literal["inbound", "outbound", "browser"]
Action = Literal["book", "change", "cancel"]
_OUTCOME = {"book": "booked", "change": "changed", "cancel": "cancelled"}


@dataclass(frozen=True)
class Handoff:
    reason: str
    summary: str


class NoAgent(LookupError):
    """The dialled tenant has no agent: only the platform account has one (Dora). Suppliers supply services."""


@dataclass(frozen=True)
class Tenant:
    tenant_id: str
    name: str
    agent_name: str
    persona: str
    voice: str
    handoff_number: str | None


class ToolGateway:
    def __init__(self, pool: asyncpg.Pool, backend: TravelBackend):
        self.pool = pool
        self.backend = backend
        self.trips = TripStore(pool)

    async def start_conversation(
        self,
        tenant_id: str,
        direction: Direction,
        on_handoff: Callable[[Handoff], Awaitable[None]] | None = None,
        *,
        conversation_id: UUID | None = None,
        call_sid: str | None = None,
        caller_masked: str | None = None,
        customer_ids: tuple[str, ...] = (),
    ) -> "Conversation":
        """Open a call. tenant_id must come from the dialled number or a server-side job, never the caller.

        customer_ids: a traveller signed in on the web (travellers.Account), their account's own record first. Never
        from anything said or typed: these trips open without the name check, and new bookings belong to the first.

        conversation_id: the id the voice-gateway signed into the Media Stream; None lets the database pick one.
        """
        async with tenant_tx(self.pool, tenant_id) as conn:
            row = await conn.fetchrow("SELECT tenant_id, name, agent_name, persona, voice, handoff_number FROM tenants")
            if row is None:
                raise LookupError(f"unknown tenant {tenant_id!r}")
            if row["agent_name"] is None:  # a supplier: no calls reach it (spec 2026-12-26, owner decision 3)
                raise NoAgent(f"no_agent: tenant {tenant_id!r} has no agent")
            conversation_id = await conn.fetchval(
                """INSERT INTO conversations (tenant_id, conversation_id, direction, call_sid, caller_masked,
                                              customer_id)
                   VALUES ($1, coalesce($2, gen_random_uuid()), $3, $4, $5, $6::uuid) RETURNING conversation_id""",
                tenant_id,
                conversation_id,
                direction,
                call_sid,
                caller_masked,
                customer_ids[0] if customer_ids else None,
            )
        return Conversation(self, Tenant(**row), conversation_id, on_handoff, customer_ids)


class Conversation(TripTools):
    def __init__(
        self,
        gateway: ToolGateway,
        tenant: Tenant,
        conversation_id: UUID,
        on_handoff: Callable[[Handoff], Awaitable[None]] | None,
        customer_ids: tuple[str, ...] = (),
    ):
        self.tenant = tenant
        self.conversation_id = conversation_id
        self.record = CallRecord()
        self._pool = gateway.pool
        self._backend = gateway.backend
        self._on_handoff = on_handoff
        self._verified_reference: str | None = None
        self._signed_in = customer_ids  # a web traveller's own customer records; empty on a phone call
        self._customer_id: str | None = customer_ids[0] if customer_ids else None
        self._verification_failures = 0
        self._tool_failures = 0
        self._offered: dict[str, Flight] = {}  # flights search_flights returned on this call, by flight_id
        # A seller's calls also sell trips (tools/trip_tools.py): which supplier each offer came from, and the trip
        # the caller proved is theirs. The hop is the only way into a supplier's tenant (CONSTRAINTS #2 amendment).
        self._flight_supplier: dict[str, str] = {}
        self._offered_stays: dict[str, tuple] = {}
        self._offered_cars: dict[str, tuple] = {}
        self._verified_trip: str | None = None
        self._trips = gateway.trips
        self._hop = SupplierHop(self._pool, self._backend, self._trips, tenant.tenant_id, conversation_id, self._spawn,
                                clock=self.record.offset_ms)  # fmt: skip
        # When the contact tools ran (ms from call start): the turns around them spell an email or a phone number
        # and are never copied into a supplier's excerpt.
        self._contact_offsets: list[int] = []
        self._consent = _Consent()
        self._background: set[asyncio.Task] = set()
        self._outcome: str | None = None  # set when a write or handoff happened
        self._summary: str | None = None
        self._closed = False

    # --- fed by the voice session ---

    def heard_agent(self, text: str) -> None:
        self._consent.agent_spoke()
        self.record.turn("assistant", text)

    def heard_caller(self, text: str) -> None:
        self._consent.caller_spoke(text)
        self.record.turn("user", text)

    def caller_interrupted(self) -> None:
        self.record.barge_in()

    def agent_started_speaking(self, total_latency_s: float | None = None) -> None:
        self.record.agent_started(total_latency_s)

    async def call(self, name: str, arguments: str) -> dict:
        """Run one tool. Always returns a JSON-ready dict; failures become instructions the model can follow."""
        started = time.monotonic()
        offset_ms = self.record.offset_ms()
        self.record.tool_used(name)
        if name in _CONTACT_TOOLS:
            self._contact_offsets.append(offset_ms)
        args: d.Args | None = None
        try:
            tool = d.TOOLS.get(name)
            if tool is None:
                raise TravelError("unknown_tool", f"There is no tool called {name}.")
            args = tool.args.model_validate_json(arguments or "{}")
            async with asyncio.timeout(TOOL_TIMEOUT_S):
                result = await getattr(self, f"_{name}")(args)
            self._tool_failures = 0
            status = "ok"
        except ValidationError as e:
            status = "invalid_arguments"
            problems = "; ".join(f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors())
            result = _error(status, f"Fix the arguments and try again. {problems}")
        except TravelError as e:
            status = e.code
            result = _error(status, e.message)
        except Exception:
            # Includes timeouts. The model gets a next step; the details go to the log only.
            log.exception("tool %s failed", name)
            self._tool_failures += 1
            status = "tool_failed"
            again = self._tool_failures < MAX_TOOL_FAILURES
            result = _error(status, "Apologise once and try again." if again else OFFER_HUMAN)
        duration_ms = round((time.monotonic() - started) * 1000)
        self._spawn(self._audit(name, args, status, duration_ms, offset_ms, _result_summary(status, result)))
        return result

    async def close(self, failed: bool = False) -> None:
        """At hang-up: wait for audit rows still being written, then write the call record. Safe to call twice."""
        await asyncio.gather(*self._background)
        if self._closed:
            return
        self._closed = True
        end = self.record.finish(self._outcome, failed, self._summary)
        times = None
        try:
            async with self._tx() as conn:
                times = await conn.fetchrow(
                    """UPDATE conversations SET ended_at = now(), intent = $2, outcome = $3, summary = $4,
                           latency_p50_ms = $5, latency_p95_ms = $6, barge_ins = $7, cost_usd = $8,
                           customer_id = $9::uuid, booking_reference = $10
                       WHERE conversation_id = $1 RETURNING started_at, ended_at""",
                    self.conversation_id, end.intent, end.outcome, end.summary, end.latency_p50_ms,
                    end.latency_p95_ms, end.barge_ins, end.cost_usd, self._customer_id,
                    self._verified_trip or self._verified_reference,
                )  # fmt: skip
                await conn.executemany(
                    """INSERT INTO call_turns (tenant_id, conversation_id, seq, role, text, offset_ms, latency_ms)
                       VALUES ($1, $2, $3, $4, $5, $6, $7)""",
                    [
                        (self.tenant.tenant_id, self.conversation_id, i, t["role"], t["text"], t["offset_ms"],
                         t["latency_ms"])
                        for i, t in enumerate(end.turns)
                    ],
                )  # fmt: skip
        except Exception:
            # The call is over either way; a lost record must not turn into an error for the caller's side.
            log.exception("could not write the record of call %s", self.conversation_id)
        if times is not None and self._hop.touched:
            await self._write_partner_calls(end, times["started_at"], times["ended_at"])
        if times is not None and self._customer_id:
            # The transcript (and trip summary after a write) for the caller's verified contacts. Only queued here;
            # the courier sends later, so hang-up never waits on a mail server.
            try:
                async with self._tx() as conn:
                    await delivery.after_call(conn, self.tenant.tenant_id, self.conversation_id)
            except Exception:
                log.exception("could not queue traveller messages for call %s", self.conversation_id)

    async def _write_partner_calls(self, end, started_at: datetime, ended_at: datetime) -> None:
        """What each touched supplier gets to know about this call (BUSINESS trip rule 9: traveller names and its
        own confirmations; never the caller's phone, email or transcript), plus its share of the minute charge
        when a write went through there (billing.minute_shares). Read from this tenant's own trip rows, then
        handed to the hop, which writes each row in the supplier's own tenant."""
        confirmations: dict[str, list[str]] = {}
        travellers: list[str] = []
        if self._verified_trip:
            try:
                trip = await self._trips.get_trip(self.tenant.tenant_id, self._verified_trip)
                for item in trip.items if trip else ():
                    confirmations.setdefault(item.supplier_tenant_id, []).append(item.supplier_confirmation)
                travellers = [f"{t.first_name} {t.last_name}" for t in trip.travellers] if trip else []
            except Exception:
                log.exception("could not read trip %s for partner calls", self._verified_trip)
        touched = self._hop.touched
        written = [s for s, actions in touched.items() if billing.is_billable(actions)]
        shares = billing.minute_shares((ended_at - started_at).total_seconds(), written)
        # The platform admin's per-supplier excerpt switch (partner_settings, platform-owned rows), read in this
        # call's own tenant. Off, missing or unreadable = no excerpt.
        sharing: set[str] = set()
        try:
            async with self._tx() as conn:
                sharing = {r["supplier_tenant_id"] for r in await conn.fetch(
                    "SELECT supplier_tenant_id FROM partner_settings WHERE share_excerpts")}  # fmt: skip
        except Exception:
            log.exception("could not read excerpt settings for call %s", self.conversation_id)
        await self._hop.write_partner_calls({
            supplier: {
                "started_at": started_at, "ended_at": ended_at, "outcome": end.outcome, "intent": end.intent,
                "actions": sorted(actions), "confirmations": confirmations.get(supplier, []),
                "travellers": travellers, "billable": supplier in shares, "minute_charge": shares.get(supplier, 0),
                "excerpt": excerpt_for(end.turns, self._hop.touched_at.get(supplier, []), self._contact_offsets)
                           if supplier in sharing else None,
            }
            for supplier, actions in touched.items()
        })  # fmt: skip

    # --- tools ---

    async def _find_booking(self, args: d.FindBooking) -> dict:
        if self._verification_failures >= MAX_VERIFICATION_FAILURES:
            raise TravelError("verification_locked", f"Verification failed too many times. {OFFER_HUMAN}")
        reference = normalize_reference(args.reference)
        # A seller's trip reference first; then this tenant's own direct booking. A supplier's confirmation number
        # is neither, so it never verifies at the seller (it lives only in the supplier's rows).
        trip = await self._trips.get_trip(self.tenant.tenant_id, reference)
        booking = None if trip else await self._backend.get_booking(self.tenant.tenant_id, reference)
        people = trip.travellers if trip else booking.passengers if booking else ()
        first, last = normalize_name(args.first_name), normalize_name(args.last_name)
        on_booking = {(normalize_name(p.first_name), normalize_name(p.last_name)) for p in people}
        own = trip is not None and trip.customer_id in self._signed_in  # signing in already proved who they are
        if not own and (not first or not last or (first, last) not in on_booking):
            self._verification_failures += 1
            if self._verification_failures >= MAX_VERIFICATION_FAILURES:
                raise TravelError("verification_locked", f"Verification failed too many times. {OFFER_HUMAN}")
            # Deliberately does not say which part was wrong.
            raise TravelError(
                "not_verified",
                "No booking matches that reference and full name. Ask the caller to spell both, then try once more.",
            )
        self._verification_failures = 0
        if trip:
            self._verified_trip, self._verified_reference = trip.reference, None
            self._belongs_to(trip.customer_id)
            return {"verified": True, "trip": trip_dict(trip)}
        self._verified(booking)
        return {"verified": True, "booking": _booking(booking)}

    async def _search_flights(self, args: d.SearchFlights) -> dict:
        tid = self.tenant.tenant_id
        search = (args.origin, args.destination, args.departure_date, args.passengers, SEARCH_RESULTS)
        suppliers = await self._hop.suppliers("flight")
        if suppliers:  # a seller: its airlines' flights, through the hop
            flights, rules = [], []
            for supplier in suppliers:
                found = await self._hop.call(supplier, "flight", "search", "search_flights", *search)
                self._flight_supplier.update({f.flight_id: supplier for f in found})
                flights += found
                rules = rules or await self._hop.call(supplier, "flight", "search", "fare_rules")
        else:  # an airline selling its own flights
            flights = await self._backend.search_flights(tid, *search)
            rules = await self._backend.fare_rules(tid) if flights else []
        if not flights:
            return {"flights": [], "instruction": "No flights match. Offer another date or nearby airport."}
        self._offered.update({f.flight_id: f for f in flights})
        return {
            "flights": [
                {**_flight(f), "seats_left": f.seats_left,
                 "price_per_person": {r.fare_class: money(f.fare + r.supplement, r.currency) for r in rules}}
                for f in flights
            ],
            "fare_classes": [_fare_terms(r) for r in rules],
            "instruction": "Offer these briefly with the cheapest price, then ask which flight and fare the caller "
            "wants and the first and last name of everyone travelling.",
        }  # fmt: skip

    async def _get_flight_status(self, args: d.FlightStatus) -> dict:
        if args.flight_number:
            number = normalize_reference(args.flight_number)
            flight = await self._backend.find_flight(self.tenant.tenant_id, number, args.departure_date)
            for supplier in [] if flight else await self._hop.suppliers("flight"):  # a seller asks its airlines
                flight = flight or await self._hop.call(supplier, "flight", "status", "find_flight", number,
                                                        args.departure_date)  # fmt: skip
            if flight is None:
                raise TravelError("flight_not_found", "No such flight. Check the number and date with the caller.")
        else:
            flight = (await self._flight_target(args.item))[1].flight
        return {"flight": _flight(flight)}

    async def _search_rebooking_options(self, args: d.ItemArg) -> dict:
        supplier, booking, _ = await self._flight_target(args.item)
        flights = await self._flight_call(supplier, "search", "search_alternatives", booking.reference,
                                          REBOOKING_OPTIONS)  # fmt: skip
        options = []
        for flight in flights:
            quote = await self._flight_call(supplier, "quote", "quote_change", booking.reference, flight.flight_id)
            options.append({**_flight(flight), "cost_to_change": money(quote.amount_due, quote.currency)})
        if not options:
            return {"options": [], "instruction": f"There are no alternative flights. {OFFER_HUMAN}"}
        return {"options": options, "instruction": "Offer these briefly and ask which one the caller prefers."}

    async def _get_fare_rules(self, args: d.ItemArg) -> dict:
        return _fare_terms((await self._flight_target(args.item))[1].fare_rule)

    async def _prepare_booking(self, args: d.PrepareBooking) -> dict:
        if args.flight_id in self._flight_supplier:
            raise TravelError("use_prepare_trip", "This agency books flights as part of a trip: use prepare_trip.")
        flight = self._offered.get(args.flight_id)
        if flight is None:
            raise TravelError("flight_not_offered", "Only a flight from search_flights can be booked. Search first.")
        rules = await self._backend.fare_rules(self.tenant.tenant_id)
        rule = pick_fare(rules, args.fare_class)
        passengers = tuple(Passenger(p.first_name, p.last_name) for p in args.passengers)
        quote = await self._backend.quote_booking(
            self.tenant.tenant_id, flight.flight_id, rule.fare_class, passengers, args.email, self._customer_id
        )
        return await self._hold(
            quote.action,
            quote.to_payload(),
            {
                "flight": _flight(flight),
                "fare": rule.fare_class,
                "passengers": [f"{p.first_name} {p.last_name}" for p in passengers],
                "price_per_person": money(quote.amount_due // len(passengers), quote.currency),
                "total_to_pay": money(quote.amount_due, quote.currency),
            },
        )

    async def _commit_booking(self, args: d.Confirm) -> dict:
        return await self._commit("book", args.confirmation_id)

    async def _prepare_change(self, args: d.PrepareChange) -> dict:
        supplier, booking, item = await self._flight_target(args.item)
        options = await self._flight_call(supplier, "search", "search_alternatives", booking.reference, 50)
        new = next((f for f in options if f.flight_id == args.flight_id), None)
        if new is None:
            raise TravelError("flight_not_offered", "That flight is not an option. Search the options again.")
        quote = await self._flight_call(supplier, "quote", "quote_change", booking.reference, new.flight_id)
        payload = quote.to_payload()
        if item:  # a trip's flight leg: the seller's copy of the item follows the airline's booking on commit
            summary = flight_summary(new, booking.fare_rule.fare_class, len(booking.passengers))
            payload = self._trip_item_payload(item, quote, summary)
        return await self._hold(
            quote.action,
            payload,
            {
                "from": _flight(booking.flight),
                "to": _flight(new),
                "passengers": len(booking.passengers),
                "change_fee": money(quote.fee, quote.currency),
                "fare_difference": money(quote.fare_difference, quote.currency),
                "total_to_pay": money(quote.amount_due, quote.currency),
            },
        )

    async def _prepare_cancellation(self, args: d.ItemArg) -> dict:
        if self._verified_trip:  # one item, or the whole trip when no item is named (trip_tools)
            return await self._prepare_trip_cancellation(args.item)
        booking = await self._booking()
        quote = await self._backend.quote_cancel(self.tenant.tenant_id, booking.reference)
        return await self._hold(
            quote.action,
            quote.to_payload(),
            {
                "cancelling": _flight(booking.flight),
                "passengers": len(booking.passengers),
                "cancellation_fee": money(quote.fee, quote.currency),
                "refund": money(quote.refund, quote.currency),
            },
        )

    async def _commit_change(self, args: d.Confirm) -> dict:
        return await self._commit("change", args.confirmation_id)

    async def _cancel_booking(self, args: d.Confirm) -> dict:
        return await self._commit("cancel", args.confirmation_id)

    async def _lookup_policy(self, args: d.Question) -> dict:
        policies = await self._backend.search_policies(self.tenant.tenant_id, args.question)
        # The platform's own terms first, then each supplier's own (baggage, check-in, city tax ...) through the
        # hop: suppliers own their policies, the platform only reads them where it sells for them.
        for kind in ("flight", "hotel", "car"):
            for supplier in await self._hop.suppliers(kind):
                policies += await self._hop.call(supplier, kind, "policy", "search_policies", args.question,
                                                 item_kind=kind)  # fmt: skip
        # Each source returns at most two matches; keep them all (at most 2 x 4 short texts) so one source's loose
        # matches never push out the one that answers ("check in at the hotel" also matches flight check-in).
        if not policies:
            return {"policies": [], "instruction": "Say you don't have that policy to hand and offer a person."}
        return {"policies": [asdict(p) for p in policies]}

    async def _request_human(self, args: d.RequestHuman) -> dict:
        if self._on_handoff is None:
            raise TravelError("no_human_available", "Nobody can take the call right now. Apologise and say so.")
        handoff = Handoff(redact(args.reason), redact(args.summary))
        await self._on_handoff(handoff)
        async with self._tx() as conn:
            await conn.execute(
                """UPDATE conversations SET outcome = 'transferred', handoff_reason = $2, handoff_summary = $3
                   WHERE conversation_id = $1""",
                self.conversation_id,
                handoff.reason,
                handoff.summary,
            )
        self._outcome, self._summary = "transferred", f"Transferred: {handoff.reason}"[:200]
        return {"transferring": True, "instruction": "Tell the caller you are connecting them now."}

    # --- traveller contacts (spec 2026-12-26 delivery §3) ---

    async def _save_contact(self, args: d.SaveContact) -> dict:
        """Prepare: normalise and spell back. Needs a known customer (verified trip or booking, or one just made),
        so nobody can attach an address to a stranger's trips without passing verification first."""
        if self._customer_id is None:
            raise TravelError("not_verified", "Verify the caller with find_booking first, or finish their booking.")
        if not args.email and not args.telegram_phone:
            raise TravelError("nothing_to_save", "Ask for an email address, a Telegram phone number, or both.")
        email = contact_rules.normalize_email(args.email) if args.email else None
        phone = contact_rules.normalize_phone(args.telegram_phone) if args.telegram_phone else None
        if not self._signed_in:
            # Booking with an address on file links the caller to that customer (BUSINESS rule 7) without proving the
            # address is theirs. Adding a contact there would redirect an account holder's trip emails.
            async with self._tx() as conn:
                if await delivery.has_account(conn, self._customer_id):
                    raise TravelError("account_holder", "This traveller has an online account: trip emails go to its "
                                      "email (use send_trip_email). Contacts can be changed after signing in on the "
                                      "website. Tell the caller.")  # fmt: skip
        details: dict = {}
        if email:
            details["email_spelled"] = contact_rules.spell(email)
        if phone:
            details["telegram_phone_spelled"] = contact_rules.spell(phone).replace("+", "plus")
        # The customer is bound into the quote: if the caller verifies a different trip before saying yes, the commit
        # refuses instead of attaching these addresses to someone else's record.
        held = await self._hold("contact", {"contact": {"email": email, "telegram_phone": phone,
                                                        "customer_id": str(self._customer_id)}}, details)  # fmt: skip
        held["instruction"] = ("Spell each address back exactly as given, letter by letter, then ask the caller for a "
                               "clear yes.")  # fmt: skip
        return held

    async def _commit_contact(self, args: d.Confirm) -> dict:
        return await self._commit("contact", args.confirmation_id)

    async def _commit_contact_payload(self, confirmation_id: str, held: dict) -> dict:
        if held.get("customer_id") != str(self._customer_id):
            raise TravelError("confirmation_expired", "The caller changed booking since. Prepare the contact again.")
        async with self._tx() as conn:
            statuses = await delivery.save(conn, self.tenant.tenant_id, self._customer_id, self.conversation_id,
                                           held.get("email"), held.get("telegram_phone"))  # fmt: skip
            result = {"done": True, **statuses, "instruction": _contact_instruction(statuses)}
            await conn.execute(
                """UPDATE pending_confirmations SET status = 'committed', result = $3
                   WHERE conversation_id = $1 AND confirmation_id = $2""",
                self.conversation_id, confirmation_id, result,
            )  # fmt: skip
            # The courier finds the trip for a newly linked Telegram chat through this call's booking_reference
            # (store.trip_of_conversation). The traveller may open the link before hanging up, so record the
            # verified trip now rather than only at close(), which writes the same value again.
            await conn.execute(
                """UPDATE conversations SET customer_id = $2::uuid, booking_reference = coalesce(booking_reference, $3)
                   WHERE conversation_id = $1""",
                self.conversation_id, self._customer_id, self._verified_trip or self._verified_reference,
            )  # fmt: skip
        return result

    async def _confirm_contact_code(self, args: d.ContactCode) -> dict:
        if self._customer_id is None:
            raise TravelError("not_verified", "Verify the caller with find_booking first.")
        async with self._tx() as conn:
            outcome = await delivery.confirm_code(conn, self.tenant.tenant_id, self._customer_id, args.code,
                                                  self._verified_trip, self._outcome == "booked")  # fmt: skip
        if outcome == "verified":
            return {"confirmed": True, "instruction": "Tell the caller the email is confirmed: the booking reference "
                    "and trip details are on their way, and transcripts of their calls from now on. If they gave "
                    "a Telegram number, a link to connect Telegram is in their email."}  # fmt: skip
        if outcome == "wrong":
            raise TravelError("wrong_code", "That code does not match. Ask the caller to read it again slowly.")
        if outcome == "locked":
            raise TravelError("code_locked", "Too many wrong codes. Offer to send a new code with save_contact.")
        raise TravelError("no_code", "No code is waiting for this caller. Offer to send one with save_contact.")

    async def _send_trip_email(self, args: d.NoArgs) -> dict:
        if self._verified_trip is None:
            raise TravelError("not_verified", "Verify the caller with find_booking first, or finish their booking.")
        if not await self._email_trip(self._verified_trip, again=str(self.conversation_id)):
            raise TravelError("no_confirmed_email", "No confirmed email is on file for this trip. Ask for an email "
                              "address and use save_contact.")  # fmt: skip
        return {"sent": True, "instruction": "Tell the caller the booking reference and trip details are on their way "
                "to their confirmed email."}  # fmt: skip

    async def _email_trip(self, reference: str, *, booked: bool = False, again: str | None = None) -> int:
        """Queue the trip for its customer's confirmed emails. Returns how many addresses it goes to."""
        async with self._tx() as conn:
            return await delivery.email_trip(conn, self.tenant.tenant_id, reference, booked=booked, again=again)

    # --- confirmation guard ---

    async def _hold(self, action: Action, payload: dict, details: dict) -> dict:
        """Store the exact quote (a Quote payload, or a trip / trip-item payload) and wait for consent. A newer quote
        replaces older ones."""
        confirmation_id = secrets.token_hex(4)
        async with self._tx() as conn:
            await conn.execute(
                """UPDATE pending_confirmations SET status = 'superseded'
                   WHERE conversation_id = $1 AND status = 'pending'""",
                self.conversation_id,
            )
            await conn.execute(
                """INSERT INTO pending_confirmations
                       (tenant_id, conversation_id, confirmation_id, action, payload, expires_at)
                   VALUES ($1, $2, $3, $4, $5, $6)""",
                self.tenant.tenant_id,
                self.conversation_id,
                confirmation_id,
                action,
                payload,
                datetime.now(UTC) + CONFIRMATION_TTL,
            )
        self._consent.requested(confirmation_id)
        return {
            "confirmation_id": confirmation_id,
            "nothing_changed_yet": True,
            **details,
            "instruction": "Read these details and the cost or refund back, then ask for a clear yes.",
        }

    async def _commit(self, action: Action, confirmation_id: str) -> dict:
        async with self._tx() as conn:
            row = await conn.fetchrow(
                "SELECT * FROM pending_confirmations WHERE conversation_id = $1 AND confirmation_id = $2",
                self.conversation_id,
                confirmation_id,
            )
        if row is None or row["action"] != action:
            raise TravelError("unknown_confirmation", "Nothing is waiting under that id. Prepare it again.")
        if row["status"] == "committed":
            return row["result"]
        if row["status"] == "superseded" or row["expires_at"] <= datetime.now(UTC):
            raise TravelError("confirmation_expired", "That quote is out of date. Prepare it again and read it back.")
        await self._consent.require(confirmation_id)

        if action == "contact":  # no travel write: no outcome, no booking reference on the call record
            return await self._commit_contact_payload(confirmation_id, row["payload"]["contact"])
        # The key is the confirmation, so a retry after a timeout or a cancelled call cannot write twice.
        key = f"{self.conversation_id}:{confirmation_id}"
        if "trip_item" in row["payload"] or "trip_cancel" in row["payload"]:
            result, reference, customer_id = await self._commit_trip_change(row["payload"], key, action)
            return await self._committed(confirmation_id, result, reference, customer_id)
        if "trip" in row["payload"]:
            try:
                result, reference, customer_id = await self._commit_trip_result(row["payload"]["trip"], key)
            except TravelError:
                # A supplier refused and the items already made were voided. Retire this quote: replaying its keys
                # would return those void reservations. The caller re-quotes with prepare_trip.
                await self._retire(confirmation_id)
                raise
            return await self._committed(confirmation_id, result, reference, customer_id)
        quote = Quote.from_payload(row["payload"])
        booking = await self._backend.execute(self.tenant.tenant_id, quote, key)
        result = {"done": True, "booking": _booking(booking)}
        if action == "book":
            result["charged"] = money(quote.amount_due, quote.currency)
            result["instruction"] = (
                "Tell the caller the booking is made and read the new booking reference letter by letter, using "
                "the phonetic alphabet for letters. Say a payment link follows."
            )
            self._verified(booking)  # they just made it, so it is theirs for the rest of the call
        elif action == "change":
            result["charged"] = money(quote.amount_due, quote.currency)
        else:
            result["refund"] = money(quote.refund, quote.currency)
        self._outcome = _OUTCOME[action]
        self._summary = {"book": f"Booked {booking.reference} on {booking.flight.flight_number}",
                         "change": f"Moved {booking.reference} to {booking.flight.flight_number}",
                         "cancel": f"Cancelled {booking.reference}"}[action]  # fmt: skip
        return await self._committed(confirmation_id, result, booking.reference, booking.customer_id)

    async def _commit_trip_result(self, held: dict, key: str) -> tuple[dict, str, str | None]:
        trip, charged = await self._commit_trip(held, key)
        self._verified_trip, self._verified_reference = trip.reference, None
        self._belongs_to(trip.customer_id)
        self._outcome = "booked"
        n = len(held["items"])
        self._summary = f"Booked trip {trip.reference}: {n} item{'s' if n != 1 else ''}"
        result = {
            "done": True,
            "trip": trip_dict(trip),
            "charged": money(charged, "INR"),
            "instruction": "Tell the caller the trip is booked and read the trip reference letter by letter, using "
            "the phonetic alphabet for letters. Say a payment link follows. ",
        }
        try:
            emailed = await self._email_trip(trip.reference, booked=True) > 0
        except Exception:  # the trip is booked; an email that could not be queued must not say otherwise
            log.exception("could not queue the confirmation of trip %s", trip.reference)
            emailed = False
        result["confirmation_email"] = "sent" if emailed else "no_confirmed_email"
        result["instruction"] += (
            "Say the booking reference was also sent to their email."
            if emailed
            else "Then ask which email address to send the booking reference to, and use save_contact."
        )
        return result, trip.reference, trip.customer_id

    async def _retire(self, confirmation_id: str) -> None:
        async with self._tx() as conn:
            await conn.execute(
                """UPDATE pending_confirmations SET status = 'superseded'
                   WHERE conversation_id = $1 AND confirmation_id = $2""",
                self.conversation_id,
                confirmation_id,
            )

    async def _committed(self, confirmation_id: str, result: dict, reference: str, customer_id: str | None) -> dict:
        """Record the commit on the pending confirmation and on the call record, then return the result."""
        async with self._tx() as conn:
            await conn.execute(
                """UPDATE pending_confirmations SET status = 'committed', result = $3
                   WHERE conversation_id = $1 AND confirmation_id = $2""",
                self.conversation_id,
                confirmation_id,
                result,
            )
            # Written now, not only at close(), so a crash after the write still leaves the record right.
            await conn.execute(
                """UPDATE conversations SET outcome = $2, booking_reference = $3, customer_id = $4::uuid
                   WHERE conversation_id = $1""",
                self.conversation_id,
                self._outcome,
                reference,
                self._customer_id if self._signed_in else customer_id,
            )
        return result

    # --- helpers ---

    def _tx(self):
        return tenant_tx(self._pool, self.tenant.tenant_id)

    def _verified(self, booking: Booking) -> None:
        self._verified_reference = booking.reference
        self._belongs_to(booking.customer_id)

    def _belongs_to(self, customer_id: str | None) -> None:
        """Whose call this is. A signed-in traveller stays themselves, even after opening someone else's trip with its
        reference and name; on the phone the verified trip's customer is the caller."""
        if not self._signed_in:
            self._customer_id = customer_id

    async def _flight_target(self, number: int | None) -> tuple[str | None, Booking, TripItem | None]:
        """The flight booking a flight tool acts on, and where it lives.

        A direct booking (this tenant's own): (None, booking, None). A verified trip's flight item: (the airline,
        the airline's booking for that leg, the trip item), read through the hop; the item number is required.
        """
        if self._verified_trip is None:
            return None, await self._booking(), None
        _, item = await self._trip_item(number, "flight")
        booking = await self._hop.call(item.supplier_tenant_id, "flight", "read", "get_booking",
                                       item.supplier_confirmation)  # fmt: skip
        if booking is None:
            raise TravelError("booking_not_found", f"That flight booking no longer exists. {OFFER_HUMAN}")
        return item.supplier_tenant_id, booking, item

    async def _flight_call(self, supplier: str | None, action: str, method: str, *args):
        """A flight backend call: this tenant's own (supplier None), or the airline's through the hop."""
        if supplier is None:
            return await getattr(self._backend, method)(self.tenant.tenant_id, *args)
        return await self._hop.call(supplier, "flight", action, method, *args)

    async def _booking(self) -> Booking:
        """The caller's own booking. No tool takes a reference, so the model cannot reach anyone else's."""
        if self._verified_reference is None:
            raise TravelError("not_verified", "Verify the caller with find_booking first.")
        booking = await self._backend.get_booking(self.tenant.tenant_id, self._verified_reference)
        if booking is None:
            raise TravelError("booking_not_found", f"That booking no longer exists. {OFFER_HUMAN}")
        return booking

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _audit(
        self, name: str, args: d.Args | None, status: str, duration_ms: int, offset_ms: int, summary: str
    ) -> None:
        """Audit row, written after the reply so it never delays the call."""
        try:
            async with self._tx() as conn:
                await conn.execute(
                    """INSERT INTO tool_calls (tenant_id, conversation_id, name, args, status, duration_ms,
                           offset_ms, result_summary)
                       VALUES ($1, $2, $3, $4, $5, $6, $7, $8)""",
                    self.tenant.tenant_id, self.conversation_id, name[:80], _redact_args(args), status,
                    duration_ms, offset_ms, summary,
                )  # fmt: skip
        except Exception:
            log.exception("could not record tool call %s", name)


class _Consent:
    """Tracks whether the caller agreed to the latest quote, in this order: quote, agent speaks, caller says yes.

    Needing the agent to speak first matters: the words that *asked* for the change ("yes, the later one")
    may be transcribed after the quote is ready, and must not count as agreeing to its price.
    """

    def __init__(self):
        self._id: str | None = None
        self._read_back = False
        self._answer: str | None = None
        self._answered = asyncio.Event()

    def requested(self, confirmation_id: str) -> None:
        self._id, self._read_back, self._answer = confirmation_id, False, None
        self._answered.clear()

    def agent_spoke(self) -> None:
        if self._id:
            self._read_back = True

    def caller_spoke(self, text: str) -> None:
        if self._read_back:
            self._answer = text  # the latest words win, so "yes... no, wait" is a no
            self._answered.set()

    async def require(self, confirmation_id: str) -> None:
        if self._id == confirmation_id and self._read_back and not self._answered.is_set():
            try:
                await asyncio.wait_for(self._answered.wait(), CALLER_TURN_WAIT_S)
            except TimeoutError:
                pass
        if self._id != confirmation_id or self._answer is None or not is_clear_yes(self._answer):
            raise TravelError(
                "not_confirmed",
                "The caller has not clearly agreed yet. Read the details back and ask them to say yes to confirm.",
            )


_CONTACT_TOOLS = frozenset({"save_contact", "commit_contact", "confirm_contact_code"})

_CONTACT_SAID = {
    ("email", "code_sent"): "A six-character code was emailed: ask the caller to read it to you when it arrives, "
                            "or on a later call.",
    ("email", "already_verified"): "That email is already confirmed.",
    ("email", "too_many_codes"): "Too many codes went to that email today: ask them to try again tomorrow.",
    ("telegram", "link_sent"): "A link to connect Telegram is in their confirmed email.",
    ("telegram", "waiting_for_email"): "Telegram connects through a link in their email, sent once the email is "
                                       "confirmed.",
    ("telegram", "already_verified"): "Telegram is already connected.",
    ("telegram", "unavailable"): "Telegram is not available right now; email works.",
}  # fmt: skip


def _contact_instruction(statuses: dict) -> str:
    parts = [_CONTACT_SAID[(channel, s)] for channel, s in statuses.items() if (channel, s) in _CONTACT_SAID]
    return "Tell the caller, briefly: " + " ".join(parts)


def _error(code: str, instruction: str) -> dict:
    return {"error": code, "instruction": instruction}


def _flight(f: Flight) -> dict:
    out = {
        "flight_id": f.flight_id,
        "flight_number": f.flight_number,
        "from": f.origin_city,
        "to": f.destination_city,
        "departs": local_time(f.departs_at, f.origin_tz),
        "arrives": local_time(f.arrives_at, f.destination_tz),
        "status": f.status,
    }
    if f.status_reason:
        out["reason"] = f.status_reason
    return out


def _fare_terms(rule: FareRule) -> dict:
    return {
        "fare": rule.fare_class,
        "changes": f"{money(rule.change_fee, rule.currency)} per passenger plus any fare difference"
        if rule.changeable
        else "not allowed",
        "cancellation": f"refundable minus {money(rule.cancel_fee, rule.currency)} per passenger"
        if rule.refundable
        else "not refundable",
        "if_airline_cancels": "free change or full refund" if rule.free_if_disrupted else "normal rules apply",
        "baggage": rule.baggage,
    }


def _booking(b: Booking) -> dict:
    return {
        "reference": b.reference,
        "status": b.status,
        "fare": b.fare_rule.fare_class,
        "passengers": [f"{p.first_name} {p.last_name}" for p in b.passengers],
        "flight": _flight(b.flight),
    }


def _result_summary(status: str, result: dict) -> str:
    """A few words for the console's tool timeline. Never names, emails or references: those stay out of the
    audit trail (the call record links the booking separately)."""
    if status != "ok":
        return status
    if result.get("done"):
        return "done"
    if "confirmation_id" in result:
        return f"quote {result.get('total_to_pay') or result.get('refund') or ''}".strip()
    for key in ("flights", "hotels", "cars", "options", "policies"):
        if key in result:
            return f"{len(result[key])} {key}"
    return "verified" if result.get("verified") else "ok"


# Arguments that identify a person or a booking. Dropped from the audit trail entirely.
_SENSITIVE_ARGS = {"reference", "first_name", "last_name", "passengers", "travellers", "email", "telegram_phone",
                   "code"}  # fmt: skip


def _redact_args(args: d.Args | None) -> dict:
    if args is None:
        return {}
    values = args.model_dump(mode="json")
    return {
        k: "[redacted]" if k in _SENSITIVE_ARGS else redact(v) if isinstance(v, str) else v for k, v in values.items()
    }
