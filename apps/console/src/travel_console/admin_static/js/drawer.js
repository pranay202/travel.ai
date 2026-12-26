// Detail drawer (right-hand panel) for one platform call or one customer. Opened from any list by changing the hash
// to #/p/calls/<id> or #/p/customers/<id>; app.js calls openCall/openCustomer when the hash says so, and closing the
// drawer puts the list's hash back. Focus moves into the drawer and returns to where it was; Esc closes it.
// Data: GET /admin/api/platform/calls/<id> (transcript, tools, trip, per-tenant panel, customer panel) and
// /admin/api/platform/customers/<id>.
import {
  WS, api, html, raw, icon, n0, dur, ms, money, full, dayTime, clock, INTENT_LABEL, outcomeBadge,
  directionCell, deliveryBadge, deliveryWhy, initials, personColor, maskPhone, emptyState, supplier, $,
} from './util.js';

const wrap = () => $('#drawer-wrap');
const box = () => $('#drawer');
let returnFocus = null;
let openKey = null;
let ctrl = null;

export const drawerOpen = () => !wrap().hidden;

function show(key) {
  if (!drawerOpen()) returnFocus = document.activeElement;
  openKey = key;
  wrap().hidden = false;
  document.body.style.overflow = 'hidden';
  box().focus();
}

export function closeDrawer({ fromRoute = false } = {}) {
  if (!drawerOpen()) return;
  ctrl?.abort();
  wrap().hidden = true;
  document.body.style.overflow = '';
  const routed = !openKey?.startsWith('panel:'); // openPanel drawers never changed the URL, so leave it alone
  openKey = null;
  if (!fromRoute && routed) {
    const h = location.hash.replace(/^#\/?/, '');
    const [path, qs] = h.split('?');
    history.pushState(null, '', `#/${path.split('/').slice(0, 2).join('/')}${qs ? `?${qs}` : ''}`);
  }
  returnFocus?.focus?.();
}

function header(titleHtml, subHtml, lead = '') {
  return html`<header class="drawer-h">${lead}<div class="grow"><h2 id="drawer-title">${titleHtml}</h2><p>${subHtml}</p></div>
    <button class="btn btn-icon btn-ghost" type="button" data-close aria-label="Close details">${icon('x')}</button></header>`;
}

function loading() {
  box().innerHTML = html`${header('Loading…', '')}<div class="drawer-b"><div class="skel" style="height:90px"></div><div class="skel" style="height:320px"></div></div>`.s;
}

function failed(err) {
  box().innerHTML = html`${header('Could not load', '')}<div class="drawer-b">${emptyState('Something went wrong', err.message || String(err), 'alert')}</div>`.s;
}

/** Turns and tool calls merged into one timeline by their offset from call start. */
function timeline(turns, tools) {
  const items = [
    ...turns.map((t) => ({ at: t.offset_ms, kind: 'turn', t })),
    ...tools.map((t) => ({ at: t.offset_ms, kind: 'tool', t })),
  ].sort((a, b) => a.at - b.at);
  return html`<div class="transcript">${items.map(({ kind, t }) => (kind === 'turn'
    ? html`<div class="turn ${t.role}"><span class="ts">${clock(t.offset_ms)}</span>
        <div class="bubble">${t.role === 'agent' ? html`<svg class="dora-avatar sm" aria-hidden="true"><use href="#dora"/></svg>` : ''}<span class="who">${t.role === 'agent' ? WS.agent : 'Caller'}${t.latency_ms
          ? html`<span class="lat ${t.latency_ms > 1200 ? 'slow' : ''}" title="End of caller speech to first agent audio">${ms(t.latency_ms)}</span>` : ''}</span>${t.text}</div></div>`
    : html`<div class="toolrow"><span></span><div class="box ${t.status === 'error' ? 'err' : ''}">${icon(t.status === 'error' ? 'alert' : 'tool')}
        <code>${t.name}</code><span class="muted">${Object.entries(t.args || {}).map(([k, v]) => `${k}=${v}`).join(' ')}</span>
        <span>→ ${t.result_summary || t.status}</span><span class="muted mono">${t.duration_ms} ms</span></div></div>`))}</div>`;
}

// The trip on this call: one row per tenant reservation, as the platform recorded it.
function itemText(i) {
  const s = i.summary || {};
  if (i.kind === 'flight') return html`<span class="mono">${s.flight_number}</span> ${s.from} → ${s.to}<span class="sub">${s.departs || ''}, ${s.fare}</span>`;
  if (i.kind === 'hotel') return html`${s.name}<span class="sub">${s.city}, ${s.nights} nights from ${s.check_in}, ${s.rate_plan}</span>`;
  return html`${s.brand} ${s.category} car<span class="sub">${s.city}, ${s.pickup_date} → ${s.return_date}, ${s.rate_plan}</span>`;
}
const VERB = { search: 'searched', quote: 'quoted', book: 'booked', change: 'changed', cancel: 'cancelled', void: 'voided',
  status: 'checked status', read: 'looked up' };
function tenantsPanel(rows) {
  return html`<div class="table-wrap"><table><thead><tr><th>Tenant</th><th>What ${WS.agent} did</th><th>Confirmations</th><th class="num">Billed share</th></tr></thead>
    <tbody>${rows.map((t) => html`<tr><td><b>${supplier(t.tenant).name}</b></td>
      <td>${Object.keys(VERB).filter((a) => t.actions.includes(a)).map((a) => VERB[a]).join(', ')}</td>
      <td class="mono">${t.confirmations.join(', ') || html`<span class="muted">–</span>`}</td>
      <td class="num">${t.billed_share ? money(t.billed_share) : html`<span class="muted">not billed</span>`}</td></tr>`)}</tbody></table></div>`;
}
function customerPanel(cu) {
  return html`<dl class="kv"><dt>Name</dt><dd><a href="#/p/customers/${cu.id}">${cu.first_name} ${cu.last_name}</a></dd>
      <dt>Email</dt><dd>${cu.email || '–'}</dd><dt>Phone</dt><dd>${maskPhone(cu.phone)}</dd>
      <dt>History</dt><dd>${n0(cu.calls)} calls · ${n0(cu.trips)} trips · lifetime value ${money(cu.lifetime_value)}</dd></dl>
    ${cu.recent_calls?.length ? html`<ul class="list flush">${cu.recent_calls.map((c) => html`<li><a class="item" href="#/p/calls/${c.id}">
      <span class="grow"><span class="t1">${c.summary || INTENT_LABEL[c.intent] || 'Call'}</span><span class="t2">${dayTime(c.started_at)}</span></span>
      <span class="end">${outcomeBadge(c.outcome)}</span></a></li>`)}</ul>` : ''}`;
}
function tripCard(t) {
  const statusBadge = (st) => (st === 'cancelled' ? html`<span class="badge bad">Cancelled</span>`
    : st === 'changed' ? html`<span class="badge warn">Changed</span>` : html`<span class="badge good">Confirmed</span>`);
  return html`<div class="booking-meta"><span>Trip <b class="mono">${t.reference}</b></span>
      <span>Status ${t.status === 'partly_cancelled' ? html`<span class="badge warn">Partly cancelled</span>` : statusBadge(t.status)}</span>
      <span>Service fee <b>${money(t.service_fee)}</b>${t.service_fee_refunded ? ' (refunded)' : ''}</span>
      <span>Booked ${dayTime(t.created_at)}</span></div>
    <div class="table-wrap"><table><thead><tr><th>#</th><th>Item</th><th>Tenant</th><th class="num">Paid</th><th>Status</th></tr></thead>
    <tbody>${t.items.map((i) => html`<tr><td>${i.item}</td><td>${itemText(i)}</td>
      <td>${supplier(i.supplier).name}<span class="sub mono">${i.confirmation}</span></td>
      <td class="num">${money(i.amount)}</td><td>${statusBadge(i.status)}</td></tr>`)}</tbody></table></div>`;
}

const MESSAGE = { booking_confirmation: 'Booking confirmation', trip_summary: 'Trip details', call_transcript: 'Call transcript',
  verify_code: 'Confirmation code', telegram_link: 'Telegram link', contact_added: 'New contact notice' };

/** What was sent to the traveller, where to, and whether it arrived. */
function messagesTable(messages) {
  return html`<div class="table-wrap"><table><thead><tr><th>Message</th><th>To</th><th>Status</th><th>When</th></tr></thead><tbody>
    ${messages.map((m) => html`<tr><td>${MESSAGE[m.kind] || m.kind}${m.reference ? html`<span class="sub mono">${m.reference}</span>` : ''}</td>
      <td>${m.channel === 'telegram' ? maskPhone(m.address) : m.address}<span class="sub">${m.channel === 'telegram' ? 'Telegram' : 'Email'}</span></td>
      <td>${deliveryBadge(m.status, m.last_error)}${m.last_error && m.status !== 'sent' ? html`<span class="sub">${deliveryWhy(m.last_error)}</span>` : ''}</td>
      <td class="nowrap muted">${dayTime(m.sent_at || m.created_at)}</td></tr>`)}</tbody></table></div>`;
}

export async function openCall(id, { fromRoute = false } = {}) {
  const key = `call:${id}`;
  if (openKey === key) return;
  if (!fromRoute) {
    const h = location.hash.replace(/^#\/?/, '');
    const qs = h.includes('?') ? h.slice(h.indexOf('?')) : '';
    history.pushState(null, '', `#/p/calls/${encodeURIComponent(id)}${location.hash.startsWith('#/p/calls') ? qs : ''}`);
  }
  show(key);
  loading();
  ctrl?.abort();
  ctrl = new AbortController();
  try {
    const d = await api(`/platform/calls/${encodeURIComponent(id)}`, { from: '', to: '' }, ctrl.signal);
    const c = d.call;
    const name = c.customer_name;
    const lead = name
      ? html`<span class="avatar lg" style="--c:${raw(personColor(name))}" aria-hidden="true">${initials(name)}</span>`
      : html`<span class="avatar lg anon" aria-hidden="true">?</span>`;
    const sentiment = { 1: 'Positive', 0: 'Neutral', '-1': 'Negative' }[c.sentiment] || '–';
    box().innerHTML = html`
      ${header(name || 'Unverified caller', html`${c.caller_masked || ''} · ${full(c.started_at)}`, lead)}
      <div class="drawer-b">
        <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">${outcomeBadge(c.outcome)}
          <span class="badge">${INTENT_LABEL[c.intent] || 'Unknown intent'}</span><span class="badge">${directionCell(c.direction)}</span>
          ${c.source === 'demo' ? html`<span class="badge warn">Demo</span>` : ''}
          ${name ? html`<a class="btn btn-sm" style="margin-left:auto" href="#/p/customers/${c.customer_id}">Customer profile ${icon('right')}</a>` : ''}</div>
        <p style="font-size:15px">${c.summary || ''}</p>
        <dl class="stat-row">
          <div><dt>Duration</dt><dd>${dur(c.duration_s)}</dd></div>
          <div><dt>Latency p50</dt><dd>${ms(c.latency_p50_ms)}</dd></div>
          <div><dt>Latency p95</dt><dd>${ms(c.latency_p95_ms)}</dd></div>
          <div><dt>Barge-ins</dt><dd>${n0(c.barge_ins)}</dd></div>
          <div><dt>Sentiment</dt><dd>${sentiment}</dd></div>
          <div><dt>Voice cost</dt><dd>${money(c.voice_cost)}</dd></div>
          <div><dt>Minute charge</dt><dd>${c.minute_charge ? money(c.minute_charge) : '–'}</dd></div>
        </dl>
        ${d.tenants.length ? html`<section><h3>Tenants on this call</h3>${tenantsPanel(d.tenants)}</section>` : ''}
        ${d.trip ? html`<section><h3>Trip on this call</h3>${tripCard(d.trip)}</section>` : ''}
        ${d.messages.length ? html`<section><h3>Sent to the traveller about this trip</h3>${messagesTable(d.messages)}</section>` : ''}
        ${d.customer ? html`<section><h3>Customer</h3>${customerPanel(d.customer)}</section>` : ''}
        <section><h3>Transcript and tools</h3>${d.turns.length ? timeline(d.turns, d.tools) : emptyState('No transcript', 'This call has no recorded turns.', 'wave')}</section>
        <section><h3>Identifiers</h3><dl class="kv">
          <dt>Conversation</dt><dd class="mono">${c.id}</dd>
          <dt>Twilio call SID</dt><dd class="mono">${c.call_sid || '–'}</dd>
          <dt>Ended</dt><dd>${c.ended_at ? full(c.ended_at) : 'Still live'}</dd></dl></section>
      </div>`.s;
  } catch (err) {
    if (err.name !== 'AbortError') failed(err);
  }
}

export async function openCustomer(id, { fromRoute = false } = {}) {
  const key = `customer:${id}`;
  if (openKey === key) return;
  if (!fromRoute) history.pushState(null, '', `#/p/customers/${encodeURIComponent(id)}`);
  show(key);
  loading();
  ctrl?.abort();
  ctrl = new AbortController();
  try {
    const d = await api(`/platform/customers/${encodeURIComponent(id)}`, { from: '', to: '' }, ctrl.signal);
    const cu = d.customer;
    const name = `${cu.first_name} ${cu.last_name}`;
    box().innerHTML = html`
      ${header(name, html`${cu.email || ''} · ${maskPhone(cu.phone)}`,
        html`<span class="avatar lg" style="--c:${raw(personColor(name))}" aria-hidden="true">${initials(name)}</span>`)}
      <div class="drawer-b">
        <dl class="stat-row">
          <div><dt>Lifetime value</dt><dd>${money(cu.lifetime_value)}</dd></div>
          <div><dt>Trips</dt><dd>${n0(d.trips.length)}</dd></div>
          <div><dt>Calls</dt><dd>${n0(cu.calls)}</dd></div>
        </dl>
        <section><h3>Web account</h3>${cu.account ? html`<dl class="kv"><dt>Signs in as</dt><dd>${cu.account.email}</dd>
          <dt>Signed up</dt><dd>${dayTime(cu.account.created_at)}</dd><dt>Last sign-in</dt><dd>${dayTime(cu.account.last_login_at)}</dd></dl>`
          : html`<p class="muted">This customer has not signed up on the web page.</p>`}</section>
        <section class="card"><div class="card-h"><h2>Trips</h2></div><div class="card-b flush">
          ${d.trips.length ? html`<div class="table-wrap"><table><thead><tr><th>Trip</th><th class="num">Items</th><th class="num">Value</th><th>Status</th><th>Booked</th></tr></thead><tbody>
          ${d.trips.map((t) => html`<tr><td class="mono">${t.reference}${t.via_agent ? html`<span class="sub">via ${WS.agent}</span>` : ''}</td>
            <td class="num">${n0(t.items)}</td><td class="num">${money(t.value)}</td>
            <td>${t.status === 'confirmed' ? html`<span class="badge good">Confirmed</span>` : t.status === 'cancelled' ? html`<span class="badge bad">Cancelled</span>` : html`<span class="badge warn">Partly cancelled</span>`}</td>
            <td class="nowrap muted">${dayTime(t.created_at)}</td></tr>`)}
          </tbody></table></div>` : emptyState('No trips', 'This customer has not booked yet.', 'ticket')}</div></section>
        ${d.messages.length ? html`<section class="card"><div class="card-h"><h2>Emails and messages</h2></div><div class="card-b flush">${messagesTable(d.messages)}</div></section>` : ''}
        <section class="card"><div class="card-h"><h2>Call history</h2></div>
          <ul class="list card-b flush">${d.calls.length ? d.calls.map((c) => html`<li><a class="item" href="#/p/calls/${c.id}">
            <span class="grow"><span class="t1">${c.summary || INTENT_LABEL[c.intent]}</span><span class="t2">${dayTime(c.started_at)} · ${dur(c.duration_s)}</span></span>
            <span class="end">${outcomeBadge(c.outcome)}</span></a></li>`) : html`<li>${emptyState('No calls', `This customer has not called ${WS.agent}.`, 'phone')}</li>`}</ul></section>
      </div>`.s;
  } catch (err) {
    if (err.name !== 'AbortError') failed(err);
  }
}

/**
 * A drawer for data the caller already holds (no fetch, no route): used by the tenant Calls list, whose rows carry
 * everything a tenant may see. title/sub/body are html`` results, so every value in them is already escaped.
 */
export function openPanel(key, { title, sub = '', lead = '', body }) {
  ctrl?.abort();
  show(`panel:${key}`);
  box().innerHTML = html`${header(title, sub, lead)}<div class="drawer-b">${body}</div>`.s;
}

// Close on scrim / close button / Esc; keep Tab inside the drawer while it is open.
wrap().addEventListener('click', (e) => { if (e.target.closest('[data-close]')) closeDrawer(); });
document.addEventListener('keydown', (e) => {
  if (!drawerOpen()) return;
  if (e.key === 'Escape') { e.preventDefault(); closeDrawer(); }
  if (e.key === 'Tab') {
    const f = [...box().querySelectorAll('a[href], button:not([disabled]), [tabindex="0"]')].filter((x) => x.offsetParent);
    if (!f.length) return;
    const first = f[0], last = f[f.length - 1];
    if (e.shiftKey && (document.activeElement === first || document.activeElement === box())) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }
});
