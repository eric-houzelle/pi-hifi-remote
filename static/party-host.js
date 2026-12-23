/* Mode soirée, côté hôte : la fiche ouverte par le bouton « Soirée » de « En cours ».
   Se sert de la télécommande (index.html) pour les fiches et les messages, et de party.js. */
(() => {
  const {ask, follow, el, trackRow, sync, plural, by} = Soiree;
  const LAUNCH = 60000;  // démarrer ou passer au suivant attend le lecteur Deezer

  function button(label, className, onclick) {
    const node = el('button', className, label);
    node.type = 'button';
    node.onclick = onclick;
    return node;
  }

  /* Une commande de l'hôte : le bouton attend la réponse, un refus s'affiche. */
  async function command(node, name, body, timeout) {
    node.disabled = true;
    try { return await ask('/api/party/' + name, body || {}, timeout); }
    catch (e) { toast(e.message, true); }
    finally { node.disabled = false; }
  }

  let opened = false;  // un double toucher empilerait deux fiches, dont une resterait vide
  function open() {
    if (opened) return;
    opened = true;
    const page = pushSheet();
    fillSheet(page, '<div id="party-host"></div>', 'Soirée');
    const root = $('#party-host');
    const lost = el('p', 'offline', 'Connexion perdue, nouvel essai…');
    const body = el('div', '', el('p', 'empty', 'Chargement…'));
    lost.hidden = true;
    root.append(el('div', 'hero', el('div', 'title', 'Soirée')), lost, body);

    let screen = null, reconnected = true;  // écran affiché : 'start' ou 'live'
    let live = null;
    const stream = follow(null, {
      lost: () => { lost.hidden = false; reconnected = true; },
      view: view => {
        lost.hidden = true;
        if (!view.active) {
          if (screen !== 'start') { screen = 'start'; live = null; body.replaceChildren(startScreen()); }
        } else {
          if (screen !== 'live') { screen = 'live'; live = liveScreen(); body.replaceChildren(live.node); reconnected = true; }
          if (reconnected) live.invite();  // une autre soirée a pu commencer pendant la coupure
          live.show(view);
        }
        reconnected = false;
        setPartyButton(view.active);
      },
    });
    page.onClose = () => { opened = false; stream.stop(); };
  }

  /* -- Choisir la playlist de fond et démarrer -- */
  function startScreen() {
    const list = el('div', 'list');
    let chosen = null;
    const start = button('Démarrer la soirée', 'btn', () => command(start, 'start', {playlist_id: chosen}, LAUNCH));
    start.disabled = true;
    const node = el('div', '',
      el('p', 'hint', 'Tes invités proposent des morceaux et votent depuis leur téléphone. ' +
        'La playlist de fond joue quand personne ne propose rien.'),
      el('div', 'actions', start), el('h2', '', 'Playlist de fond'), list);
    const load = async () => {
      list.replaceChildren(el('p', 'empty', 'Chargement…'));
      try {
        const {playlists, loved_id: loved} = await ask('/api/library', undefined, LAUNCH);
        const rows = [{id: 'loved', title: 'Coups de cœur', detail: 'Tes titres favoris'},
          ...playlists.filter(p => p.id !== loved).map(p => ({...p, detail: plural(p.count, 'titre')}))];
        list.replaceChildren(...rows.map(playlist => {
          const line = trackRow('button', el('span', 'tick', '✓'));
          line.show(playlist, playlist.detail);
          line.setAttribute('aria-pressed', 'false');
          line.onclick = () => {
            chosen = playlist.id;
            start.disabled = false;
            for (const other of list.children) other.setAttribute('aria-pressed', String(other === line));
          };
          return line;
        }));
      } catch (e) {
        list.replaceChildren(el('p', 'empty', e.message), el('div', 'actions', button('Réessayer', 'btn ghost', load)));
      }
    };
    load();
    return node;
  }

  /* -- Soirée en cours -- */
  function liveScreen() {
    const code = el('div', 'party-code'), address = el('div', 'party-address'), qr = el('img', 'party-qr');
    const guests = el('p', 'hint'), current = el('div', 'list'), queue = el('div', 'list');
    const empty = el('p', 'hint', 'Rien en attente : la playlist de fond continue.');
    qr.alt = 'QR code qui ouvre la page des invités';
    qr.hidden = true;
    const next = button('Morceau suivant', 'btn', () => command(next, 'next', {}, LAUNCH));
    const stop = button('Terminer la soirée', 'btn ghost', () => {
      if (confirm('Terminer la soirée ? La file et les votes seront effacés, la musique continue.')) command(stop, 'stop');
    });
    const node = el('div', '',
      el('div', 'card party-invite', el('div', 'hint', 'Tes invités scannent ce code, ou ouvrent'), address, qr,
        el('div', 'hint', 'puis entrent le code'), code, guests),
      el('h2', '', 'En cours'), current, el('div', 'actions', next),
      el('h2', '', 'File'), empty, queue, el('div', 'actions party-end', stop));

    return {
      node,
      async invite() {
        try {
          const invite = await ask('/api/party/invite');
          code.textContent = invite.code;
          address.textContent = invite.url;
          qr.src = 'data:image/svg+xml,' + encodeURIComponent(invite.qr);
          qr.hidden = false;
        } catch (e) { if (node.isConnected) toast(e.message, true); }
      },
      show(view) {
        guests.textContent = `${view.guests ? plural(view.guests, 'invité') : 'Aucun invité pour l’instant'} · ` +
          `playlist de fond : ${view.background.title}`;
        sync(current, view.current ? [{id: 'current', ...view.current}] : [], () => trackRow('div'), (line, item) =>
          line.show(item.track, item.by ? by(item) : item.track.artist || ''));
        empty.hidden = view.queue.length > 0;
        sync(queue, view.queue, () => {
          const votes = el('span', 'votes'), drop = button('✕', 'party-remove');
          return Object.assign(trackRow('div', votes, drop), {votes, drop});
        }, (line, entry) => {
          line.show(entry.track, by(entry));
          line.votes.textContent = entry.votes;
          line.votes.setAttribute('aria-label', plural(entry.votes, 'vote'));
          line.drop.setAttribute('aria-label', `Retirer ${entry.track.title}`);
          line.drop.onclick = () => command(line.drop, 'remove', {id: entry.id});
        });
      },
    };
  }

  $('#party').onclick = open;
})();
