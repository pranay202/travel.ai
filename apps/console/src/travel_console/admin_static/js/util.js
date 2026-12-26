// Shared helpers for every view: safe HTML templating, formatters, the API client and the outcome vocabulary.
// Every string from the API goes through html`` (which escapes) before it reaches innerHTML: transcripts carry
// caller speech, so nothing from the server is trusted as markup.

class Raw { constructor(s) { this.s = s; } toString() { return this.s; } }
export const raw = (s) => new Raw(String(s));

const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
export const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ESC[c]);

function part(v) {
  if (v === null || v === undefined || v === false) return '';
  if (v instanceof Raw) return v.s;
  if (Array.isArray(v)) return v.map(part).join('');
  return esc(v);
}
/** Tagged template: interpolations are escaped unless they are Raw (another html`` result or raw()). */
export function html(strings, ...vals) {
  let out = '';
  strings.forEach((s, i) => { out += s + (i < vals.length ? part(vals[i]) : ''); });
  return new Raw(out);
}
export const icon = (name, cls = 'i') => raw(`<svg class="${cls}" aria-hidden="true"><use href="#i-${name}"/></svg>`);

// ---------- API ----------
// The session lives in an HttpOnly cookie (Path=/admin) that this code never sees. A 401 from any call means the
// session is gone (expired, idle, signed out elsewhere, user disabled): we fire 'tv:signed-out' and app.js shows
// the sign-in form. State-changing calls carry X-Console: 1, which the server requires as its CSRF check (auth.py).
export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}
const signedOut = () => window.dispatchEvent(new Event('tv:signed-out'));
async function check(res, path) {
  if (res.ok) return res.json();
  if (res.status === 401) { signedOut(); throw new ApiError('Your session ended. Sign in again.', 401); }
  let detail = '';
  try { detail = (await res.json()).detail; } catch (_) { /* not JSON */ }
  throw new ApiError(typeof detail === 'string' && detail ? detail : `The server answered ${res.status} for ${path}.`, res.status);
}
export async function api(path, params = {}, signal) {
  const all = { ...rangeParams(), ...params };
  const qs = new URLSearchParams(Object.entries(all).filter(([, v]) => v !== '' && v != null)).toString();
  const res = await fetch(`/admin/api${path}${qs ? `?${qs}` : ''}`, { signal, credentials: 'same-origin' });
  return check(res, path);
}
async function send(method, path, body) {
  const res = await fetch(`/admin/api${path}`, {
    method, credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json', 'X-Console': '1' },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  return check(res, path);
}
export const apiPost = (path, body) => send('POST', path, body);
export const apiPut = (path, body) => send('PUT', path, body);

/** The signed-in console user, from GET /auth/me (app.js sets it at boot). role: platform_admin | tenant_user. */
export const ME = { email: '', name: '', role: '', tenant_id: '' };
export const isPlatform = () => ME.role === 'platform_admin';

// ---------- Formatters ----------
const nf0 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });
const nf1 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 1 });
export const n0 = (v) => (v == null ? '–' : nf0.format(v));
export const n1 = (v) => (v == null ? '–' : nf1.format(v));
export const pct = (v, d = 0) => (v == null ? '–' : `${(v * 100).toFixed(d)}%`);
// The platform and its suppliers. Name, agent, currency and the supplier list come from /admin/api/workspace at boot
// (app.js), so nothing here is hard-coded to one company. Money from the API is in rupees (WS.currency).
export const WS = { id: '', name: 'travel.voice.ai', agent: 'Dora', currency: 'INR', suppliers: [] };
export function setWorkspace(w) {
  // A tenant user's /workspace carries no platform details, so keep the default agent name when none is sent.
  Object.assign(WS, { id: w.tenant_id, name: w.name, agent: w.agent || 'Dora', currency: w.currency || 'INR', suppliers: w.suppliers || [] });
}
export const supplier = (id) => WS.suppliers.find((s) => s.tenant_id === id) || { tenant_id: id, name: id, kinds: [] };
const KIND_WORD = { flight: 'Flights', hotel: 'Hotels', car: 'Cars' };
export const kindsLabel = (kinds) => (kinds || []).map((k) => KIND_WORD[k] || k).join(', ');
const moneyFmt = (opts = {}) => new Intl.NumberFormat('en-IN', { style: 'currency', currency: WS.currency, maximumFractionDigits: 0, ...opts });
export const money = (v) => (v == null ? '–' : moneyFmt().format(v));
export function moneyShort(v) {
  if (v == null) return '–';
  if (WS.currency === 'INR') { // lakh and crore read naturally for Indian tenants
    if (v >= 1e7) return `₹${(v / 1e7).toFixed(2)} Cr`;
    if (v >= 1e5) return `₹${(v / 1e5).toFixed(2)} L`;
    return money(v);
  }
  return v >= 1e4 ? moneyFmt({ notation: 'compact', maximumFractionDigits: 1 }).format(v) : money(v);
}
export const usd = (v, d = 3) => (v == null ? '–' : `$${Number(v).toFixed(d)}`);
export function dur(s) {
  if (s == null) return '–';
  s = Math.round(s);
  const m = Math.floor(s / 60);
  return m ? `${m}m ${String(s % 60).padStart(2, '0')}s` : `${s}s`;
}
export const ms = (v) => (v == null ? '–' : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${Math.round(v)} ms`);
export const clock = (offsetMs) => {
  const s = Math.floor(offsetMs / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
};

const TZ = 'Asia/Kolkata'; // matches ADMIN_TZ on the server, so charts and tables agree on what "today" is
const isoDay = new Intl.DateTimeFormat('en-CA', { timeZone: TZ, year: 'numeric', month: '2-digit', day: '2-digit' });
export const todayIso = () => isoDay.format(new Date());
export function addDays(iso, n) {
  const d = new Date(`${iso}T12:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

// ---------- Date range (every page, spec 2026-12-26 §4) ----------
// RANGE.from / RANGE.to are local (IST) days, inclusive; both '' = all time. app.js keeps them in the URL
// (from=…&to=…, or range=all) and in localStorage, and sends them with every API call.
export const RANGE = { from: '', to: '' };
export const PRESETS = [['today', 'Today'], ['7', '7 days'], ['30', '30 days'], ['90', '90 days'], ['all', 'All time']];
export function presetDates(p) {
  const t = todayIso();
  if (p === 'all') return { from: '', to: '' };
  if (p === 'today') return { from: t, to: t };
  return { from: addDays(t, -(+p - 1)), to: t };
}
export function currentPreset() {
  return PRESETS.map(([p]) => p).find((p) => { const d = presetDates(p); return d.from === RANGE.from && d.to === RANGE.to; }) || 'custom';
}
export function rangeText() {
  const p = currentPreset();
  if (p === 'all') return 'all time';
  if (p === 'today') return 'today';
  if (p !== 'custom') return `the last ${p} days`;
  return RANGE.from === RANGE.to ? day(RANGE.from) : `${day(RANGE.from)} to ${day(RANGE.to)}`;
}
export const rangeParams = () => ({ from: RANGE.from, to: RANGE.to });
const dtf = (o) => new Intl.DateTimeFormat('en-IN', { timeZone: TZ, ...o });
const fTime = dtf({ hour: '2-digit', minute: '2-digit', hour12: false });
const fDay = dtf({ day: 'numeric', month: 'short' });
const fDayTime = dtf({ day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', hour12: false });
const fFull = dtf({ weekday: 'short', day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false });
const fWeekday = dtf({ weekday: 'short', day: 'numeric', month: 'short' });
export const time = (iso) => (iso ? fTime.format(new Date(iso)) : '–');
export const day = (iso) => (iso ? fDay.format(new Date(iso.length === 10 ? `${iso}T12:00:00+05:30` : iso)) : '–');
export const weekday = (iso) => (iso ? fWeekday.format(new Date(iso.length === 10 ? `${iso}T12:00:00+05:30` : iso)) : '–');
export const dayTime = (iso) => (iso ? fDayTime.format(new Date(iso)) : '–');
export const full = (iso) => (iso ? fFull.format(new Date(iso)) : '–');
export function ago(iso) {
  if (!iso) return '–';
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 0) return dayTime(iso);
  if (s < 60) return 'just now';
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  if (s < 86400 * 7) return `${Math.floor(s / 86400)} d ago`;
  return day(iso);
}
export const initials = (name) => (name || '').split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]).join('').toUpperCase();
/** A stable avatar colour per name, from the categorical set (identity, not rank). */
export function personColor(name) {
  let h = 0;
  for (const ch of name || '') h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return `var(--s${(h % 5) + 1})`;
}
export const maskPhone = (p) => (p ? `${p.slice(0, 3)} ••••• ${p.slice(-5)}` : '–');

// ---------- Vocabulary ----------
// Outcome groups: the order and colours every chart and badge uses (matches GROUPS in admin_api.py).
export const GROUPS = [
  { key: 'booked', label: 'Booked', color: 'var(--s1)' },
  { key: 'changed', label: 'Changed or cancelled', color: 'var(--s2)' },
  { key: 'answered', label: 'Answered', color: 'var(--s3)' },
  { key: 'transferred', label: 'Transferred', color: 'var(--s4)' },
  { key: 'dropped', label: 'Dropped', color: 'var(--s5)' },
];
const OUTCOME_GROUP = { booked: 0, changed: 1, cancelled: 1, answered: 2, transferred: 3, abandoned: 4, failed: 4 };
const OUTCOME_LABEL = { booked: 'Booked', changed: 'Changed', cancelled: 'Cancelled', answered: 'Answered', transferred: 'Transferred', abandoned: 'Abandoned', failed: 'Failed' };
export const INTENT_LABEL = { new_booking: 'New trip', change: 'Change', cancel: 'Cancel', status: 'Status', policy: 'Policy question', other: 'Other' };
export const DIRECTION = {
  inbound: { label: 'Inbound', icon: 'in' },
  outbound: { label: 'Outbound', icon: 'out' },
  browser: { label: 'Web page', icon: 'globe' },
};

export function outcomeBadge(o) {
  if (!o) return html`<span class="badge good"><span class="sw" style="--c:var(--good)"></span>Live</span>`;
  const g = GROUPS[OUTCOME_GROUP[o] ?? 2];
  return html`<span class="badge outline"><span class="sw" style="--c:${raw(g.color)}"></span>${OUTCOME_LABEL[o] || o}</span>`;
}
// Delivery of one message to a traveller (traveller_messages.status), and why it was held back or failed.
const DELIVERY = { sent: ['good', 'Sent'], queued: ['warn', 'Queued'], failed: ['bad', 'Failed'], suppressed: ['bad', 'Not sent'] };
const DELIVERY_WHY = {
  not_allowlisted: 'The address is not in DELIVERY_ALLOWLIST', email_not_configured: 'No mail server is configured',
  telegram_not_configured: 'No Telegram bot is configured', not_verified: 'The contact is no longer confirmed',
};
export function deliveryBadge(status, why) {
  const [tone, label] = DELIVERY[status] || ['outline', status];
  return html`<span class="badge ${tone}" title="${why ? DELIVERY_WHY[why] || why : ''}">${label}</span>`;
}
export const deliveryWhy = (why) => (why ? DELIVERY_WHY[why] || why : '');
export function directionCell(d) {
  const x = DIRECTION[d] || { label: d, icon: 'phone' };
  return html`<span class="dir">${icon(x.icon)}${x.label}</span>`;
}
export function person(name, sub, { anon = 'Unverified caller' } = {}) {
  if (!name) return html`<span class="cell-person"><span class="avatar anon" aria-hidden="true">?</span><span>${anon}<span class="sub">${sub}</span></span></span>`;
  return html`<span class="cell-person"><span class="avatar" style="--c:${raw(personColor(name))}" aria-hidden="true">${initials(name)}</span><span>${name}<span class="sub">${sub}</span></span></span>`;
}
export function delta(cur, prev, { goodWhen = 'up', fmt = (d) => `${Math.abs(d * 100).toFixed(1)}%`, relative = true } = {}) {
  if (cur == null || prev == null || prev === 0) return html`<span class="delta flat">–</span>`;
  const d = relative ? (cur - prev) / Math.abs(prev) : cur - prev;
  if (Math.abs(d) < 0.0005) return html`<span class="delta flat">0%</span>`;
  const up = d > 0;
  const good = goodWhen === 'up' ? up : !up;
  return html`<span class="delta ${good ? 'good' : 'bad'}" title="${good ? 'Better' : 'Worse'} than the previous period">${icon(up ? 'up' : 'down')}${fmt(d)}</span>`;
}

// ---------- Small DOM helpers ----------
export const $ = (sel, root = document) => root.querySelector(sel);
export const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
export function toast(msg) {
  const t = $('#toast');
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => { t.hidden = true; }, 2600);
}
export const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (_) { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) { /* private mode: keep going */ } },
};
export function emptyState(title, text, ic = 'search') {
  return html`<div class="empty">${icon(ic)}<strong>${title}</strong><span>${text}</span></div>`;
}
export function errorCard(err, retryId) {
  return html`<div class="card error-card"><div class="empty">${icon('alert')}<strong>Could not load this view</strong>
    <span>${err.message || String(err)}</span>
    <button class="btn btn-sm" type="button" id="${retryId}">Try again</button></div></div>`;
}
/** Download rows as CSV (client side, from what the table already holds). */
export function downloadCsv(filename, cols, rows) {
  const q = (v) => {
    const s = v == null ? '' : String(v);
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const body = [cols.map((c) => q(c.label)).join(','), ...rows.map((r) => cols.map((c) => q(c.get(r))).join(','))].join('\n');
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([body], { type: 'text/csv' }));
  a.download = filename;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

/** Service chips for a call: one per tenant Dora mentioned, ticked when a write went through there. */
export function serviceChips(services) {
  if (!services || !services.length) return html`<span class="muted">–</span>`;
  return html`<span class="chips">${services.map((x) => html`<span class="chip ${x.booked ? 'booked' : ''}" title="${supplier(x.tenant).name}: ${x.booked ? 'booked' : 'mentioned'}">${x.booked ? icon('check') : ''}${supplier(x.tenant).name.split(' ')[0]}</span>`)}</span>`;
}

/**
 * The one pager under every table: "1–25 of 312 calls", newer / older, page size. onChange({page, size}).
 * Page and size live in the URL (app.js setParams), so a reload or a shared link lands on the same page.
 */
export const PAGE_SIZES = [25, 50, 100];
export function pager(el, { total, page, size, noun }, onChange) {
  const from = total ? page * size + 1 : 0;
  const to = Math.min(total, (page + 1) * size);
  el.innerHTML = html`<span>${n0(from)}–${n0(to)} of ${n0(total)} ${noun}</span>
    <div class="pager-ctl"><label class="sr" for="${el.id}-size">Rows per page</label>
      <select id="${el.id}-size">${PAGE_SIZES.map((n) => html`<option value="${n}" ${n === size ? 'selected' : ''}>${n} a page</option>`)}</select>
      <button class="btn btn-sm" data-go="-1" type="button" ${page === 0 ? 'disabled' : ''}>${icon('left')}Previous</button>
      <button class="btn btn-sm" data-go="1" type="button" ${to >= total ? 'disabled' : ''}>Next${icon('right')}</button></div>`.s;
  el.querySelectorAll('[data-go]').forEach((b) => b.addEventListener('click', () => onChange({ page: page + +b.dataset.go, size })));
  el.querySelector('select').addEventListener('change', (e) => onChange({ page: 0, size: +e.target.value }));
}
