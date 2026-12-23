// Fait vivre Soiree.follow (static/party.js) avec un réseau et une horloge simulés ; lancé par test_party_page.py.
const assert = require('assert');
const fs = require('fs');

let now = 0, timers = [], requests = [];
const wakers = {};
global.setTimeout = (run, delay) => { const t = {run, at: now + delay}; timers.push(t); return t; };
global.clearTimeout = t => { timers = timers.filter(x => x !== t); };
Date.now = () => now;
global.document = {hidden: false, addEventListener: (n, f) => wakers[n] = f, removeEventListener: n => delete wakers[n]};
global.window = global.document;
global.fetch = (url, {signal}) => new Promise((resolve, reject) => {
  const chunks = [], waiting = [];
  const request = {
    url, signal,
    refuse: (status, error) => resolve({ok: false, status, json: async () => ({error})}),
    fail: () => { reject(new TypeError('Failed to fetch')); waiting.splice(0).forEach(w => w.reject(new Error('coupé'))); },
    accept: () => resolve({ok: true, status: 200, body: {getReader: () => ({read: () => new Promise((ok, ko) => {
      if (chunks.length) ok(chunks.shift()); else waiting.push({resolve: ok, reject: ko});
    })})}}),
    send: bytes => { const c = {done: false, value: bytes}; if (waiting.length) waiting.shift().resolve(c); else chunks.push(c); },
  };
  signal.addEventListener('abort', request.fail);
  requests.push(request);
});
const settle = async () => { for (let i = 0; i < 50; i++) await null; };
async function advance(ms) {
  for (const end = now + ms;;) {
    const next = timers.filter(t => t.at <= end).sort((a, b) => a.at - b.at)[0];
    if (!next) { now = end; return; }
    timers = timers.filter(t => t !== next);
    now = next.at; next.run(); await settle();
  }
}
const bytes = text => new TextEncoder().encode(text);
const message = view => bytes(`data: ${JSON.stringify(view)}\n\n`);

const Soiree = new Function(fs.readFileSync(process.argv[2], 'utf8') + '; return Soiree;')();
let seen;
function follow(token) {
  requests = []; timers = []; seen = [];
  return Soiree.follow(token, {view: v => seen.push(v), lost: () => seen.push('coupé'), refused: e => seen.push(e)});
}

(async () => {
  // Un message coupé n'importe où, même au milieu d'un caractère, et un signe de vie.
  let stream = follow('a b');
  assert.equal(requests[0].url, '/api/party/events?token=a%20b');
  requests[0].accept(); await settle();
  const whole = message({active: true, by: 'Zoé'}), middle = whole.indexOf(0xC3) + 1;
  requests[0].send(whole.slice(0, middle)); await settle();
  assert.deepEqual(seen, []);
  requests[0].send(whole.slice(middle)); await settle();
  requests[0].send(bytes(': en attente\n\n')); await settle();
  assert.deepEqual(seen, [{active: true, by: 'Zoé'}]);

  // Des signes de vie : rien ne bouge. Plus rien du tout : coupé, puis une nouvelle connexion.
  for (let i = 0; i < 6; i++) { await advance(5000); requests[0].send(bytes(': en attente\n\n')); await settle(); }
  assert.equal(requests.length, 1);
  await advance(12000);
  assert.deepEqual(seen.slice(1), ['coupé']);
  await advance(1000);
  assert.equal(requests.length, 2);
  requests[1].fail(); await settle(); await advance(1000);  // toujours pas de Wi-Fi
  requests[2].accept(); requests[2].send(message({active: true, n: 2})); await settle();
  assert.deepEqual(seen.slice(1), ['coupé', 'coupé', {active: true, n: 2}]);

  // Au réveil du téléphone, une connexion muette est refaite sans attendre.
  await advance(7000);
  wakers.visibilitychange(); await settle(); await advance(1000);
  assert.equal(requests.length, 4);
  // Et le retour du Wi-Fi écourte l'attente.
  requests[3].fail(); await settle();
  wakers.online(); await settle();
  assert.equal(requests.length, 5);

  // La fin de la soirée arrête tout pour un invité...
  requests[4].accept(); requests[4].send(message({active: false})); await settle(); await advance(60000);
  assert.deepEqual(seen.at(-1), {active: false});
  assert.equal(requests.length, 5);

  // ... comme un jeton refusé ...
  follow('vieux');
  requests[0].refuse(403, "Tu n'es pas dans cette soirée"); await settle(); await advance(60000);
  assert.deepEqual([seen, requests.length], [["Tu n'es pas dans cette soirée"], 1]);

  // ... mais pas pour l'hôte, qui voit la soirée suivante ; sa fiche fermée, plus rien.
  stream = follow(null);
  assert.equal(requests[0].url, '/api/party/events');
  requests[0].accept(); requests[0].send(message({active: false})); await settle();
  requests[0].send(message({active: true})); await settle();
  assert.deepEqual(seen, [{active: false}, {active: true}]);
  stream.stop(); await settle(); await advance(60000);
  assert.deepEqual([seen.length, requests.length, requests[0].signal.aborted], [2, 1, true]);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
