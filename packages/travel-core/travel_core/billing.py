"""The platform's money rules in one place (BUSINESS.md "Platform money rules", owner decision 2026-12-26).

Amounts are INR paise. Who uses this:
  tools/gateway.py  Conversation.close()  -> minute_shares() per supplier written to, stored on partner_calls rows
  demo_history.py                          -> the same, for demo calls
  apps/console admin_api                   -> the constants, in SQL, for platform and tenant P&L

Rules:
  voice cost      = cost_usd x USD_INR, carried by the platform on every call
  minute charge   = duration / 60 x MINUTE_FEE (prorated by the second), only when the call made at least one
                    successful book / change / cancel at a supplier, split evenly across those suppliers
  plan fee        = PLAN_FEE_MONTHLY per supplier per calendar month, accrued daily (/ days in that month)
"""

import calendar
from collections.abc import Iterable
from datetime import date

PLAN_FEE_MONTHLY = 99900  # Rs 999 a month per supplier tenant
MINUTE_FEE = 1200  # Rs 12 a call minute
USD_INR = 85  # fixed conversion for call costs recorded in USD

# Hop actions that make a call billable for that supplier: a write that went through (spec: "booked their services").
BILLABLE_ACTIONS = frozenset({"book", "change", "cancel"})


def voice_cost(cost_usd: float) -> int:
    return round(float(cost_usd) * USD_INR * 100)


def minute_charge(duration_s: float) -> int:
    return round(duration_s / 60 * MINUTE_FEE)


def minute_shares(duration_s: float, written_to: Iterable[str]) -> dict[str, int]:
    """Each written-to supplier's share of the call's minute charge; {} when nothing was written (not billed)."""
    suppliers = sorted(set(written_to))
    if not suppliers:
        return {}
    share = round(duration_s / 60 * MINUTE_FEE / len(suppliers))
    return {s: share for s in suppliers}


def plan_fee_for_day(day: date) -> float:
    return PLAN_FEE_MONTHLY / calendar.monthrange(day.year, day.month)[1]


def is_billable(actions: Iterable[str]) -> bool:
    return not BILLABLE_ACTIONS.isdisjoint(actions)
