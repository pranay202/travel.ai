"""The Tenant workspace API: /admin/api/tenant/{tenant_id}/* (spec 2026-12-26 §3, owner decisions 1, 5, 9).

What a supplier would see with its own login (later): its own P&L, the platform calls that mentioned or booked its
services (its partner_calls rows: date, length, outcome, what Dora did there, its confirmations, traveller names;
never the caller's phone, email or the transcript), its reservations and, for an airline, its flights. Every query
runs in that supplier's own transaction (one tenant per query); `supplier_id` 404s any id that is not one of the
platform's suppliers. Reader audits each request in the tenant's platform_reads.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query

from . import money
from .admin_api import TZ_NAME, Page, Period, Reader, in_range, page, period, reader, supplier_id
from .auth import principal

# Open to the platform admin (any supplier, audited) and to that tenant's own users (supplier_id + Reader pin them).
router = APIRouter(prefix="/admin/api/tenant/{tenant_id}", dependencies=[Depends(principal)])

_VERBS = [("search", "searched"), ("quote", "quoted"), ("book", "booked"), ("change", "changed"),
          ("cancel", "cancelled"), ("void", "voided"), ("status", "checked a flight"),
          ("read", "looked up")]  # fmt: skip
_NOUN = {"flight": "flights", "hotel": "hotels", "car": "cars"}


def describe(actions: list[str], kinds: list[str]) -> str:
    """One plain line for a partner call, e.g. "Dora searched, quoted and booked your hotels"."""
    verbs = [v for a, v in _VERBS if a in actions] or ["contacted"]
    said = verbs[0] if len(verbs) == 1 else ", ".join(verbs[:-1]) + " and " + verbs[-1]
    return f"Dora {said} your {' and '.join(_NOUN[k] for k in kinds)}"


async def _earliest(r: Reader, tenant_id: str) -> date | None:
    first = await r.one(tenant_id, "SELECT (min(started_at) AT TIME ZONE $1)::date AS d FROM partner_calls", TZ_NAME)
    return date.fromisoformat(first["d"]) if first and first["d"] else None


@router.get("/overview")
async def overview(tenant_id: str = Depends(supplier_id), p: Period = Depends(period), r: Reader = Depends(reader)):
    days = p.days(await _earliest(r, tenant_id))
    mine = await money.supplier_pnl(r, tenant_id, p, days)
    prev_p = p.previous()
    prev = (await money.supplier_pnl(r, tenant_id, prev_p, prev_p.days(None)))["totals"] if prev_p else {}

    def tiles(t: dict) -> dict:
        return {**{k: t.get(k) for k in ("income", "cost", "profit", "margin", "plan_fees", "minute_charges",
                                          "reservations", "calls_mentioning", "calls_booking", "billed_minutes")},
                "platform_fees": t.get("cost")} if t else {}  # fmt: skip

    return {"tenant_id": tenant_id, "kinds": (await r.suppliers())[tenant_id], "series": mine["series"],
            "tiles": tiles(mine["totals"]), "prev": tiles(prev)}  # fmt: skip


@router.get("/calls")
async def calls(tenant_id: str = Depends(supplier_id), p: Period = Depends(period), pg: Page = Depends(page),
                booked: bool = False, r: Reader = Depends(reader)):  # fmt: skip
    kinds = (await r.suppliers())[tenant_id]
    # The excerpt column is selected only while the platform admin's switch is on for this tenant; written copies
    # are purged when it goes off, and this check hides any copy a racing hang-up wrote after the purge.
    sharing = await r.shares_excerpts(tenant_id)
    excerpt = "excerpt" if sharing else "NULL::jsonb AS excerpt"
    w = f"{in_range('started_at', 1)} AND (NOT $3 OR billable)"
    total = await r.one(tenant_id, f"SELECT count(*) AS n FROM partner_calls WHERE {w}", p.start, p.end, booked)
    rows = await r.all(tenant_id, f"""SELECT conversation_id AS id, started_at, ended_at,
                                             round(extract(epoch FROM ended_at - started_at)) AS duration_s, outcome,
                                             intent, actions, confirmations, travellers, billable,
                                             minute_charge / 100.0 AS minute_charge, source, {excerpt}
                                      FROM partner_calls WHERE {w} ORDER BY started_at DESC LIMIT $4 OFFSET $5""",
                       p.start, p.end, booked, pg.limit, pg.offset)  # fmt: skip
    items = [{**c, "description": describe(c["actions"], kinds)} for c in rows]
    if not sharing:
        for c in items:
            c.pop("excerpt", None)
    return {"total": total["n"], "excerpts": sharing, "items": items}


_RESERVATION_PARTS = {
    "flight": """SELECT 'flight' AS kind, b.reference AS confirmation, b.status, b.created_at,
                        f.flight_number || ' ' || f.origin || '-' || f.destination AS what, f.departs_at AS starts,
                        b.fare_paid * (SELECT count(*) FROM travel_passengers p WHERE p.reference = b.reference)
                            / 100.0 AS amount,
                        (SELECT array_agg(p.first_name || ' ' || p.last_name ORDER BY p.position)
                         FROM travel_passengers p WHERE p.reference = b.reference) AS names,
                        b.seller_tenant_id AS sold_by, b.seller_reference
                 FROM travel_bookings b JOIN travel_flights f ON f.flight_id = b.flight_id""",
    "hotel": """SELECT 'hotel' AS kind, s.confirmation, s.status, s.created_at,
                       h.name || ', ' || s.nights || ' nights, ' || s.rate_plan AS what,
                       s.check_in::timestamptz AS starts, s.amount / 100.0 AS amount, s.guests AS names,
                       s.seller_tenant_id AS sold_by, s.seller_reference
                FROM travel_hotel_stays s JOIN travel_hotels h ON h.hotel_id = s.hotel_id""",
    "car": """SELECT 'car' AS kind, r.confirmation, r.status, r.created_at,
                     c.category || ' car, ' || c.city || ', ' || r.rate_plan AS what,
                     r.pickup_date::timestamptz AS starts, r.amount / 100.0 AS amount, ARRAY[r.driver] AS names,
                     r.seller_tenant_id AS sold_by, r.seller_reference
              FROM travel_car_rentals r JOIN travel_cars c ON c.car_id = r.car_id""",
}


@router.get("/reservations")
async def reservations(tenant_id: str = Depends(supplier_id), p: Period = Depends(period), pg: Page = Depends(page),
                       kind: str = Query("", pattern="^(flight|hotel|car)?$"), q: str = "",
                       r: Reader = Depends(reader)):  # fmt: skip
    """Its own reservations (created in the period), each marked with who sold it (the platform, in this build)."""
    kinds = (await r.suppliers())[tenant_id]
    union = " UNION ALL ".join(sql for k, sql in _RESERVATION_PARTS.items() if k in kinds and kind in ("", k))
    if not union:
        return {"total": 0, "items": []}
    w = f"""{in_range("x.created_at", 1)} AND ($3 = '' OR x.confirmation ILIKE $4 OR x.what ILIKE $4
                                                OR x.seller_reference ILIKE $4
                                                OR array_to_string(x.names, ' ') ILIKE $4)"""
    args = (p.start, p.end, q, f"%{q}%")
    total = await r.one(tenant_id, f"SELECT count(*) AS n FROM ({union}) x WHERE {w}", *args)
    items = await r.all(tenant_id, f"""SELECT * FROM ({union}) x WHERE {w}
                                       ORDER BY x.created_at DESC, x.confirmation LIMIT $5 OFFSET $6""",
                        *args, pg.limit, pg.offset)  # fmt: skip
    return {"total": total["n"], "items": items}


@router.get("/flights")
async def flights(tenant_id: str = Depends(supplier_id), p: Period = Depends(period), pg: Page = Depends(page),
                  q: str = "", r: Reader = Depends(reader)):  # fmt: skip
    """An airline's flights departing in the period."""
    if "flight" not in (await r.suppliers())[tenant_id]:
        raise HTTPException(404, "this tenant has no flights")
    w = f"""{in_range("f.departs_at", 1)} AND ($3 = '' OR f.flight_number ILIKE $4 OR f.origin ILIKE $4
            OR f.destination ILIKE $4 OR f.origin_city ILIKE $4 OR f.destination_city ILIKE $4)"""
    args = (p.start, p.end, q, f"%{q}%")
    total = await r.one(tenant_id, f"SELECT count(*) AS n FROM travel_flights f WHERE {w}", *args)
    items = await r.all(tenant_id, f"""SELECT f.flight_id AS id, f.flight_number, f.origin, f.destination,
                                              f.departs_at, f.arrives_at, f.status, f.fare / 100.0 AS price,
                                              f.seats_left,
                                              (SELECT count(*) FROM travel_bookings b WHERE b.flight_id = f.flight_id
                                                 AND b.status = 'confirmed') AS booked
                                       FROM travel_flights f WHERE {w}
                                       ORDER BY f.departs_at, f.flight_number LIMIT $5 OFFSET $6""",
                        *args, pg.limit, pg.offset)  # fmt: skip
    return {"total": total["n"], "items": items}
