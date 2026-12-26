// Console shell: workspace switcher, hash router, date range, theme, global search, gateway status and the drawer.
//
// Routes (spec 2026-12-26 §3): #/p/<page>[/<id>]?… is the Platform workspace (an id opens the call or customer
// drawer over the list); #/t/<tenant>/<page>?… is one supplier's Tenant workspace. The API mirrors them
// (/admin/api/platform/*, /admin/api/tenant/<id>/*). Every view and drawer can be linked to and survives a reload.
//
// Date range (§4): from/to ride in every URL (or range=all) and in localStorage for the next visit; util.api sends
// them with every request. Changing the range re-renders the page and goes back to page 1.
//
// Sign-in (spec RBAC §1): boot() asks GET /auth/me. No session → the sign-in form (body[data-auth="out"]). A
// platform_admin gets both workspaces; a tenant_user is pinned to their own tenant: the switcher lists only it,
// every #/p/… or other-tenant link lands on their overview, and /status is never polled. The server enforces all of
// this on its own (403/404); the UI only avoids showing doors that are locked anyway.
import {
  $, store, errorCard, html, api, apiPost, WS, ME, isPlatform, setWorkspace, initials, RANGE, PRESETS, presetDates,
  currentPreset, todayIso, supplier, kindsLabel,
} from './util.js';
import { openCall, openCustomer, closeDrawer, drawerOpen } from './drawer.js';
import * as platform from './views/platform.js';
import * as callsView from './views/calls.js';
import { bookings, customers, reservations, flights } from './views/business.js';
import { dora, actions } from './views/agent.js';
import * as system from './views/system.js';
import * as tenantViews from './views/tenant.js';

const PLATFORM = {
  overview: platform.overview, calls: callsView, tenants: platform.tenants, bookings, customers, dora, actions, system,
  sharing: platform.sharing,
};
const TENANT = { overview: tenantViews.overview, calls: tenantViews.calls, reservations, flights };
const PLATFORM_NAV = [
  ['Monitor', [['overview', 'Overview', 'grid'], ['calls', 'Calls', 'phone']]],
  ['Business', [['tenants', 'Tenants', 'table'], ['bookings', 'Bookings', 'ticket'], ['customers', 'Customers', 'users']]],
  ['Agent', [['dora', 'Dora', 'wave'], ['actions', 'Write actions', 'shield']]],
  ['System', [['system', 'System health', 'server'], ['sharing', 'Sharing', 'share']]],
];
const tenantNav = (tid) => [['Tenant', [['overview', 'Overview', 'grid'], ['calls', 'Calls', 'phone'],
  ['reservations', 'Reservations', 'table'], ...(supplier(tid).kinds.includes('flight') ? [['flights', 'Flights', 'plane']] : [])]]];
// Links from before the workspaces (#/calls/<id>, #/customers, …) still land on the platform page.
const LEGACY = { agent: 'dora', flights: 'tenants', reservations: 'tenants' };

const ctx = { controller: null };

function parseHash() {
  const h = location.hash.replace(/^#\/?/, '') || 'p/overview';
  const [path, qs] = h.split('?');
  const parts = path.split('/').map(decodeURIComponent);
  const params = new URLSearchParams(qs || '');
  if (!isPlatform()) { // a tenant user has one workspace: their own; anything else is their overview
    const tid = ME.tenant_id;
    const own = parts[0] === 't' && parts[1] === tid;
    const want = own ? parts[2] : 'overview';
    const page = TENANT[want] && (want !== 'flights' || supplier(tid).kinds.includes('flight')) ? want : 'overview';
    return { ws: 't', tenant: tid, page, id: null, params, base: `t/${tid}`, redirected: !own || page !== parts[2] };
  }
  if (parts[0] === 't' && WS.suppliers.some((s) => s.tenant_id === parts[1])) {
    const page = TENANT[parts[2]] && (parts[2] !== 'flights' || supplier(parts[1]).kinds.includes('flight')) ? parts[2] : 'overview';
    return { ws: 't', tenant: parts[1], page, id: null, params, base: `t/${parts[1]}` };
  }
  if (parts[0] !== 'p') parts.unshift('p'); // legacy #/calls…
  const page = PLATFORM[parts[1]] ? parts[1] : PLATFORM[LEGACY[parts[1]]] ? LEGACY[parts[1]] : 'overview';
  return { ws: 'p', tenant: null, page, id: parts[2] || null, params, base: 'p' };
}

// ---------- Date range ----------
function rangeQuery() {
  return RANGE.from || RANGE.to ? { from: RANGE.from, to: RANGE.to } : { range: 'all' };
}
function loadRange(params) {
  if (params.get('range') === 'all') Object.assign(RANGE, { from: '', to: '' });
  else if (params.get('from') || params.get('to')) {
    const from = params.get('from') || params.get('to');
    Object.assign(RANGE, { from, to: params.get('to') || from });
  } else {
    const saved = store.get('tva-range', { preset: '30' });
    Object.assign(RANGE, saved.preset ? presetDates(saved.preset) : { from: saved.from || '', to: saved.to || '' });
    return false; // the URL did not carry it yet
  }
  return true;
}
function saveRange() {
  const p = currentPreset();
  store.set('tva-range', p === 'custom' ? { from: RANGE.from, to: RANGE.to } : { preset: p });
}
function paintRange() {
  const p = currentPreset();
  $('#range-preset').value = p;
  $('#range-from').value = RANGE.from;
  $('#range-to').value = RANGE.to;
  $('#range-from').max = $('#range-to').max = todayIso();
}
function setRange(next) {
  Object.assign(RANGE, next);
  if (RANGE.from && RANGE.to && RANGE.to < RANGE.from) [RANGE.from, RANGE.to] = [RANGE.to, RANGE.from];
  saveRange();
  paintRange();
  // A new range starts every list on page 1; the other filters stay.
  const { params, base, page } = parseHash();
  params.delete('page');
  ['from', 'to', 'range'].forEach((k) => params.delete(k));
  const qs = new URLSearchParams({ ...Object.fromEntries(params), ...rangeQuery() }).toString();
  history.replaceState(null, '', `#/${base}/${page}?${qs}`);
  render({ force: true });
}
$('#range-preset').addEventListener('change', (e) => {
  if (e.target.value === 'custom') { $('#range-from').focus(); return; }
  setRange(presetDates(e.target.value));
});
for (const id of ['range-from', 'range-to']) {
  $(`#${id}`).addEventListener('change', () => {
    const from = $('#range-from').value;
    const to = $('#range-to').value;
    if (from || to) setRange({ from: from || to, to: to || from });
  });
}

/** Change the URL without re-rendering when only the filters of the current view change (the range stays). */
export function setParams(params, { replace = true } = {}) {
  const { base, page } = parseHash();
  const all = { ...Object.fromEntries(Object.entries(params).filter(([, v]) => v !== '' && v != null)), ...rangeQuery() };
  const url = `#/${base}/${page}?${new URLSearchParams(all)}`;
  if (replace) history.replaceState(null, '', url); else history.pushState(null, '', url);
}
export const go = (hash) => { location.hash = hash; };

// ---------- Sidebar: switcher and nav ----------
function paintSidebar(r) {
  const sw = $('#ws-switch');
  sw.innerHTML = isPlatform()
    ? html`<option value="p">Platform · ${WS.name}</option>${WS.suppliers.map((s) => html`<option value="t/${s.tenant_id}">${s.name}</option>`)}`.s
    : html`<option value="t/${r.tenant}">${supplier(r.tenant).name}</option>`.s;
  sw.disabled = !isPlatform(); // nothing to switch to
  sw.value = r.ws === 'p' ? 'p' : `t/${r.tenant}`;
  const card = $('#ws-card');
  card.classList.toggle('tenant', r.ws === 't');
  $('#ws-avatar').innerHTML = r.ws === 'p' ? '<svg class="dora-avatar" aria-hidden="true"><use href="#dora"/></svg>'
    : html`<span>${initials(supplier(r.tenant).name)}</span>`.s;
  $('#ws-kind').textContent = r.ws === 'p' ? `Platform workspace · agent ${WS.agent}` : `Tenant workspace · ${kindsLabel(supplier(r.tenant).kinds)}`;
  const nav = r.ws === 'p' ? PLATFORM_NAV : tenantNav(r.tenant);
  $('#nav').innerHTML = html`${nav.map(([label, items]) => html`<p class="nav-label">${label}</p>${items.map(([page, text, ic]) => html`
    <a href="#/${r.base}/${page}" data-page="${page}" ${page === r.page ? 'aria-current="page"' : ''}><svg class="i"><use href="#i-${ic}"/></svg>${text}${page === 'calls' && r.ws === 'p' ? html`<span class="nav-live" id="nav-live" hidden></span>` : ''}</a>`)}`)}`.s;
  $('#search-form').hidden = r.ws !== 'p'; // global search looks through platform calls only
}
$('#ws-switch').addEventListener('change', (e) => go(`#/${e.target.value}/overview`));

let current = { key: null };

async function render({ force = false } = {}) {
  if (document.body.dataset.auth !== 'in') return;
  const r = parseHash();
  const urlHadRange = loadRange(r.params);
  if (!urlHadRange || r.redirected) { // put the remembered range (and a tenant user's own route) in the URL
    ['from', 'to', 'range'].forEach((k) => r.params.delete(k));
    history.replaceState(null, '', `#/${r.base}/${r.page}${r.id ? `/${encodeURIComponent(r.id)}` : ''}?${new URLSearchParams({ ...Object.fromEntries(r.params), ...rangeQuery() })}`);
  }
  paintRange();
  const views = r.ws === 'p' ? PLATFORM : TENANT;
  const view = views[r.page];
  const listParams = new URLSearchParams(r.params);
  const key = `${r.base}/${r.page}?${listParams}`;

  // Drawer routes (#/p/calls/<id>, #/p/customers/<id>): the list underneath renders once and stays.
  if (!force && current.key === key) { syncDrawer(r); return; }
  if (current.key?.split('?')[0] !== key.split('?')[0]) window.scrollTo(0, 0);
  current = { key };
  paintSidebar(r);
  const title = view.title || r.page;
  $('#page-title').textContent = r.ws === 't' ? `${supplier(r.tenant).name} · ${title}` : title;
  const c = { ...ctx, params: r.params, tenant: r.tenant, setParams, go, openCall, openCustomer };
  $('#page-sub').textContent = typeof view.sub === 'function' ? view.sub(c) : view.sub || '';
  document.title = `${$('#page-title').textContent} · travel.voice.ai Console`;
  $('#range').style.visibility = view.usesPeriod === false ? 'hidden' : '';

  ctx.controller?.abort();
  const mine = new AbortController(); // a newer render aborts this one; only the newest may clear aria-busy
  ctx.controller = mine;
  const el = $('#view');
  el.setAttribute('aria-busy', 'true');
  try {
    await view.render(el, { ...c, signal: mine.signal });
  } catch (err) {
    if (err.name === 'AbortError') return;
    el.innerHTML = errorCard(err, 'retry').s;
    $('#retry')?.addEventListener('click', () => render({ force: true }));
  } finally {
    if (ctx.controller === mine) el.setAttribute('aria-busy', 'false');
  }
  syncDrawer(r);
  pollStatus();
}

function syncDrawer(r) {
  if (r.ws === 'p' && r.id && r.page === 'calls') openCall(r.id, { fromRoute: true });
  else if (r.ws === 'p' && r.id && r.page === 'customers') openCustomer(r.id, { fromRoute: true });
  else if (drawerOpen()) closeDrawer({ fromRoute: true });
}

// ---------- Refresh ----------
$('#refresh-btn').addEventListener('click', async () => {
  const b = $('#refresh-btn');
  b.classList.add('spinning');
  await Promise.all([render({ force: true }), pollStatus()]);
  setTimeout(() => b.classList.remove('spinning'), 300);
});

// ---------- Theme ----------
function effectiveTheme() {
  const t = document.documentElement.dataset.theme;
  if (t) return t;
  return matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
}
function paintThemeBtn() {
  const dark = effectiveTheme() === 'dark';
  $('#theme-btn').innerHTML = html`<svg class="i" aria-hidden="true"><use href="#i-${dark ? 'sun' : 'moon'}"/></svg><span>${dark ? 'Light theme' : 'Dark theme'}</span>`.s;
  $('#theme-btn').setAttribute('aria-label', dark ? 'Switch to light theme' : 'Switch to dark theme');
}
$('#theme-btn').addEventListener('click', () => {
  const next = effectiveTheme() === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  try { localStorage.setItem('tva-theme', next); } catch (_) { /* fine */ }
  paintThemeBtn();
  render({ force: true }); // charts read colours at draw time
});

// ---------- Mobile menu ----------
function setMenu(open) {
  $('#side').classList.toggle('open', open);
  $('#scrim').hidden = !open;
  $('#menu-btn').setAttribute('aria-expanded', String(open));
}
$('#menu-btn').addEventListener('click', () => setMenu(!$('#side').classList.contains('open')));
$('#scrim').addEventListener('click', () => setMenu(false));
$('#nav').addEventListener('click', (e) => { if (e.target.closest('a')) setMenu(false); });

// ---------- Global search: the platform's calls list filtered by the query ----------
$('#search-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const q = $('#global-q').value.trim();
  go(`#/p/calls${q ? `?q=${encodeURIComponent(q)}` : ''}`);
});
document.addEventListener('keydown', (e) => {
  if (e.key === '/' && !/input|textarea|select/i.test(document.activeElement.tagName) && !drawerOpen()) {
    const input = $('#global-q');
    if (input.offsetParent) { e.preventDefault(); input.focus(); }
  }
});

// ---------- Gateway status (Dora online/offline, live calls) ----------
async function pollStatus() {
  const card = $('#agent-card');
  if (document.body.dataset.auth !== 'in' || !isPlatform()) return; // /status is platform-only (403 otherwise)
  try {
    const s = await api('/status', { from: '', to: '' });
    card.classList.toggle('online', s.gateway.ok);
    card.classList.toggle('offline', !s.gateway.ok);
    $('#agent-status').textContent = s.gateway.ok ? 'Online · answering calls' : 'Gateway offline';
    const live = $('#nav-live');
    if (live) { live.hidden = !s.calls_live; live.textContent = s.calls_live ? `${s.calls_live} live` : ''; }
  } catch (_) {
    card.classList.remove('online');
    card.classList.add('offline');
    $('#agent-status').textContent = 'Status unknown';
  }
}

window.addEventListener('hashchange', () => render());
window.addEventListener('popstate', () => render());

// ---------- Sign-in, sign-out ----------
const ROLE_TEXT = { platform_admin: 'Platform admin', tenant_user: 'Tenant user' };
function setAuth(state) { document.body.dataset.auth = state; }

function showLogin(message = '') {
  // Drop everything the last user could see: open drawer, in-flight requests, the rendered view.
  ctx.controller?.abort();
  closeDrawer({ fromRoute: true });
  $('#view').innerHTML = '';
  current = { key: null };
  Object.assign(ME, { email: '', name: '', role: '', tenant_id: '' });
  setAuth('out');
  setMenu(false);
  document.title = 'Sign in · travel.voice.ai Console';
  const err = $('#login-error');
  err.hidden = !message;
  err.textContent = message;
  $('#login-password').value = '';
  $($('#login-email').value ? '#login-password' : '#login-email').focus();
}
window.addEventListener('tv:signed-out', () => { if (document.body.dataset.auth === 'in') showLogin('Your session ended. Sign in again.'); });

$('#login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const email = $('#login-email').value.trim();
  const password = $('#login-password').value;
  const err = $('#login-error');
  if (!email || !password) { err.textContent = 'Enter your email and password.'; err.hidden = false; return; }
  const btn = $('#login-btn');
  btn.disabled = true;
  btn.textContent = 'Signing in…';
  try {
    // Not util.api: a 401 here is a wrong password, not an ended session.
    const res = await fetch('/admin/api/auth/login', {
      method: 'POST', credentials: 'same-origin',
      headers: { 'Content-Type': 'application/json', 'X-Console': '1' },
      body: JSON.stringify({ email, password }),
    });
    if (res.ok) { await start(await res.json()); return; }
    err.textContent = res.status === 429 ? 'Too many sign-in attempts from here. Wait a few minutes and try again.'
      : res.status === 401 ? 'Email or password not accepted.' : `Sign-in failed (server answered ${res.status}).`;
    err.hidden = false;
    $('#login-password').value = '';
    $('#login-password').focus();
  } catch (_) {
    err.textContent = 'Could not reach the console server.';
    err.hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = 'Sign in';
  }
});

$('#logout-btn').addEventListener('click', async () => {
  try { await apiPost('/auth/logout'); } catch (_) { /* the session is dropped on screen either way */ }
  showLogin();
});

/** Enter the console as `me` ({email, name, role, tenant_id} from /auth/me or /auth/login). */
async function start(me) {
  Object.assign(ME, me);
  // Platform name, agent and the supplier list come from the database, so the first render waits for them.
  try { setWorkspace(await api('/workspace', { from: '', to: '' })); } catch (err) { if (err.status === 401) return; }
  $('#agent-name').textContent = WS.agent;
  $('#agent-card').hidden = !isPlatform();
  $('#me-email').textContent = ME.email;
  $('#me-role').textContent = isPlatform() ? ROLE_TEXT.platform_admin : `${ROLE_TEXT.tenant_user} · ${supplier(ME.tenant_id).name}`;
  $('#side-sub').textContent = isPlatform() ? `Platform console · ${WS.agent}` : 'Tenant console';
  setAuth('in');
  current = { key: null };
  await render({ force: true });
}

async function boot() {
  $('#range-preset').innerHTML = html`${PRESETS.map(([v, l]) => html`<option value="${v}">${l}</option>`)}<option value="custom">Custom</option>`.s;
  let me = null;
  try {
    const res = await fetch('/admin/api/auth/me', { credentials: 'same-origin' });
    if (res.ok) me = await res.json();
  } catch (_) { /* server down: the form says so on submit */ }
  if (me) await start(me); else showLogin();
}

paintThemeBtn();
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => { paintThemeBtn(); render({ force: true }); });
boot();
setInterval(() => { if (!document.hidden) pollStatus(); }, 30000);
