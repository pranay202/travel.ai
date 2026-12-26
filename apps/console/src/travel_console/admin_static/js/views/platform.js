// Platform workspace: Overview (the platform's own P&L, the average tenant P&L, tenants snapshot, live and
// attention calls) and Tenants (one row per supplier). Data: GET /admin/api/platform/overview | /tenants.
// Money rules: BUSINESS.md "Platform money rules" (computed on the server, console_app money.py).
import {
  WS, api, apiPut, html, raw, icon, n0, pct, money, moneyShort, dur, ago, day, weekday, INTENT_LABEL, outcomeBadge,
  delta, emptyState, initials, personColor, rangeText, kindsLabel, toast, $,
} from '../util.js';
import { listPage } from '../list.js';
import { pnlChart } from '../charts.js';

const TILES = [
  { key: 'income', label: 'Platform income', icon: 'chart', fmt: moneyShort, feature: true,
    sub: (t) => `plan ${moneyShort(t.plan_fees)} · minutes ${moneyShort(t.minute_charges)} · fees ${moneyShort(t.service_fees)}` },
  { key: 'cost', label: 'Platform cost', icon: 'db', fmt: moneyShort, good: 'down', sub: () => 'voice: Twilio + Deepgram, at ₹85/USD' },
  { key: 'profit', label: 'Platform profit', icon: 'up', fmt: moneyShort },
  { key: 'margin', label: 'Margin', icon: 'chart', fmt: (v) => pct(v, 1), abs: true },
  { key: 'calls', label: 'Calls', icon: 'phone', fmt: n0 },
  { key: 'bookings', label: 'Trips booked', icon: 'ticket', fmt: n0 },
  { key: 'sales', label: 'Trip sales value', icon: 'users', fmt: moneyShort, sub: () => 'items + service fees, collected for tenants' },
];

export function tile(def, t, prev) {
  const d = def.abs
    ? delta(t[def.key], prev[def.key], { goodWhen: def.good || 'up', relative: false, fmt: (x) => `${Math.abs(x * 100).toFixed(1)} pts` })
    : delta(t[def.key], prev[def.key], { goodWhen: def.good || 'up' });
  return html`<article class="card kpi ${def.feature ? 'feature' : ''}">
    <span class="kpi-label">${icon(def.icon)}${def.label}</span>
    <span class="kpi-value">${def.fmt(t[def.key])}${def.sub ? html`<small>${def.sub(t)}</small>` : ''}</span>
    <div class="kpi-foot"><span class="kpi-cmp">${prev && Object.keys(prev).length ? html`${d}<span class="delta-note">vs the period before</span>` : html`<span class="delta-note">All time</span>`}</span></div>
  </article>`;
}

export function pnlLegend(costLabel = 'Cost') {
  return html`<div class="legend" style="margin-bottom:10px"><span><i class="sw" style="--c:var(--s1)"></i>Income</span>
    <span><i class="sw" style="--c:var(--s4)"></i>${costLabel}</span><span><i class="sw line" style="--c:var(--ink)"></i>Profit</span></div>`;
}

export const daySeries = (series) => series.map((x) => ({ ...x, label: weekday(x.day), short: day(x.day) }));

function callItem(c) {
  const who = c.customer_name || c.caller_masked || 'Unverified caller';
  return html`<li><a class="item" href="#/p/calls/${c.id}">
    ${c.customer_name
      ? html`<span class="avatar" style="--c:${raw(personColor(c.customer_name))}" aria-hidden="true">${initials(c.customer_name)}</span>`
      : html`<span class="avatar anon" aria-hidden="true">?</span>`}
    <span class="grow"><span class="t1">${who}</span>
      <span class="t2">${c.summary || INTENT_LABEL[c.intent] || 'Call'} · ${dur(c.duration_s)} · ${ago(c.started_at)}</span></span>
    <span class="end">${outcomeBadge(c.outcome)}</span>
  </a></li>`;
}

export const overview = {
  title: 'Overview',
  sub: () => `The platform's P&L and Dora's calls for ${rangeText()}`,
  async render(el, ctx) {
    el.innerHTML = html`<div class="kpis">${Array.from({ length: 7 }, () => html`<div class="skel skel-card"></div>`)}</div>
      <div class="grid"><div class="skel skel-chart c-12"></div></div>`.s;
    const d = await api('/platform/overview', {}, ctx.signal);
    const t = d.tiles;
    const demo = [...d.live, ...d.attention].some((c) => c.source === 'demo') || t.calls > 200;
    el.innerHTML = html`
      ${demo ? html`<div class="notice">${icon('alert')}<span><strong>Demo data.</strong> Older calls and trips come from
        <code>travel-core seed --history</code>; live calls are added as Dora takes them.</span></div>` : ''}
      ${d.live.length ? html`<section class="card" aria-label="Live calls"><div class="card-h"><div><h2>On a call now</h2>
        <p>${d.live.length} live conversation${d.live.length > 1 ? 's' : ''}</p></div></div>
        <ul class="list card-b flush">${d.live.map(callItem)}</ul></section>` : ''}

      <section class="kpis" aria-label="Platform money">${TILES.map((def) => tile(def, t, d.prev))}</section>

      <div class="grid">
        <section class="card c-12">
          <div class="card-h"><div><h2>Platform P&amp;L</h2><p>Income (plan fees + per-minute charges + service fees) against voice cost, per day. Click a day to open its calls.</p></div></div>
          <div class="card-b">${pnlLegend('Voice cost')}<div class="chart" id="pnl-chart"></div></div>
        </section>
        <section class="card c-12">
          <div class="card-h"><div><h2>Average tenant P&amp;L</h2><p>Per day, the mean over ${n0(d.tenants.length)} tenants of what they keep from reservations against what they pay the platform (₹999 a month + ₹12 a billed minute).</p></div></div>
          <div class="card-b">${pnlLegend('Platform fees')}<div class="chart" id="avg-chart"></div></div>
        </section>

        <section class="card c-7">
          <div class="card-h"><div><h2>Tenants</h2><p>${rangeText()[0].toUpperCase()}${rangeText().slice(1)}</p></div>
            <a class="btn btn-sm" href="#/p/tenants">All tenants ${icon('right')}</a></div>
          <div class="card-b flush"><div class="table-wrap"><table>
            <thead><tr><th>Tenant</th><th class="num">Income</th><th class="num">Fees paid</th><th class="num">Profit</th><th class="num">Calls</th><th class="num">Booked</th></tr></thead>
            <tbody>${d.tenants.map((x) => html`<tr class="clickable" tabindex="0" data-href="#/t/${x.tenant_id}/overview">
              <td><b>${x.name}</b><span class="sub">${kindsLabel(x.kinds)}</span></td>
              <td class="num">${money(x.income)}</td><td class="num">${money(x.cost)}</td>
              <td class="num ${x.profit < 0 ? 'neg' : ''}">${money(x.profit)}</td>
              <td class="num">${n0(x.calls_mentioning)}</td><td class="num">${n0(x.calls_booking)}</td></tr>`)}</tbody>
          </table></div></div>
        </section>

        <section class="card c-5">
          <div class="card-h"><div><h2>Needs a look</h2><p>Failed, transferred or unhappy calls, last 48 hours</p></div></div>
          <ul class="list card-b flush">${d.attention.length ? d.attention.map(callItem) : html`<li>${emptyState('All clear', 'No failed or unhappy calls in the last 48 hours.', 'check')}</li>`}</ul>
        </section>
      </div>`.s;

    const series = daySeries(d.series);
    pnlChart($('#pnl-chart', el), series, {
      fmt: moneyShort, label: 'Platform income, voice cost and profit by day',
      onBar: (i) => ctx.go(`#/p/calls?from=${series[i].day}&to=${series[i].day}`),
    });
    pnlChart($('#avg-chart', el), daySeries(d.tenant_avg), { fmt: moneyShort, label: 'Average tenant income, fees and profit by day' });
    el.querySelectorAll('tr[data-href]').forEach((tr) => {
      tr.addEventListener('click', () => ctx.go(tr.dataset.href));
      tr.addEventListener('keydown', (e) => { if (e.key === 'Enter') ctx.go(tr.dataset.href); });
    });
  },
};

// Sharing (spec RBAC §2): one switch per supplier for redacted call excerpts. Off by default. On applies to calls
// that end from now on; off deletes every excerpt already copied into that supplier's rows (the server purges in
// the supplier's own transaction and returns how many), so turning off asks first. Data: GET/PUT /platform/sharing.
function sharingRow(x, kinds) {
  return html`<li class="share-row" data-id="${x.tenant_id}">
    <div class="grow"><span class="t1">${x.name}</span>
      <span class="t2">${kindsLabel(kinds)} · ${x.share_excerpts ? 'sharing excerpts of new calls' : 'not sharing'}${x.updated_at ? html` · changed ${ago(x.updated_at)}` : ''}</span></div>
    <button class="switch" type="button" role="switch" aria-checked="${x.share_excerpts ? 'true' : 'false'}"
      aria-label="Share call excerpts with ${x.name}"><span class="knob" aria-hidden="true"></span></button>
    <div class="share-confirm" hidden role="group" aria-label="Confirm turning off excerpts for ${x.name}">
      ${icon('alert')}<span>Turn off sharing with <b>${x.name}</b>? Every excerpt already shared with them is deleted. This cannot be undone.</span>
      <span class="share-confirm-btns"><button class="btn btn-sm" type="button" data-keep>Keep sharing</button>
      <button class="btn btn-sm btn-danger" type="button" data-off>Turn off and delete</button></span></div>
  </li>`;
}

export const sharing = {
  title: 'Sharing',
  sub: () => 'What each tenant may see of the calls that touched its services',
  usesPeriod: false,
  async render(el, ctx) {
    el.innerHTML = html`<div class="skel skel-chart"></div>`.s;
    const d = await api('/platform/sharing', { from: '', to: '' }, ctx.signal);
    const kinds = Object.fromEntries(WS.suppliers.map((s) => [s.tenant_id, s.kinds]));
    el.innerHTML = html`
      <div class="notice brand">${icon('shield')}<span>Tenants always see the date, length, outcome, their confirmations and
        traveller names of calls that mentioned them. With sharing on, they also see a short <strong>redacted excerpt</strong>:
        the caller's line just before ${WS.agent} reached their service and ${WS.agent}'s reply after it, at most 12 lines.
        Emails, phone and card numbers are masked, and lines near a traveller giving contact details are left out.</span></div>
      <section class="card"><div class="card-h"><div><h2>Call excerpts</h2>
        <p>Off by default. Turning on applies to calls that end from now on.</p></div></div>
        <ul class="list card-b flush" id="share-list">${d.items.length ? d.items.map((x) => sharingRow(x, kinds[x.tenant_id]))
          : html`<li>${emptyState('No tenants', 'The platform sells for no suppliers yet.', 'users')}</li>`}</ul></section>`.s;

    const list = $('#share-list', el);
    async function set(li, on) {
      const sw = $('.switch', li);
      sw.disabled = true;
      try {
        const res = await apiPut(`/platform/sharing/${encodeURIComponent(li.dataset.id)}`, { share_excerpts: on });
        const item = d.items.find((x) => x.tenant_id === li.dataset.id);
        Object.assign(item, { share_excerpts: res.share_excerpts, updated_at: new Date().toISOString() });
        li.outerHTML = sharingRow(item, kinds[item.tenant_id]).s;
        $(`.share-row[data-id="${CSS.escape(item.tenant_id)}"] .switch`, list)?.focus();
        toast(on ? `Sharing excerpts with ${item.name} for new calls.`
          : `Sharing with ${item.name} is off. ${n0(res.purged)} excerpt${res.purged === 1 ? '' : 's'} deleted.`);
      } catch (err) {
        sw.disabled = false;
        if (err.status !== 401) toast(err.message);
      }
    }
    list.addEventListener('click', (e) => {
      const li = e.target.closest('.share-row');
      if (!li) return;
      const confirmBox = $('.share-confirm', li);
      if (e.target.closest('.switch')) {
        const on = $('.switch', li).getAttribute('aria-checked') === 'true';
        if (!on) { set(li, true); return; }
        confirmBox.hidden = false; // turning off deletes shared text: ask first
        $('[data-keep]', li).focus();
      } else if (e.target.closest('[data-keep]')) {
        confirmBox.hidden = true;
        $('.switch', li).focus();
      } else if (e.target.closest('[data-off]')) {
        set(li, false);
      }
    });
  },
};

export const tenants = {
  title: 'Tenants',
  sub: () => `What each tenant earned, paid the platform and got from Dora, ${rangeText()}`,
  render: (el, ctx) => listPage(el, ctx, {
    endpoint: '/platform/tenants', noun: 'tenants', search: null,
    columns: [['Tenant'], ['Services'], ['Plan fee', 'num'], ['Billed minutes', 'num'], ['Minute charges', 'num'],
      ['Income', 'num'], ['Profit', 'num'], ['Calls mentioning', 'num'], ['Calls booking', 'num'], ['Reservations', 'num']],
    row: (x) => html`<tr class="clickable" tabindex="0" data-id="${x.tenant_id}">
      <td><b>${x.name}</b><span class="sub mono">${x.tenant_id}</span></td><td>${kindsLabel(x.kinds)}</td>
      <td class="num">${money(x.plan_fee)}</td><td class="num">${n0(x.billed_minutes)}</td>
      <td class="num">${money(x.minute_charges)}</td><td class="num">${money(x.income)}</td>
      <td class="num ${x.profit < 0 ? 'neg' : ''}">${money(x.profit)}</td>
      <td class="num">${n0(x.calls_mentioning)}</td><td class="num">${n0(x.calls_booking)}</td><td class="num">${n0(x.reservations)}</td></tr>`,
    open: (id) => ctx.go(`#/t/${id}/overview`),
    csv: { file: 'tenants.csv', cols: ['tenant_id', 'name', 'plan_fee', 'billed_minutes', 'minute_charges', 'income', 'profit',
      'calls_mentioning', 'calls_booking', 'reservations'].map((k) => ({ label: k, get: (r) => r[k] })) },
  }),
};

