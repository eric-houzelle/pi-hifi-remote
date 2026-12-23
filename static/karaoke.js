/* Paroles : calcul de la ligne en cours, sans rien afficher (voir karaoke-view.js).
   Chargé par la page comme `Karaoke`, et par Node pour les tests. Temps en secondes,
   sauf les instants de l'horloge du téléphone, en millisecondes. */
const Karaoke = (() => {
  // Deux lectures de l'état ne tombent jamais tout à fait d'accord : un recul plus petit que
  // cela ne ramène pas à la ligne d'avant, sinon l'affichage ferait un aller-retour.
  const SLACK = 0.25;
  const EPSILON = 0.001;  // arrondis : une ligne atteinte à un millième près est atteinte
  const STEP = 0.5;       // pas du réglage « Avancer / Retarder »

  /* Instant où la position a été lue. `age` : temps passé sur le serveur depuis cette lecture ;
     le reste de l'attente est du trajet, supposé égal à l'aller et au retour. */
  function readAt(sent, received, age) {
    const answered = Math.max(sent, received - (age || 0) * 1000);
    return answered - (answered - sent) / 2;
  }

  /* Position à l'instant `now`, estimée d'après l'état lu à l'instant `at`. */
  function positionAt(state, at, now) {
    if (!state) return 0;
    const speed = state.demo ? state.demo.speed : 1;
    const p = state.position + (state.status === 'Playing' ? (now - at) / 1000 * speed : 0);
    return Math.min(p, state.duration || p);
  }

  /* Rang de la dernière ligne commencée à cette position, -1 avant la première. */
  function lineAt(lines, position) {
    let low = 0, high = lines.length;
    while (low < high) {
      const middle = (low + high) >> 1;
      if (lines[middle].at <= position + EPSILON) low = middle + 1; else high = middle;
    }
    return low - 1;
  }

  /* Comme lineAt, en gardant la ligne affichée (`shown`, ou null) malgré un léger recul. */
  function followLine(lines, position, shown) {
    const line = lineAt(lines, position);
    const slightlyBack = shown !== null && line < shown && lines[shown].at - position <= SLACK;
    return slightlyBack ? shown : line;
  }

  /* Des lignes au même temps sont chantées ensemble : toutes sont en cours. */
  const isCurrent = (lines, index, current) => current >= 0 && lines[index].at === lines[current].at;

  /* Position à demander pour que cette ligne soit en cours, décalage compris. */
  const seekTarget = (line, offset) => Math.max(0, line.at - offset);

  /* Sans les identifiants de Deezer (mode limité), le titre et l'artiste désignent le morceau. */
  const trackKey = track => !track ? '' : track.id ? String(track.id) : `${track.title}|${track.artist}`;

  /* Décalage gardé sur ce téléphone, par morceau. Positif : les paroles sont avancées.
     Le navigateur peut refuser le stockage : le réglage ne vaut alors que pour l'instant. */
  const slot = key => 'paroles-decalage:' + key;
  function loadOffset(storage, key) {
    try { return Number(storage.getItem(slot(key))) || 0; } catch (e) { return 0; }
  }
  function saveOffset(storage, key, offset) {
    try { if (offset) storage.setItem(slot(key), offset); else storage.removeItem(slot(key)); } catch (e) { /* refusé */ }
  }
  const offsetLabel = offset =>
    (offset > 0 ? '+' : offset < 0 ? '−' : '') + String(Math.abs(offset)).replace('.', ',') + ' s';

  return {STEP, readAt, positionAt, lineAt, followLine, isCurrent, seekTarget, trackKey, loadOffset, saveOffset, offsetLabel};
})();
if (typeof module !== 'undefined') module.exports = Karaoke;
