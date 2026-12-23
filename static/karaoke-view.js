/* Vue « Paroles » en plein écran. Le calcul de la ligne en cours est dans karaoke.js.
   `player` est ce que la page lui prête : track(), position(), seek(secondes), api(chemin), esc(texte). */
function createKaraokeView(player) {
  const TICK = 100;            // ms entre deux calculs de la ligne en cours
  const RETRY = 15000;         // ms avant de redemander des paroles indisponibles
  const el = id => document.getElementById(id);
  const view = el('karaoke'), scroller = el('karaoke-lines'), opener = el('karaoke-open');
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)');
  let storage = null;
  try { storage = window.localStorage; } catch (e) { /* refusé : le décalage ne sera pas gardé */ }

  let open = false, ticker = 0, retry = 0;
  let key = null, asked = 0;   // morceau affiché (null : à redemander), et numéro de la dernière demande
  let lines = [];              // lignes synchronisées, vide pour tout le reste
  let current = null, offset = 0, following = true;

  /* ----- Affichage ----- */
  function show(kind, html) {
    view.dataset.kind = kind;
    scroller.innerHTML = html;
    scroller.scrollTop = 0;
    lines = []; current = null;
    follow(true);
  }
  const message = (text, more) => show('message', `<p>${player.esc(text)}</p>${more || ''}`);

  function render(found) {
    if (found.kind === 'synced') {
      show('synced', found.lines.map((line, i) => line.text
        ? `<button class="karaoke-line" data-line="${i}">${player.esc(line.text)}</button>`
        : `<button class="karaoke-line" data-line="${i}" aria-label="Passage sans paroles">♪</button>`).join(''));
      lines = found.lines;
      update(true);
    } else if (found.kind === 'plain') {
      show('plain', found.lines.map(line => `<p>${player.esc(line.text)}</p>`).join(''));
    } else {
      message(found.kind === 'instrumental' ? 'Morceau instrumental' : 'Pas de paroles pour ce morceau');
    }
  }

  function update(immediate) {
    if (!lines.length) return;
    const line = Karaoke.followLine(lines, player.position() + offset, current);
    if (line === current) return;
    current = line;
    [...scroller.children].forEach((node, i) => {
      const on = Karaoke.isCurrent(lines, i, line);
      node.classList.toggle('on', on);
      if (on) node.setAttribute('aria-current', 'true'); else node.removeAttribute('aria-current');
    });
    if (following) center(immediate);
  }

  function center(immediate) {
    if (!lines.length) return;
    const node = scroller.children[current];
    const top = node ? node.offsetTop - (scroller.clientHeight - node.offsetHeight) / 2 : 0;
    scroller.scrollTo({top, behavior: immediate || calm.matches ? 'auto' : 'smooth'});
  }

  function follow(on) {
    following = on;
    el('karaoke-resume').hidden = on;
  }

  /* ----- Paroles du morceau en cours ----- */
  /* À chaque lecture de l'état : ne demande rien tant que la vue est fermée ou le morceau le même. */
  function refresh() {
    if (!open) return;
    const track = player.track(), wanted = Karaoke.trackKey(track);
    if (wanted === key) return;
    key = wanted;
    el('karaoke-title').textContent = track ? track.title : '';
    el('karaoke-artist').textContent = track ? track.artist || '' : '';
    offset = Karaoke.loadOffset(storage, key);
    showOffset();
    load(track);
  }

  async function load(track) {
    const turn = ++asked;
    clearTimeout(retry);
    if (!track) return message('Rien en lecture');
    message('Recherche des paroles…');
    try {
      const found = await player.api('/api/lyrics');
      if (turn !== asked) return;
      // Le lecteur est déjà passé au morceau suivant : la prochaine lecture de l'état le dira.
      if (found.track_id && track.id && found.track_id !== track.id) key = null;
      else render(found);
    } catch (e) {
      if (turn !== asked) return;
      // fetch échoue par une TypeError, au message en anglais, quand le Raspberry ne répond pas.
      message(e instanceof TypeError ? 'Le Raspberry ne répond pas' : e.message,
              '<button class="btn ghost" data-retry>Réessayer</button>');
      retry = setTimeout(reload, RETRY);
    }
  }
  function reload() { key = null; refresh(); }

  /* ----- Décalage ----- */
  function showOffset() { el('karaoke-offset').textContent = Karaoke.offsetLabel(offset); }
  function shift(step) {
    offset += step;
    Karaoke.saveOffset(storage, key, offset);
    showOffset();
    update();
  }
  el('karaoke-later').onclick = () => shift(-Karaoke.STEP);
  el('karaoke-sooner').onclick = () => shift(Karaoke.STEP);

  /* ----- Toucher et défilement à la main ----- */
  scroller.addEventListener('click', e => {
    if (e.target.closest('[data-retry]')) return reload();
    const node = e.target.closest('[data-line]');
    if (!node) return;
    follow(true);
    player.seek(Karaoke.seekTarget(lines[node.dataset.line], offset));
    current = null;  // la ligne touchée se place au centre, même si elle était déjà en cours
    update();
  });
  // L'événement « scroll » ne dit pas qui défile : ce sont les gestes qui suspendent le suivi.
  const byHand = () => { if (lines.length && following) follow(false); };
  scroller.addEventListener('touchmove', byHand, {passive: true});
  scroller.addEventListener('wheel', byHand, {passive: true});
  scroller.addEventListener('mousedown', e => { if (e.target === scroller && e.offsetX >= scroller.clientWidth) byHand(); });
  scroller.addEventListener('keydown', e => {
    if (['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', 'Tab'].includes(e.key)) byHand();
  });
  el('karaoke-resume').onclick = () => { follow(true); center(); };
  window.addEventListener('resize', () => { if (open && following) center(true); });

  /* ----- Écran allumé -----
     Le navigateur le refuse souvent hors HTTPS, et le relâche quand la page est cachée. */
  let lock = null, locking = false;
  async function keepAwake() {
    if (lock || locking || !navigator.wakeLock) return;
    locking = true;
    try {
      const got = await navigator.wakeLock.request('screen');
      got.addEventListener('release', () => { if (lock === got) lock = null; });
      lock = got;
    } catch (e) { /* refusé : l'écran s'éteindra comme d'habitude */ }
    locking = false;
    if (!open) letSleep();
  }
  function letSleep() { if (lock) { lock.release().catch(() => {}); lock = null; } }
  document.addEventListener('visibilitychange', () => { if (open && !document.hidden) keepAwake(); });

  /* ----- Ouverture : une entrée de l'historique, pour que le geste « retour » ferme la vue ----- */
  let closing = false;  // un double appui ne doit pas reculer de deux pages
  function close() { if (open && !closing) { closing = true; history.back(); } }
  function toggle(on) {
    if (on === open) return;
    open = on; closing = false;
    view.hidden = !on;
    clearInterval(ticker); clearTimeout(retry);
    if (on) {
      ticker = setInterval(update, TICK);
      if (view.dataset.kind === 'message') key = null;  // une erreur ou une attente se redemande
      refresh();
      follow(true); current = null; update(true);
      keepAwake();
      el('karaoke-close').focus();
    } else {
      letSleep();
      opener.focus();
    }
  }
  opener.onclick = () => { history.pushState({sheet: 0, karaoke: true}, ''); toggle(true); };
  el('karaoke-close').onclick = close;
  document.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });
  window.addEventListener('popstate', e => toggle(!!(e.state && e.state.karaoke)));

  return {refresh, isOpen: () => open};
}
