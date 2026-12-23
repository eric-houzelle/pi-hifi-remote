/* Mode soirée : ce que partagent la page des invités (soiree.html) et l'écran de l'hôte (party-host.js).
   Prénoms et titres viennent de n'importe qui : ils passent toujours par textContent, jamais par innerHTML. */
const Soiree = (() => {
  const RETRY = 1000;     // ms avant de retenter une connexion perdue
  const SILENCE = 12000;  // le serveur donne signe de vie toutes les 5 s : au-delà, la connexion est morte
  const STALE = 6000;     // même chose au réveil du téléphone, quand on n'a pas envie d'attendre

  /* Appel au serveur ; toute erreur porte une phrase à montrer telle quelle. */
  async function ask(path, body, timeout = 20000) {
    const abort = new AbortController(), timer = setTimeout(() => abort.abort(), timeout);
    let answer, content;
    try {
      const options = body === undefined ? {} :
        {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)};
      answer = await fetch(path, {...options, signal: abort.signal});
      content = await answer.json();
    } catch (e) {
      throw new Error('Pas de réponse : vérifie le Wi-Fi et réessaie.');
    } finally { clearTimeout(timer); }
    if (!answer.ok) throw Object.assign(new Error(content.error || 'Demande refusée.'), {status: answer.status});
    return content;
  }

  /* Suit la file et se reconnecte seul, jusqu'à stop().
     on.view(vue) à chaque changement, on.lost() quand la connexion est coupée,
     on.refused(phrase) quand le jeton ne vaut plus rien : le suivi est alors fini, comme après
     {active: false} pour un invité.
     fetch plutôt qu'EventSource : lui ne dit ni qu'un jeton est refusé, ni que le Wi-Fi est tombé. */
  function follow(token, on) {
    const url = '/api/party/events' + (token ? '?token=' + encodeURIComponent(token) : '');
    let stopped = false, abort = null, heardAt = 0, endPause = null;

    async function listen() {
      let watchdog;
      const heard = () => { heardAt = Date.now(); clearTimeout(watchdog); watchdog = setTimeout(() => abort.abort(), SILENCE); };
      abort = new AbortController();
      heard();
      try {
        const answer = await fetch(url, {signal: abort.signal, cache: 'no-store'});
        if (stopped) return;
        if (answer.status === 403) { const {error} = await answer.json(); if (!stopped) { stop(); on.refused(error); } return; }
        if (!answer.ok) return;
        const reader = answer.body.getReader(), decoder = new TextDecoder();
        for (let text = '';;) {
          const {done, value} = await reader.read();
          if (done || stopped) return;
          heard();
          text += decoder.decode(value, {stream: true});
          const messages = text.split('\n\n');
          text = messages.pop();
          for (const message of messages) {
            if (!message.startsWith('data: ')) continue;  // simple signe de vie
            const view = JSON.parse(message.slice(6));
            if (token && !view.active) stop();
            on.view(view);
            if (stopped) return;
          }
        }
      } catch (e) { /* coupure : on recommence */ }
      finally { clearTimeout(watchdog); }
    }
    async function loop() {
      while (!stopped) {
        await listen();
        if (stopped) return;
        on.lost();
        await new Promise(resolve => { endPause = resolve; setTimeout(resolve, RETRY); });
      }
    }
    const wake = () => {
      if (document.hidden) return;
      if (endPause) endPause();
      if (abort && Date.now() - heardAt > STALE) abort.abort();
    };
    function stop() {
      stopped = true;
      if (abort) abort.abort();
      document.removeEventListener('visibilitychange', wake);
      window.removeEventListener('online', wake);
    }
    document.addEventListener('visibilitychange', wake);
    window.addEventListener('online', wake);
    loop();
    return {stop};
  }

  /* <tag class="..."> contenant ces textes ou ces éléments */
  function el(tag, className, ...children) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    node.append(...children.filter(c => c !== null && c !== undefined));
    return node;
  }

  /* Une ligne « pochette, titre, détail » ; row.show(morceau, détail) la remplit. */
  function trackRow(tag, ...extra) {
    const img = el('img'), title = el('span', 'ellipsis'), detail = el('span', 'detail');
    const node = el(tag, 'row', img, el('span', 'text', title, detail), ...extra);
    if (tag === 'button') node.type = 'button';
    img.alt = '';
    node.show = (track, text) => {
      const cover = (track.cover || '').replace(/\/\d+x\d+-/, '/120x120-');
      if (img.getAttribute('src') !== cover) { if (cover) img.src = cover; else img.removeAttribute('src'); }
      title.textContent = track.title || '';
      detail.textContent = text;
    };
    return node;
  }

  /* Met `list` à l'image de `items` en gardant les lignes déjà là : un toucher en cours n'est pas
     perdu parce qu'un autre invité vient de voter. fill(ligne, item) remplit une ligne. */
  function sync(list, items, make, fill) {
    const rows = new Map([...list.children].map(row => [row.dataset.key, row]));
    const wanted = items.map(item => {
      const key = String(item.id), row = rows.get(key) || make();
      rows.delete(key);
      row.dataset.key = key;
      fill(row, item);
      return row;
    });
    rows.forEach(row => row.remove());
    wanted.forEach((row, i) => { if (list.children[i] !== row) list.insertBefore(row, list.children[i] || null); });
  }

  const plural = (n, word) => `${n} ${word}${n > 1 ? 's' : ''}`;
  const by = entry => [entry.track.artist, `par ${entry.by}`].filter(Boolean).join(' · ');

  return {ask, follow, el, trackRow, sync, plural, by};
})();
