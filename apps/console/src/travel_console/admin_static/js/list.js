// One list page: search, filters, a table, the pager and CSV export, all driven by the URL. Every table in both
// workspaces is built here, so each one has the same date range (sent by util.api), the same pager and the same
// "changing a filter goes back to page 1" rule (spec 2026-12-26 §4).
//
// cfg = {
//   endpoint: '/platform/calls',               API path (util.api adds from/to)
//   noun: 'calls',                             for the pager ("1–25 of 312 calls")
//   search: 'Name, ref…' | null,               placeholder of the search box (param q), or no search
//   filters: [{ key, label, options: [[value, label], …] }],   selects; value '' = all
//   columns: [['Label', 'num'?], …],
//   row: (item) => html`<tr>…</tr>`,            rows with data-id open cfg.open(id)
//   open: (id, item) => void,                   optional
//   summary: (data) => html,                    optional block above the table (stat row)
//   empty: ['Title', 'Text', 'icon'],
//   csv: { file, cols: [{ label, get }] },      optional
//   extra: (f) => ({…}),                        optional extra API params from the filter state
// }
import { api, html, icon, emptyState, downloadCsv, pager, PAGE_SIZES, $ } from './util.js';

const skeleton = (cols) => html`<tr><td colspan="${cols}"><div class="skel" style="height:220px"></div></td></tr>`;

export async function listPage(el, ctx, cfg) {
  const p = ctx.params;
  const f = { q: p.get('q') || '' };
  for (const x of cfg.filters || []) f[x.key] = p.get(x.key) || '';
  let page = Math.max(0, +(p.get('page') || 0));
  let size = PAGE_SIZES.includes(+p.get('size')) ? +p.get('size') : 25;

  el.innerHTML = html`
    <div id="list-summary"></div>
    <div class="toolbar">
      ${cfg.search ? html`<form class="search" id="list-search" role="search">${icon('search')}
        <label class="sr" for="list-q">Search</label>
        <input id="list-q" type="search" value="${f.q}" placeholder="${cfg.search}" autocomplete="off"></form>` : ''}
      ${(cfg.filters || []).map((x) => html`<div class="field"><label for="f-${x.key}">${x.label}</label>
        <select id="f-${x.key}" data-key="${x.key}">${x.options.map(([v, l]) => html`<option value="${v}" ${f[x.key] === v ? 'selected' : ''}>${l}</option>`)}</select></div>`)}
      <span class="grow"></span>
      ${cfg.csv ? html`<button class="btn" id="list-export" type="button">${icon('download')}Export CSV</button>` : ''}
    </div>
    <section class="card"><div class="table-wrap"><table>
      <thead><tr>${cfg.columns.map(([label, cls]) => html`<th class="${cls || ''}">${label}</th>`)}</tr></thead>
      <tbody id="list-body">${skeleton(cfg.columns.length)}</tbody></table></div>
      <div class="pager" id="list-pager"></div></section>`.s;

  let last = [];
  const sync = () => {
    const keep = Object.fromEntries(Object.entries(f).filter(([, v]) => v));
    ctx.setParams({ ...keep, page: page || '', size: size === 25 ? '' : size });
  };
  async function load() {
    const data = await api(cfg.endpoint, { ...f, ...(cfg.extra ? cfg.extra(f) : {}), limit: size, offset: page * size }, ctx.signal);
    last = data.items;
    if (cfg.summary) $('#list-summary', el).innerHTML = cfg.summary(data).s;
    const [t, tx, ic] = cfg.empty || ['Nothing here', 'Try a wider date range or clear a filter.', 'search'];
    $('#list-body', el).innerHTML = data.items.length
      ? html`${data.items.map(cfg.row)}`.s
      : html`<tr><td colspan="${cfg.columns.length}">${emptyState(t, tx, ic)}</td></tr>`.s;
    pager($('#list-pager', el), { total: data.total, page, size, noun: cfg.noun }, (next) => {
      ({ page, size } = next);
      sync();
      load();
      el.querySelector('.table-wrap')?.scrollIntoView({ block: 'nearest' });
    });
  }
  const refilter = () => { page = 0; sync(); load(); };

  if (cfg.search) {
    let timer;
    $('#list-search', el).addEventListener('submit', (e) => { e.preventDefault(); f.q = $('#list-q', el).value.trim(); refilter(); });
    $('#list-q', el).addEventListener('input', (e) => {
      clearTimeout(timer);
      timer = setTimeout(() => { f.q = e.target.value.trim(); refilter(); }, 300);
    });
  }
  el.querySelectorAll('select[data-key]').forEach((s) => s.addEventListener('change', () => { f[s.dataset.key] = s.value; refilter(); }));
  if (cfg.open) {
    const open = (tr) => { if (tr) cfg.open(tr.dataset.id, last.find((x) => String(x.id) === tr.dataset.id)); };
    $('#list-body', el).addEventListener('click', (e) => { if (!e.target.closest('a')) open(e.target.closest('tr[data-id]')); });
    $('#list-body', el).addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(e.target.closest('tr[data-id]')); }
    });
  }
  if (cfg.csv) $('#list-export', el).addEventListener('click', () => downloadCsv(cfg.csv.file, cfg.csv.cols, last));
  await load();
}
