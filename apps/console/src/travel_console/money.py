"""Platform and tenant P&L, computed on read from the rules in BUSINESS.md "Platform money rules" (owner decision
2026-12-26) and the constants in travel_core.billing. Nothing is stored: every number traces to a row and a rule.

Called by platform_api (overview, tenants) and tenant_api (overview). Each function reads ONE tenant's rows inside
that tenant's transaction (Reader.tx); the platform-wide views call them per tenant and merge (approach A).

  platform, per local day   income = plan fees (Rs 999 / month per supplier, accrued daily)
                                     + minute charges (Rs 12 a minute on calls that wrote at a supplier, split
                                       evenly over the suppliers written to; from the platform's supplier_calls)
                                     + service fees (Rs 999 per traveller on trips created, unless refunded)
                            cost   = voice cost (cost_usd x Rs 85) of every call
  supplier, per local day   income = what it keeps from reservations created that day: price held (flights
                                     fare_paid x passengers, hotels / cars amount); cancelled: price minus the refund
                                     its cancel write recorded (none recorded = fully refunded); void: nothing;
                                     plus the change fees its write results recorded
                            cost   = its plan fee for the day + its partner_calls minute charges
  average tenant, per day   the mean of the suppliers' income, cost and profit
"""

from datetime import date

from travel_core import billing

from .admin_api import TZ_NAME, Period, Reader, in_range, rupees

WRITES = sorted(billing.BILLABLE_ACTIONS)
_VOICE = billing.USD_INR * 100  # paise per USD

# One row per platform call: its day, voice cost and minute charge (paise). `w` counts the distinct suppliers a
# write went through at, from the platform's own hop audit (supplier_calls).
_PLATFORM_CALLS = f"""
    WITH w AS (SELECT conversation_id, count(DISTINCT supplier_tenant_id) AS n FROM supplier_calls
               WHERE status = 'ok' AND action = ANY($4::text[]) GROUP BY 1)
    SELECT (c.started_at AT TIME ZONE $3)::date AS day, count(*) AS calls,
           coalesce(sum(round(coalesce(c.cost_usd, 0) * {_VOICE})), 0) AS voice,
           coalesce(sum(round(extract(epoch FROM c.ended_at - c.started_at) / 60 * {billing.MINUTE_FEE} / w.n) * w.n)
                    FILTER (WHERE w.n > 0 AND c.ended_at IS NOT NULL), 0) AS minutes
    FROM conversations c LEFT JOIN w USING (conversation_id)
    WHERE {in_range("c.started_at", 1)} GROUP BY 1"""

_PLATFORM_TRIPS = f"""
    SELECT (t.created_at AT TIME ZONE $3)::date AS day, count(*) AS bookings,
           sum(CASE WHEN t.service_fee_refunded THEN 0 ELSE t.service_fee END) AS fees,
           sum((SELECT coalesce(sum(i.amount_paid), 0) FROM travel_trip_items i WHERE i.reference = t.reference)
               + CASE WHEN t.service_fee_refunded THEN 0 ELSE t.service_fee END) AS sales
    FROM travel_trips t WHERE {in_range("t.created_at", 1)} GROUP BY 1"""

# One row per reservation a supplier holds, with what it keeps (see the module docstring).
_KEPT = """CASE status WHEN 'void' THEN 0
                       WHEN 'cancelled' THEN greatest(price - coalesce(refund, price), 0) + change_fees
                       ELSE price + change_fees END"""
_RESERVATIONS = f"""
    WITH r AS (
        SELECT b.created_at, b.status,
               b.fare_paid * (SELECT count(*) FROM travel_passengers p WHERE p.reference = b.reference) AS price,
               (SELECT sum((w.result ->> 'refund')::bigint) FROM travel_writes w
                WHERE w.reference = b.reference AND w.result ->> 'action' = 'cancel') AS refund,
               (SELECT coalesce(sum((w.result ->> 'fee')::bigint), 0) FROM travel_writes w
                WHERE w.reference = b.reference AND w.result ->> 'action' = 'change') AS change_fees
        FROM travel_bookings b
        UNION ALL
        SELECT s.created_at, s.status, s.amount,
               (SELECT sum((w.result ->> 'refund')::bigint) FROM travel_item_writes w
                WHERE w.kind = 'hotel' AND w.confirmation = s.confirmation AND w.result ->> 'action' = 'cancel'),
               (SELECT coalesce(sum((w.result ->> 'fee')::bigint), 0) FROM travel_item_writes w
                WHERE w.kind = 'hotel' AND w.confirmation = s.confirmation AND w.result ->> 'action' = 'change')
        FROM travel_hotel_stays s
        UNION ALL
        SELECT c.created_at, c.status, c.amount,
               (SELECT sum((w.result ->> 'refund')::bigint) FROM travel_item_writes w
                WHERE w.kind = 'car' AND w.confirmation = c.confirmation AND w.result ->> 'action' = 'cancel'),
               (SELECT coalesce(sum((w.result ->> 'fee')::bigint), 0) FROM travel_item_writes w
                WHERE w.kind = 'car' AND w.confirmation = c.confirmation AND w.result ->> 'action' = 'change')
        FROM travel_car_rentals c)
    SELECT (created_at AT TIME ZONE $3)::date AS day, count(*) FILTER (WHERE status <> 'void') AS reservations,
           coalesce(sum({_KEPT}), 0) AS income
    FROM r WHERE {in_range("created_at", 1)} GROUP BY 1"""

_PARTNER_CALLS = f"""
    SELECT (started_at AT TIME ZONE $3)::date AS day, count(*) AS mentioning,
           count(*) FILTER (WHERE billable) AS booking,
           coalesce(sum(minute_charge), 0) AS minutes,
           coalesce(sum(extract(epoch FROM ended_at - started_at)) FILTER (WHERE billable), 0) AS billed_seconds
    FROM partner_calls WHERE {in_range("started_at", 1)} GROUP BY 1"""


def _by_day(rows: list[dict]) -> dict[str, dict]:
    return {r["day"]: r for r in rows}


async def platform_pnl(r: Reader, p: Period, days: list[date], n_suppliers: int) -> dict:
    """{series: one row per day, totals: summed over the days} for the platform account, in rupees."""
    calls = _by_day(await r.all(r.platform, _PLATFORM_CALLS, p.start, p.end, TZ_NAME, WRITES))
    trips = _by_day(await r.all(r.platform, _PLATFORM_TRIPS, p.start, p.end, TZ_NAME))
    series = []
    for d in days:
        c, t = calls.get(d.isoformat(), {}), trips.get(d.isoformat(), {})
        plan = n_suppliers * billing.plan_fee_for_day(d)
        income = plan + float(c.get("minutes") or 0) + float(t.get("fees") or 0)
        cost = float(c.get("voice") or 0)
        series.append({
            "day": d.isoformat(), "income": rupees(income), "cost": rupees(cost), "profit": rupees(income - cost),
            "plan_fees": rupees(plan), "minute_charges": rupees(c.get("minutes")),
            "service_fees": rupees(t.get("fees")), "calls": c.get("calls", 0), "bookings": t.get("bookings", 0),
            "sales": rupees(t.get("sales")),
        })  # fmt: skip
    return {"series": series, "totals": _totals(series)}


async def supplier_pnl(r: Reader, tenant_id: str, p: Period, days: list[date]) -> dict:
    """{series, totals} for one supplier, from its own rows only."""
    res = _by_day(await r.all(tenant_id, _RESERVATIONS, p.start, p.end, TZ_NAME))
    calls = _by_day(await r.all(tenant_id, _PARTNER_CALLS, p.start, p.end, TZ_NAME))
    series = []
    for d in days:
        x, c = res.get(d.isoformat(), {}), calls.get(d.isoformat(), {})
        plan = billing.plan_fee_for_day(d)
        income = float(x.get("income") or 0)
        cost = plan + float(c.get("minutes") or 0)
        series.append({
            "day": d.isoformat(), "income": rupees(income), "cost": rupees(cost), "profit": rupees(income - cost),
            "plan_fees": rupees(plan), "minute_charges": rupees(c.get("minutes")),
            "reservations": x.get("reservations", 0), "calls_mentioning": c.get("mentioning", 0),
            "calls_booking": c.get("booking", 0), "billed_minutes": round(float(c.get("billed_seconds") or 0) / 60, 1),
        })  # fmt: skip
    return {"series": series, "totals": _totals(series)}


def average(per_tenant: list[list[dict]]) -> list[dict]:
    """Day by day, the mean income, cost and profit over the suppliers (each list covers the same days)."""
    if not per_tenant:
        return []
    n = len(per_tenant)
    return [{"day": rows[0]["day"], **{k: round(sum(s[k] for s in rows) / n, 2) for k in ("income", "cost", "profit")}}
            for rows in zip(*per_tenant, strict=True)]  # fmt: skip


def _totals(series: list[dict]) -> dict:
    keys = [k for k in (series[0] if series else {}) if k != "day"]
    out = {k: round(sum(x[k] for x in series), 2) for k in keys}
    if "income" in out:
        out["margin"] = round(out["profit"] / out["income"], 4) if out["income"] else None
    return out


async def earliest_day(r: Reader, tenant_id: str) -> date | None:
    """First day with platform calls (for an "All time" chart)."""
    first = await r.one(tenant_id, "SELECT (min(started_at) AT TIME ZONE $1)::date AS d FROM conversations", TZ_NAME)
    return date.fromisoformat(first["d"]) if first and first["d"] else None
