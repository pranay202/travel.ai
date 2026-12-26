// Hand-written SVG charts (no chart library: CONSTRAINTS #10, no new dependencies). Each chart measures its
// container, draws at that width, and redraws when the container resizes. Marks follow the dataviz spec: thin bars
// with 4px rounded data ends, 2px surface gaps between stacked segments, recessive grid, hover tooltip on every mark.
import { $, esc, n0 } from './util.js';

const NS = 'http://www.w3.org/2000/svg';
const observers = new WeakMap();

/** Draw now and again whenever the element's width changes. */
function responsive(el, draw) {
  observers.get(el)?.disconnect();
  let w = 0;
  const ro = new ResizeObserver(() => {
    const nw = Math.round(el.clientWidth);
    if (nw && nw !== w) { w = nw; draw(nw); }
  });
  ro.observe(el);
  observers.set(el, ro);
}

function niceMax(v) {
  if (v <= 0) return 4;
  const p = 10 ** Math.floor(Math.log10(v));
  const m = v / p;
  return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * p;
}

/** Rect with rounded top corners only (bars grow from the baseline). */
function topRounded(x, y, w, h, r) {
  r = Math.max(0, Math.min(r, w / 2, h));
  return `M${x},${y + h}V${y + r}Q${x},${y} ${x + r},${y}H${x + w - r}Q${x + w},${y} ${x + w},${y + r}V${y + h}Z`;
}

// ---------- Tooltip ----------
const tip = () => $('#tip');
export function showTip(htmlStr, evt) {
  const t = tip();
  t.innerHTML = htmlStr;
  t.hidden = false;
  const pad = 14;
  const { innerWidth: W, innerHeight: H } = window;
  const r = t.getBoundingClientRect();
  let x = evt.clientX + pad;
  let y = evt.clientY + pad;
  if (x + r.width > W - 8) x = evt.clientX - r.width - pad;
  if (y + r.height > H - 8) y = evt.clientY - r.height - pad;
  t.style.left = `${Math.max(8, x)}px`;
  t.style.top = `${Math.max(8, y)}px`;
}
export const hideTip = () => { tip().hidden = true; };
const tipRow = (label, value, color) =>
  `<div class="row"><span>${color ? `<i class="sw" style="--c:${color}"></i>` : ''}${esc(label)}</span><b>${esc(value)}</b></div>`;

/**
 * Stacked bars over days. data: [{label, ...values}], series: [{key, label, color}].
 * opts.onBar(i) is called on click (used to drill into the calls list for that day).
 */
export function stackedBars(el, data, series, opts = {}) {
  const H = opts.height || 260;
  responsive(el, (W) => {
    const m = { t: 10, r: 4, b: 26, l: 34 };
    const iw = W - m.l - m.r;
    const ih = H - m.t - m.b;
    const totals = data.map((d) => series.reduce((s, k) => s + (d[k.key] || 0), 0));
    const max = niceMax(Math.max(...totals, 1));
    const step = iw / data.length;
    const bw = Math.max(2, Math.min(28, step * 0.62));
    const y = (v) => m.t + ih - (v / max) * ih;
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * max);
    const labelEvery = Math.ceil(data.length / Math.max(2, Math.floor(iw / 64)));

    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || 'Stacked bar chart')}">`;
    for (const t of ticks) {
      s += `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`;
      s += `<text x="${m.l - 8}" y="${y(t) + 4}" text-anchor="end">${n0(t)}</text>`;
    }
    data.forEach((d, i) => {
      const cx = m.l + step * i + step / 2;
      const x = cx - bw / 2;
      let acc = 0;
      s += `<g class="bar-col" data-i="${i}">`;
      const visible = series.filter((k) => d[k.key] > 0);
      visible.forEach((k, j) => {
        const v = d[k.key];
        const y0 = y(acc);
        const y1 = y(acc + v);
        const h = Math.max(0, y0 - y1 - (j > 0 ? 2 : 0)); // 2px surface gap below every segment but the first
        const top = y1;
        if (j === visible.length - 1) s += `<path d="${topRounded(x, top, bw, h, 4)}" fill="${k.color}"/>`;
        else s += `<rect x="${x}" y="${top}" width="${bw}" height="${h}" fill="${k.color}"/>`;
        acc += v;
      });
      s += `</g>`;
      if (i % labelEvery === 0 || i === data.length - 1 && data.length < 10) {
        s += `<text x="${cx}" y="${H - 8}" text-anchor="middle">${esc(d.short || d.label)}</text>`;
      }
      s += `<rect class="hit" data-i="${i}" x="${m.l + step * i}" y="${m.t}" width="${step}" height="${ih}"/>`;
    });
    s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}"/></svg>`;
    el.innerHTML = s;

    const cols = el.querySelectorAll('.bar-col');
    el.querySelectorAll('.hit').forEach((hit) => {
      const i = +hit.dataset.i;
      const d = data[i];
      hit.addEventListener('mousemove', (e) => {
        cols.forEach((c, j) => c.classList.toggle('dim', j !== i));
        showTip(`<h4>${esc(d.label)}</h4>${series.slice().reverse().map((k) => tipRow(k.label, n0(d[k.key] || 0), k.color)).join('')}
          <div class="row total"><span>Total calls</span><b>${n0(totals[i])}</b></div>`, e);
      });
      hit.addEventListener('mouseleave', () => { cols.forEach((c) => c.classList.remove('dim')); hideTip(); });
      if (opts.onBar) hit.addEventListener('click', () => opts.onBar(i));
    });
  });
}

/** Tiny trend line for KPI tiles. Colour comes from CSS `color` on the container. */
export function sparkline(el, values) {
  const pts = values.map((v) => (v == null ? null : v));
  const real = pts.filter((v) => v != null);
  if (real.length < 2) { el.innerHTML = ''; return; }
  const W = 140, H = 34, p = 3;
  const min = Math.min(...real), max = Math.max(...real);
  const span = max - min || 1;
  const xy = pts.map((v, i) => (v == null ? null : [p + (i / (pts.length - 1)) * (W - 2 * p), H - p - ((v - min) / span) * (H - 2 * p)]));
  const line = xy.filter(Boolean).map((q, i) => `${i ? 'L' : 'M'}${q[0].toFixed(1)},${q[1].toFixed(1)}`).join('');
  const first = xy.find(Boolean), last = [...xy].reverse().find(Boolean);
  const area = `${line}L${last[0]},${H}L${first[0]},${H}Z`;
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" aria-hidden="true" style="width:100%;height:100%">
    <path d="${area}" fill="currentColor" opacity=".10"/>
    <path d="${line}" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round" stroke-linecap="round" vector-effect="non-scaling-stroke"/>
    <circle cx="${last[0]}" cy="${last[1]}" r="2.6" fill="currentColor"/></svg>`;
}

/** Day-of-week x hour grid. cells: [{dow 1-7, hour 0-23, n}]. One hue, light to dark (sequential). */
export function heatmap(el, cells, opts = {}) {
  const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const grid = Array.from({ length: 7 }, () => Array(24).fill(0));
  cells.forEach((c) => { grid[c.dow - 1][c.hour] = c.n; });
  const max = Math.max(1, ...cells.map((c) => c.n));
  responsive(el, (W) => {
    const m = { t: 4, r: 2, b: 20, l: 36 };
    const cw = (W - m.l - m.r) / 24;
    const ch = Math.max(16, Math.min(28, cw * 0.9));
    const H = m.t + ch * 7 + m.b;
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || 'Calls by weekday and hour')}">`;
    grid.forEach((row, r) => {
      s += `<text x="${m.l - 8}" y="${m.t + r * ch + ch / 2 + 4}" text-anchor="end">${days[r]}</text>`;
      row.forEach((n, h) => {
        const f = n / max;
        const mix = n === 0 ? 0 : Math.round(12 + f * 88);
        const fill = n === 0 ? 'var(--surface-3)' : `color-mix(in oklab, var(--s1) ${mix}%, var(--surface))`;
        s += `<rect class="cell" data-r="${r}" data-h="${h}" x="${m.l + h * cw + 1}" y="${m.t + r * ch + 1}" width="${Math.max(1, cw - 2)}" height="${ch - 2}" rx="3" fill="${fill}"/>`;
      });
    });
    for (let h = 0; h < 24; h += cw < 22 ? 3 : 2) {
      s += `<text x="${m.l + h * cw + cw / 2}" y="${H - 5}" text-anchor="middle">${String(h).padStart(2, '0')}</text>`;
    }
    s += `</svg>`;
    el.innerHTML = s;
    el.querySelectorAll('.cell').forEach((c) => {
      const r = +c.dataset.r, h = +c.dataset.h;
      c.addEventListener('mousemove', (e) => showTip(`<h4>${days[r]} ${String(h).padStart(2, '0')}:00–${String(h).padStart(2, '0')}:59</h4>${tipRow('Calls', n0(grid[r][h]))}`, e));
      c.addEventListener('mouseleave', hideTip);
    });
  });
  return max;
}

/** Histogram of latency buckets with reference lines (p50, p95, target). buckets: [{bucket, n}] in ms. */
export function histogram(el, buckets, refs = [], opts = {}) {
  const H = opts.height || 220;
  responsive(el, (W) => {
    const m = { t: 22, r: 8, b: 26, l: 34 };
    const iw = W - m.l - m.r, ih = H - m.t - m.b;
    const lo = 300, hi = 2200, size = 100;
    const bins = [];
    for (let b = lo; b < hi; b += size) bins.push({ b, n: 0 });
    buckets.forEach(({ bucket, n }) => {
      const i = Math.min(bins.length - 1, Math.max(0, Math.floor((bucket - lo) / size)));
      bins[i].n += n;
    });
    const max = niceMax(Math.max(...bins.map((x) => x.n), 1));
    const x = (v) => m.l + ((v - lo) / (hi - lo)) * iw;
    const y = (v) => m.t + ih - (v / max) * ih;
    const bw = iw / bins.length;
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || 'Latency distribution')}">`;
    [0, 0.5, 1].forEach((f) => {
      s += `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${y(f * max)}" y2="${y(f * max)}"/><text x="${m.l - 8}" y="${y(f * max) + 4}" text-anchor="end">${n0(f * max)}</text>`;
    });
    bins.forEach((bn, i) => {
      const h = m.t + ih - y(bn.n);
      s += `<path class="hb" data-i="${i}" d="${topRounded(x(bn.b) + 1, y(bn.n), bw - 2, h, 3)}" fill="var(--s3)"/>`;
      s += `<rect class="hit" data-i="${i}" x="${x(bn.b)}" y="${m.t}" width="${bw}" height="${ih}"/>`;
    });
    for (let v = 400; v < hi; v += 400) s += `<text x="${x(v)}" y="${H - 8}" text-anchor="middle">${(v / 1000).toFixed(1)}s</text>`;
    refs.forEach((r, k) => {
      if (r.value == null) return;
      const rx = x(Math.min(hi, Math.max(lo, r.value)));
      s += `<line class="ref" x1="${rx}" x2="${rx}" y1="${m.t - 4}" y2="${m.t + ih}"/>`;
      s += `<text class="ref-label" x="${rx + (k % 2 ? -6 : 6)}" y="${m.t - 8}" text-anchor="${k % 2 ? 'end' : 'start'}">${esc(r.label)}</text>`;
    });
    s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}"/></svg>`;
    el.innerHTML = s;
    const total = bins.reduce((a, b) => a + b.n, 0) || 1;
    el.querySelectorAll('.hit').forEach((hit) => {
      const bn = bins[+hit.dataset.i];
      hit.addEventListener('mousemove', (e) => showTip(`<h4>${bn.b}–${bn.b + size - 1} ms${bn.b + size >= hi ? ' and slower' : ''}</h4>${tipRow('Agent turns', n0(bn.n))}${tipRow('Share', `${((bn.n / total) * 100).toFixed(1)}%`)}`, e));
      hit.addEventListener('mouseleave', hideTip);
    });
  });
}

/**
 * P&L over days: income and cost as paired thin bars, profit as a line with dots (it can go below zero).
 * data: [{label, short, income, cost, profit}]; opts.fmt formats money for the axis and tooltip;
 * opts.colors = {income, cost, profit}; opts.onBar(i) on click.
 */
export function pnlChart(el, data, opts = {}) {
  const H = opts.height || 260;
  const fmt = opts.fmt || n0;
  const C = { income: 'var(--s1)', cost: 'var(--s4)', profit: 'var(--ink)', ...(opts.colors || {}) };
  responsive(el, (W) => {
    const m = { t: 12, r: 6, b: 26, l: 56 };
    const iw = W - m.l - m.r;
    const ih = H - m.t - m.b;
    const hi = niceMax(Math.max(1, ...data.flatMap((d) => [d.income, d.cost, d.profit])));
    const lowest = Math.min(0, ...data.map((d) => d.profit));
    const lo = lowest < 0 ? -niceMax(-lowest) : 0;
    const y = (v) => m.t + ih - ((v - lo) / (hi - lo)) * ih;
    const step = iw / Math.max(1, data.length);
    const bw = Math.max(1.5, Math.min(12, step * 0.32));
    const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => lo + f * (hi - lo));
    const labelEvery = Math.ceil(data.length / Math.max(2, Math.floor(iw / 64)));
    let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(opts.label || 'Income, cost and profit by day')}">`;
    for (const t of ticks) {
      s += `<line class="gridline" x1="${m.l}" x2="${W - m.r}" y1="${y(t)}" y2="${y(t)}"/>`;
      s += `<text x="${m.l - 8}" y="${y(t) + 4}" text-anchor="end">${esc(fmt(t))}</text>`;
    }
    const pts = [];
    data.forEach((d, i) => {
      const cx = m.l + step * i + step / 2;
      s += `<g class="bar-col" data-i="${i}">`;
      for (const [k, x] of [['income', cx - bw - 1], ['cost', cx + 1]]) {
        const v = Math.max(0, d[k]);
        const h = Math.max(0, y(0) - y(v));
        if (h > 0) s += `<path d="${topRounded(x, y(v), bw, h, 3)}" fill="${C[k]}"/>`;
      }
      s += `</g>`;
      pts.push([cx, y(d.profit)]);
      if (i % labelEvery === 0) s += `<text x="${cx}" y="${H - 8}" text-anchor="middle">${esc(d.short || d.label)}</text>`;
      s += `<rect class="hit" data-i="${i}" x="${m.l + step * i}" y="${m.t}" width="${step}" height="${ih}"/>`;
    });
    s += `<line class="axis" x1="${m.l}" x2="${W - m.r}" y1="${y(0)}" y2="${y(0)}"/>`;
    s += `<polyline fill="none" stroke="${C.profit}" stroke-width="1.8" stroke-linejoin="round" points="${pts.map((p) => p.join(',')).join(' ')}"/>`;
    if (data.length <= 45) s += pts.map(([x, yy]) => `<circle cx="${x}" cy="${yy}" r="2.4" fill="${C.profit}"/>`).join('');
    s += `</svg>`;
    el.innerHTML = s;
    const cols = el.querySelectorAll('.bar-col');
    el.querySelectorAll('.hit').forEach((hit) => {
      const i = +hit.dataset.i;
      const d = data[i];
      hit.addEventListener('mousemove', (e) => {
        cols.forEach((c, j) => c.classList.toggle('dim', j !== i));
        showTip(`<h4>${esc(d.label)}</h4>${tipRow('Income', fmt(d.income), C.income)}${tipRow('Cost', fmt(d.cost), C.cost)}
          <div class="row total"><span>Profit</span><b>${esc(fmt(d.profit))}</b></div>`, e);
      });
      hit.addEventListener('mouseleave', () => { cols.forEach((c) => c.classList.remove('dim')); hideTip(); });
      if (opts.onBar) hit.addEventListener('click', () => opts.onBar(i));
    });
  });
}
