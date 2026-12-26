// The "Talk to Dora" page: start screen, one conversation over the /talk WebSocket, transcript and cards.
//
// The message shapes are listed in talk.py (flow) and cards.py (cards). Everything from the server is put on the page as
// text, never as HTML: transcripts carry whatever the traveller said.

import { account, loadTrips, onSignedOut, setUpAccount } from './account.js';
import { Mic, Speaker } from './audio.js';
import { cardNode } from './cards.js';
import { $, el } from './dom.js';

const body = document.body;

let now = null; // the running conversation: { ws, speaker, mic, ready, waiting, working, soundOn }

// ---------- Small page helpers ----------
const setIcon = (button, name) => button.querySelector('use').setAttribute('href', `#i-${name}`);
function label(button, text) { button.setAttribute('aria-label', text); button.title = text; }
function notice(text) { $('notice').textContent = text || ''; $('notice').hidden = !text; }

const toEnd = () => scrollTo({ top: document.documentElement.scrollHeight });

function addTo(parent, node) {
  // Follow the conversation unless the traveller has scrolled up to read something.
  const atEnd = innerHeight + scrollY >= document.documentElement.scrollHeight - 160;
  parent.append(node);
  if (atEnd) toEnd();
}

// ---------- Status line ----------
function refresh() {
  if (!now) { body.removeAttribute('data-doing'); return; }
  const speaking = now.speaker.speaking;
  let text = now.mic ? 'Listening' : 'Your turn';
  if (!now.ready) text = 'Connecting…';
  else if (now.working) text = `${now.working}…`;
  else if (speaking) text = 'Speaking';
  $('status').textContent = text;
  body.dataset.doing = speaking ? 'speaking' : 'quiet';
}

// ---------- Transcript and cards ----------
let lastSaid = null; // the newest bubble, so consecutive sentences from one side share it

function said(role, text) {
  if (!text.trim()) return;
  if (lastSaid?.role === role && lastSaid.node === $('log').lastElementChild) {
    addTo(lastSaid.node, el('p', '', text));
    return;
  }
  const who = role === 'user' ? 'You' : 'Dora';
  const node = el('li', `said ${role === 'user' ? 'user' : 'dora'}`, el('span', 'sr', `${who}: `), el('p', '', text));
  lastSaid = { role, node };
  addTo($('log'), node);
}

function showCard(card) {
  const extra = card.emailed ? [el('p', 'note', `Your booking reference is on its way to ${account.email}.`)] : [];
  addTo($('log'), cardNode(card, { say: sendText, extra }));
}

// ---------- One conversation ----------
/** Open a conversation. `voice` asks for the microphone; `first` is sent as soon as Dora is ready. */
async function start({ voice = false, first = null } = {}) {
  if (now) return;
  $('log').replaceChildren();
  lastSaid = null;
  notice('');
  $('over').hidden = true;
  body.dataset.state = 'connecting';
  // Created inside the click, so the browser lets it play sound.
  const talk = { ws: null, speaker: new Speaker(refresh), mic: null, ready: false, waiting: first, working: null, soundOn: true };
  now = talk;
  showMic();
  showSound();
  refresh();
  talk.speaker.ctx.resume();
  if (voice) await micOn();
  if (now !== talk) return; // ended while the browser was asking for the microphone

  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/talk`);
  ws.binaryType = 'arraybuffer';
  talk.ws = ws;
  ws.addEventListener('message', ({ data }) => {
    if (now !== talk) return;
    if (data instanceof ArrayBuffer) talk.speaker.play(data);
    else onMessage(JSON.parse(data));
  });
  ws.addEventListener('close', () => { if (now === talk) finish('The connection was lost.'); });
}

const ENDED = {
  time: 'This conversation reached its time limit.',
  error: 'Something went wrong on our side and the conversation ended. Please try again.',
  left: 'The conversation has ended.',
};

function onMessage(m) {
  switch (m.type) {
    case 'ready':
      now.ready = true;
      body.dataset.state = 'live';
      if (now.waiting) sendText(now.waiting);
      if (!now.mic) $('text').focus();
      break;
    case 'say': said(m.role, m.text); break;
    case 'interrupt': now.speaker.stop(); break;
    case 'working': now.working = m.label; break;
    case 'card': showCard(m.card); break;
    case 'refused':
      finish(m.message);
      if (m.reason === 'sign_in') { showStart(); onSignedOut('Your sign-in has ended. Please sign in again.'); }
      return;
    case 'ended': finish(ENDED[m.reason] || ENDED.left); return;
  }
  refresh();
}

function sendText(text) {
  const clean = text.trim();
  if (!now?.ready || !clean) return false;
  now.speaker.stop(); // typing interrupts Dora, like speaking does
  now.ws.send(JSON.stringify({ type: 'text', text: clean }));
  toEnd(); // they want the answer, wherever they had scrolled to
  return true;
}

function finish(message) {
  const ended = now;
  now = null;
  ended.mic?.stop();
  ended.speaker.close();
  if (ended.ws && ended.ws.readyState <= WebSocket.OPEN) ended.ws.close();
  body.dataset.state = 'ended';
  $('status').textContent = 'Conversation ended';
  $('log').querySelectorAll('.choices button').forEach((b) => { b.disabled = true; });
  notice('');
  $('over-text').textContent = message;
  $('over').hidden = false;
  refresh();
  $('over').scrollIntoView({ block: 'nearest' });
  $('again').focus({ preventScroll: true });
  loadTrips(); // the start screen lists what was just booked or changed
}

// ---------- Microphone and sound buttons ----------
const MIC_PROBLEMS = {
  NotAllowedError: 'Your browser is blocking the microphone. Allow it in the address bar, then press the microphone button. You can type in the meantime.',
  NotFoundError: 'No microphone was found. You can type to Dora instead.',
  NotReadableError: 'Another app is using your microphone. Close it and try again, or type instead.',
  NotSupportedError: 'The microphone only works over a secure (https) connection. You can type to Dora instead.',
};

function showMic() {
  const on = Boolean(now?.mic);
  $('mic').setAttribute('aria-pressed', on);
  setIcon($('mic'), on ? 'mic' : 'mic-off');
  label($('mic'), on ? 'Turn microphone off' : 'Turn microphone on');
}
function showSound() {
  const on = now?.soundOn ?? true;
  $('sound').setAttribute('aria-pressed', on);
  setIcon($('sound'), on ? 'sound' : 'sound-off');
  label($('sound'), on ? 'Mute Dora’s voice' : 'Unmute Dora’s voice');
}

async function micOn() {
  const talk = now;
  const mic = new Mic(
    talk.speaker.ctx,
    (pcm) => { if (talk.ready && talk.ws.readyState === WebSocket.OPEN) talk.ws.send(pcm); },
    (level) => $('mic').style.setProperty('--level', level.toFixed(2)),
  );
  $('mic').disabled = true;
  try {
    await mic.start();
    if (now !== talk) { mic.stop(); return; }
    talk.mic = mic;
    notice('');
  } catch (e) {
    if (now === talk) notice(MIC_PROBLEMS[e.name] || 'The microphone could not be started. You can type to Dora instead.');
  } finally {
    $('mic').disabled = false;
  }
  showMic();
  refresh();
}

$('mic').addEventListener('click', () => {
  if (!now) return;
  if (!now.mic) { micOn(); return; }
  now.mic.stop();
  now.mic = null;
  showMic();
  refresh();
});
$('sound').addEventListener('click', () => {
  if (!now) return;
  now.soundOn = !now.soundOn;
  now.speaker.mute(!now.soundOn);
  showSound();
});

// ---------- Start, send, end ----------
$('start-voice').addEventListener('click', () => start({ voice: true }));
$('start-text').addEventListener('click', () => start());
document.querySelectorAll('[data-say]').forEach((b) => b.addEventListener('click', () => start({ first: b.dataset.say })));
$('dock').addEventListener('submit', (e) => {
  e.preventDefault();
  if (sendText($('text').value)) $('text').value = '';
});
$('end').addEventListener('click', () => {
  if (now?.ws?.readyState === WebSocket.OPEN) now.ws.send(JSON.stringify({ type: 'end' }));
  if (now) finish(ENDED.left);
});
function showStart() { body.dataset.state = 'idle'; scrollTo({ top: 0 }); }
$('again').addEventListener('click', () => { showStart(); $('start-voice').focus({ preventScroll: true }); });

setUpAccount({ talkAbout: (text) => start({ first: text }) });
