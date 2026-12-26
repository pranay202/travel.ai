// Platform agent views. "Dora": her live configuration, conversation quality, latency distribution, tool health,
// the intent x outcome matrix and how she served each tenant. "Write actions": the prepare/commit audit trail behind
// every booking, change and cancellation (CONSTRAINTS #7). Data: GET /admin/api/platform/dora and /actions.
import { WS,
  api, html, raw, icon, n0, n1, pct, ms, dayTime, INTENT_LABEL, emptyState, rangeText, kindsLabel, $,
} from '../util.js';
import { histogram } from '../charts.js';
import { listPage } from '../list.js';

const OUTCOME_COLS = [
  ['booked', 'Booked'], ['changed', 'Changed'], ['cancelled', 'Cancelled'], ['answered', 'Answered'],
  ['transferred', 'Transferred'], ['abandoned', 'Abandoned'], ['failed', 'Failed'],
];
// One line per travel-core tool (packages/travel-core/travel_core/tools/definitions.py).
const TOOL_INFO = {
  find_booking: 'Verifies the caller: booking reference + full name',
  search_flights: 'Finds bookable flights and fares on a route',
  get_flight_status: 'On time, delayed or cancelled',
  search_rebooking_options: 'Alternatives for the verified booking',
  get_fare_rules: 'Change fees, refunds and baggage for the booking',
  prepare_booking: 'Quotes a new booking until the caller says yes',
  commit_booking: 'Makes the booking once and generates its reference',
  prepare_change: 'Quotes a flight change until the caller says yes',
  commit_change: 'Makes the change once (idempotent)',
  prepare_cancellation: 'Quotes the refund until the caller says yes',
  cancel_booking: 'Cancels once (idempotent)',
  lookup_policy: 'Searches company policy',
  request_human: 'Transfers the caller to a person',
};

export const dora = {
  get title() { return WS.agent; },
  sub: () => `The platform's voice agent: quality, tool health and the tenants she served, ${rangeText()}`,
  async render(el, ctx) {
    el.innerHTML = html`<div class="grid"><div class="skel skel-chart c-4"></div><div class="skel skel-chart c-8"></div></div>`.s;
    const d = await api('/platform/dora', {}, ctx.signal);
    const ov = { kpis: d.kpis };
    const w = d.workspace;
    const m = d.misc;
    const toolMax = Math.max(1, ...d.tools.map((t) => t.n));
    const cell = Object.fromEntries(d.matrix.map((r) => [`${r.intent}:${r.outcome}`, r.n]));
    const rowTotal = (i) => OUTCOME_COLS.reduce((s, [o]) => s + (cell[`${i}:${o}`] || 0), 0);
    const intents = Object.keys(INTENT_LABEL).filter((i) => rowTotal(i));
    const cellMax = Math.max(1, ...d.matrix.map((r) => r.n));

    el.innerHTML = html`
      <div class="grid">
        <section class="card c-4">
          <div class="card-h"><svg class="dora-avatar lg" aria-hidden="true"><use href="#dora"/></svg><div class="grow"><h2>${w.agent}, live configuration</h2><p>What callers hear on the platform line</p></div><span class="badge good">${icon('check')}Published</span></div>
          <div class="card-b">
            <blockquote style="margin:0 0 16px;padding:12px 14px;border-left:3px solid var(--brand);background:var(--surface-2);border-radius:0 8px 8px 0;font-size:14px">“${w.greeting}”</blockquote>
            <dl class="kv">
              <dt>Voice</dt><dd class="mono">${w.voice}</dd>
              <dt>Speech to text</dt><dd>${w.stt}</dd>
              <dt>Language model</dt><dd>${w.llm}</dd>
              <dt>Call cap</dt><dd>${Math.round(w.max_call_seconds / 60)} min per call, ${w.max_concurrent_calls} at once</dd>
              <dt>Writes</dt><dd>Read back, spoken “yes”, then commit once</dd>
              <dt>Account</dt><dd class="mono">${w.tenant_id}</dd>
              <dt>Number</dt><dd class="mono">${(w.numbers || []).join(', ') || '–'}</dd>
            </dl>
          </div>
          <div class="card-f muted">Read from the platform account and <code class="code">voice/settings.py</code>, as the gateway runs them.</div>
        </section>

        <section class="card c-8">
          <div class="card-h"><div><h2>Response latency</h2><p>End of caller speech to ${WS.agent}'s first audio, every agent turn. Under 1 s feels like a person.</p></div></div>
          <div class="card-b">
            <dl class="stat-row" style="margin-bottom:14px">
              <div><dt>p50</dt><dd>${ms(ov.kpis.p50_ms)}</dd></div>
              <div><dt>p95</dt><dd>${ms(ov.kpis.p95_ms)}</dd></div>
              <div><dt>Turns per call</dt><dd>${n1(m.turns_per_call)}</dd></div>
              <div><dt>Calls with barge-in</dt><dd>${pct(m.barge_share)}</dd></div>
            </dl>
            <div class="chart" id="lat-hist"></div>
          </div>
        </section>

        <section class="card c-7">
          <div class="card-h"><div><h2>Tool health</h2><p>Tool calls ${WS.agent} made through the tool gateway</p></div></div>
          <div class="card-b flush"><div class="table-wrap"><table>
            <thead><tr><th>Tool</th><th>Volume</th><th class="num">Calls</th><th class="num">Errors</th><th class="num">Avg</th><th class="num">p95</th></tr></thead>
            <tbody>${d.tools.length ? d.tools.map((t) => {
              const er = t.errors / t.n;
              return html`<tr><td><code class="mono">${t.name}</code><span class="sub">${TOOL_INFO[t.name] || ''}</span></td>
                <td style="min-width:120px"><span class="load"><span class="track"><span class="fill" style="width:${raw(((t.n / toolMax) * 100).toFixed(1))}%"></span></span></span></td>
                <td class="num">${n0(t.n)}</td>
                <td class="num">${er > 0.04 ? html`<span class="badge bad">${icon('alert')}${pct(er, 1)}</span>` : er > 0.02 ? html`<span class="badge warn">${pct(er, 1)}</span>` : html`<span class="badge good">${pct(er, 1)}</span>`}</td>
                <td class="num">${ms(t.avg_ms)}</td><td class="num">${ms(t.p95_ms)}</td></tr>`;
            }) : html`<tr><td colspan="6">${emptyState('No tool calls yet', `Tools appear once ${WS.agent} handles a call.`, 'tool')}</td></tr>`}</tbody></table></div></div>
        </section>

        <section class="card c-5">
          <div class="card-h"><div><h2>Caller mood</h2><p>Sentiment at the end of the call</p></div></div>
          <div class="card-b">
            <div class="mixbar" role="img" aria-label="Sentiment shares">
              <i style="--c:var(--s1);flex:${raw(m.positive || 0)}" title="Positive"></i>
              <i style="--c:var(--surface-3);flex:${raw(1 - (m.positive || 0) - (m.negative || 0))}" title="Neutral"></i>
              <i style="--c:var(--s5);flex:${raw(m.negative || 0)}" title="Negative"></i></div>
            <ul class="mixlist">
              <li><span class="lbl"><i class="sw" style="--c:var(--s1)"></i>Positive</span><span></span><span class="pct">${pct(m.positive)}</span></li>
              <li><span class="lbl"><i class="sw" style="--c:var(--surface-3)"></i>Neutral</span><span></span><span class="pct">${pct(1 - (m.positive || 0) - (m.negative || 0))}</span></li>
              <li><span class="lbl"><i class="sw" style="--c:var(--s5)"></i>Negative</span><span></span><span class="pct">${pct(m.negative)}</span></li>
            </ul>
          </div>
          <div class="card-f"><a href="#/p/calls?outcome=transferred">Read transferred calls ${icon('right')}</a></div>
        </section>

        <section class="card c-12">
          <div class="card-h"><div><h2>Tenants served</h2><p>Calls where ${WS.agent} searched or quoted a tenant's services, and calls where she booked, changed or cancelled with it</p></div></div>
          <div class="card-b flush"><div class="table-wrap"><table>
            <thead><tr><th>Tenant</th><th>Services</th><th class="num">Calls mentioning</th><th class="num">Calls booking</th><th class="num">Conversion</th></tr></thead>
            <tbody>${d.by_tenant.map((t) => html`<tr class="clickable" tabindex="0" data-tenant="${t.tenant}">
              <td><b>${t.name}</b></td><td>${kindsLabel(t.kinds)}</td><td class="num">${n0(t.calls)}</td>
              <td class="num">${n0(t.bookings)}</td><td class="num">${pct(t.conversion, 1)}</td></tr>`)}</tbody></table></div></div>
        </section>

        <section class="card c-12">
          <div class="card-h"><div><h2>Intent by outcome</h2><p>Where each kind of call ends up. Darker cells hold more calls; click a row to open those calls.</p></div></div>
          <div class="card-b flush"><div class="table-wrap"><table>
            <thead><tr><th>Intent</th>${OUTCOME_COLS.map(([, l]) => html`<th class="num">${l}</th>`)}<th class="num">Total</th><th class="num">Resolved</th></tr></thead>
            <tbody>${intents.map((i) => {
              const tot = rowTotal(i);
              const res = ['booked', 'changed', 'cancelled', 'answered'].reduce((s, o) => s + (cell[`${i}:${o}`] || 0), 0);
              return html`<tr class="clickable" tabindex="0" data-intent="${i}"><td class="nowrap">${INTENT_LABEL[i]}</td>
                ${OUTCOME_COLS.map(([o]) => {
                  const n = cell[`${i}:${o}`] || 0;
                  const mix = n ? Math.round(8 + (n / cellMax) * 62) : 0;
                  return html`<td class="num" style="${raw(n ? `background:color-mix(in oklab, var(--s1) ${mix}%, var(--surface));${mix > 45 ? 'color:#fff;font-weight:600' : ''}` : 'color:var(--muted)')}">${n ? n0(n) : '·'}</td>`;
                })}<td class="num"><b>${n0(tot)}</b></td><td class="num">${pct(res / tot)}</td></tr>`;
            })}</tbody></table></div></div>
        </section>
      </div>`.s;

    histogram($('#lat-hist', el), d.latency_hist, [
      { label: `p50 ${ms(ov.kpis.p50_ms)}`, value: ov.kpis.p50_ms },
      { label: `p95 ${ms(ov.kpis.p95_ms)}`, value: ov.kpis.p95_ms },
    ], { label: 'Distribution of agent response latency' });
    el.querySelectorAll('tr[data-intent]').forEach((tr) => {
      const go = () => ctx.go(`#/p/calls?intent=${tr.dataset.intent}`);
      tr.addEventListener('click', go);
      tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    });
    el.querySelectorAll('tr[data-tenant]').forEach((tr) => {
      const go = () => ctx.go(`#/p/calls?tenant=${tr.dataset.tenant}`);
      tr.addEventListener('click', go);
      tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
    });
  },
};

const ACTION_LABEL = { book: 'New trip', change: 'Change', cancel: 'Cancellation' };
const STATUS_BADGE = {
  committed: html`<span class="badge good">${icon('check')}Committed</span>`,
  expired: html`<span class="badge warn">${icon('clock')}Expired</span>`,
  pending: html`<span class="badge brand">${icon('clock')}Waiting for yes</span>`,
  superseded: html`<span class="badge outline">Superseded</span>`,
};

export const actions = {
  title: 'Write actions',
  sub: () => `Every booking, change and cancellation ${WS.agent} prepared ${rangeText()}, and whether the caller confirmed it`,
  render: (el, ctx) => listPage(el, ctx, {
    endpoint: '/platform/actions', noun: 'actions', search: null,
    summary: (d) => {
      const c = d.counts;
      const total = (c.committed || 0) + (c.expired || 0) + (c.pending || 0);
      return html`<div class="notice brand">${icon('shield')}<span>${WS.agent} never books or changes anything in one step. She calls a
        <code>prepare_*</code> tool, reads the details back, and only after a spoken “yes” calls the matching commit tool, which
        runs at most once. A quote nobody confirms expires after 10 minutes; a newer quote supersedes it.</span></div>
        <dl class="stat-row"><div><dt>Committed</dt><dd>${n0(c.committed || 0)}</dd></div>
        <div><dt>Expired unconfirmed</dt><dd>${n0(c.expired || 0)}</dd></div><div><dt>Waiting for yes</dt><dd>${n0(c.pending || 0)}</dd></div>
        <div><dt>Confirmation rate</dt><dd>${pct(total ? (c.committed || 0) / total : null)}</dd></div></dl>`;
    },
    columns: [['Prepared'], ['Action'], ['Customer'], ['Trip'], ['Status'], ['Call']],
    row: (a) => html`<tr><td class="nowrap">${dayTime(a.created_at)}</td><td>${ACTION_LABEL[a.action] || a.action}${a.items ? html`<span class="sub">${n0(a.items)} items</span>` : ''}</td>
      <td>${a.customer_id ? html`<a href="#/p/customers/${a.customer_id}">${a.customer_name}</a>` : '–'}</td>
      <td class="mono">${a.reference || '–'}</td><td>${STATUS_BADGE[a.status] || a.status}</td>
      <td><a class="btn btn-sm btn-ghost" href="#/p/calls/${a.call_id}">Open ${icon('right')}</a></td></tr>`,
    empty: ['No write actions', 'Bookings, changes and cancellations show up here.', 'shield'],
  }),
};
