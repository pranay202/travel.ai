// Tenant workspace: one supplier's view, seen by that tenant's own users or by the platform admin (audited).
// Overview = its own P&L; Calls = its partner_calls rows (date, length, outcome, what Dora did with it, its
// confirmations, traveller names; never the caller's phone, email or transcript: BUSINESS trip rule 9). A call row
// opens a drawer; it shows a redacted excerpt only when the API says excerpts are on for this tenant (spec RBAC §2).
// Data: /admin/api/tenant/<id>/*.
import {
  WS, api, html, icon, n0, money, moneyShort, dur, dayTime, full, outcomeBadge, supplier, rangeText, kindsLabel,
  isPlatform, $,
} from '../util.js';
import { listPage } from '../list.js';
import { openPanel } from '../drawer.js';
import { pnlChart } from '../charts.js';
import { tile, pnlLegend, daySeries } from './platform.js';

const TILES = [
  { key: 'income', label: 'Income', icon: 'chart', fmt: moneyShort, feature: true, sub: () => 'kept from reservations made in the period' },
  { key: 'platform_fees', label: 'Platform fees', icon: 'db', fmt: moneyShort, good: 'down',
    sub: (t) => `plan ${moneyShort(t.plan_fees)} · ${n0(t.billed_minutes)} billed min ${moneyShort(t.minute_charges)}` },
  { key: 'profit', label: 'Profit', icon: 'up', fmt: moneyShort },
  { key: 'reservations', label: 'Reservations', icon: 'table', fmt: n0 },
  { key: 'calls_mentioning', label: 'Calls mentioning you', icon: 'phone', fmt: n0 },
  { key: 'calls_booking', label: 'Calls booking you', icon: 'ticket', fmt: n0 },
];

export const overview = {
  title: 'Overview',
  sub: (ctx) => `${supplier(ctx.tenant).name} (${kindsLabel(supplier(ctx.tenant).kinds)}) on ${WS.name}, ${rangeText()}`,
  async render(el, ctx) {
    el.innerHTML = html`<div class="kpis">${Array.from({ length: 6 }, () => html`<div class="skel skel-card"></div>`)}</div>
      <div class="skel skel-chart"></div>`.s;
    const d = await api(`/tenant/${ctx.tenant}/overview`, {}, ctx.signal);
    el.innerHTML = html`
      <div class="notice brand">${icon('users')}<span>${isPlatform()
        ? html`You are viewing <strong>${supplier(ctx.tenant).name}</strong> as that tenant sees it (your reads are logged
          in its audit trail): its own money and the calls that mentioned or booked its services.`
        : html`<strong>${supplier(ctx.tenant).name}</strong> on ${WS.name}: your money and the calls where ${WS.agent}
          mentioned or booked your services.`} Callers' phone numbers, emails and transcripts stay with the platform.</span></div>
      <section class="kpis" aria-label="Tenant money">${TILES.map((def) => tile(def, d.tiles, d.prev))}</section>
      <section class="card"><div class="card-h"><div><h2>Income and platform fees</h2>
        <p>What ${supplier(ctx.tenant).name} keeps from reservations, against ₹999 a month and ₹12 per billed call minute.</p></div>
        <a class="btn btn-sm" href="#/t/${ctx.tenant}/calls?booked=1">Calls that booked you ${icon('right')}</a></div>
        <div class="card-b">${pnlLegend('Platform fees')}<div class="chart" id="t-pnl"></div></div></section>`.s;
    pnlChart($('#t-pnl', el), daySeries(d.series), { fmt: moneyShort, label: 'Tenant income, platform fees and profit by day' });
  },
};

// The excerpt block: text is redacted on the server and goes through html`` (escaped), never raw innerHTML.
function excerptBlock(c) {
  if (!c.excerpt?.length) {
    return html`<p class="muted">No excerpt for this call: it ended before sharing was turned on, or no line near your
      service could be shared.</p>`;
  }
  return html`<div class="transcript excerpt">${c.excerpt.map((t) => html`<div class="turn ${t.role === 'agent' ? 'agent' : 'caller'}"><span class="ts"></span>
    <div class="bubble"><span class="who">${t.role === 'agent' ? WS.agent : 'Caller'}</span>${t.text}</div></div>`)}</div>
    <p class="muted excerpt-note">Redacted: emails, phone and card numbers are masked. Only the lines around
      ${WS.agent}'s requests to your service are shown.</p>`;
}

function openTenantCall(c, ctx, sharing) {
  openPanel(`tcall:${c.id}`, {
    title: c.description,
    sub: html`${full(c.started_at)} · ${dur(c.duration_s)}`,
    body: html`
      <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">${outcomeBadge(c.outcome)}
        ${c.source === 'demo' ? html`<span class="badge warn">Demo</span>` : ''}</div>
      <dl class="stat-row">
        <div><dt>Length</dt><dd>${dur(c.duration_s)}</dd></div>
        <div><dt>Billed</dt><dd>${c.billable ? money(c.minute_charge) : 'No'}</dd></div>
        <div><dt>Ended</dt><dd>${c.ended_at ? dayTime(c.ended_at) : 'Live'}</dd></div>
      </dl>
      <section><h3>Your confirmations</h3><dl class="kv">
        <dt>Confirmations</dt><dd class="mono">${(c.confirmations || []).join(', ') || '–'}</dd>
        <dt>Travellers</dt><dd>${(c.travellers || []).join(', ') || '–'}</dd></dl></section>
      ${sharing ? html`<section><h3>Excerpt</h3>${excerptBlock(c)}</section>`
        : html`<section><h3>Excerpt</h3><p class="muted">${isPlatform()
          ? html`Excerpts are off for ${supplier(ctx.tenant).name}. Turn them on under <a href="#/p/sharing">Sharing</a>.`
          : html`The platform does not share call excerpts with ${supplier(ctx.tenant).name}.`}</p></section>`}`,
  });
}

export const calls = {
  title: 'Calls',
  sub: (ctx) => `Platform calls that mentioned or booked ${supplier(ctx.tenant).name}, ${rangeText()}`,
  render: (el, ctx) => {
    let sharing = false; // from the API's `excerpts` flag on each page load
    return listPage(el, ctx, {
    endpoint: `/tenant/${ctx.tenant}/calls`, noun: 'calls', search: null,
    filters: [{ key: 'booked', label: 'Calls', options: [['', 'Mentioned or booked'], ['1', 'Booked only']] }],
    extra: (f) => ({ booked: f.booked ? 'true' : '' }),
    summary: (data) => { sharing = !!data.excerpts; return html``; },
    open: (id, item) => { if (item) openTenantCall(item, ctx, sharing); },
    columns: [['Started'], ['What Dora did'], ['Outcome'], ['Confirmations'], ['Travellers'], ['Length', 'num'], ['Billed', 'num']],
    row: (c) => html`<tr class="clickable" tabindex="0" data-id="${c.id}"><td class="nowrap">${dayTime(c.started_at)}</td>
      <td>${c.description}</td><td>${outcomeBadge(c.outcome)}</td>
      <td class="mono">${(c.confirmations || []).join(', ') || html`<span class="muted">–</span>`}</td>
      <td>${(c.travellers || []).join(', ') || html`<span class="muted">–</span>`}</td>
      <td class="num">${dur(c.duration_s)}</td>
      <td class="num">${c.billable ? money(c.minute_charge) : html`<span class="muted">not billed</span>`}</td></tr>`,
    empty: ['No calls', 'Dora did not mention this tenant in this date range.', 'phone'],
    csv: { file: `${ctx.tenant}-calls.csv`, cols: ['started_at', 'duration_s', 'outcome', 'description', 'confirmations', 'travellers',
      'billable', 'minute_charge'].map((k) => ({ label: k, get: (r) => (Array.isArray(r[k]) ? r[k].join(' ') : r[k]) })) },
    });
  },
};
