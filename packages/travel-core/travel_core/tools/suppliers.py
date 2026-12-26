"""The supplier hop: the only code that passes a tenant id other than the call's own into the travel backend.

CONSTRAINTS #2 (amended 2026-12-25, H-025): a seller acts inside a supplier's tenant only through here, only when
both halves of the contract name that pair and item kind, and every hop leaves an audit row in the seller's tenant.

  1. The seller's half: `supplier` must be in the seller's own travel_suppliers rows for `kind` (read in the
     seller's transaction by TripStore.suppliers). Supplier ids therefore come from those rows, never from the
     caller or the model; trip tools pick them from `suppliers()` and remember them per offer.
  2. The supplier's half: the backend method runs with tenant_id = supplier and seller = this seller, and its first
     step inside the supplier's transaction is the supplier's partner_grants row (stays.check_grant).
  3. The audit: one supplier_calls row (seller tenant, conversation, supplier, action, status) per hop, written by
     a background task (`spawn`, the conversation's fire-and-forget runner) so the call never waits on it
     (CONSTRAINTS #5).
  4. The supplier's copy (spec 2026-12-26): `touched` remembers, in memory, which actions succeeded at each
     supplier; at hang-up Conversation.close() calls write_partner_calls(), which leaves one partner_calls row in
     each touched supplier's own tenant. That row is all a supplier ever sees of a platform call.

Called by: tools/trip_tools.py (TripTools on each Conversation). Each Conversation builds its own hop with the
call's tenant as `seller`.
"""

import logging
from collections.abc import Callable, Coroutine
from uuid import UUID

import asyncpg

from ..db import tenant_tx
from ..travel.backend import ItemKind, TravelBackend, TravelError
from ..travel.trips import TripStore

log = logging.getLogger(__name__)

# Backend methods a hop may run in a supplier's tenant. Anything else (seed, demo controls) is refused outright.
SUPPLIER_METHODS = frozenset({
    "get_booking", "find_flight", "search_flights", "fare_rules", "search_alternatives", "quote_booking",
    "quote_change", "quote_cancel", "execute", "void_booking",
    "rate_plans", "search_hotels", "search_cars", "get_reservation", "quote_item", "quote_item_change",
    "quote_item_cancel", "execute_item", "void_item", "search_policies",
})  # fmt: skip


class SupplierHop:
    def __init__(
        self,
        pool: asyncpg.Pool,
        backend: TravelBackend,
        trips: TripStore,
        seller: str,
        conversation_id: UUID,
        spawn: Callable[[Coroutine], None],
        clock: Callable[[], int] | None = None,
    ):
        self.seller = seller
        self.conversation_id = conversation_id
        self._pool = pool
        self._backend = backend
        self._trips = trips
        self._spawn = spawn
        self._clock = clock or (lambda: 0)
        # supplier -> actions that succeeded there on this call (search, quote, book, change, cancel, read, ...)
        self.touched: dict[str, set[str]] = {}
        # supplier -> when (ms from call start) each of those hops ran: where that supplier's excerpt windows sit
        self.touched_at: dict[str, list[int]] = {}

    async def suppliers(self, kind: ItemKind) -> list[str]:
        """Whom this seller may sell for `kind`: its own travel_suppliers rows."""
        return await self._trips.suppliers(self.seller, kind)

    async def call(self, supplier: str, kind: ItemKind, action: str, method: str, *args, **kwargs):
        """Run backend.<method>(supplier, *args, seller=<this seller>, **kwargs) if both sides agree.

        `action` is the audit label (search, quote, book, change, cancel, void). Refusals and failures are audited
        too, then re-raised unchanged for the tool layer to explain.
        """
        if method not in SUPPLIER_METHODS:
            raise ValueError(f"{method} is not a supplier method")
        status = "tool_failed"
        try:
            if supplier not in await self.suppliers(kind):
                raise TravelError("supplier_not_granted", "That company is not one this agency sells. Search again.")
            result = await getattr(self._backend, method)(supplier, *args, seller=self.seller, **kwargs)
            status = "ok"
            # A policy search fans out to every supplier on any policy question: reading terms is not a mention
            # of a supplier's service, so it never makes a partner call row (the console counts the same way).
            if action != "policy":
                self.touched.setdefault(supplier, set()).add(action)
                self.touched_at.setdefault(supplier, []).append(self._clock())
            return result
        except TravelError as e:
            status = e.code
            raise
        finally:
            self._spawn(self._audit(supplier, action, status))

    async def _audit(self, supplier: str, action: str, status: str) -> None:
        """Written after the reply; a lost audit row is logged, never turned into an error for the caller."""
        try:
            async with tenant_tx(self._pool, self.seller) as conn:
                await conn.execute(
                    """INSERT INTO supplier_calls (tenant_id, conversation_id, supplier_tenant_id, action, status)
                       VALUES ($1, $2, $3, $4, $5)""",
                    self.seller, self.conversation_id, supplier, action[:40], status[:80],
                )  # fmt: skip
        except Exception:
            log.exception("could not record supplier call %s %s", supplier, action)

    async def write_partner_calls(self, rows: dict[str, dict]) -> None:
        """One partner_calls row per supplier, each in that supplier's own transaction (one tenant per query).
        `rows` maps supplier -> column values (built by Conversation.close from `touched`). Called after the call
        ended; a lost row is logged, never raised: the call is over either way."""
        for supplier, row in rows.items():
            try:
                async with tenant_tx(self._pool, supplier) as conn:
                    await conn.execute(
                        """INSERT INTO partner_calls (tenant_id, conversation_id, seller_tenant_id, started_at,
                               ended_at, outcome, intent, actions, confirmations, travellers, billable, minute_charge,
                               excerpt)
                           VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
                           ON CONFLICT (tenant_id, conversation_id) DO UPDATE SET ended_at = excluded.ended_at,
                               outcome = excluded.outcome, intent = excluded.intent, actions = excluded.actions,
                               confirmations = excluded.confirmations, travellers = excluded.travellers,
                               billable = excluded.billable, minute_charge = excluded.minute_charge,
                               excerpt = excluded.excerpt""",
                        supplier, self.conversation_id, self.seller, row["started_at"], row["ended_at"],
                        row["outcome"], row["intent"], row["actions"], row["confirmations"], row["travellers"],
                        row["billable"], row["minute_charge"], row.get("excerpt"),
                    )  # fmt: skip
            except Exception:
                log.exception("could not write partner call %s for %s", self.conversation_id, supplier)
