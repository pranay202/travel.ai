"""What happened on one call, collected in memory while it runs and turned into the console's call record at the end.

Who calls what:
  voice.session  -> Conversation.heard_caller / heard_agent / caller_interrupted / agent_started_speaking
  Conversation   -> CallRecord.turn / barge_in / agent_started / tool_used (sync, O(1), no I/O: safe on the
                    audio path, CONSTRAINTS #5)
  Conversation.close() -> CallRecord.finish() -> one UPDATE of `conversations` plus the `call_turns` rows

Text is redacted before it is kept (CONSTRAINTS #4). Outcome comes from the gateway, which knows when a write or a
handoff happened; this module only fills in "answered", "abandoned" or "failed" when nothing like that did.
"""

import statistics
import time
from dataclasses import dataclass
from typing import Any

from .tools.text import redact

# Twilio inbound leg + Media Streams + Deepgram Voice Agent, USD per minute. Estimates from DUAL-SUBMISSION-PLAN §4
# (unconfirmed list prices); the console labels cost "est.".
COST_PER_MINUTE_USD = 0.0085 + 0.004 + 0.075

_INTENT_BY_TOOL = {
    "search_flights": "new_booking", "prepare_booking": "new_booking", "commit_booking": "new_booking",
    "search_rebooking_options": "change", "prepare_change": "change", "commit_change": "change",
    "prepare_cancellation": "cancel", "cancel_booking": "cancel",
    "find_booking": "status", "get_flight_status": "status",
    "get_fare_rules": "policy", "lookup_policy": "policy",
}  # fmt: skip
# A later, stronger signal replaces a weaker one: asking to rebook after a status check is a change call.
_RANK = {"status": 1, "policy": 2, "new_booking": 3, "change": 3, "cancel": 3}

_ANSWERED = {
    "status": "Booking or flight status given",
    "policy": "Policy question answered",
    "new_booking": "Quoted flights, no booking made",
    "change": "Change not confirmed by the caller",
    "cancel": "Cancellation not confirmed by the caller",
}


EXCERPT_MAX_TURNS = 12
EXCERPT_MAX_CHARS = 300
CONTACT_GUARD_MS = 20_000  # turns this close to a contact tool call may spell an email or phone number


def excerpt_for(turns: list[dict[str, Any]], hops_at: list[int], contact_at: list[int]) -> list[dict] | None:
    """The redacted turns a supplier may see when the platform admin shares excerpts with it (spec RBAC §2):
    for each hop to that supplier, the caller turn just before it and the agent turn just after it. Turns near a
    traveller-contact tool call are left out, and so is anything the redactor masked. Called by
    Conversation._write_partner_calls; the result goes into the supplier's own partner_calls row."""
    if not hops_at:
        return None
    picked: set[int] = set()
    for at in hops_at:
        before = [i for i, t in enumerate(turns) if t["role"] == "caller" and t["offset_ms"] <= at]
        after = [i for i, t in enumerate(turns) if t["role"] == "agent" and t["offset_ms"] >= at]
        picked.update(before[-1:] + after[:1])
    out = []
    for i in sorted(picked):
        t = turns[i]
        if any(abs(t["offset_ms"] - c) <= CONTACT_GUARD_MS for c in contact_at) or "[redacted]" in t["text"]:
            continue
        out.append({"role": t["role"], "text": redact(t["text"])[:EXCERPT_MAX_CHARS]})
    return out[:EXCERPT_MAX_TURNS] or None


@dataclass(frozen=True)
class CallEnd:
    intent: str | None
    outcome: str
    summary: str
    latency_p50_ms: int | None
    latency_p95_ms: int | None
    barge_ins: int
    cost_usd: float
    turns: list[dict[str, Any]]


class CallRecord:
    def __init__(self) -> None:
        self._t0 = time.monotonic()
        self.turns: list[dict[str, Any]] = []
        self.barge_ins = 0
        self.intent: str | None = None
        self._user_said_at: float | None = None  # when the last caller turn arrived (latency fallback)
        self._pending_latency: int | None = None  # measured before the agent's text for that turn arrived

    def offset_ms(self) -> int:
        return int((time.monotonic() - self._t0) * 1000)

    def turn(self, role: str, text: str) -> None:
        """A finished utterance. role is Deepgram's: 'user' or 'assistant'."""
        if not text.strip():
            return
        who = "caller" if role == "user" else "agent"
        entry = {"role": who, "text": redact(text)[:4000], "offset_ms": self.offset_ms(), "latency_ms": None}
        if who == "caller":
            self._user_said_at = time.monotonic()
            self._pending_latency = None
        elif self._pending_latency is not None:
            entry["latency_ms"], self._pending_latency = self._pending_latency, None
        self.turns.append(entry)

    def agent_started(self, total_latency_s: float | None) -> None:
        """Deepgram AgentStartedSpeaking. Uses its `total_latency` when sent, else the time since the caller's last
        turn. Attached to the agent turn for this reply, whichever of the two events arrives first."""
        if isinstance(total_latency_s, int | float):
            ms = int(total_latency_s * 1000)
        elif self._user_said_at is not None:
            ms = int((time.monotonic() - self._user_said_at) * 1000)
        else:
            return  # the greeting: no caller turn to measure from
        self._user_said_at = None
        last = self.turns[-1] if self.turns else None
        follows_caller = len(self.turns) > 1 and self.turns[-2]["role"] == "caller"
        if last and last["role"] == "agent" and last["latency_ms"] is None and follows_caller:
            last["latency_ms"] = ms
        else:
            self._pending_latency = ms

    def barge_in(self) -> None:
        self.barge_ins += 1

    def tool_used(self, name: str) -> None:
        intent = _INTENT_BY_TOOL.get(name)
        if intent and _RANK[intent] >= _RANK.get(self.intent or "", 0):
            self.intent = intent

    def finish(self, outcome: str | None, failed: bool, written_summary: str | None) -> CallEnd:
        """outcome/written_summary are set by the gateway when a booking was made, changed or cancelled, or the
        caller was transferred. Otherwise the turns decide."""
        callers = sum(1 for t in self.turns if t["role"] == "caller")
        agents = sum(1 for t in self.turns if t["role"] == "agent")
        intent = self.intent or ("other" if callers else None)
        if outcome:
            summary = written_summary or outcome
        elif failed:
            outcome, summary = "failed", "Call dropped by a system error"
        elif callers and agents >= 2:
            outcome, summary = "answered", _ANSWERED.get(intent or "", "Question answered")
        else:
            outcome, summary = "abandoned", "Caller hung up before resolution"
        latencies = sorted(t["latency_ms"] for t in self.turns if t["latency_ms"] is not None)
        p50 = int(statistics.median(latencies)) if latencies else None
        p95 = latencies[min(len(latencies) - 1, round(0.95 * (len(latencies) - 1)))] if latencies else None
        minutes = (time.monotonic() - self._t0) / 60
        return CallEnd(intent, outcome, summary, p50, p95, self.barge_ins, round(minutes * COST_PER_MINUTE_USD, 4),
                       self.turns)  # fmt: skip
