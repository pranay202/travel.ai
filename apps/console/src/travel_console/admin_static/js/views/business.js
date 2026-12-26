// Business lists. Platform: Bookings (every trip the platform sold, each item labelled with its tenant and that
// tenant's confirmation) and Customers. Tenant: Reservations (its own, sold by the platform) and Flights (airline
// only). All on list.js: date range, filters and page in the URL. Data: /admin/api/platform/bookings | /customers,
// /admin/api/tenant/<id>/reservations | /flights.
import {
  WS, html, icon, n0, money, moneyShort, dayTime, weekday, time, ago, person, maskPhone, supplier, rangeText, deliveryBadge,
} from '../util.js';
import { listPage } from '../list.js';

const STATUS = {
  confirmed: html`<span class="badge good">${icon('check')}Confirmed</span>`,
  cancelled: html`<span class="badge bad">Cancelled</span>`,
  partly_cancelled: html`<span class="badge warn">Partly cancelled</span>`,
  changed: html`<span class="badge warn">Changed</span>`,
  void: html`<span class="badge outline">Void</span>`,
};
const status = (s) => STATUS[s] || html`<span class="badge">${s}</span>`;

function itemLine(i) {
  const s = i.summary || {};
  const what = i.kind === 'flight' ? `${s.flight_number} ${s.from} → ${s.to}`
    : i.kind === 'hotel' ? `${s.name}, ${s.nights} nights` : `${s.category} car, ${s.city}`;
  return html`<span class="item-line"><span class="chip">${supplier(i.supplier).name.split(' ')[0]}</span>${what}
    <span class="mono muted">${i.confirmation}</span></span>`;
}

export const bookings = {
  title: 'Bookings',
  sub: () => `Every trip the platform sold, ${rangeText()}`,
  render: (el, ctx) => listPage(el, ctx, {
    endpoint: '/platform/bookings', noun: 'trips', search: 'Trip ref or customer name',
    filters: [
      { key: 'channel', label: 'Booked', options: [['', 'Anywhere'], ['web', 'On the web page'], ['phone', 'By phone'], ['none', 'Without a call']] },
      { key: 'status', label: 'Status', options: [['', 'All'], ['confirmed', 'Confirmed'], ['partly_cancelled', 'Partly cancelled'], ['cancelled', 'Cancelled']] },
    ],
    summary: (d) => html`<dl class="stat-row"><div><dt>Trips</dt><dd>${n0(d.summary.n)}</dd></div>
      <div><dt>Live</dt><dd>${n0(d.summary.live)}</dd></div><div><dt>Cancelled</dt><dd>${n0(d.summary.cancelled)}</dd></div>
      <div><dt>Value of live trips</dt><dd>${moneyShort(d.summary.value)}</dd></div></dl>`,
    columns: [['Trip'], ['Customer'], ['Items, by tenant'], ['Value', 'num'], ['Status'], ['Channel'], ['Reference email'], ['Booked']],
    row: (b) => html`<tr>
      <td class="mono">${b.reference}</td>
      <td>${b.customer_id ? html`<a href="#/p/customers/${b.customer_id}">${b.customer_name}</a>` : '–'}</td>
      <td class="wrap">${(b.items || []).map(itemLine)}</td>
      <td class="num">${money(b.value)}</td><td>${status(b.status)}</td>
      <td>${b.call_id ? html`<a class="badge brand" href="#/p/calls/${b.call_id}">${icon(b.channel === 'browser' ? 'globe' : 'phone')}${b.channel === 'browser' ? 'Web page' : 'Phone'}</a>` : html`<span class="badge">No call</span>`}</td>
      <td>${b.email_status ? deliveryBadge(b.email_status, b.email_error) : html`<span class="muted">None</span>`}</td>
      <td class="nowrap muted">${dayTime(b.created_at)}</td></tr>`,
    empty: ['No trips match', 'Try a wider date range or clear a filter.', 'ticket'],
    csv: { file: 'trips.csv', cols: [['reference', (r) => r.reference], ['customer', (r) => r.customer_name],
      ['items', (r) => (r.items || []).map((i) => `${i.supplier}:${i.confirmation}`).join(' ')], ['value_inr', (r) => r.value],
      ['status', (r) => r.status], ['channel', (r) => (r.call_id ? (r.channel === 'browser' ? 'web' : 'phone') : '')],
      ['email_status', (r) => r.email_status], ['created_at', (r) => r.created_at]].map(([label, get]) => ({ label, get })) },
  }),
};

export const customers = {
  title: 'Customers',
  sub: () => `Platform customers with a call, a trip or a web sign-in, ${rangeText()}`,
  render: (el, ctx) => listPage(el, ctx, {
    endpoint: '/platform/customers', noun: 'customers', search: 'Name, email or phone',
    filters: [{ key: 'account', label: 'Web account', options: [['', 'Any'], ['yes', 'Signed up'], ['no', 'No account']] }],
    columns: [['Customer'], ['Email'], ['Web account'], ['Trips', 'num'], ['Lifetime value', 'num'], ['Calls', 'num'], ['Last call']],
    row: (c) => html`<tr class="clickable" tabindex="0" data-id="${c.id}">
      <td>${person(`${c.first_name} ${c.last_name}`, maskPhone(c.phone))}</td><td class="muted">${c.email || '–'}</td>
      <td class="nowrap">${c.signed_up_at ? html`<span class="badge good">Signed up</span><span class="sub">last in ${ago(c.last_login_at)}</span>` : html`<span class="muted">–</span>`}</td>
      <td class="num">${n0(c.trips)}</td><td class="num">${money(c.lifetime_value)}</td><td class="num">${n0(c.calls)}</td>
      <td class="nowrap muted">${c.last_call ? ago(c.last_call) : 'Never'}</td></tr>`,
    open: (id) => ctx.openCustomer(id),
    empty: ['No customers match', 'Try a wider date range or another name.', 'users'],
    csv: { file: 'customers.csv', cols: ['first_name', 'last_name', 'email', 'signed_up_at', 'last_login_at', 'trips', 'lifetime_value', 'calls', 'last_call']
      .map((k) => ({ label: k, get: (r) => r[k] })) },
  }),
};

const KIND_LABEL = { flight: 'Flight', hotel: 'Hotel', car: 'Car' };

export const reservations = {
  title: 'Reservations',
  sub: (ctx) => `${supplier(ctx.tenant).name}'s reservations made ${rangeText()}, and who sold them`,
  render: (el, ctx) => listPage(el, ctx, {
    endpoint: `/tenant/${ctx.tenant}/reservations`, noun: 'reservations', search: 'Confirmation, name or trip ref',
    filters: supplier(ctx.tenant).kinds.length > 1
      ? [{ key: 'kind', label: 'Kind', options: [['', 'All'], ...supplier(ctx.tenant).kinds.map((k) => [k, KIND_LABEL[k]])] }] : [],
    columns: [['Confirmation'], ['What'], ['Starts'], ['Travellers'], ['Amount', 'num'], ['Status'], ['Sold by'], ['Made']],
    row: (r) => html`<tr><td class="mono">${r.confirmation}<span class="sub">${KIND_LABEL[r.kind]}</span></td>
      <td>${r.what}</td><td class="nowrap">${weekday(r.starts)}</td><td>${(r.names || []).join(', ')}</td>
      <td class="num">${money(r.amount)}</td><td>${status(r.status)}</td>
      <td>${r.sold_by ? html`<span class="badge brand">${r.sold_by === WS.id ? WS.name : r.sold_by}</span><span class="sub mono">${r.seller_reference || ''}</span>` : html`<span class="badge">Direct</span>`}</td>
      <td class="nowrap muted">${dayTime(r.created_at)}</td></tr>`,
    empty: ['No reservations', 'Nothing was reserved in this date range.', 'table'],
    csv: { file: `${ctx.tenant}-reservations.csv`, cols: ['kind', 'confirmation', 'what', 'starts', 'amount', 'status', 'sold_by',
      'seller_reference', 'created_at'].map((k) => ({ label: k, get: (r) => r[k] })) },
  }),
};

export const flights = {
  title: 'Flights',
  sub: (ctx) => `${supplier(ctx.tenant).name}'s flights departing ${rangeText()}`,
  render: (el, ctx) => listPage(el, ctx, {
    endpoint: `/tenant/${ctx.tenant}/flights`, noun: 'flights', search: 'Flight, airport or city',
    columns: [['Flight'], ['Departs'], ['Status'], ['Fare', 'num'], ['Booked', 'num'], ['Seats left', 'num']],
    row: (f) => html`<tr><td><span class="mono">${f.flight_number}</span><span class="sub">${f.origin} → ${f.destination}</span></td>
      <td class="nowrap">${weekday(f.departs_at)}<span class="sub">${time(f.departs_at)}</span></td>
      <td>${f.status === 'scheduled' ? html`<span class="badge good">On time</span>` : f.status === 'delayed' ? html`<span class="badge warn">Delayed</span>` : html`<span class="badge bad">Cancelled</span>`}</td>
      <td class="num">${money(f.price)}</td><td class="num">${n0(f.booked)}</td>
      <td class="num">${f.seats_left === 0 ? html`<span class="badge bad">0</span>` : n0(f.seats_left)}</td></tr>`,
    empty: ['No flights', 'No departures in this date range.', 'plane'],
  }),
};
