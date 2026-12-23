"""Écoutes : garde dans une base SQLite ce qui passe sur la chaîne.

PlayRecorder reçoit les observations du lecteur (player_watch.py) et en déduit le temps
réellement écouté ; PlayStore l'écrit, et relit l'historique page par page. Module à
part, sans D-Bus ni Chromium.
"""
import contextlib
import json
import os
import sqlite3
import sys
import time
from datetime import datetime, timezone

SCHEMA_VERSION = 1
SCHEMA = (
    """CREATE TABLE plays (
        id INTEGER PRIMARY KEY,
        track_id TEXT NOT NULL,
        title TEXT NOT NULL,
        artist TEXT NOT NULL,
        album TEXT NOT NULL,
        artist_id TEXT NOT NULL,
        album_id TEXT NOT NULL,
        cover TEXT,
        duration REAL NOT NULL,     -- secondes
        started_at TEXT NOT NULL,   -- UTC, AAAA-MM-JJTHH:MM:SSZ
        listened REAL NOT NULL      -- secondes réellement écoutées
    )""",
    "CREATE INDEX plays_started_at ON plays (started_at)",
    # L'écoute en cours, une seule ligne remplacée au fil du temps : de quoi la continuer
    # après un redémarrage, qu'elle compte déjà (play_id) ou pas encore.
    """CREATE TABLE current (
        only INTEGER PRIMARY KEY CHECK (only = 1),
        play_id INTEGER,
        track TEXT NOT NULL,        -- JSON
        started_at REAL,            -- secondes depuis 1970, comme seen_at
        listened REAL NOT NULL,
        position REAL NOT NULL,
        playing INTEGER NOT NULL,
        seen_at REAL NOT NULL
    )""",
)

MIN_LISTENED = 30    # secondes à écouter pour compter, ou la moitié d'un morceau d'une minute au plus
SAVE_EVERY = 20      # secondes entre deux écritures : un arrêt brutal ne perd pas davantage
JITTER = 1.5         # écart toléré entre la position annoncée et l'horloge
MAX_GAP = 30         # au-delà, on ne devine plus ce qui s'est passé entre deux observations
MAX_PAGE = 200       # écoutes au plus par page de l'historique

COLUMNS = ("id", "track_id", "title", "artist", "album", "artist_id", "album_id", "cover",
           "duration", "started_at", "listened")


class Play:
    """Une écoute, et la dernière observation du lecteur pendant celle-ci."""

    def __init__(self, track, position, playing, at, started_at=None, listened=0.0, row=None):
        self.track = track
        self.position = position
        self.playing = playing
        self.at = at
        self.started_at = started_at
        self.listened = listened
        self.row = row        # sa ligne dans `plays`, dès qu'elle compte

    @property
    def duration(self):
        return self.track.get("duration") or 0

    @property
    def counts(self):
        return self.listened >= (self.duration / 2 if 0 < self.duration < 60 else MIN_LISTENED)

    @property
    def left(self):
        """Secondes jusqu'à la fin du morceau ; infini si sa durée est inconnue."""
        return max(self.duration - self.position, 0) if self.duration else float("inf")

    def continues(self, seen):
        """Cette observation est-elle la suite de l'écoute, ou le morceau rejoué du début ?"""
        if seen.track_id != self.track["id"]:
            return False
        elapsed, moved = seen.at - self.at, seen.position - self.position
        if moved < -JITTER:  # retour en arrière : un nouveau départ s'il a pu partir du début
            return seen.position > elapsed + JITTER
        # Après une longue absence, il a pu finir puis être relancé, sauf s'il n'a pas bougé
        # ou s'il était en pause : la durée de la pause ne dit rien, il a seulement repris.
        return moved <= JITTER or not self.playing or elapsed < self.left + seen.position

    def heard_until(self, seen):
        """Temps écouté entre la dernière observation et celle-ci, qui continue l'écoute."""
        elapsed, moved = seen.at - self.at, seen.position - self.position
        if not (self.playing or seen.playing):
            return 0
        if 0 <= moved <= elapsed + JITTER:
            return moved  # la position avance avec la lecture : une pause entre-temps n'y est pas
        # Saut dans le morceau : seule l'horloge renseigne, si la lecture n'a pas cessé.
        return elapsed if self.playing and seen.playing and elapsed <= MAX_GAP else 0


class PlayStore:
    """La base, ouverte à chaque opération : réparée ou déplacée, elle resservira aussitôt."""

    def __init__(self, path):
        self.path = path

    @contextlib.contextmanager
    def open(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with contextlib.closing(sqlite3.connect(self.path)) as db, db:
            version = self._version(db)
            if version == 0:
                db.execute("BEGIN IMMEDIATE")
                version = self._version(db)  # créée entre-temps par un autre processus ?
                if version == 0:
                    for statement in SCHEMA:
                        db.execute(statement)
                    db.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
                    version = SCHEMA_VERSION
                db.commit()
            if version != SCHEMA_VERSION:
                raise RuntimeError(f"schéma {version} inconnu de cette version ({SCHEMA_VERSION})")
            yield db

    @staticmethod
    def _version(db):
        return db.execute("PRAGMA user_version").fetchone()[0]

    def load(self, now, wall):
        """L'écoute en cours au dernier arrêt, ou None. `now` et `wall` sont le même instant."""
        with self.open() as db:
            row = db.execute("SELECT track, position, playing, seen_at, started_at, listened, play_id"
                             " FROM current").fetchone()
        if row is None:
            return None
        track, position, playing, seen_at, started_at, listened, play_id = row
        # L'heure du système a pu reculer pendant l'arrêt.
        return Play(json.loads(track), position, bool(playing), now - max(wall - seen_at, 0),
                    started_at, listened, play_id)

    def save(self, play, seen_at):
        """Écrit l'écoute en cours, et sa ligne dans `plays` si elle compte."""
        t, listened, row = play.track, round(play.listened, 1), play.row
        with self.open() as db:
            if row is not None and not db.execute("UPDATE plays SET listened = ? WHERE id = ?",
                                                  (listened, row)).rowcount:
                current = db.execute("SELECT play_id FROM current").fetchone()
                if current != (row,):
                    row = None  # la base a été remplacée pendant l'écoute
                # Sinon la ligne a été retirée de l'historique : elle ne doit pas y revenir.
            if row is None and play.counts:
                started = datetime.fromtimestamp(play.started_at, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                row = db.execute(
                    "INSERT INTO plays (track_id, title, artist, album, artist_id, album_id, cover,"
                    " duration, started_at, listened) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (t["id"], *(t.get(k) or "" for k in ("title", "artist", "album", "artist_id", "album_id")),
                     t.get("cover"), play.duration, started, listened)).lastrowid
            db.execute("INSERT OR REPLACE INTO current VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                       (row, json.dumps(t, ensure_ascii=False), play.started_at, play.listened,
                        play.position, play.playing, seen_at))
        play.row = row  # seulement une fois la transaction validée

    def page(self, before=None, limit=50):
        """Les écoutes enregistrées avant celle-ci, de la plus récente à la plus ancienne.

        L'ordre est celui des identifiants : une page se retrouve même si l'écoute `before` a
        été retirée, et une horloge remise à l'heure ne fait sauter aucune ligne.
        """
        limit = min(max(limit, 1), MAX_PAGE)
        where, args = ("WHERE id < ?", (before,)) if before is not None else ("", ())
        with self.open() as db:
            rows = db.execute(f"SELECT {', '.join(COLUMNS)} FROM plays {where} ORDER BY id DESC LIMIT ?",
                              (*args, limit + 1)).fetchall()
        return {"plays": [dict(zip(COLUMNS, row)) for row in rows[:limit]], "more": len(rows) > limit}

    def remove(self, play_id, started_at=None):
        """Retire une écoute ; False si elle n'y est pas (ou plus).

        SQLite redonne l'identifiant de la dernière écoute une fois celle-ci retirée :
        `started_at` évite qu'une liste périmée retire l'écoute qui en a hérité.
        """
        with self.open() as db:
            return db.execute("DELETE FROM plays WHERE id = ? AND started_at = COALESCE(?, started_at)",
                              (play_id, started_at)).rowcount > 0


class PlayRecorder:
    """Tient l'écoute en cours. `observe` est à abonner à un PlayerWatcher."""

    def __init__(self, store, wall=time.time):
        self.store = store
        self.wall = wall
        self.play = None
        self._failing = False
        self._saved_at = 0.0
        self._saved_position = None
        self._resumed = False
        self._try(lambda: store.load(0, 0))  # crée la base dès le lancement

    def observe(self, seen):
        if not self._resumed:
            self._resumed = True
            self.play = self._try(lambda: self.store.load(seen.at, self.wall()))
        if seen.track is None:
            return  # comme une absence : la page se recharge, ou la file est vide
        play = self.play
        if play is None or not play.continues(seen):
            self._begin(seen)
            return
        heard, was_playing, counted = play.heard_until(seen), play.playing, play.counts
        self._advance(play, seen, heard)
        if seen.playing != was_playing or play.counts != counted \
                or (seen.at - self._saved_at >= SAVE_EVERY and seen.position != self._saved_position):
            self._save(seen.at)

    def _begin(self, seen):
        """Un autre morceau, ou le même rejoué : clôt l'écoute précédente et en ouvre une."""
        before = self.play
        elapsed = seen.at - before.at if before else 0
        known = elapsed <= MAX_GAP
        heard = min(seen.position, elapsed) if known and seen.position <= elapsed + JITTER else 0
        if before:
            if before.playing and known:
                tail = max(min(elapsed - heard, before.left), 0)
                before.listened += tail
                before.position += tail
                before.at += tail
            self._save(seen.at)  # la dernière écriture a pu précéder la dernière observation
        self.play = Play(seen.track, seen.position, seen.playing, seen.at)
        self._advance(self.play, seen, heard)
        self._save(seen.at)

    def _advance(self, play, seen, heard):
        if play.started_at is None and (seen.playing or heard):
            play.started_at = self.wall() - heard
        play.listened += heard
        play.position, play.playing, play.at = seen.position, seen.playing, seen.at

    def _save(self, now):
        self._saved_at, self._saved_position = now, self.play.position
        self._try(lambda: self.store.save(self.play, self.wall() - (now - self.play.at)))

    def _try(self, operation):
        """Une base inutilisable ne coûte que l'historique : une ligne au journal par panne."""
        try:
            result = operation()
        except Exception as exc:
            if not self._failing:
                print(f"Écoutes : base inutilisable ({self.store.path}) : {exc}", file=sys.stderr, flush=True)
            self._failing = True
            return None
        if self._failing:
            print("Écoutes : base de nouveau utilisable", file=sys.stderr, flush=True)
        self._failing = False
        return result
