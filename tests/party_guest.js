// Ouvre la page des invités (static/soiree.html) dans des onglets simulés qui partagent la mémoire du
// téléphone ; lancé par test_party_page.py.
const assert = require('assert');
const fs = require('fs');

const script = fs.readFileSync(process.argv[2], 'utf8').match(/<script>([\s\S]*)<\/script>/)[1];
const settle = async () => { for (let i = 0; i < 20; i++) await null; };
let memory = {};
const localStorage = {getItem: key => memory[key] ?? null, setItem: (key, value) => { memory[key] = value; }};

/* Un onglet : ses éléments, le jeton qu'il suit et ce que le serveur lui dit. */
function tab(search = '') {
  const nodes = {}, page = {streams: [], $: name => nodes[name] = nodes[name] || {}};
  const Soiree = {
    follow: (token, on) => { page.streams.push({token, on}); return {stop() {}}; },
    ask: async (path, body) => ({token: 'jeton ' + body.code, name: body.name}),
    sync() {},
  };
  const location = {search, pathname: '/soiree'};
  const history = {replaceState: () => { location.search = ''; }};
  const document = {querySelector: page.$, activeElement: {blur() {}}};
  new Function('Soiree', 'document', 'localStorage', 'location', 'history', script)(
    Soiree, document, localStorage, location, history);
  page.tokens = () => page.streams.map(s => s.token);
  page.hears = view => page.streams.at(-1).on.view(view);
  page.join = async name => { page.$('#name').value = name; page.$('#join').onsubmit({preventDefault() {}}); await settle(); };
  return page;
}
const calm = {active: true, current: null, queue: []}, over = {active: false};

(async () => {
  // Le code du QR code est déjà rempli ; après un rechargement, l'invité est toujours là.
  const first = tab('?code=UN');
  assert.deepEqual([first.tokens(), first.$('#code').value], [[], 'UN']);
  await first.join('Zoé');
  first.hears(calm);
  assert.equal(first.$('#party').hidden, false);
  const reloaded = tab();
  assert.deepEqual(reloaded.tokens(), ['jeton UN']);

  // La soirée finie, la page le dit et ne garde que le prénom.
  reloaded.hears(over);
  assert.match(reloaded.$('#notice').textContent, /terminée/);
  assert.deepEqual([reloaded.$('#join').hidden, reloaded.$('#name').value], [false, 'Zoé']);
  assert.deepEqual(tab().tokens(), []);

  // Le premier onglet dormait : il apprend la fin alors qu'un autre est entré dans la soirée suivante.
  const second = tab('?code=DEUX');
  await second.join('Zoé');
  second.hears(calm);
  first.streams.at(-1).on.refused("Tu n'es pas dans cette soirée");
  assert.deepEqual(first.tokens(), ['jeton UN', 'jeton DEUX']);
  assert.deepEqual(tab().tokens(), ['jeton DEUX']);
  first.hears(over);
  assert.match(first.$('#notice').textContent, /terminée/);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
