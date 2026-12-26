// Signing in with an emailed code, and the signed-in traveller's own trips. API: account.py.

import { cardNode } from './cards.js';
import { $, button, el } from './dom.js';

export let account = null; // { email, first_name, last_name } once signed in
let challenge = null; // names the code this browser asked for
let talkAbout = () => {};

async function api(path, body) {
  const options = body === undefined ? {} : {
    method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Traveller': '1' }, body: JSON.stringify(body),
  };
  let res;
  try {
    res = await fetch(`/api${path}`, options);
  } catch {
    throw new Error('We could not reach the server. Check your connection and try again.');
  }
  const data = await res.json().catch(() => ({}));
  if (res.ok) return data;
  const error = new Error(typeof data.detail === 'string' ? data.detail : 'Something went wrong. Please try again.');
  error.status = res.status;
  throw error;
}

function fail(text) { $('form-error').textContent = text || ''; $('form-error').hidden = !text; }

function step(name) {
  for (const s of ['email', 'code', 'name']) $(`${s}-form`).hidden = s !== name;
  fail('');
}

// ---------- Signed in or not ----------
function show(me) {
  account = me;
  if (me.needs_name) {
    document.body.dataset.auth = 'out';
    step('name');
    $('first').focus();
    return;
  }
  document.body.dataset.auth = 'in';
  $('me').textContent = me.email;
  $('start-title').textContent = `Where to next, ${me.first_name}?`;
  loadTrips();
}

export function onSignedOut(message) {
  account = null;
  document.body.dataset.auth = 'out';
  $('start-title').textContent = 'Tell Dora where you’re going';
  $('trip-list').replaceChildren();
  $('trips').hidden = true;
  $('code').value = '';
  step('email');
  fail(message);
}

/** Run a form's request with its button disabled, and show what went wrong under the form. */
function onSubmit(id, run) {
  $(id).addEventListener('submit', async (e) => {
    e.preventDefault();
    const submit = e.target.querySelector('[type="submit"]');
    if (submit.disabled) return;
    submit.disabled = true;
    fail('');
    try {
      await run();
    } catch (error) {
      if (error.status === 401) onSignedOut('Please sign in again.');
      else fail(error.message);
    } finally {
      submit.disabled = false;
    }
  });
}

// ---------- Trips ----------
export async function loadTrips() {
  if (!account) return;
  let trips;
  try {
    ({ trips } = await api('/trips'));
  } catch (error) {
    if (error.status === 401) onSignedOut('Your sign-in has ended. Please sign in again.');
    return; // otherwise keep what is on screen; Dora can still look a trip up
  }
  $('trip-list').replaceChildren(...trips.map(tripItem));
  $('trips').hidden = !trips.length;
}

function tripItem(trip) {
  const card = { ...trip, title: trip.status === 'cancelled' ? 'Cancelled trip' : 'Booked with Dora' };
  const mail = button('btn btn-small', 'Email me the reference', async () => {
    mail.disabled = true;
    try {
      await api(`/trips/${encodeURIComponent(trip.reference)}/email`, {});
      mail.textContent = 'On its way to your email';
    } catch (error) {
      mail.disabled = false;
      mail.textContent = 'Not sent. Try again';
      mail.title = error.message;
    }
  });
  const change = trip.status === 'cancelled' ? null
    : button('btn btn-small', 'Change or cancel', () => talkAbout(`I'd like to change my trip ${trip.reference}.`));
  return cardNode(card, { extra: [el('div', 'trip-actions', change, mail)] });
}

// ---------- Set up ----------
export async function setUpAccount(options) {
  talkAbout = options.talkAbout;

  onSubmit('email-form', async () => {
    const email = $('email').value.trim();
    ({ challenge } = await api('/auth/code', { email }));
    $('code-to').textContent = email;
    $('code').value = '';
    step('code');
    $('code').focus();
  });
  onSubmit('code-form', async () => show(await api('/auth/verify', { challenge, code: $('code').value })));
  onSubmit('name-form', async () => {
    show(await api('/me/name', { first_name: $('first').value, last_name: $('last').value }));
    $('start-voice').focus({ preventScroll: true });
  });
  $('other-email').addEventListener('click', () => { step('email'); $('email').focus(); });
  $('sign-out').addEventListener('click', async () => {
    try {
      await api('/auth/logout', {});
      onSignedOut('');
    } catch {
      $('sign-out').textContent = 'Not signed out. Try again';
    }
  });

  try {
    show(await api('/me'));
  } catch (error) {
    onSignedOut(error.status === 401 ? '' : error.message);
  }
}
