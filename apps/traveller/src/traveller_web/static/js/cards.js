// Cards for what Dora's tools returned: options to pick, a quote to agree to, a booked trip, a flight's status.
// The shapes are listed in cards.py. Used by the conversation (app.js) and by the trip list (account.js).

import { el } from './dom.js';

function amounts(rows) {
  if (!rows?.length) return null;
  const list = el('dl', 'amounts');
  rows.forEach(([name, value]) => {
    list.append(el('div', name === 'Total to pay' || name === 'Refund' ? 'sum' : '', el('dt', '', name), el('dd', '', value)));
  });
  return list;
}

function options(card, say) {
  return card.items.map((item) => {
    const choices = el('div', 'choices');
    item.choices.forEach((c) => {
      const button = el('button', '', el('small', '', c.label), el('b', '', c.amount));
      button.type = 'button';
      button.addEventListener('click', () => say(c.say));
      choices.append(button);
    });
    return el('div', 'option', el('h4', '', item.title), ...item.details.map((d) => el('p', '', d)), choices);
  });
}

const STATUS = { confirmed: 'Confirmed', changed: 'Changed', cancelled: 'Cancelled', partly_cancelled: 'Partly cancelled',
  scheduled: 'On time', on_time: 'On time', delayed: 'Delayed' };
const statusWord = (s) => STATUS[s] || s;
const isBad = (s) => ['cancelled', 'partly_cancelled', 'delayed'].includes(s);

/** One card as a list item. `say(text)` is called when a choice is clicked; `extra` nodes go at the end of a trip. */
export function cardNode(card, { say, extra = [] } = {}) {
  const node = el('li', `card card-${card.kind}`, el('h3', '', card.title));
  if (card.kind === 'options') node.append(...options(card, say));
  if (card.kind === 'quote') {
    node.append(el('div', 'card-body', el('ul', 'lines', ...card.lines.map((l) => el('li', '', l))), amounts(card.amounts), el('p', 'note', card.note)));
  }
  if (card.kind === 'flight') {
    node.append(el('div', 'card-body', el('p', `state ${isBad(card.status) ? 'bad' : ''}`, statusWord(card.status)), ...card.details.map((d) => el('p', '', d))));
  }
  if (card.kind === 'trip') {
    const lines = card.lines.map((l) => el('li', l.status === 'cancelled' ? 'off' : '', l.text));
    node.append(
      el('div', 'ref', el('span', '', 'Booking reference'), el('strong', '', card.reference)),
      el('div', 'card-body', el('p', 'who', card.travellers.join(', ')), el('ul', 'lines', ...lines),
        card.status === 'confirmed' ? null : el('p', `state ${isBad(card.status) ? 'bad' : ''}`, statusWord(card.status)), amounts(card.amounts),
        ...extra),
    );
  }
  return node;
}
