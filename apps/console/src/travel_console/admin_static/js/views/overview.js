// Overview: KPI tiles (with deltas against the previous period of the same length), volume by outcome, outcome
// mix, calling hours, intents, calls needing attention, recent calls, routes the agent sold and flights running out of seats.
// Data: GET /admin/api/overview?days=N (admin_api.overview).
import { WS,
  api, html, raw, icon, n0, pct, moneyShort, money, dur, ms, usd, day, weekday, time, ago, GROUPS, INTENT_LABEL,
  outcomeBadge, delta, emptyState, initials, personColor, $,
} from '../util.js';
import { stackedBars, sparkline, heatmap } from '../charts.js';

export const title = 'Overview';
export const sub = (ctx) => `How ${WS.agent} handled ${WS.name} callers over the last ${ctx.days} days`;

function skeleton() {
  return html`<div class="kpis">${Array.from({ length: 8 }, () => html`<div class="skel skel-card"></div>`)}</div>
    <div class="grid"><div class="skel skel-chart c-8"></div><div class="skel skel-chart c-4"></div></div>`;
}

const KPIS = [
  { key: 'calls', label: 'Calls handled', icon: 'phone', value: (k) => n0(k.calls), feature: true, good: 'up' },
  { key: 'containment', label: 'Resolved by the agent', icon: 'check', value: (k) => pct(k.containment, 1), good: 'up', abs: true },
  { key: 'conversion', label: 'Booking conversion', icon: 'ticket', value: (k) => pct(k.conversion, 1), good: 'up', abs: true },
  { key: 'revenue', label: 'Revenue booked', icon: 'chart', value: (k) => moneyShort(k.revenue), good: 'up',
    sub: (k) => `${n0(k.bookings)} bookings` },
  { key: 'aht_s', label: 'Avg handle time', icon: 'clock', value: (k) => dur(k.aht_s), good: 'down' },
  { key: 'p50_ms', label: 'Response latency, p50', icon: 'wave', value: (k) => ms(k.p50_ms), good: 'down',
    sub: (k) => `p95 ${ms(k.p95_ms)}` },
  { key: 'transfer_rate', label: 'Transferred to desk', icon: 'users', value: (k) => pct(k.transfer_rate, 1), good: 'down', abs: true },
  { key: 'cost_per_call', label: 'Cost per call, est.', icon: 'db', value: (k) => usd(k.cost_per_call), good: 'down' },
];

function kpiTile(def, k, prev, days) {
  const d = def.abs
    ? delta(k[def.key], prev[def.key], { goodWhen: def.good, relative: false, fmt: (x) => `${Math.abs(x * 100).toFixed(1)} pts` })
    : delta(k[def.key], prev[def.key], { goodWhen: def.good });
  return html`<article class="card kpi ${def.feature ? 'feature' : ''}">
    <span class="kpi-label">${icon(def.icon)}${def.label}</span>
    <span class="kpi-value">${def.value(k)}${def.sub ? html`<small>${def.sub(k)}</small>` : ''}</span>
    <div class="kpi-foot">
      <span class="kpi-cmp">${d}<span class="delta-note">vs previous ${days} days</span></span>
      <span class="spark" data-spark="${def.key}"></span>
    </div>
  </article>`;
}

function callItem(c) {
  const who = c.customer_name || c.caller_masked || 'Unverified caller';
  return html`<li><a class="item" href="#/calls/${c.id}">
    ${c.customer_name
      ? html`<span class="avatar" style="--c:${raw(personColor(c.customer_name))}" aria-hidden="true">${initials(c.customer_name)}</span>`
      : html`<span class="avatar anon" aria-hidden="true">?</span>`}
    <span class="grow"><span class="t1">${who}</span>
      <span class="t2">${c.summary || INTENT_LABEL[c.intent] || 'Call'} · ${dur(c.duration_s)} · ${ago(c.started_at)}</span></span>
    <span class="end">${outcomeBadge(c.outcome)}</span>
  </a></li>`;
}

export async function render(el, ctx) {
  el.innerHTML = skeleton().s;
  const d = await api('/overview', { days: ctx.days }, ctx.signal);
  const k = d.kpis;
  const totals = Object.fromEntries(GROUPS.map((g) => [g.key, d.series.reduce((s, x) => s + (x[g.key] || 0), 0)]));
  const totalCalls = k.calls || 0;
  const demo = d.recent.some((c) => c.source === 'demo');

  const intentMax = Math.max(1, ...d.intents.map((i) => i.n));
  const heatMax = Math.max(1, ...d.heatmap.map((c) => c.n));
  const busiest = d.heatmap.reduce((a, c) => (c.n > (a?.n || 0) ? c : a), null);
  const DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

  el.innerHTML = html`
    ${demo ? html`<div class="notice">${icon('alert')}<span><strong>Demo data.</strong> Some calls shown here come from
      <code>travel-core seed --history</code>; live calls are added as the voice gateway takes them. Reset without the
      demo history with <code>uv run travel-core seed</code>.</span></div>` : ''}

    ${d.live.length ? html`<section class="card" aria-label="Live calls"><div class="card-h"><div><h2>On a call now</h2>
      <p>${d.live.length} live conversation${d.live.length > 1 ? 's' : ''}</p></div></div>
      <ul class="list card-b flush">${d.live.map(callItem)}</ul></section>` : ''}

    <section class="kpis" aria-label="Key metrics">${KPIS.map((def) => kpiTile(def, k, d.prev, ctx.days))}</section>

    <div class="grid">
      <section class="card c-8">
        <div class="card-h">
          <div><h2>Calls by outcome</h2><p>Daily volume, ${day(d.series[0]?.day)} to ${day(d.series.at(-1)?.day)}. Click a day to open its calls.</p></div>
          <button class="btn btn-sm btn-ghost" type="button" id="vol-toggle" aria-pressed="false">${icon('table')}Table</button>
        </div>
        <div class="card-b">
          <div class="legend" style="margin-bottom:10px">${GROUPS.map((g) => html`<span><i class="sw" style="--c:${raw(g.color)}"></i>${g.label}</span>`)}</div>
          <div class="chart" id="vol-chart"></div>
          <div class="table-wrap" id="vol-table" hidden></div>
        </div>
      </section>

      <section class="card c-4">
        <div class="card-h"><div><h2>Outcome mix</h2><p>${n0(totalCalls)} calls in the period</p></div></div>
        <div class="card-b">
          <div class="mixbar" role="img" aria-label="Outcome shares">${GROUPS.map((g) => (totals[g.key] ? html`<i style="--c:${raw(g.color)};flex:${totals[g.key]}" title="${g.label}"></i>` : ''))}</div>
          <ul class="mixlist">${GROUPS.map((g) => html`<li>
            <span class="lbl"><i class="sw" style="--c:${raw(g.color)}"></i>${g.label}</span>
            <span class="cnt">${n0(totals[g.key])}</span>
            <span class="pct">${pct(totalCalls ? totals[g.key] / totalCalls : null)}</span></li>`)}</ul>
        </div>
        <div class="card-f"><a href="#/calls?outcome=transferred">Review transferred calls ${icon('right')}</a></div>
      </section>

      <section class="card c-7">
        <div class="card-h"><div><h2>When people call</h2>
          <p>${busiest ? `Busiest: ${DOW[busiest.dow - 1]} ${String(busiest.hour).padStart(2, '0')}:00, ${busiest.n} calls. ` : ''}Hours in IST.</p></div>
          <span class="ramp" aria-hidden="true">Fewer${[12, 40, 70, 100].map((m) => html`<i style="background:color-mix(in oklab, var(--s1) ${m}%, var(--surface))"></i>`)}More</span>
        </div>
        <div class="card-b"><div class="chart" id="heat"></div></div>
      </section>

      <section class="card c-5">
        <div class="card-h"><div><h2>What callers want</h2><p>Calls by intent; the dark part was resolved by ${WS.agent}</p></div></div>
        <div class="card-b">
          ${d.intents.length ? html`<ul class="hbars">${d.intents.map((i) => html`<li>
            <a href="#/calls?intent=${i.intent}">${INTENT_LABEL[i.intent] || i.intent}</a>
            <span class="track" title="${n0(i.resolved)} of ${n0(i.n)} resolved">
              <span class="fill" style="width:${raw(((i.resolved / intentMax) * 100).toFixed(2))}%"></span>
              <span class="fill rest" style="width:${raw((((i.n - i.resolved) / intentMax) * 100).toFixed(2))}%"></span>
            </span>
            <span class="val"><b>${n0(i.n)}</b> · ${pct(i.resolved / i.n)}</span></li>`)}</ul>` : emptyState('No calls yet', 'Intents appear after the first call.')}
        </div>
      </section>

      <section class="card c-7">
        <div class="card-h"><div><h2>Recent calls</h2><p>Latest conversations across every line</p></div>
          <a class="btn btn-sm" href="#/calls">All calls ${icon('right')}</a></div>
        <ul class="list card-b flush">${d.recent.length ? d.recent.map(callItem) : html`<li>${emptyState('No calls yet', `Calls appear here as soon as ${WS.agent} answers one.`, 'phone')}</li>`}</ul>
      </section>

      <section class="card c-5">
        <div class="card-h"><div><h2>Needs a look</h2><p>Failed, transferred or unhappy calls, last 48 hours</p></div></div>
        <ul class="list card-b flush">${d.attention.length ? d.attention.map(callItem) : html`<li>${emptyState('All clear', 'No failed or unhappy calls in the last 48 hours.', 'check')}</li>`}</ul>
      </section>

      <section class="card c-6">
        <div class="card-h"><div><h2>Routes ${WS.agent} sold</h2><p>Bookings made on calls in the period</p></div>
          <a class="btn btn-sm" href="#/bookings?channel=agent">Bookings ${icon('right')}</a></div>
        <div class="card-b flush">
          ${d.routes.length ? html`<div class="table-wrap"><table><thead><tr><th>Route</th><th class="num">Bookings</th><th class="num">Revenue</th><th class="num">Avg fare</th></tr></thead>
          <tbody>${d.routes.map((r) => html`<tr><td><span class="route">${r.origin}${icon('right')}${r.destination}</span></td>
            <td class="num">${n0(r.n)}</td><td class="num">${money(r.revenue)}</td><td class="num">${money(r.revenue / r.n)}</td></tr>`)}</tbody></table></div>`
            : emptyState('No bookings on calls yet', `Routes show up after ${WS.agent} books a seat.`, 'ticket')}
        </div>
      </section>

      <section class="card c-6">
        <div class="card-h"><div><h2>Seats running out</h2><p>Departures in the next 7 days with 3 seats or fewer</p></div>
          <a class="btn btn-sm" href="#/flights">Flights ${icon('right')}</a></div>
        <div class="card-b flush">
          ${d.low_seats.length ? html`<div class="table-wrap"><table><thead><tr><th>Flight</th><th>Departs</th><th class="num">Booked</th><th class="num">Seats left</th></tr></thead>
          <tbody>${d.low_seats.map((f) => html`<tr><td><span class="mono">${f.flight_number}</span> <span class="route">${f.origin}${icon('right')}${f.destination}</span></td>
            <td class="nowrap">${weekday(f.departs_at)}, ${time(f.departs_at)}</td><td class="num">${n0(f.booked)}</td>
            <td class="num">${f.seats_left === 0 ? html`<span class="badge bad">Sold out</span>` : html`<span class="badge warn">${f.seats_left} left</span>`}</td></tr>`)}</tbody></table></div>`
            : emptyState('Plenty of seats', 'No departure this week is close to full.', 'plane')}
        </div>
      </section>
    </div>`.s;

  // Charts and sparklines draw after the markup exists (they measure their containers).
  const series = d.series.map((x) => ({ ...x, label: weekday(x.day), short: day(x.day) }));
  stackedBars($('#vol-chart', el), series, GROUPS, {
    label: `Daily calls by outcome over ${ctx.days} days`,
    onBar: (i) => ctx.go(`#/calls?days=${ctx.days}&on=${series[i].day}`),
  });
  heatmap($('#heat', el), d.heatmap, { label: `Calls by weekday and hour, peak ${heatMax}` });
  for (const def of KPIS) {
    const spot = el.querySelector(`[data-spark="${def.key}"]`);
    if (spot) sparkline(spot, d.series.map((x) => (x.calls ? x[def.key] : null)));
  }

  // Accessible table view of the volume chart.
  const toggle = $('#vol-toggle', el);
  toggle.addEventListener('click', () => {
    const on = toggle.getAttribute('aria-pressed') !== 'true';
    toggle.setAttribute('aria-pressed', String(on));
    toggle.innerHTML = html`${icon(on ? 'chart' : 'table')}${on ? 'Chart' : 'Table'}`.s;
    $('#vol-chart', el).hidden = on;
    const t = $('#vol-table', el);
    t.hidden = !on;
    if (on && !t.innerHTML) {
      t.innerHTML = html`<table><thead><tr><th>Day</th>${GROUPS.map((g) => html`<th class="num">${g.label}</th>`)}<th class="num">Total</th></tr></thead>
        <tbody>${series.slice().reverse().map((x) => html`<tr><td class="nowrap">${x.label}</td>${GROUPS.map((g) => html`<td class="num">${n0(x[g.key])}</td>`)}<td class="num"><b>${n0(x.calls)}</b></td></tr>`)}</tbody></table>`.s;
    }
  });
}
