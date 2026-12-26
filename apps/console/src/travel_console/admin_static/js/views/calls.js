// Platform Calls: every call Dora took, with the customer (name, masked phone, email), duration, the services she
// mentioned at each tenant (a chip per tenant, ticked when booked there), voice cost, per-minute charge and sale
// value. Filters live in the URL; a row opens #/p/calls/<id> (drawer.js). Data: GET /admin/api/platform/calls.
import {
  WS, html, dur, money, dayTime, GROUPS, INTENT_LABEL, DIRECTION, outcomeBadge, directionCell, person,
  serviceChips, rangeText,
} from '../util.js';
import { listPage } from '../list.js';

export const title = 'Calls';
export const sub = () => `Every call ${WS.agent} took, ${rangeText()}, with the services she found and booked`;

export function render(el, ctx) {
  return listPage(el, ctx, {
    endpoint: '/platform/calls', noun: 'calls', search: 'Name, email, number, trip ref, summary',
    filters: [
      { key: 'tenant', label: 'Tenant', options: [['', 'Any tenant'], ...WS.suppliers.map((s) => [s.tenant_id, s.name])] },
      { key: 'tenant_mode', label: 'Tenant was', options: [['', 'Mentioned'], ['booked', 'Booked']] },
      { key: 'outcome', label: 'Outcome', options: [['', 'All outcomes'], ...GROUPS.map((g) => [g.key, g.label])] },
      { key: 'intent', label: 'Intent', options: [['', 'All intents'], ...Object.entries(INTENT_LABEL)] },
      { key: 'direction', label: 'Line', options: [['', 'All lines'], ...Object.entries(DIRECTION).map(([k, v]) => [k, v.label])] },
    ],
    columns: [['Started'], ['Customer'], ['Intent'], ['Outcome'], ['Services'], ['Duration', 'num'], ['Voice cost', 'num'],
      ['Minute charge', 'num'], ['Sale', 'num']],
    row: (c) => html`<tr class="clickable" tabindex="0" data-id="${c.id}">
      <td class="nowrap">${dayTime(c.started_at)}<span class="sub">${directionCell(c.direction)}</span></td>
      <td>${person(c.customer_name, [c.caller_masked, c.customer_email].filter(Boolean).join(' · '))}</td>
      <td class="nowrap">${INTENT_LABEL[c.intent] || '–'}${c.booking_ref ? html`<span class="sub mono">${c.booking_ref}</span>` : ''}</td>
      <td>${outcomeBadge(c.outcome)}</td>
      <td>${serviceChips(c.services)}</td>
      <td class="num">${dur(c.duration_s)}</td>
      <td class="num">${money(c.voice_cost)}</td>
      <td class="num">${c.minute_charge ? money(c.minute_charge) : html`<span class="muted">–</span>`}</td>
      <td class="num">${c.sale_value ? money(c.sale_value) : html`<span class="muted">–</span>`}</td></tr>`,
    open: (id) => ctx.openCall(id),
    empty: ['No calls match', 'Try a wider date range or clear a filter.', 'phone'],
    csv: { file: 'calls.csv', cols: [
      ['started_at', (r) => r.started_at], ['conversation_id', (r) => r.id], ['direction', (r) => r.direction],
      ['customer', (r) => r.customer_name], ['email', (r) => r.customer_email], ['caller', (r) => r.caller_masked],
      ['intent', (r) => r.intent], ['outcome', (r) => r.outcome], ['trip', (r) => r.booking_ref],
      ['mentioned', (r) => (r.services || []).map((s) => s.tenant).join(' ')],
      ['booked', (r) => (r.services || []).filter((s) => s.booked).map((s) => s.tenant).join(' ')],
      ['duration_s', (r) => r.duration_s], ['voice_cost_inr', (r) => r.voice_cost], ['minute_charge_inr', (r) => r.minute_charge],
      ['sale_value_inr', (r) => r.sale_value],
    ].map(([label, get]) => ({ label, get })) },
  });
}
