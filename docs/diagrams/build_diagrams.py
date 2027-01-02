#!/usr/bin/env python3
"""Build the architecture diagrams in docs/diagrams/ as plain SVG + HTML.

Run:  python3 docs/diagrams/build_diagrams.py

Every diagram is drawn here with explicit coordinates (no layout engine, no
third-party dependency, no external fonts or scripts), so the output is
deterministic and reviewable in a diff. Each diagram function places boxes and
arrows on a fixed canvas; `Diagram` turns them into SVG and checks, at build
time, that every label fits its box (estimated text width). A warning is
printed for any label that may overflow; the script exits non-zero if any.

Source of truth for what is drawn: the code (apps/voice-gateway, apps/traveller,
apps/console, packages/travel-core), the migrations in
packages/travel-core/travel_core/migrations/ (001-006), FLOW.md, and the
2026-12-26 specs (Dora platform console, RBAC + traveller delivery).

Type scale (px at 1:1): title 28, subtitle 16, group label 15, node title 17,
body / edge labels 14 (minimum). The HTML wrapper never scales a diagram below
86% of its native width, so the smallest text stays at or above 12 px.
"""
from __future__ import annotations

import html
import pathlib
import sys

OUT = pathlib.Path(__file__).resolve().parent
PLAN = "the code (apps/, migrations 001–006) and docs/specs/2026-12-26-*"
UPDATED = "2026-12-27"
# Orange "NEW" marks what was added on top of the first hackathon cut (2026-12-26/27: Dora, console logins,
# traveller delivery, the web page). The ERD uses it for migrations 005–006 only.
NEW_LABEL = "New since 2026-12-26"

SANS = "Inter, 'Helvetica Neue', Arial, 'Liberation Sans', sans-serif"
MONO = "'JetBrains Mono', 'SFMono-Regular', Consolas, 'Liberation Mono', monospace"

T_TITLE, T_SUB, T_GROUP, T_NODE, T_BODY = 28, 16, 15, 17, 14

INK = "#0F172A"      # primary text (contrast > 15:1 on every fill below)
MUTED = "#334155"    # secondary text (contrast > 9:1)
EDGE = "#1E293B"     # arrows
LIFELINE = "#64748B"
NEW = "#C2410C"      # "new in the Dora build" accent

# kind -> (fill, stroke). Fills are light tints so dark text stays high-contrast.
PALETTE = {
    "ext": ("#F1F5F9", "#475569"),
    "app": ("#E0F2FE", "#0369A1"),
    "core": ("#EDE9FE", "#6D28D9"),
    "data": ("#DCFCE7", "#15803D"),
    "tenant": ("#FEF3C7", "#B45309"),
    "note": ("#FFFFFF", "#64748B"),
    "white": ("#FFFFFF", "#475569"),
}
LEGEND_NAMES = {
    "ext": "External service / person",
    "app": "Our app or API",
    "core": "travel-core library",
    "data": "Database / platform rows",
    "tenant": "Supplier tenant",
}

WARNINGS: list[str] = []


def esc(s: str) -> str:
    return html.escape(s, quote=True)


def text_width(s: str, size: float, bold: bool = False, mono: bool = False) -> float:
    """Conservative width estimate (Arial / Liberation Sans metrics)."""
    if mono:
        return len(s) * size * 0.61
    factor = 0.60 if bold else 0.55
    wide = sum(1 for c in s if c in "mwMW@%")
    return (len(s) + wide * 0.4) * size * factor


class Diagram:
    def __init__(self, slug: str, short: str, w: int, h: int, title: str, subtitle: str):
        self.slug, self.short, self.w, self.h = slug, short, w, h
        self.title, self.subtitle = title, subtitle
        self.defs: dict[str, str] = {}
        self.back: list[str] = []   # groups, lanes (drawn first)
        self.mid: list[str] = []    # edges
        self.front: list[str] = []  # boxes and labels (drawn last)

    # ---------- checks ----------
    def check(self, s: str, size: float, room: float, bold=False, mono=False):
        need = text_width(s, size, bold, mono)
        if need > room:
            WARNINGS.append(f"{self.slug}: '{s}' needs ~{need:.0f}px, has {room:.0f}px")

    # ---------- primitives ----------
    def text(self, x, y, s, size=T_BODY, bold=False, mono=False, color=INK, anchor="start",
             layer=None, italic=False):
        fam = MONO if mono else SANS
        wt = ' font-weight="700"' if bold else ""
        it = ' font-style="italic"' if italic else ""
        (layer if layer is not None else self.front).append(
            f'<text x="{x:.1f}" y="{y:.1f}" font-family="{fam}" font-size="{size}"{wt}{it} '
            f'fill="{color}" text-anchor="{anchor}">{esc(s)}</text>')

    def badge_new(self, x_right, y_top):
        w = 46
        self.front.append(
            f'<rect x="{x_right - w - 8}" y="{y_top - 11}" width="{w}" height="22" rx="11" fill="{NEW}"/>')
        self.text(x_right - 8 - w / 2, y_top + 5, "NEW", size=13, bold=True, color="#FFFFFF",
                  anchor="middle")

    def box(self, x, y, w, h, title, lines=(), kind="app", new=False, tmono=False, lmono=False,
            align="middle", tsize=T_NODE, lsize=T_BODY, lh=None, rx=8, pill=False):
        """A labelled node. `lines` items are str or (str, {"color", "mono", "bold"})."""
        fill, stroke = PALETTE[kind]
        sw = 2
        if new:
            stroke, sw = NEW, 2.5
        r = h / 2 if pill else rx
        self.front.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" '
            f'stroke="{stroke}" stroke-width="{sw}"/>')
        lh = lh or round(lsize * 1.45)
        n = len(lines)
        block = tsize + (6 + n * lh if n else 0)
        top = y + (h - block) / 2
        pad = 16
        tx = x + w / 2 if align == "middle" else x + pad
        room = w - 2 * pad - (50 if new and align == "start" else 0)
        self.text(tx, top + tsize * 0.82, title, size=tsize, bold=True, mono=tmono, anchor=align)
        self.check(title, tsize, room, bold=True, mono=tmono)
        for i, ln in enumerate(lines):
            opts = {}
            if isinstance(ln, tuple):
                ln, opts = ln
            mono = opts.get("mono", lmono)
            base = top + tsize + 6 + i * lh + lsize * 0.82 + (lh - lsize) / 2
            self.text(tx, base, ln, size=lsize, mono=mono, bold=opts.get("bold", False),
                      color=opts.get("color", MUTED if not opts.get("bold") else INK), anchor=align)
            self.check(ln, lsize, room, bold=opts.get("bold", False), mono=mono)
        if new:
            self.badge_new(x + w, y)

    def group(self, x, y, w, h, label, kind="app", label_at="top", label_dx=0):
        """Dashed container. label_at: "top", "top-right" or "bottom" (keeps titles clear of arrows)."""
        fill, stroke = PALETTE[kind]
        self.back.append(
            f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" fill-opacity="0.35" '
            f'stroke="{stroke}" stroke-width="1.5" stroke-dasharray="7 5"/>')
        ly = y + h - 14 if label_at == "bottom" else y + 26
        if label_at == "top-right":
            self.text(x + w - 16, ly, label, size=T_GROUP, bold=True, color=INK, layer=self.back,
                      anchor="end")
        else:
            self.text(x + 16 + label_dx, ly, label, size=T_GROUP, bold=True, color=INK, layer=self.back)
        self.check(label, T_GROUP, w - 32, bold=True)

    def marker(self, color):
        mid = "ah" + color.lstrip("#")
        if mid not in self.defs:
            self.defs[mid] = (
                f'<marker id="{mid}" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="11" '
                f'markerHeight="11" orient="auto-start-reverse" markerUnits="userSpaceOnUse">'
                f'<path d="M0,0 L12,6 L0,12 z" fill="{color}"/></marker>')
        return mid

    def edge(self, pts, label=None, lab=None, anchor="middle", dashed=False, color=EDGE,
             both=False, head=True, width=2):
        d = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
        m = self.marker(color)
        attrs = f' marker-end="url(#{m})"' if head else ""
        if both:
            attrs += f' marker-start="url(#{m})"'
        dash = ' stroke-dasharray="8 6"' if dashed else ""
        self.mid.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"'
                        f'{dash}{attrs} stroke-linejoin="round"/>')
        if label:
            if lab is None:
                (x1, y1), (x2, y2) = pts[0], pts[1]
                lab = ((x1 + x2) / 2, (y1 + y2) / 2 - 10)
            self.label(lab[0], lab[1], label, anchor=anchor,
                       color=NEW if color == NEW else INK)

    def label(self, x, y, s, anchor="middle", color=INK, size=T_BODY, bold=False, mono=False):
        """Edge label with a white plate behind it so lines never cut through text."""
        w = text_width(s, size, bold, mono) + 10
        x0 = x - w / 2 if anchor == "middle" else (x - 5 if anchor == "start" else x - w + 5)
        self.front.append(f'<rect x="{x0:.1f}" y="{y - size - 1:.1f}" width="{w:.1f}" '
                          f'height="{size + 8}" rx="3" fill="#FFFFFF" fill-opacity="0.96"/>')
        self.text(x, y + 1, s, size=size, color=color, anchor=anchor, bold=bold, mono=mono)

    def note(self, x, y, w, lines, h=None, color=MUTED):
        lh = 22
        h = h or 20 + lh * len(lines)
        self.front.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#FFFFFF" '
                          f'stroke="#94A3B8" stroke-width="1.5"/>'
                          f'<rect x="{x}" y="{y}" width="5" height="{h}" rx="2" fill="#64748B"/>')
        for i, ln in enumerate(lines):
            self.text(x + 18, y + 26 + i * lh, ln, color=color)
            self.check(ln, T_BODY, w - 30)

    def diamond(self, cx, cy, w, h, lines, kind="white"):
        fill, stroke = PALETTE[kind]
        pts = f"{cx},{cy - h / 2} {cx + w / 2},{cy} {cx},{cy + h / 2} {cx - w / 2},{cy}"
        self.front.append(f'<polygon points="{pts}" fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
        lh = 20
        top = cy - (len(lines) * lh) / 2
        for i, ln in enumerate(lines):
            self.text(cx, top + 15 + i * lh, ln, bold=True, anchor="middle")
            self.check(ln, T_BODY, w * 0.62, bold=True)

    def legend(self, items, x=40, y=124):
        """items: ("box", kind, label) | ("new", label) | ("line", dashed, color, label)."""
        cx = x
        for it in items:
            if it[0] == "box":
                _, kind, lab = it
                fill, stroke = PALETTE[kind]
                self.front.append(f'<rect x="{cx}" y="{y - 14}" width="30" height="20" rx="4" '
                                  f'fill="{fill}" stroke="{stroke}" stroke-width="2"/>')
                cx += 40
            elif it[0] == "new":
                lab = it[1]
                self.front.append(f'<rect x="{cx}" y="{y - 14}" width="30" height="20" rx="4" '
                                  f'fill="#FFFFFF" stroke="{NEW}" stroke-width="2.5"/>')
                cx += 40
            elif it[0] == "erd":
                _, dashed, color, lab = it
                dash = ' stroke-dasharray="8 6"' if dashed else ""
                self.front.append(f'<path d="M{cx},{y - 4} L{cx + 44},{y - 4}" stroke="{color}" '
                                  f'stroke-width="2"{dash}/>')
                if dashed:
                    self.front.append(f'<circle cx="{cx + 44}" cy="{y - 4}" r="4" fill="{color}"/>')
                else:
                    for s_ in (-7, 0, 7):
                        self.front.append(f'<path d="M{cx + 30},{y - 4} L{cx + 44},{y - 4 + s_}" '
                                          f'stroke="{color}" stroke-width="2"/>')
                cx += 54
            else:
                _, dashed, color, lab = it
                m = self.marker(color)
                dash = ' stroke-dasharray="8 6"' if dashed else ""
                self.front.append(f'<path d="M{cx},{y - 4} L{cx + 44},{y - 4}" stroke="{color}" '
                                  f'stroke-width="2"{dash} marker-end="url(#{m})"/>')
                cx += 54
            self.text(cx, y + 1, lab, color=INK)
            cx += text_width(lab, T_BODY) + 30
        if cx > self.w - 20:
            WARNINGS.append(f"{self.slug}: legend runs to x={cx:.0f} (canvas {self.w})")

    # ---------- output ----------
    def svg(self) -> str:
        head = [
            f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" '
            f'width="{self.w}" height="{self.h}" role="img" aria-labelledby="t-{self.slug} d-{self.slug}">',
            f'<title id="t-{self.slug}">{esc(self.title)}</title>',
            f'<desc id="d-{self.slug}">{esc(self.subtitle)}</desc>',
            "<defs>" + "".join(self.defs.values()) + "</defs>",
            f'<rect width="{self.w}" height="{self.h}" fill="#FFFFFF"/>',
        ]
        hdr: list[str] = []
        self.text(40, 56, self.title, size=T_TITLE, bold=True, layer=hdr)
        self.text(40, 86, self.subtitle, size=T_SUB, color=MUTED, layer=hdr)
        self.check(self.subtitle, T_SUB, self.w - 80)
        foot: list[str] = []
        self.text(40, self.h - 18, f"Drawn from: {PLAN} · updated {UPDATED}", size=13,
                  color=MUTED, layer=foot)
        return "\n".join(head + hdr + self.back + self.mid + self.front + foot + ["</svg>"])

    def write(self):
        svg = self.svg()
        (OUT / f"{self.slug}.svg").write_text(svg + "\n", encoding="utf-8")
        min_w = round(self.w * 0.86)
        page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(self.short)}</title>
<style>
  :root {{ color-scheme: light; }}
  body {{ margin: 0; background: #FFFFFF; color: {INK}; font-family: {SANS}; }}
  main {{ padding: 16px; }}
  .frame {{ overflow-x: auto; }}
  .frame svg {{ display: block; width: 100%; min-width: {min_w}px; max-width: {self.w}px; height: auto; }}
  p {{ font-size: 14px; color: {MUTED}; margin: 12px 0 0; }}
  a {{ color: #0369A1; }}
</style>
</head>
<body>
<main>
<div class="frame">
{svg}
</div>
<p>Open <a href="{self.slug}.svg">{self.slug}.svg</a> on its own for full-size viewing or printing.
Regenerate with <code>python3 docs/diagrams/build_diagrams.py</code>.</p>
</main>
</body>
</html>
"""
        (OUT / f"{self.slug}.html").write_text(page, encoding="utf-8")


# =====================================================================================
# 01 System overview
# =====================================================================================
def d01():
    d = Diagram("01-system-overview", "System Overview", 1900, 1500,
                "travel.voice.ai — system overview",
                "One platform agent, Dora, answers the phone and the web page, and books trips from supplier "
                "tenants' flights, hotels and cars.")
    d.legend([("box", "ext", LEGEND_NAMES["ext"]), ("box", "app", LEGEND_NAMES["app"]),
              ("box", "core", LEGEND_NAMES["core"]), ("box", "data", "Database"),
              ("new", NEW_LABEL)])

    # Row A: phone caller -> Twilio -> voice-gateway
    d.group(40, 160, 240, 480, "Travellers", "ext")
    d.box(60, 240, 200, 84, "Phone caller", ["dials the platform", "number"], "ext")
    d.box(60, 500, 200, 100, "Web traveller", ["browser · speech", "or text · signed in"], "ext")
    d.box(340, 220, 220, 124, "Twilio Voice", ["Programmable Voice", "Media Streams", "signed webhooks"],
          "ext")
    d.edge([(260, 282), (340, 282)], "PSTN", lab=(300, 272))

    d.group(670, 160, 400, 250, "apps/voice-gateway — FastAPI", "app")
    d.box(690, 200, 360, 94, "POST /twiml/inbound",
          ["signature · kill switch · call cap", "resolve_tenant(To) → platform"], "app", tmono=True)
    d.box(690, 305, 360, 94, "WS /media — Bridge",
          ["one per call · audio both ways", "barge-in → Twilio clear"], "app")
    d.edge([(560, 250), (690, 250)], "webhook", lab=(625, 240))
    d.edge([(560, 330), (690, 330)], "media (WSS)", lab=(625, 320), both=True)

    # Row B: web traveller -> apps/traveller (no Twilio)
    d.group(340, 440, 730, 210, "apps/traveller — FastAPI · “Talk to Dora” page", "app")
    d.box(360, 480, 330, 150, "/api/auth · /api/trips",
          ["sign-in by emailed code", "own trips · “Email me”", "open sign-in · hourly caps"], "app",
          tmono=True, new=True)
    d.box(710, 480, 340, 150, "WS /talk — Talk",
          ["origin · sign-in · session caps", "speech or text · kill switch",
           "start_conversation(“browser”)"], "app", new=True)
    d.edge([(260, 550), (340, 550)], "HTTPS", lab=(300, 540))

    # Deepgram: the same agent for both entry points
    d.box(1180, 225, 420, 360, "Deepgram Voice Agent API",
          ["speech-to-text · managed LLM · Aura TTS", ("agent Dora · voice aura-2-thalia-en",
                                                       {"color": NEW}),
           "same agent settings for phone and web", "tool calls come back as", "FunctionCallRequest"], "ext")
    d.edge([(1050, 340), (1180, 340)], "audio + events", lab=(1115, 330), both=True)

    # Function calls from Bridge and Talk go to Conversation (in-process). Drawn first so the
    # Talk <-> Deepgram edge can jump over it.
    d.edge([(1050, 380), (1120, 380), (1120, 665), (1460, 665), (1460, 740)])
    d.edge([(1050, 610), (1120, 610)], head=False)
    d.label(1290, 655, "FunctionCallRequest → Conversation.call()")
    d.mid.append('<path d="M1056,530 L1174,530" stroke="#FFFFFF" stroke-width="10"/>')
    d.edge([(1050, 530), (1180, 530)], "audio", lab=(1152, 520), both=True)

    # travel-core
    d.group(540, 700, 1060, 260, "packages/travel-core — shared library (+ CLI: migrate · seed · courier)",
            "core")
    xs = [560, 820, 1080, 1340]
    d.box(xs[3], 740, 240, 84, "Conversation", ["ToolGateway · consent", "redaction · call record"],
          "core")
    d.box(xs[2], 740, 240, 84, "TripTools", ["search · prepare", "commit · change · cancel"], "core")
    d.box(xs[1], 740, 240, 84, "SupplierHop", ["checks supplier list", "and partner grant"], "core")
    d.box(xs[0], 740, 240, 84, "MockTravelBackend", ["flights · stays · cars"], "core")
    d.box(xs[0], 856, 240, 84, "billing.py", ["₹999/month · ₹12/minute", "₹85 per USD"], "core", new=True)
    d.box(xs[1], 856, 240, 84, "partner_calls", ["written at call close", "+ excerpt if switched on"],
          "core", new=True)
    d.box(xs[2], 856, 240, 84, "TripStore", ["trips · fees · references"], "core")
    d.box(xs[3], 856, 240, 84, "delivery", ["contacts · outbox · courier", "in voice-gateway + web app"], "core",
          new=True)
    for a, b in zip(xs[1:], xs):
        d.edge([(a, 782), (b + 240, 782)])
    for i in (1, 2, 3):
        d.edge([(xs[i] + 120, 824), (xs[i] + 120, 856)])

    d.box(1680, 856, 180, 84, "Gmail SMTP", ["Telegram Bot API"], "ext")
    d.edge([(1580, 898), (1680, 898)], "async", lab=(1630, 888))

    # Postgres
    d.group(540, 1010, 1060, 330, "Postgres 18 — one database, row-level security on tenant_id", "data",
            label_at="bottom")
    d.box(xs[0], 1055, 240, 136, "travel.voice.ai",
          ["agent Dora · phone number", "calls · customers · trips",
           ("+ contacts · outbox", {"color": NEW}), ("+ web accounts", {"color": NEW})], "data")
    for x, name, what in [(xs[1], "Skyline Airways", "flights"), (xs[2], "Lumen Hotels", "hotel stays"),
                          (xs[3], "Roadway Rentals", "car rentals")]:
        d.box(x, 1055, 240, 136, name, [f"supplier · {what}", "own reservations",
                                        ("+ partner_calls", {"color": NEW}),
                                        ("+ platform_reads", {"color": NEW})], "tenant")
    d.note(560, 1205, 1020, ["Every tenant query runs in one tenant's transaction: tenant_tx(tenant_id), role travel_app.",
                             "Cross-tenant only through SupplierHop (audit: supplier_calls) and the console's platform read loop",
                             "(audit: platform_reads). Logins live under roles console_auth and traveller_auth (no travel_app grant)."],
           h=88)
    d.edge([(680, 960), (680, 1055)], "tenant_tx(platform)", lab=(692, 1000), anchor="start")
    d.edge([(940, 960), (940, 1055)], "tenant_tx(supplier)", lab=(952, 1000), anchor="start")

    # Console
    d.box(40, 700, 460, 84, "Console user",
          ["platform admin, or tenant user of one supplier", "email + password · session cookie"], "ext")
    d.group(40, 820, 460, 520, "apps/console — FastAPI + static SPA", "app")
    d.box(80, 860, 400, 112, "Console SPA",
          ["sign-in screen · CSRF on writes", "switcher: Platform | each supplier",
           "tenant user pinned to its own tenant"], "app", new=True)
    d.box(80, 995, 400, 120, "/admin/api/platform/*",
          ["platform admin only · one tenant_tx", "per tenant, merged in Python",
           "writes platform_reads per supplier"], "app", tmono=True, new=True)
    d.box(80, 1138, 400, 120, "/admin/api/tenant/{id}/*",
          ["a platform supplier the login may", "see, else 404 · one tenant_tx(id)",
           "no caller phone or email"], "app", tmono=True, new=True)
    d.edge([(440, 784), (440, 860)], "HTTPS · session", lab=(428, 826), anchor="end")
    d.edge([(270, 972), (270, 995)])
    d.edge([(80, 930), (58, 930), (58, 1198), (80, 1198)])
    d.edge([(480, 1080), (560, 1080)], "each tenant", lab=(520, 1070))
    d.edge([(480, 1220), (540, 1220)], "one", lab=(510, 1210))

    d.note(40, 1370, 1820, ["Hosting: one Google Cloud e2-micro VM. Caddy (TLS) routes three sslip.io host names: dora → apps/traveller, "
                            "console → apps/console, voice → apps/voice-gateway (Twilio webhooks + wss /media);",
                            "the three apps run under systemd, Postgres 18 on the same VM. Detail: docs/features/FEATURE-gcp-deployment.md."],
           h=66)
    return d


# =====================================================================================
# 02 Inbound call sequence
# =====================================================================================
def d02():
    lanes = [("Caller", "phone (or web page)", "ext"), ("Twilio", "Voice · Media Streams", "ext"),
             ("voice-gateway", "twiml.py · Bridge", "app"), ("Deepgram", "Voice Agent · Dora", "ext"),
             ("Conversation", "travel-core tools", "core"), ("SupplierHop", "travel-core", "core"),
             ("Supplier rows", "3 supplier tenants", "tenant"),
             ("Platform rows", "tenant platform", "data")]
    X = [130 + i * 214 for i in range(len(lanes))]
    phases = [
        ("Call setup", [
            (0, 1, "1  dials the number", ""),
            (1, 2, "2  POST /twiml/inbound", ""),
            (2, 7, "3  resolve_tenant(To) via tenant_numbers → platform", ""),
            (2, 1, "4  TwiML Connect/Stream", "r"),
            (1, 2, "5  WSS /media start", ""),
            (2, 4, "6  start_conversation() · refuses a no-agent tenant", "n"),
            (4, 7, "7  INSERT conversations (live)", ""),
            (2, 3, "8  Dora settings, tools", "n"),
            (3, 0, "9  “Hi, I'm Dora, your travel assistant…” (audio)", "rn"),
        ]),
        ("Search — repeats for search_flights / search_hotels / search_cars", [
            (3, 2, "10  FunctionCallRequest", ""),
            (2, 4, "11  Conversation.call(name, args)", ""),
            (4, 5, "12  hop: search", ""),
            (5, 6, "13  grant check, search", ""),
            (5, 7, "14  supplier_calls audit (async)", "a"),
            (4, 3, "15  result (via Bridge)", "r"),
        ]),
        ("Read-back, explicit “yes”, commit", [
            (4, 5, "16  hop: quote items", ""),
            (4, 7, "17  hold → pending_confirmations", ""),
            (3, 0, "18  read-back: items, fee, total", "r"),
            (0, 3, "19  caller says “yes”", ""),
            (4, 5, "20  hop: execute", ""),
            (5, 6, "21  INSERT reservation", ""),
            (4, 7, "22  TripStore.create_trip (last)", ""),
            (4, 7, "23  email_trip → traveller_messages (booking confirmation)", "n"),
        ]),
        ("Hang-up and call record", [
            (1, 2, "24  stop", ""),
            (2, 4, "25  Conversation.close()", ""),
            (4, 7, "26  UPDATE conversations, INSERT call_turns", ""),
            (4, 6, "27  partner_calls per supplier, + excerpt if on", "an"),
            (4, 7, "28  after_call: transcript + trip summary queued", "an"),
        ]),
    ]
    row, band = 44, 46
    y0 = 250
    total = y0 + sum(band + row * len(m) for _, m in phases) + 24
    h = total + 170
    d = Diagram("02-inbound-call-sequence", "Inbound Call Sequence", 1760, h,
                "Inbound call with Dora — sequence",
                "A caller books a trip: setup, supplier search through the hop, read-back and "
                "confirmation, the booking email, then the call record.")
    d.legend([("line", False, EDGE, "call / write"), ("line", True, EDGE, "reply or async (fire-and-forget)"),
              ("line", False, NEW, NEW_LABEL.lower())])
    for (name, sub, kind), x in zip(lanes, X):
        d.box(x - 102, 150, 204, 70, name, [sub], kind)
        d.back.append(f'<path d="M{x},220 L{x},{total}" stroke="{LIFELINE}" stroke-width="1.5" '
                      f'stroke-dasharray="4 5"/>')
    y = y0
    for pname, msgs in phases:
        d.back.append(f'<rect x="24" y="{y}" width="{d.w - 48}" height="32" rx="4" fill="#F1F5F9"/>')
        d.text(40, y + 22, pname, size=T_GROUP, bold=True, layer=d.back)
        y += band
        for a, b, lab, flags in msgs:
            yy = y + 26
            color = NEW if "n" in flags else EDGE
            xa, xb = X[a], X[b]
            d.edge([(xa, yy), (xb + (-4 if xb > xa else 4), yy)], dashed=("r" in flags or "a" in flags),
                   color=color)
            span = abs(xb - xa)
            d.check(lab, T_BODY, span - 16)
            d.label((xa + xb) / 2, yy - 9, lab, color=color)
            y += row
    d.note(40, total + 12, d.w - 80,
           ["Write tools are idempotent (key per conversation + item) and run only after the spoken “yes”.",
            "If a supplier refuses an item at commit, the items already made are voided and no trip is written. "
            "Steps 14, 27 and 28 never block the audio loop.",
            "Queued traveller_messages go only to the customer's verified contacts; a courier task sends them "
            "(voice-gateway: email + Telegram; apps/traveller: email only).",
            "Web page (apps/traveller): the same steps 6–28 with WS /talk + Talk in place of Twilio and the Bridge; "
            "direction = browser, and no transcript email."], h=110)
    return d


# =====================================================================================
# 03 Tenancy and data isolation
# =====================================================================================
def d03():
    d = Diagram("03-tenancy-isolation", "Tenancy and Isolation", 1560, 1560,
                "Tenancy and data isolation — who may read which rows",
                "Each tenant's rows sit behind row-level security; only two audited paths cross a "
                "tenant boundary, and logins sit under roles the agent cannot use.")
    d.legend([("box", "core", LEGEND_NAMES["core"]), ("box", "app", "Console API"),
              ("box", "data", "Platform tenant"), ("box", "tenant", "Supplier tenant"),
              ("line", True, EDGE, "audit write (async)"), ("new", NEW_LABEL)])

    d.box(60, 150, 400, 96, "Phone or web call — Conversation",
          ["TripTools · TripStore · delivery", "runs as tenant platform"], "core")
    d.box(540, 150, 940, 96, "SupplierHop",
          ["passes only if the platform's travel_suppliers row AND the supplier's partner_grants row name the pair + kind",
           ("at call close: one partner_calls row per supplier touched (in that supplier's tenant)",
            {"color": NEW})], "core")
    d.edge([(460, 198), (540, 198)], "hop", lab=(500, 188))

    top, bottom = 360, 940
    d.group(40, 330, 1460, bottom - 330 + 40, "Postgres 18 · role travel_app · RLS", "white",
            label_at="bottom", label_dx=170)
    cols = [
        (60, 400, "travel.voice.ai", "platform", "data", [
            "tenants (kind platform, Dora)", "tenant_numbers", "conversations", "call_turns", "tool_calls",
            "pending_confirmations", "travel_customers", "travel_trips", "travel_trip_items",
            "travel_trip_travellers", "travel_suppliers", "supplier_calls (hop audit)",
            "+traveller_contacts", "+traveller_messages", "+partner_settings", "+traveller_accounts (read)"]),
        (540, 280, "Skyline Airways", "skyline", "tenant", [
            "tenants (kind supplier)", "partner_grants", "travel_flights", "travel_fare_rules",
            "travel_bookings", "travel_passengers", "travel_writes", "travel_policies",
            "+partner_calls", "+platform_reads"]),
        (870, 280, "Lumen Hotels", "lumen", "tenant", [
            "tenants (kind supplier)", "partner_grants", "travel_hotels", "travel_rate_plans",
            "travel_hotel_stays", "travel_item_writes", "+partner_calls", "+platform_reads"]),
        (1200, 280, "Roadway Rentals", "roadway", "tenant", [
            "tenants (kind supplier)", "partner_grants", "travel_cars", "travel_rate_plans",
            "travel_car_rentals", "travel_item_writes", "+partner_calls", "+platform_reads"]),
    ]
    for x, w, name, tid, kind, tables in cols:
        fill, stroke = PALETTE[kind]
        d.front.append(f'<rect x="{x}" y="{top}" width="{w}" height="{bottom - top}" rx="10" '
                       f'fill="{fill}" stroke="{stroke}" stroke-width="3"/>')
        d.text(x + 16, top + 30, name, size=T_NODE, bold=True)
        d.text(x + 16, top + 54, f"RLS: tenant_id = '{tid}'", mono=True, color=MUTED)
        d.front.append(f'<path d="M{x},{top + 70} L{x + w},{top + 70}" stroke="{stroke}" stroke-width="1"/>')
        for i, t in enumerate(tables):
            ty = top + 98 + i * 29
            is_new = t.startswith("+")
            t = t.lstrip("+")
            d.text(x + 20, ty, t, mono=True, color=NEW if is_new else INK)
            d.check(t, T_BODY, w - 40 - (52 if is_new else 0), mono=True)
            if is_new:
                d.badge_new(x + w - 4, ty - 5)
    d.edge([(260, 246), (260, top)], "tenant_tx(platform)", lab=(272, 320), anchor="start")
    for x, w, *_ in cols[1:]:
        c = x + w / 2
        d.edge([(c, 246), (c, top)], f"tenant_tx({_[1]})", lab=(c + 12, 300), anchor="start")
    d.edge([(560, 246), (560, 280), (420, 280), (420, top)], "supplier_calls audit (async)",
           lab=(490, 272), dashed=True)

    # Console paths (who is asking comes from the console_auth session, never from the URL)
    cy = 1080
    d.box(60, cy, 560, 120, "Console — Platform workspace (platform_admin)",
          ["/admin/api/platform/*: one tenant_tx per tenant,", "same single-tenant SQL, merged in Python;",
           "writes platform_reads in each supplier it read"], "app", new=True)
    d.box(700, cy, 780, 120, "Console — Tenant workspace (example: Skyline)",
          ["/admin/api/tenant/{id}/*: a platform supplier; a tenant_user only its own, else 404",
           "one tenant_tx(id) · own rows only, including partner_calls (+ excerpt if switched on)",
           "never the caller's phone or email"], "app", new=True)
    d.edge([(340, cy), (340, cy - 55)], head=False)
    drops = [x + w / 2 - 50 for x, w, *_ in cols]
    d.edge([(drops[0], cy - 55), (drops[-1], cy - 55)], head=False)
    for c in drops:
        d.edge([(c, cy - 55), (c, bottom)])
    d.label(380, cy - 30, "tenant_tx(t) for each tenant t, one at a time", anchor="start")
    d.edge([(760, cy), (760, bottom)], "tenant_tx(skyline)", lab=(772, cy - 16), anchor="start")

    # Login roles: travel_app (the agent, the gateway, every tenant query) has no grant here.
    gy = 1260
    d.group(40, gy, 1460, 248, "Postgres 18 · login roles — travel_app has no grant, so nothing the agent "
            "reaches can read or forge a session", "white", label_at="bottom")
    d.box(60, gy + 50, 680, 150, "role console_auth",
          ["console_users: platform_admin (platform) or tenant_user (one supplier)",
           "console_sessions (token hashes) · console_audit (logins, lockouts)",
           "used only by apps/console auth.py"], "app", new=True)
    d.box(800, gy + 50, 680, 150, "role traveller_auth",
          ["traveller_accounts (travel_app may only read)",
           "traveller_login_codes · traveller_sessions (hashes only)",
           "used only by apps/traveller account.py"], "app", new=True)
    d.edge([(340, gy + 50), (340, cy + 120)], "who is asking (session → login)", lab=(352, gy - 15), anchor="start")
    return d


# =====================================================================================
# 04 Console user flow
# =====================================================================================
def d04():
    d = Diagram("04-console-user-flow", "Console User Flow", 1640, 1290,
                "Admin console — sign-in and operator flow",
                "A platform admin lands on the Platform workspace and can open any supplier's workspace; "
                "a tenant user sees only its own.")
    d.legend([("box", "ext", "User step"), ("box", "app", "Platform workspace"),
              ("box", "tenant", "Tenant workspace"), ("new", NEW_LABEL)])

    d.box(40, 154, 240, 76, "Console user", ["opens /admin/"], "ext", pill=True)
    d.box(40, 262, 240, 84, "Sign in", ["email + password", "lockout · session cookie"], "ext", new=True)
    d.box(40, 380, 240, 84, "platform_admin", ["→ #/p/overview"], "app", new=True)
    d.edge([(160, 230), (160, 262)])
    d.edge([(160, 346), (160, 380)], "role?", lab=(172, 368), anchor="start")
    d.edge([(280, 422), (330, 422)])

    d.group(330, 150, 760, 625, "Platform workspace — #/p/… (platform_admin only)", "app")
    L, R, W, H = 350, 720, 350, 104
    pages = [
        (L, 190, "Overview", ["income · cost · profit · margin", "chart: platform income vs cost",
                             "chart: average tenant P&L"]),
        (R, 190, "Calls", ["services mentioned / booked", "per tenant · channel phone / web",
                          "from a chart day: from = to = day"]),
        (L, 305, "Bookings", ["every trip; each item's tenant", "and confirmation · emailed?"]),
        (R, 305, "Customers", ["contact · past calls · trips", "lifetime value"]),
        (L, 420, "Dora", ["containment · conversion · latency", "tool reliability · by tenant"]),
        (R, 420, "Write actions", ["book / change / cancel log"]),
        (L, 535, "System health", ["row counts for every tenant"]),
        (R, 535, "Sharing", ["call excerpts on / off", "per supplier · off purges them"]),
        (L, 650, "Tenants", ["plan fee · billed minutes · income", "profit · calls mentioning it"]),
    ]
    for x, y, t, lines in pages:
        d.box(x, y, W, H, t, lines, "app", new=t in ("Overview", "Tenants", "Dora", "Sharing"))

    d.box(1150, 170, 450, 185, "Call drawer",
          ["transcript · tool calls · trip", "channel · web account · email status",
           "per-tenant panel: searched, quoted,", "booked, confirmations, billed share",
           "customer panel: contact, calls, value"], "app", new=True)
    d.edge([(1070, 242), (1150, 242)], "row click", lab=(1110, 232))
    d.box(1150, 395, 450, 200, "On every list page",
          ["date range: Today · 7 · 30 · 90 days ·", "All time · custom from–to",
           "kept in the URL and localStorage", "pager: 25 / 50 / 100 · “1–25 of 312”",
           "changing a filter → back to page 1"], "app", new=True)
    d.edge([(1150, 495), (1090, 495)], dashed=True)

    # Tenant switch (platform_admin) and the pinned tenant_user
    d.box(40, 862, 240, 96, "Sidebar switcher", ["Platform | Skyline |", "Lumen | Roadway"], "app",
          new=True)
    d.diamond(470, 910, 250, 150, ["tenant_id is one", "of the platform's", "suppliers?"])
    d.edge([(280, 910), (345, 910)], "pick", lab=(312, 900))
    d.edge([(L + 120, 754), (L + 120, 835)], "row click opens its workspace", lab=(L + 132, 810),
           anchor="start")
    d.box(390, 1050, 160, 60, "404 Not found", [], "white", tsize=16)
    d.edge([(470, 985), (470, 1050)], "no", lab=(486, 1022), anchor="start")
    d.edge([(595, 910), (640, 910)], "yes", lab=(617, 900))

    d.group(640, 820, 960, 340, "Tenant workspace — #/t/{id}/…", "tenant")
    tx = [660, 893, 1126, 1359]
    d.box(tx[0], 870, 221, 170, "Overview", ["income · platform fees", "(plan + minutes)",
                                             "profit · reservations", "chart: income vs cost"],
          "tenant", new=True)
    d.box(tx[1], 870, 221, 170, "Calls", ["its partner_calls only", "what Dora did with it",
                                          "excerpt if switched on", "no caller phone/email"],
          "tenant", new=True)
    d.box(tx[2], 870, 221, 170, "Reservations", ["its own reservations", "sold by the platform",
                                                 "or direct"], "tenant")
    d.box(tx[3], 870, 221, 170, "Flights", ["airline tenants only", "flights · seats · fares"],
          "tenant")
    d.text(660, 1085, "Every tenant page reads one tenant_tx(id): that tenant's own rows only.", color=MUTED)
    d.text(660, 1110, "The same date range and pager apply here.", color=MUTED)

    # tenant_user: straight to its own workspace; any other tenant id answers 404 (server-side).
    d.edge([(40, 304), (22, 304), (22, 1200), (1120, 1200), (1120, 1160)], dashed=True, color=NEW)
    d.label(60, 1192, "tenant_user → its own tenant's workspace only (pinned by its login, not the URL; "
            "any other id → 404)", anchor="start", color=NEW)
    return d


# =====================================================================================
# 05 Money rules (P&L)
# =====================================================================================
def d05():
    d = Diagram("05-pnl-money-rules", "P&L Money Rules", 1680, 1010,
                "Platform and tenant P&L — how each number is computed",
                "Owner-approved rules (BUSINESS.md, 2026-12-26). All amounts in ₹ INR; days bucketed "
                "in ADMIN_TZ; computed on read.")
    d.legend([("box", "data", "Rows read"), ("box", "core", "Rule in billing.py"),
              ("box", "app", "P&L shown in the console"), ("new", NEW_LABEL)])

    d.group(40, 150, 380, 690, "Inputs — rows read", "data")
    d.box(60, 190, 340, 84, "travel_trips", ["platform rows · service_fee,", "service_fee_refunded"],
          "data", tmono=True)
    d.box(60, 305, 340, 84, "conversations.cost_usd", ["platform rows · recorded in USD"], "data",
          tmono=True)
    d.box(60, 425, 340, 84, "tenants + calendar", ["kind = supplier · days in month"], "data")
    d.box(60, 545, 340, 72, "conversations.duration", ["seconds per call"], "data", tmono=True)
    d.box(60, 630, 340, 72, "partner_calls.billable", ["a write succeeded there"], "data", tmono=True,
          new=True)
    d.box(60, 725, 340, 100, "supplier reservations",
          ["bookings (fare × passengers),", "hotel stays, car rentals;", "not void, net of refunds"], "data")

    d.group(480, 150, 500, 570, "Rules — billing.py constants", "core")
    d.box(500, 190, 460, 90, "Service fee", ["₹999 per traveller on new trips",
                                              "not counted when refunded"], "core")
    d.box(500, 305, 460, 90, "Voice cost", ["cost_usd × ₹85 (USD_INR = 85)",
                                             "the platform carries every call"], "core", new=True)
    d.box(500, 425, 460, 90, "Plan fee", ["₹999 per supplier per month",
                                           "accrued daily: 999 ÷ days in month"], "core", new=True)
    d.box(500, 545, 460, 160, "Per-minute charge",
          ["seconds ÷ 60 × ₹12, prorated by the second", "only if the call made ≥ 1 successful",
           "book / change / cancel at a supplier;", "split evenly across those suppliers"], "core",
          new=True)

    d.edge([(400, 235), (500, 235)])
    d.edge([(400, 350), (500, 350)])
    d.edge([(400, 467), (500, 467)])
    d.edge([(400, 581), (500, 581)], "seconds", lab=(450, 571))
    d.edge([(400, 666), (500, 666)], "who", lab=(450, 656))

    # Outputs
    d.group(1060, 150, 560, 340, "Platform P&L", "app")
    d.box(1080, 190, 520, 150, "Income",
          ["service fees", "+ plan fees (paid by tenants)", "+ per-minute charges (paid by tenants)"],
          "app", align="start")
    d.box(1080, 355, 520, 70, "Cost", ["voice cost of every call"], "app", align="start")
    d.text(1096, 465, "profit = income − cost · margin = profit ÷ income", bold=True)

    d.group(1060, 530, 560, 290, "Tenant P&L — each supplier tenant", "tenant")
    d.box(1080, 570, 520, 96, "Cost", ["its plan fee", "+ its share of per-minute charges"], "tenant",
          align="start")
    d.box(1080, 680, 520, 84, "Income", ["its reservations created in the period,",
                                         "net of refunds"], "tenant", align="start")
    d.text(1096, 800, "profit = income − cost", bold=True)
    d.box(1060, 860, 560, 80, "Average tenant P&L",
          ["per day: mean over supplier tenants of income, cost, profit"], "app", new=True)

    d.edge([(960, 235), (1080, 235)])
    d.edge([(960, 380), (1080, 380)])
    d.edge([(960, 470), (1010, 470), (1010, 600), (1080, 600)])
    d.edge([(960, 640), (1080, 640)])
    d.edge([(400, 790), (1040, 790), (1040, 722), (1080, 722)])
    d.edge([(1600, 618), (1640, 618), (1640, 290), (1600, 290)], "paid to the platform", lab=(1560, 520),
           anchor="middle")
    d.edge([(1340, 820), (1340, 860)])
    d.text(40, 880, "Calls that book nothing are charged to no one;", color=MUTED)
    d.text(40, 904, "the platform carries their voice cost.", color=MUTED)
    d.text(40, 936, "Money collected on a trip for suppliers passes", color=MUTED)
    d.text(40, 960, "through and is not platform income.", color=MUTED)
    return d


# =====================================================================================
# 06 Entity-relationship diagram
# =====================================================================================
ROW, HDR = 24, 36


def entity(d: Diagram, x, y, w, name, rows, kind="data", new=False):
    """rows: (column, tag) with tag in '', 'PK', 'FK', 'PK FK', 'NEW'. Returns height."""
    fill, stroke = PALETTE[kind]
    h = HDR + ROW * len(rows) + 10
    sc, sw = (NEW, 2.5) if new else (stroke, 2)
    d.front.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="#FFFFFF" '
                   f'stroke="{sc}" stroke-width="{sw}"/>'
                   f'<path d="M{x + 1},{y + HDR} L{x + w - 1},{y + HDR} L{x + w - 1},{y + 6} '
                   f'Q{x + w - 1},{y + 1} {x + w - 6},{y + 1} L{x + 6},{y + 1} Q{x + 1},{y + 1} '
                   f'{x + 1},{y + 6} Z" fill="{fill}"/>'
                   f'<path d="M{x},{y + HDR} L{x + w},{y + HDR}" stroke="{sc}" stroke-width="1.5"/>')
    d.text(x + 14, y + 24, name, size=15, bold=True, mono=True)
    d.check(name, 15, w - 28 - (56 if new else 0), bold=True, mono=True)
    if new:
        d.badge_new(x + w, y)
    for i, (col, tag) in enumerate(rows):
        ry = y + HDR + 4 + i * ROW + 17
        if tag:
            tc = NEW if tag == "NEW" else ("#B45309" if "PK" in tag else "#0369A1")
            d.text(x + 12, ry, tag, size=13, bold=True, mono=True, color=tc)
        d.text(x + 66, ry, col, size=T_BODY, mono=True, color=NEW if tag == "NEW" else INK)
        d.check(col, T_BODY, w - 78, mono=True)
    return h


def link(d: Diagram, pts, logical=False, label=None, lab=None, anchor="middle"):
    """ERD relationship. pts[0] is on the child (many) entity edge, pts[-1] on the parent (one)."""
    color = "#B45309" if logical else EDGE
    dpath = "M" + " L".join(f"{x:.1f},{y:.1f}" for x, y in pts)
    dash = ' stroke-dasharray="8 6"' if logical else ""
    d.mid.append(f'<path d="{dpath}" fill="none" stroke="{color}" stroke-width="2"{dash}/>')
    if not logical:
        # crow's foot (many) at the child end
        (x0, y0), (x1, y1) = pts[0], pts[1]
        ux, uy = (x1 - x0), (y1 - y0)
        n = max(abs(ux), abs(uy)) or 1
        ux, uy = ux / n, uy / n
        px, py = -uy, ux
        tip = (x0 + ux * 16, y0 + uy * 16)
        for s in (-9, 0, 9):
            d.mid.append(f'<path d="M{tip[0]:.1f},{tip[1]:.1f} L{x0 + px * s:.1f},{y0 + py * s:.1f}" '
                         f'stroke="{color}" stroke-width="2"/>')
        # two bars (exactly one) at the parent end
        (x0, y0), (x1, y1) = pts[-1], pts[-2]
        ux, uy = (x1 - x0), (y1 - y0)
        n = max(abs(ux), abs(uy)) or 1
        ux, uy = ux / n, uy / n
        px, py = -uy, ux
        for off in (8, 14):
            cx, cy = x0 + ux * off, y0 + uy * off
            d.mid.append(f'<path d="M{cx + px * 8:.1f},{cy + py * 8:.1f} L{cx - px * 8:.1f},{cy - py * 8:.1f}" '
                         f'stroke="{color}" stroke-width="2"/>')
    else:
        d.mid.append(f'<circle cx="{pts[-1][0]}" cy="{pts[-1][1]}" r="4" fill="{color}"/>')
    if label:
        d.label(lab[0], lab[1], label, anchor=anchor, color=color)


def d06():
    d = Diagram("06-erd", "Data Model ERD", 1880, 2320,
                "Data model — tables after migration 006",
                "Every tenant-owned table has tenant_id (first key column, foreign key to tenants, not drawn) and an "
                "RLS policy; console_sessions and console_audit have no tenant_id (they key on the console user).")
    d.legend([("box", "data", "Platform tenant table"), ("box", "tenant", "Supplier tenant table"),
              ("erd", False, EDGE, "foreign key (crow's foot = many)"),
              ("erd", True, "#B45309", "logical link across tenants, no FK"),
              ("box", "app", "Login table (own role)"), ("new", "New in migrations 005–006")])

    # Tenancy
    d.group(40, 150, 340, 450, "Tenancy", "ext")
    entity(d, 60, 195, 300, "tenants", [
        ("tenant_id", "PK"), ("name", ""), ("kind", ""), ("agent_name · persona", ""),
        ("voice", ""), ("(agent cols nullable)", ""), ("handoff_number", ""),
        ("service_fee_per_traveller", "")], kind="ext")
    entity(d, 60, 480, 300, "tenant_numbers", [("e164", "PK"), ("tenant_id", "FK")], kind="ext")
    link(d, [(210, 480), (210, 437)])

    # Platform tenant
    d.group(420, 150, 1440, 720, "Platform tenant — tenant_id = 'platform' (agent Dora)", "data")
    entity(d, 440, 195, 320, "conversations", [
        ("conversation_id", "PK"), ("direction · source", ""), ("started_at · ended_at", ""),
        ("intent · outcome", ""), ("caller_masked", ""), ("call_sid", ""), ("customer_id", "FK"),
        ("booking_reference", ""), ("cost_usd", ""), ("latency_p50 · p95", ""), ("barge_ins", ""),
        ("sentiment · summary", "")])
    entity(d, 440, 590, 320, "travel_customers", [
        ("customer_id", "PK"), ("first_name · last_name", ""), ("email · phone", ""), ("created_at", "")])
    entity(d, 820, 195, 320, "call_turns", [
        ("conversation_id", "PK FK"), ("seq", "PK"), ("role · text", ""), ("offset_ms · latency_ms", "")])
    entity(d, 820, 365, 320, "tool_calls", [
        ("seq", "PK"), ("conversation_id", "FK"), ("name · args", ""), ("status · duration_ms", ""),
        ("result_summary", "")])
    entity(d, 820, 560, 320, "pending_confirmations", [
        ("conversation_id", "PK FK"), ("confirmation_id", "PK"), ("action · payload", ""),
        ("status · result", ""), ("expires_at", "")])
    entity(d, 1200, 195, 320, "travel_trips", [
        ("reference", "PK"), ("customer_id", "FK"), ("status · version", ""), ("service_fee", ""),
        ("service_fee_refunded", ""), ("idempotency_key", ""), ("created_at", "")])
    entity(d, 1200, 430, 320, "travel_trip_travellers", [
        ("reference", "PK FK"), ("position", "PK"), ("first_name · last_name", "")])
    entity(d, 1200, 580, 320, "travel_trip_items", [
        ("reference", "PK FK"), ("position", "PK"), ("kind", ""), ("supplier_tenant_id", ""),
        ("supplier_confirmation", ""), ("summary · amount_paid", ""), ("status", "")])
    entity(d, 1560, 195, 280, "supplier_calls", [
        ("seq", "PK"), ("conversation_id", ""), ("supplier_tenant_id", ""), ("action · status", ""),
        ("at", "")])
    entity(d, 1560, 400, 280, "travel_suppliers", [("supplier_tenant_id", "PK"), ("kind", "PK")])

    # platform FKs
    link(d, [(820, 275), (760, 275)])
    link(d, [(820, 445), (790, 445), (790, 275), (760, 275)])
    link(d, [(820, 640), (790, 640), (790, 275)])
    link(d, [(600, 529), (600, 590)])
    link(d, [(1200, 285), (1170, 285), (1170, 800), (600, 800), (600, 732)])
    link(d, [(1520, 470), (1540, 470), (1540, 255), (1520, 255)])
    link(d, [(1520, 620), (1540, 620), (1540, 470)])

    # Supplier tenants
    d.group(40, 960, 1820, 760, "Supplier tenants — each supplier's own rows "
            "(Skyline: flights · Lumen: hotels · Roadway: cars)", "tenant", label_at="bottom")
    entity(d, 60, 1005, 320, "partner_calls", [
        ("conversation_id", "PK"), ("seller_tenant_id", ""), ("started_at · ended_at", ""),
        ("outcome · intent", ""), ("actions[]", ""), ("confirmations[]", ""), ("travellers[]", ""),
        ("billable", ""), ("source (live | demo)", ""), ("excerpt", "NEW")], kind="tenant")
    entity(d, 60, 1330, 320, "platform_reads", [("seq", "PK"), ("at", ""), ("endpoint", ""), ("actor", "NEW")],
           kind="tenant")
    entity(d, 440, 1005, 320, "travel_flights", [
        ("flight_id", "PK"), ("flight_number", ""), ("origin · destination", ""),
        ("departs_at · arrives_at", ""), ("status · status_reason", ""), ("seats_left", ""), ("fare", "")],
        kind="tenant")
    entity(d, 440, 1260, 320, "travel_fare_rules", [
        ("fare_class", "PK"), ("currency · supplement", ""), ("changeable · change_fee", ""),
        ("refundable · cancel_fee", ""), ("free_if_disrupted", ""), ("baggage", "")], kind="tenant")
    entity(d, 440, 1490, 320, "travel_policies", [("topic", "PK"), ("body", ""), ("search (tsvector)", "")],
           kind="tenant")
    entity(d, 820, 1005, 320, "travel_bookings", [
        ("reference", "PK"), ("flight_id", "FK"), ("fare_class", "FK"), ("customer_id", ""),
        ("fare_paid · status", ""), ("seller_tenant_id", ""), ("seller_reference", "")], kind="tenant")
    entity(d, 820, 1260, 320, "travel_passengers", [
        ("reference", "PK FK"), ("position", "PK"), ("first_name · last_name", "")], kind="tenant")
    entity(d, 820, 1410, 320, "travel_writes", [
        ("idempotency_key", "PK"), ("reference", "FK"), ("result · created_at", "")], kind="tenant")
    entity(d, 1200, 1005, 320, "travel_hotel_stays", [
        ("confirmation", "PK"), ("hotel_id", "FK"), ("rate_plan", ""), ("check_in · nights", ""),
        ("guests · amount", ""), ("status · version", ""), ("seller_tenant_id", ""),
        ("seller_reference", "")], kind="tenant")
    entity(d, 1200, 1280, 320, "travel_hotels", [
        ("hotel_id", "PK"), ("name · city · tz", ""), ("stars · rooms", ""), ("nightly_rate", "")],
        kind="tenant")
    entity(d, 1200, 1470, 320, "travel_rate_plans", [
        ("kind", "PK"), ("plan", "PK"), ("price_pct", ""), ("changeable · change_fee", ""),
        ("refundable · cutoff_hours", ""), ("cancel / late units", "")], kind="tenant")
    entity(d, 1560, 1005, 280, "partner_grants", [("seller_tenant_id", "PK"), ("kind", "PK")],
           kind="tenant")
    entity(d, 1560, 1130, 280, "travel_car_rentals", [
        ("confirmation", "PK"), ("car_id", "FK"), ("rate_plan", ""), ("pickup · return date", ""),
        ("driver · amount", ""), ("status · version", ""), ("seller_tenant_id", ""),
        ("seller_reference", "")], kind="tenant")
    entity(d, 1560, 1405, 280, "travel_cars", [
        ("car_id", "PK"), ("brand · city · tz", ""), ("category · fleet", ""), ("daily_rate", "")],
        kind="tenant")
    entity(d, 1560, 1580, 280, "travel_item_writes", [
        ("idempotency_key", "PK"), ("kind · confirmation", ""), ("result · created_at", "")],
        kind="tenant")

    # supplier FKs
    link(d, [(820, 1065), (760, 1065)])
    link(d, [(820, 1113), (790, 1113), (790, 1320), (760, 1320)])
    link(d, [(980, 1260), (980, 1219)])
    link(d, [(1140, 1470), (1170, 1470), (1170, 1065), (1140, 1065)])
    link(d, [(1360, 1280), (1360, 1253)])
    link(d, [(1700, 1405), (1700, 1378)])

    # cross-tenant logical links
    link(d, [(1700, 460), (1700, 1005)], logical=True, label="same pair + kind on both sides",
         lab=(1688, 920), anchor="end")
    link(d, [(1300, 812), (1300, 1005)], logical=True,
         label="supplier_confirmation → reservation in the supplier's tenant", lab=(1288, 920), anchor="end")
    link(d, [(220, 1005), (220, 930), (405, 930), (405, 420), (440, 420)], logical=True)
    d.label(60, 908, "conversation_id → the platform's call", anchor="start", color="#B45309")

    # Migrations 005-006: console logins, traveller contacts + outbox, excerpt switch, web accounts
    d.group(40, 1770, 1820, 490, "Logins, contacts and delivery — migrations 005–006 (platform tenant, "
            "except console_* which is platform-wide)", "app")
    y0 = 1815
    entity(d, 60, y0, 320, "console_users", [
        ("user_id", "PK"), ("email · name", ""), ("password_hash", ""), ("role", ""),
        ("tenant_id", "FK"), ("active · failed_logins", ""), ("locked_until", "")], kind="app", new=True)
    entity(d, 60, 2065, 320, "console_sessions", [
        ("token_hash", "PK"), ("user_id", "FK"), ("last_seen · expires_at", ""), ("revoked_at", "")],
        kind="app", new=True)
    link(d, [(210, 2065), (210, 2029)])
    entity(d, 420, y0, 300, "console_audit", [
        ("seq", "PK"), ("at", ""), ("user_id (no FK)", ""), ("action · detail", "")], kind="app", new=True)
    entity(d, 420, 1990, 300, "partner_settings", [
        ("supplier_tenant_id", "PK"), ("share_excerpts", ""), ("updated_at · updated_by", "")],
        kind="data", new=True)
    entity(d, 760, y0, 340, "traveller_accounts", [
        ("account_id", "PK"), ("email (unique)", ""), ("first_name · last_name", ""), ("customer_id", ""),
        ("last_login_at", "")], kind="app", new=True)
    entity(d, 760, 2015, 340, "traveller_login_codes", [
        ("challenge_id", "PK"), ("email · code_hash", ""), ("attempts · expires_at", "")], kind="app",
        new=True)
    entity(d, 1140, y0, 320, "traveller_sessions", [
        ("token_hash", "PK"), ("account_id", "FK"), ("expires_at · revoked_at", "")], kind="app", new=True)
    link(d, [(1140, 1875), (1100, 1875)])
    entity(d, 1140, 1965, 320, "traveller_contacts", [
        ("contact_id", "PK"), ("customer_id", "FK"), ("channel (email | telegram)", ""),
        ("address · status", ""), ("code / link hashes", ""), ("telegram_chat_id", ""), ("verified_at", "")],
        kind="data", new=True)
    entity(d, 1500, y0, 340, "traveller_messages", [
        ("message_id", "PK"), ("contact_id", "FK"), ("customer_id", ""), ("kind · reference", ""),
        ("dedupe_key", ""), ("subject · body", ""), ("status · attempts", ""), ("next_attempt_at · sent_at", "")],
        kind="data", new=True)
    link(d, [(1500, 2020), (1460, 2020)])
    d.note(1500, 2090, 340, ["Foreign keys to tables above:", "console_users.tenant_id → tenants",
                             "traveller_contacts.customer_id →", "    travel_customers",
                             "Logical, no FK: accounts.customer_id,", "    messages.reference → travel_trips"],
           h=152)
    return d


def main() -> int:
    for build in (d01, d02, d03, d04, d05, d06):
        build().write()
    for w in WARNINGS:
        print("WARN", w, file=sys.stderr)
    print(f"built 6 diagrams in {OUT} ({len(WARNINGS)} warnings)")
    return 1 if WARNINGS else 0


if __name__ == "__main__":
    sys.exit(main())
