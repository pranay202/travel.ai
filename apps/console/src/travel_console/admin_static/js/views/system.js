// System health: the services Dora depends on (Postgres, voice gateway, tool gateway), every tenant's row counts
// (read in each tenant's own transaction) and the demo-data commands. Data: GET /admin/api/platform/system.
import { WS, api, html, icon, n0, full } from '../util.js';

export const title = 'System health';
export const sub = () => `Services behind ${WS.agent}, and what is in the database`;
export const usesPeriod = false; // the date range does not apply here

function service(name, ok, lines, ic) {
  return html`<section class="card c-4"><div class="card-h"><div style="display:flex;gap:12px;align-items:center">
      <span class="ws-avatar" style="width:36px;height:36px">${icon(ic)}</span><div><h2>${name}</h2></div></div>
      ${ok ? html`<span class="badge good">${icon('check')}Healthy</span>` : html`<span class="badge bad">${icon('alert')}Down</span>`}</div>
    <div class="card-b"><dl class="kv">${lines.map(([k, v]) => html`<dt>${k}</dt><dd>${v}</dd>`)}</dl></div></section>`;
}

export async function render(el, ctx) {
  el.innerHTML = html`<div class="grid"><div class="skel skel-card c-4"></div><div class="skel skel-card c-4"></div><div class="skel skel-card c-4"></div></div>`.s;
  const s = await api('/platform/system', {}, ctx.signal);
  const db = s.database;
  el.innerHTML = html`
    <div class="grid">
      ${service('Postgres', db.ok, [['Stats query', `${db.ms} ms`], ['Size', db.db_size], ['Open confirmations', n0(db.open_actions)]], 'db')}
      ${service('Voice gateway', s.gateway.ok, [['URL', html`<span class="mono">${s.gateway.url}</span>`],
        ['Answer', s.gateway.ok ? 'GET /health returned 200' : String(s.gateway.detail)], ['Live calls', n0(db.calls_live)]], 'wave')}
      ${service('Tool gateway', true, [['Runs in', html`<span class="mono">voice-gateway</span>`], ['Tools', n0(s.tools.length)],
        ['Server time', full(s.server_time)]], 'tool')}

      <section class="card c-8"><div class="card-h"><div><h2>Data per tenant</h2><p>Rows each tenant holds, read in its own transaction</p></div></div>
        <div class="card-b flush"><div class="table-wrap"><table>
          <thead><tr><th>Tenant</th><th class="num">Calls</th><th class="num">Customers</th><th class="num">Trips</th>
            <th class="num">Reservations</th><th class="num">Flights</th><th class="num">Partner calls</th><th class="num">Console reads</th></tr></thead>
          <tbody>${s.tenants.map((t) => html`<tr><td><b>${t.name}</b><span class="sub mono">${t.tenant_id} · ${t.kind}</span></td>
            <td class="num">${n0(t.calls)}</td><td class="num">${n0(t.customers)}</td><td class="num">${n0(t.trips)}</td>
            <td class="num">${n0(t.reservations)}</td><td class="num">${n0(t.flights)}</td><td class="num">${n0(t.partner_calls)}</td>
            <td class="num">${t.kind === 'platform' ? '–' : n0(t.platform_reads)}</td></tr>`)}</tbody></table></div>
          <p class="muted" style="padding:10px 16px">Transcript turns ${n0(db.turns)} · tool calls ${n0(db.tool_calls)}. “Console reads” is
          the audit each tenant keeps of platform-console requests that read its rows.</p></div></section>

      <section class="card c-4"><div class="card-h"><div><h2>Demo data</h2><p>${n0(s.tenants[0].demo_calls)} of ${n0(s.tenants[0].calls)} calls are demo rows</p></div></div>
        <div class="card-b"><p class="muted" style="margin-bottom:10px">Run from the repository root:</p>
          <dl class="kv"><dt>Reset + history</dt><dd><code class="code">uv run travel-core seed --history</code></dd>
          <dt>Reset only</dt><dd><code class="code">uv run travel-core seed</code></dd>
          <dt>Migrations</dt><dd><code class="code">${(db.migrations || []).join(', ')}</code></dd></dl></div></section>

      <section class="card c-12"><div class="card-h"><div><h2>Tools available to ${s.workspace.agent}</h2><p>The only way the agent touches booking data</p></div></div>
        <div class="card-b" style="display:flex;flex-wrap:wrap;gap:8px">${s.tools.map((t) => html`<span class="badge outline mono">${icon('tool')}${t}</span>`)}</div></section>
    </div>`.s;
}
