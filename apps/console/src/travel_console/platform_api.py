"""The Platform workspace API: /admin/api/platform/* (spec 2026-12-26 §3, owner decisions 1, 6).

The platform admin sees everything: the platform's own P&L and the average tenant P&L (money.py), every call with
the services Dora mentioned and booked at each tenant, the tenants, bookings, customers, Dora's performance, the
write trail and system health. Platform rows are read in the platform's transaction; anything about a supplier is
read in that supplier's own transaction (Reader audits it). See admin_api for the period / page conventions.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from travel_core import access, billing
from travel_core.access import Principal
from travel_core.db import tenant_tx
from travel_core.tools.definitions import TOOLS

from . import money
from .admin_api import (
    FAULTS,
    LIVE,
    TZ_NAME,
    Page,
    Period,
    Reader,
    gateway_health,
    in_range,
    page,
    parse_uuid,
    period,
    platform_workspace,
    reader,
    rupees,
    tenant_name,
)  # fmt: skip
from .auth import csrf, require_platform

# Every platform page is for the platform admin only: a tenant user gets 403 on all of them (RBAC spec §1).
router = APIRouter(prefix="/admin/api/platform", dependencies=[Depends(require_platform)])

WRITES = money.WRITES
RESOLVED = ("booked", "changed", "cancelled", "answered")
# Outcome groups every chart and filter uses: one colour per group in the UI, in this order.
GROUPS = {
    "booked": ("booked",),
    "changed": ("changed", "cancelled"),
    "answered": ("answered",),
    "transferred": ("transferred",),
    "dropped": ("abandoned", "failed"),
}

# What Dora did at each supplier on a call, from the platform's own hop audit. Policy look-ups fan out to every
# supplier and are not a mention of its service (tools/suppliers.py counts the same way for partner_calls).
_SERVICES = f"""LEFT JOIN LATERAL (
    SELECT coalesce(jsonb_agg(jsonb_build_object('tenant', x.s, 'booked', x.booked) ORDER BY x.s), '[]') AS services,
           count(*) FILTER (WHERE x.booked) AS written
    FROM (SELECT sc.supplier_tenant_id AS s, bool_or(sc.action = ANY('{{{",".join(WRITES)}}}')) AS booked
          FROM supplier_calls sc WHERE sc.conversation_id = c.conversation_id AND sc.status = 'ok'
            AND sc.action <> 'policy' GROUP BY 1) x) sv ON true"""
_TRIP_VALUE = """(SELECT (coalesce(sum(i.amount_paid), 0)
                          + CASE WHEN t.service_fee_refunded THEN 0 ELSE t.service_fee END)
                  / 100.0 FROM travel_trips t LEFT JOIN travel_trip_items i ON i.reference = t.reference
                  WHERE t.reference = c.booking_reference GROUP BY t.service_fee, t.service_fee_refunded)"""
_CALL_COLS = f"""c.conversation_id AS id, c.direction, c.caller_masked, c.intent, c.outcome, c.started_at, c.ended_at,
    c.latency_p50_ms, c.latency_p95_ms, c.barge_ins, c.cost_usd, c.sentiment, c.summary, c.source, c.customer_id,
    cu.first_name || ' ' || cu.last_name AS customer_name, cu.email AS customer_email,
    c.booking_reference AS booking_ref,
    round(extract(epoch FROM c.ended_at - c.started_at)) AS duration_s,
    round(coalesce(c.cost_usd, 0) * {billing.USD_INR}, 2) AS voice_cost,
    sv.services,
    CASE WHEN sv.written > 0 AND c.ended_at IS NOT NULL
         THEN round(extract(epoch FROM c.ended_at - c.started_at) / 60 * {billing.MINUTE_FEE} / sv.written)
              * sv.written / 100.0 ELSE 0 END AS minute_charge,
    CASE WHEN c.outcome = 'booked' THEN {_TRIP_VALUE} END AS sale_value"""
_CALL_FROM = f"FROM conversations c LEFT JOIN travel_customers cu ON cu.customer_id = c.customer_id {_SERVICES}"


# Emails and Telegram messages to travellers: where each went and whether it arrived. Never the text (a queued body can
# hold a sign-up code or a trip), only what the outbox keeps about it.
_MAIL_COLS = """m.message_id AS id, m.kind, m.reference, m.status, m.attempts, m.last_error, m.created_at, m.sent_at,
    tc.channel, tc.address"""
_MAIL_FROM = "FROM traveller_messages m JOIN traveller_contacts tc ON tc.contact_id = m.contact_id"
# The email that carried a trip's reference: the newest one, whichever kind it was.
_TRIP_MAIL = """LEFT JOIN LATERAL (
    SELECT m.status AS email_status, m.sent_at AS email_sent_at, m.last_error AS email_error
    FROM traveller_messages m JOIN traveller_contacts tc ON tc.contact_id = m.contact_id
    WHERE m.reference = t.reference AND tc.channel = 'email' ORDER BY m.created_at DESC LIMIT 1) ml ON true"""
# The conversation that booked a trip, else the latest one about it: 'browser' is the web page, the rest is the phone.
_TRIP_CALL = """LEFT JOIN LATERAL (
    SELECT c.conversation_id AS call_id, c.direction AS channel FROM conversations c
    WHERE c.booking_reference = t.reference
    ORDER BY (c.outcome = 'booked') IS TRUE DESC, c.started_at DESC LIMIT 1) bc ON true"""


def _kpis(t: dict) -> dict:
    return {k: t.get(k) for k in ("income", "cost", "profit", "margin", "calls", "bookings", "sales", "plan_fees",
                                  "minute_charges", "service_fees")}  # fmt: skip


@router.get("/overview")
async def overview(p: Period = Depends(period), r: Reader = Depends(reader)):
    suppliers = await r.suppliers()
    days = p.days(await money.earliest_day(r, r.platform))
    mine = await money.platform_pnl(r, p, days, len(suppliers))
    prev_p = p.previous()
    prev = (await money.platform_pnl(r, prev_p, prev_p.days(None), len(suppliers)))["totals"] if prev_p else {}
    tenants = []
    per_tenant = []
    for tid, kinds in suppliers.items():
        pnl = await money.supplier_pnl(r, tid, p, days)
        per_tenant.append(pnl["series"])
        tenants.append({"tenant_id": tid, "name": await tenant_name(r, tid), "kinds": kinds, **pnl["totals"]})
    live = await r.all(r.platform, f"SELECT {_CALL_COLS} {_CALL_FROM} WHERE {LIVE} ORDER BY c.started_at DESC")
    attention = await r.all(r.platform, f"""SELECT {_CALL_COLS} {_CALL_FROM}
                                            WHERE c.started_at >= now() - interval '48 hours'
                                              AND (c.outcome IN ('failed','transferred') OR c.sentiment = -1)
                                            ORDER BY c.started_at DESC LIMIT 6""")  # fmt: skip
    return {
        "from": days[0].isoformat() if days else None, "to": days[-1].isoformat() if days else None,
        "timezone": TZ_NAME, "tiles": _kpis(mine["totals"]), "prev": _kpis(prev) if prev else {},
        "series": mine["series"], "tenant_avg": money.average(per_tenant), "tenants": tenants,
        "live": live, "attention": attention,
    }  # fmt: skip


@router.get("/calls")
async def calls(p: Period = Depends(period), pg: Page = Depends(page), q: str = "", outcome: str = "",
                intent: str = "", direction: str = "", tenant: str = "",
                tenant_mode: str = Query("mentioned", pattern="^(mentioned|booked)$"),
                r: Reader = Depends(reader)):  # fmt: skip
    """Every call. `tenant` keeps calls that mentioned (or, with tenant_mode=booked, booked) that tenant."""
    args: list = [p.start, p.end]

    def arg(v) -> str:
        args.append(v)
        return f"${len(args)}"

    where = [in_range("c.started_at", 1)]
    if q:
        pat = arg(f"%{q}%")
        where.append(f"""(cu.first_name || ' ' || cu.last_name ILIKE {pat} OR cu.email ILIKE {pat}
                          OR c.caller_masked ILIKE {pat} OR c.booking_reference ILIKE {pat} OR c.summary ILIKE {pat}
                          OR c.conversation_id::text ILIKE {pat})""")
    if outcome:
        where.append(f"c.outcome = ANY({arg(list(GROUPS.get(outcome, (outcome,))))})")
    if intent:
        where.append(f"c.intent = {arg(intent)}")
    if direction:
        where.append(f"c.direction = {arg(direction)}")
    if tenant:
        writes = f" AND sc.action = ANY({arg(WRITES)})" if tenant_mode == "booked" else ""
        where.append(f"""EXISTS (SELECT 1 FROM supplier_calls sc WHERE sc.conversation_id = c.conversation_id
                                 AND sc.status = 'ok' AND sc.action <> 'policy'
                                 AND sc.supplier_tenant_id = {arg(tenant)}{writes})""")
    w = " AND ".join(where)
    total = await r.one(r.platform, f"""SELECT count(*) AS n FROM conversations c
                                        LEFT JOIN travel_customers cu ON cu.customer_id = c.customer_id
                                        WHERE {w}""", *args)  # fmt: skip
    items = await r.all(r.platform, f"""SELECT {_CALL_COLS} {_CALL_FROM} WHERE {w} ORDER BY c.started_at DESC
                                        LIMIT {arg(pg.limit)} OFFSET {arg(pg.offset)}""", *args)  # fmt: skip
    return {"total": total["n"], "items": items}


@router.get("/calls/{call_id}")
async def call_detail(call_id: str, r: Reader = Depends(reader)):
    cid = parse_uuid(call_id, "call")
    call = await r.one(r.platform, f"SELECT {_CALL_COLS}, c.call_sid {_CALL_FROM} WHERE c.conversation_id = $1", cid)
    if not call:
        raise HTTPException(404, "call not found")
    turns = await r.all(r.platform, """SELECT seq, role, text, offset_ms, latency_ms FROM call_turns
                                       WHERE conversation_id = $1 ORDER BY seq""", cid)  # fmt: skip
    # The gateway records an error code; the timeline only tells system faults apart from normal answers.
    tools = await r.all(r.platform, """SELECT name, args, CASE WHEN status = ANY($2) THEN 'error' ELSE 'ok' END
                                              AS status, status AS code, duration_ms, offset_ms, result_summary
                                       FROM tool_calls WHERE conversation_id = $1
                                       ORDER BY offset_ms NULLS LAST, seq""", cid, FAULTS)  # fmt: skip
    trip = await _trip(r, call["booking_ref"]) if call["booking_ref"] else None
    hops = await r.all(r.platform, """SELECT supplier_tenant_id AS tenant, array_agg(DISTINCT action ORDER BY action)
                                             AS actions
                                      FROM supplier_calls WHERE conversation_id = $1 AND status = 'ok'
                                        AND action <> 'policy' GROUP BY 1 ORDER BY 1""", cid)  # fmt: skip
    written = [h["tenant"] for h in hops if billing.is_billable(h["actions"])]
    shares = billing.minute_shares(call.get("duration_s") or 0, written) if call.get("ended_at") else {}
    panels = [{**h, "billed_share": rupees(shares.get(h["tenant"], 0)),
               "confirmations": [i["confirmation"] for i in (trip or {}).get("items", [])
                                 if i["supplier"] == h["tenant"]]}
              for h in hops]  # fmt: skip
    customer = await _customer_panel(r, call["customer_id"]) if call["customer_id"] else None
    messages = await r.all(r.platform, f"""SELECT {_MAIL_COLS} {_MAIL_FROM} WHERE m.reference = $1
                                           ORDER BY m.created_at DESC LIMIT 20""", call["booking_ref"])  # fmt: skip
    return {"call": call, "turns": turns, "tools": tools, "trip": trip, "tenants": panels, "customer": customer,
            "messages": messages}  # fmt: skip


async def _trip(r: Reader, reference: str) -> dict | None:
    """A trip as the platform recorded it: items name the supplier and its confirmation, never its rows."""
    trip = await r.one(r.platform, """SELECT reference, status, created_at, service_fee / 100.0 AS service_fee,
                                             service_fee_refunded FROM travel_trips WHERE reference = $1""",
                       reference)  # fmt: skip
    if trip is None:
        return None
    trip["items"] = await r.all(r.platform, """SELECT position + 1 AS item, kind, supplier_tenant_id AS supplier,
                                                      supplier_confirmation AS confirmation, summary,
                                                      amount_paid / 100.0 AS amount, status
                                               FROM travel_trip_items WHERE reference = $1 ORDER BY position""",
                                reference)  # fmt: skip
    return trip


_TRIP_ROW_VALUE = """((SELECT coalesce(sum(i.amount_paid), 0) FROM travel_trip_items i WHERE i.reference = t.reference)
                      + CASE WHEN t.service_fee_refunded THEN 0 ELSE t.service_fee END) / 100.0"""


async def _customer_panel(r: Reader, customer_id) -> dict | None:
    cu = await r.one(r.platform, """SELECT customer_id AS id, first_name, last_name, email, phone,
                                           (SELECT count(*) FROM conversations c WHERE c.customer_id = $1) AS calls,
                                           (SELECT count(*) FROM travel_trips t WHERE t.customer_id = $1) AS trips
                                    FROM travel_customers WHERE customer_id = $1""", customer_id)  # fmt: skip
    if cu is None:
        return None
    cu["account"] = await r.one(r.platform, """SELECT email, created_at, last_login_at FROM traveller_accounts
                                               WHERE customer_id = $1""", customer_id)  # fmt: skip
    cu["lifetime_value"] = (await r.one(r.platform, f"""SELECT coalesce(sum({_TRIP_ROW_VALUE}), 0) AS v
                                                        FROM travel_trips t WHERE t.customer_id = $1
                                                          AND t.status <> 'cancelled'""",
                                         customer_id))["v"]  # fmt: skip
    cu["recent_calls"] = await r.all(r.platform, """SELECT conversation_id AS id, started_at, intent, outcome, summary
                                                    FROM conversations WHERE customer_id = $1
                                                    ORDER BY started_at DESC LIMIT 5""", customer_id)  # fmt: skip
    return cu


@router.get("/tenants")
async def tenants(p: Period = Depends(period), pg: Page = Depends(page), r: Reader = Depends(reader)):
    """One row per supplier: its plan fee, billed minutes and charges, income and profit, calls and reservations."""
    days = p.days(await money.earliest_day(r, r.platform))
    items = []
    for tid, kinds in (await r.suppliers()).items():
        t = (await money.supplier_pnl(r, tid, p, days))["totals"]
        items.append({"tenant_id": tid, "name": await tenant_name(r, tid), "kinds": kinds,
                      "plan_fee": t["plan_fees"], "billed_minutes": t["billed_minutes"],
                      "minute_charges": t["minute_charges"], "income": t["income"],
                      "profit": round(t["income"] - t["plan_fees"] - t["minute_charges"], 2),
                      "calls_mentioning": t["calls_mentioning"], "calls_booking": t["calls_booking"],
                      "reservations": t["reservations"]})  # fmt: skip
    return {"total": len(items), "items": items[pg.offset : pg.offset + pg.limit]}


class Sharing(BaseModel):
    share_excerpts: bool


@router.get("/sharing")
async def sharing(r: Reader = Depends(reader)):
    """The platform admin's per-supplier switch for redacted call excerpts (off unless turned on)."""
    rows = await r.all(r.platform, "SELECT supplier_tenant_id AS t, share_excerpts, updated_at FROM partner_settings")
    on = {x["t"]: x for x in rows}
    return {"items": [{"tenant_id": tid, "name": await tenant_name(r, tid),
                       "share_excerpts": bool(on.get(tid, {}).get("share_excerpts")),
                       "updated_at": on.get(tid, {}).get("updated_at")}
                      for tid in await r.suppliers()]}  # fmt: skip


@router.put("/sharing/{tenant_id}", dependencies=[Depends(csrf)])
async def set_sharing(tenant_id: str, body: Sharing, r: Reader = Depends(reader),
                      who: Principal = Depends(require_platform)):  # fmt: skip
    """Turn excerpts on (new calls only) or off. Off also purges every excerpt already copied into that supplier's
    partner_calls rows, in the supplier's own transaction, so switching off really takes the text back."""
    if tenant_id not in await r.suppliers():
        raise HTTPException(404, "tenant not found")
    async with tenant_tx(r.pool, r.platform) as conn:
        await conn.execute(
            """INSERT INTO partner_settings (tenant_id, supplier_tenant_id, share_excerpts, updated_at, updated_by)
               VALUES ($1, $2, $3, now(), $4::uuid)
               ON CONFLICT (tenant_id, supplier_tenant_id) DO UPDATE SET share_excerpts = excluded.share_excerpts,
                   updated_at = now(), updated_by = excluded.updated_by""",
            r.platform, tenant_id, body.share_excerpts, who.user_id,
        )  # fmt: skip
    purged = 0
    if not body.share_excerpts:
        async with r.tx(tenant_id) as conn:  # audited as a platform read/write of that supplier
            purged = int((await conn.execute(
                "UPDATE partner_calls SET excerpt = NULL WHERE excerpt IS NOT NULL")).split()[-1])  # fmt: skip
    await access.audit(r.pool, who, "sharing_changed",
                       {"tenant_id": tenant_id, "share_excerpts": body.share_excerpts, "purged": purged})  # fmt: skip
    return {"tenant_id": tenant_id, "share_excerpts": body.share_excerpts, "purged": purged}


@router.get("/bookings")
async def bookings(p: Period = Depends(period), pg: Page = Depends(page), q: str = "",
                   status_: str = Query("", alias="status"),
                   channel: str = Query("", pattern="^(web|phone|none)?$"),
                   r: Reader = Depends(reader)):  # fmt: skip
    """Every trip the platform sold, each item labelled with its tenant and that tenant's confirmation; where it was
    booked (web page or phone) and whether its reference reached the traveller by email."""
    where = f"""{in_range("t.created_at", 1)}
                AND ($3 = '' OR t.reference ILIKE $4 OR cu.first_name || ' ' || cu.last_name ILIKE $4)
                AND ($5 = '' OR t.status = $5)
                AND ($6 = '' OR $6 = CASE WHEN bc.call_id IS NULL THEN 'none' WHEN bc.channel = 'browser' THEN 'web'
                                          ELSE 'phone' END)"""
    args = (p.start, p.end, q, f"%{q}%", status_, channel)
    base = f"FROM travel_trips t LEFT JOIN travel_customers cu ON cu.customer_id = t.customer_id {_TRIP_CALL}"
    summary = await r.one(r.platform, f"""SELECT count(*) AS n, count(*) FILTER (WHERE t.status <> 'cancelled') AS live,
                                                 count(*) FILTER (WHERE t.status = 'cancelled') AS cancelled,
                                                 coalesce(sum({_TRIP_ROW_VALUE}) FILTER (WHERE t.status <> 'cancelled'),
                                                          0) AS value
                                          {base} WHERE {where}""", *args)  # fmt: skip
    items = await r.all(
        r.platform,
        f"""
        SELECT t.reference AS id, t.reference, t.status, t.created_at, t.customer_id,
               cu.first_name || ' ' || cu.last_name AS customer_name, {_TRIP_ROW_VALUE} AS value,
               t.service_fee / 100.0 AS service_fee, bc.call_id, bc.channel, ml.email_status, ml.email_sent_at,
               ml.email_error,
               (SELECT jsonb_agg(jsonb_build_object('item', i.position + 1, 'kind', i.kind,
                                                    'supplier', i.supplier_tenant_id,
                                                    'confirmation', i.supplier_confirmation, 'summary', i.summary,
                                                    'amount', i.amount_paid / 100.0, 'status', i.status)
                                 ORDER BY i.position)
                FROM travel_trip_items i WHERE i.reference = t.reference) AS items
        {base} {_TRIP_MAIL} WHERE {where} ORDER BY t.created_at DESC LIMIT $7 OFFSET $8""",
        *args,
        pg.limit,
        pg.offset,
    )
    return {"total": summary["n"], "summary": summary, "items": items}


@router.get("/customers")
async def customers(p: Period = Depends(period), pg: Page = Depends(page), q: str = "",
                    account: str = Query("", pattern="^(yes|no)?$"), r: Reader = Depends(reader)):  # fmt: skip
    """Platform customers with a call, a trip or a web sign-in in the period (All time: everyone)."""
    where = f"""($3 = '' OR cu.first_name || ' ' || cu.last_name ILIKE $4 OR cu.email ILIKE $4 OR cu.phone ILIKE $4
             OR ac.email ILIKE $4)
        AND ($5 = '' OR ($5 = 'yes') = (ac.account_id IS NOT NULL))
        AND ($1::timestamptz IS NULL
             OR EXISTS (SELECT 1 FROM conversations c WHERE c.customer_id = cu.customer_id
                        AND {in_range("c.started_at", 1)})
             OR EXISTS (SELECT 1 FROM travel_trips t WHERE t.customer_id = cu.customer_id
                        AND {in_range("t.created_at", 1)})
             OR ({in_range("ac.last_login_at", 1)}))"""
    args = (p.start, p.end, q, f"%{q}%", account)
    accounts = "LEFT JOIN traveller_accounts ac ON ac.customer_id = cu.customer_id"
    total = await r.one(r.platform, f"SELECT count(*) AS n FROM travel_customers cu {accounts} WHERE {where}", *args)
    # Aggregate trips and calls once per customer, then join (correlated subqueries were slow at 2k calls).
    items = await r.all(r.platform, f"""
        WITH tr AS (SELECT t.customer_id, count(*) AS trips,
                           coalesce(sum({_TRIP_ROW_VALUE}) FILTER (WHERE t.status <> 'cancelled'), 0) AS lifetime_value
                    FROM travel_trips t GROUP BY 1),
             cl AS (SELECT customer_id, count(*) AS calls, max(started_at) AS last_call
                    FROM conversations WHERE customer_id IS NOT NULL GROUP BY 1)
        SELECT cu.customer_id AS id, cu.first_name, cu.last_name, coalesce(cu.email, ac.email) AS email, cu.phone,
               ac.created_at AS signed_up_at, ac.last_login_at,
               coalesce(tr.trips, 0) AS trips, coalesce(tr.lifetime_value, 0) AS lifetime_value,
               coalesce(cl.calls, 0) AS calls, cl.last_call
        FROM travel_customers cu {accounts} LEFT JOIN tr ON tr.customer_id = cu.customer_id
             LEFT JOIN cl ON cl.customer_id = cu.customer_id
        WHERE {where} ORDER BY greatest(cl.last_call, ac.last_login_at) DESC NULLS LAST, cu.created_at, cu.customer_id
        LIMIT $6 OFFSET $7""",
                        *args, pg.limit, pg.offset)  # fmt: skip
    return {"total": total["n"], "items": items}


@router.get("/customers/{customer_id}")
async def customer_detail(customer_id: str, r: Reader = Depends(reader)):
    cid = parse_uuid(customer_id, "customer")
    cu = await _customer_panel(r, cid)
    if not cu:
        raise HTTPException(404, "customer not found")
    trips = await r.all(r.platform, f"""SELECT t.reference, t.status, t.created_at, {_TRIP_ROW_VALUE} AS value,
                                               (SELECT count(*) FROM travel_trip_items i
                                                WHERE i.reference = t.reference) AS items,
                                               EXISTS (SELECT 1 FROM conversations c
                                                       WHERE c.booking_reference = t.reference
                                                         AND c.outcome = 'booked') AS via_agent
                                        FROM travel_trips t WHERE t.customer_id = $1
                                        ORDER BY t.created_at DESC""", cid)  # fmt: skip
    calls_ = await r.all(r.platform, f"SELECT {_CALL_COLS} {_CALL_FROM} WHERE c.customer_id = $1 "
                                     "ORDER BY c.started_at DESC LIMIT 50", cid)  # fmt: skip
    messages = await r.all(r.platform, f"""SELECT {_MAIL_COLS} {_MAIL_FROM} WHERE m.customer_id = $1
                                           ORDER BY m.created_at DESC LIMIT 20""", cid)  # fmt: skip
    return {"customer": cu, "trips": trips, "calls": calls_, "messages": messages}


@router.get("/dora")
async def dora(p: Period = Depends(period), r: Reader = Depends(reader)):
    """Agent performance (containment, conversion, latency, tool reliability, intent x outcome) and how Dora served
    each tenant: calls that mentioned it, calls that booked it, conversion."""
    w = in_range("c.started_at", 1)
    args = (p.start, p.end)
    kpis = await r.one(r.platform, f"""SELECT count(*) AS calls,
                                              count(*) FILTER (WHERE outcome IN {RESOLVED}) AS resolved,
                                              count(*) FILTER (WHERE outcome = 'transferred') AS transferred,
                                              count(*) FILTER (WHERE outcome = 'booked') AS booked,
                                              count(*) FILTER (WHERE intent = 'new_booking') AS booking_intent,
                                              avg(extract(epoch FROM ended_at - started_at)) AS aht_s,
                                              percentile_cont(0.5) WITHIN GROUP (ORDER BY latency_p50_ms) AS p50_ms,
                                              percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_p95_ms) AS p95_ms
                                       FROM conversations c WHERE {w}""", *args)  # fmt: skip
    n = kpis["calls"] or 0
    kpis |= {"containment": kpis["resolved"] / n if n else None,
             "transfer_rate": kpis["transferred"] / n if n else None,
             "conversion": kpis["booked"] / kpis["booking_intent"] if kpis["booking_intent"] else None}  # fmt: skip
    tools = await r.all(r.platform, f"""SELECT t.name, count(*) AS n,
                                               count(*) FILTER (WHERE t.status = ANY($3)) AS errors,
                                               round(avg(t.duration_ms)) AS avg_ms,
                                               percentile_cont(0.95) WITHIN GROUP (ORDER BY t.duration_ms) AS p95_ms
                                        FROM tool_calls t JOIN conversations c USING (tenant_id, conversation_id)
                                        WHERE {w} GROUP BY 1 ORDER BY 2 DESC""", *args, FAULTS)  # fmt: skip
    hist = await r.all(
        r.platform,
        f"""SELECT (t.latency_ms / 100) * 100 AS bucket, count(*) AS n
                                       FROM call_turns t JOIN conversations c USING (tenant_id, conversation_id)
                                       WHERE t.latency_ms IS NOT NULL AND {w} GROUP BY 1 ORDER BY 1""",
        *args,
    )
    matrix = await r.all(r.platform,
                         f"SELECT intent, outcome, count(*) AS n FROM conversations c WHERE {w} GROUP BY 1, 2",
                         *args)  # fmt: skip
    misc = await r.one(r.platform, f"""SELECT avg(barge_ins) AS barge_ins,
                                              count(*) FILTER (WHERE barge_ins > 0)::float / nullif(count(*), 0)
                                                  AS barge_share,
                                              count(*) FILTER (WHERE sentiment = 1)::float / nullif(count(*), 0)
                                                  AS positive,
                                              count(*) FILTER (WHERE sentiment = -1)::float / nullif(count(*), 0)
                                                  AS negative,
                                              avg((SELECT count(*) FROM call_turns t
                                                   WHERE t.conversation_id = c.conversation_id)) AS turns_per_call
                                       FROM conversations c WHERE {w}""", *args)  # fmt: skip
    served = await r.all(r.platform, f"""SELECT sc.supplier_tenant_id AS tenant,
                                                count(DISTINCT sc.conversation_id) AS calls,
                                                count(DISTINCT sc.conversation_id)
                                                    FILTER (WHERE sc.action = ANY($3)) AS bookings
                                         FROM supplier_calls sc JOIN conversations c USING (tenant_id, conversation_id)
                                         WHERE sc.status = 'ok' AND sc.action <> 'policy' AND {w}
                                         GROUP BY 1""", *args, WRITES)  # fmt: skip
    by = {s["tenant"]: s for s in served}
    by_tenant = []
    for tid, kinds in (await r.suppliers()).items():
        s = by.get(tid, {"calls": 0, "bookings": 0})
        by_tenant.append(
            {
                "tenant": tid,
                "name": await tenant_name(r, tid),
                "kinds": kinds,
                "calls": s["calls"],
                "bookings": s["bookings"],
                "conversion": s["bookings"] / s["calls"] if s["calls"] else 0,
            }
        )
    return {"workspace": await platform_workspace(r), "kpis": kpis, "tools": tools, "latency_hist": hist,
            "matrix": matrix, "misc": misc, "by_tenant": by_tenant}  # fmt: skip


@router.get("/actions")
async def actions(p: Period = Depends(period), pg: Page = Depends(page), r: Reader = Depends(reader)):
    """The two-step write trail (CONSTRAINTS #7): every quote Dora read back, and what became of it."""
    w = in_range("p.created_at", 1)
    args = (p.start, p.end)
    total = await r.one(r.platform, f"SELECT count(*) AS n FROM pending_confirmations p WHERE {w}", *args)
    items = await r.all(r.platform, f"""
        SELECT p.confirmation_id AS id, p.conversation_id AS call_id, p.action,
               CASE WHEN p.status = 'pending' AND p.expires_at < now() THEN 'expired' ELSE p.status END AS status,
               p.created_at, p.expires_at,
               coalesce(p.result -> 'trip' ->> 'reference', p.result -> 'booking' ->> 'reference',
                        p.payload -> 'trip' ->> 'reference', p.payload -> 'trip_item' ->> 'reference',
                        p.payload -> 'trip_cancel' ->> 'reference', p.payload ->> 'reference') AS reference,
               jsonb_array_length(coalesce(p.payload -> 'trip' -> 'items', '[]')) AS items,
               cu.first_name || ' ' || cu.last_name AS customer_name, c.customer_id
        FROM pending_confirmations p JOIN conversations c USING (tenant_id, conversation_id)
        LEFT JOIN travel_customers cu ON cu.customer_id = c.customer_id
        WHERE {w} ORDER BY p.created_at DESC LIMIT $3 OFFSET $4""", *args, pg.limit, pg.offset)  # fmt: skip
    counts = await r.all(r.platform, f"""SELECT CASE WHEN status = 'pending' AND expires_at < now() THEN 'expired'
                                                     ELSE status END AS status, count(*) AS n
                                         FROM pending_confirmations p WHERE {w} GROUP BY 1""", *args)  # fmt: skip
    return {"total": total["n"], "items": items, "counts": {c["status"]: c["n"] for c in counts}}


_COUNTS = """SELECT (SELECT count(*) FROM conversations) AS calls,
                    (SELECT count(*) FROM conversations WHERE source = 'demo') AS demo_calls,
                    (SELECT count(*) FROM travel_customers) AS customers, (SELECT count(*) FROM travel_trips) AS trips,
                    (SELECT count(*) FROM travel_bookings) + (SELECT count(*) FROM travel_hotel_stays)
                        + (SELECT count(*) FROM travel_car_rentals) AS reservations,
                    (SELECT count(*) FROM travel_flights) AS flights,
                    (SELECT count(*) FROM partner_calls) AS partner_calls,
                    (SELECT count(*) FROM platform_reads) AS platform_reads"""


@router.get("/system")
async def system(r: Reader = Depends(reader)):
    from datetime import datetime

    t0 = datetime.now()
    db = await r.one(
        r.platform,
        f"""SELECT (SELECT count(*) FROM conversations c WHERE {LIVE}) AS calls_live,
                                            (SELECT count(*) FROM call_turns) AS turns,
                                            (SELECT count(*) FROM tool_calls) AS tool_calls,
                                            (SELECT count(*) FROM pending_confirmations
                                             WHERE status = 'pending' AND expires_at > now()) AS open_actions,
                                            (SELECT array_agg(name ORDER BY name) FROM schema_migrations) AS migrations,
                                            pg_size_pretty(pg_database_size(current_database())) AS db_size""",
    )
    db_ms = (datetime.now() - t0).total_seconds() * 1000
    tenants_ = [{"tenant_id": r.platform, "name": "platform", "kind": "platform",
                 **await r.one(r.platform, _COUNTS)}]  # fmt: skip
    tenants_[0]["name"] = await tenant_name(r, r.platform)
    for tid in await r.suppliers():
        tenants_.append({"tenant_id": tid, "name": await tenant_name(r, tid), "kind": "supplier",
                         **await r.one(tid, _COUNTS)})  # fmt: skip
    gateway = await gateway_health()
    return {"database": {"ok": True, "ms": round(db_ms, 1), **db}, "gateway": {"url": _gateway_url(), **gateway},
            "tools": list(TOOLS), "tenants": tenants_, "workspace": await platform_workspace(r, gateway),
            "server_time": datetime.now().astimezone().isoformat(), "today": date.today().isoformat()}  # fmt: skip


def _gateway_url() -> str:
    from . import admin_api

    return admin_api.GATEWAY_URL
