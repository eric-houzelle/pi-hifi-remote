"""Lecteur de démonstration : tient le rôle de Chromium et de Deezer, sans son ni Internet.

Activé par REMOTE_DEMO=1 (voir server.py). DemoPlayer répond aux mêmes appels que le script
injecté dans la page Deezer (PAGE_JS), avec les mêmes formes de données, et aux recherches et
pages que le serveur demande sinon à l'API publique. Morceaux, artistes et albums sont inventés.

Rien ne tourne en arrière-plan : à chaque appel, la position est recalculée d'après l'horloge.
"""
import math
import random
import threading
import time
import unicodedata
import urllib.parse

# (nom, fans)
_ARTISTS = [
    ("Les Marées Hautes", 48210), ("Nora Velin", 132700), ("Quai Numéro 9", 8640),
    ("Okapi Mécanique", 27350), ("Trio Lanterne", 3910),
]

# (titre, rang de l'artiste, année, label, [(titre, durée en secondes), ...])
_ALBUMS = [
    ("Phare Ouest", 0, "2019", "Disques du Large",
     [("La Digue", 214), ("Sel et Sémaphore", 187), ("Courant contraire", 251), ("Marée basse", 198)]),
    ("Papier calque", 1, "2021", "Studio Vitrail",
     [("Encre bleue", 176), ("Les Heures pliées", 223), ("Brouillon", 164), ("À contre-jour", 242)]),
    ("Dernier train pour Ivelle", 2, "2016", "Voie B",
     [("Correspondance", 205), ("L'Écluse", 268), ("Banlieue lunaire", 192), ("Terminus", 311)]),
    ("Zoologie électrique", 3, "2023", "Ressort",
     [("Moteur à plumes", 183), ("Giratoire", 229), ("Le Bal des pistons", 201)]),
    ("Veilleuse", 4, "2012", "Petite Salle",
     [("Trois bougies", 334), ("Valse du concierge", 278), ("Neige à l'écluse", 412)]),
    ("Fenêtre sur cour d'eau", 1, "2024", "Studio Vitrail",
     [("Ricochets", 158), ("Passerelle", 217), ("La Pluie d'abord", 236)]),
]

# (titre, rangs des morceaux dans l'ordre des albums)
_PLAYLISTS = [
    ("Dimanche matin", [4, 15, 1, 18, 7, 16, 20, 3]),
    ("Sur la route", [8, 12, 0, 13, 10, 2, 14, 19, 11]),
    ("Fin de soirée", [17, 9, 5, 15, 6, 11]),
]
_LOVED = [9, 4, 13, 18]
_UNAVAILABLE = {10}  # affiché grisé dans les playlists et jamais joué, comme chez Deezer

LOVED_ID = "6000"
UPNEXT = 15


def parse_speed(text):
    """Valeur de REMOTE_DEMO_SPEED : un nombre strictement positif."""
    try:
        speed = float(text)
    except ValueError:
        speed = 0
    if not (math.isfinite(speed) and speed > 0):
        raise ValueError(f"REMOTE_DEMO_SPEED doit être un nombre positif : {text!r}")
    return speed


def _picture(seed):
    """Pochette dessinée dans l'URL même : rien à télécharger."""
    hue = seed * 67 % 360
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100">'
           f'<rect width="100" height="100" fill="hsl({hue},45%,32%)"/>'
           f'<circle cx="{25 + seed * 17 % 50}" cy="62" r="34" fill="hsl({(hue + 50) % 360},60%,58%)"/>'
           f'<path d="M0 {60 + seed * 7 % 20}L100 {50 + seed * 11 % 30}V100H0z" fill="hsl({hue},50%,18%)"/></svg>')
    return "data:image/svg+xml," + urllib.parse.quote(svg)


def _fold(text):
    """Minuscules sans accents ni apostrophe courbe (celle des claviers de téléphone)."""
    text = unicodedata.normalize("NFD", text.lower().replace("’", "'"))
    return "".join(c for c in text if not unicodedata.combining(c))


def _pick(item, *keys):
    return {k: item[k] for k in keys}


def _by_id(items, item_id):
    for item in items:
        if item["id"] == str(item_id):
            return item
    raise RuntimeError(f"introuvable dans la démonstration : {item_id}")


class DemoPlayer:
    CALLS = ("state", "control", "seek", "jump", "play", "playIn", "playParty", "playlist", "library", "toggleLike")

    def __init__(self, speed=1.0, clock=time.monotonic, rng=None):
        self.speed = speed
        self._clock = clock
        self._rng = rng or random.Random()
        self._lock = threading.Lock()

        self._artists = [{"id": str(8001 + i), "name": name, "fans": fans, "picture": _picture(20 + i)}
                         for i, (name, fans) in enumerate(_ARTISTS)]
        self._albums, self._tracks = [], []
        for i, (title, artist_rank, year, label, songs) in enumerate(_ALBUMS):
            by = self._artists[artist_rank]
            alb = {"id": str(9001 + i), "title": title, "artist": by["name"], "artist_id": by["id"],
                   "cover": _picture(i), "year": year, "label": label}
            self._albums.append(alb)
            for song, duration in songs:
                self._tracks.append({
                    "id": str(7001 + len(self._tracks)), "title": song, "artist": by["name"],
                    "album": title, "album_id": alb["id"], "artist_id": by["id"], "cover": alb["cover"],
                    "duration": duration, "files": {"flac": True, "mp3_320": True}, "year": year})
        self._unavailable = {self._tracks[i]["id"] for i in _UNAVAILABLE}
        self._playlists = [{"id": str(6001 + i), "title": title, "cover": _picture(40 + i),
                            "tracks": [self._tracks[k] for k in ranks]}
                           for i, (title, ranks) in enumerate(_PLAYLISTS)]
        self._loved = {"id": LOVED_ID, "title": "Coups de cœur", "cover": _picture(50),
                       "tracks": [self._tracks[k] for k in _LOVED]}

        self._start(self._playlists[0]["tracks"])

    def call(self, name, *args, timeout=None):
        """Même signature que Chromium.call. Seule entrée du lecteur : verrou et temps y sont tenus."""
        if name not in self.CALLS:
            raise RuntimeError(f"appel inconnu : {name}")
        with self._lock:
            self._sync()
            return getattr(self, name)(*args)

    # -- Temps et file d'attente -------------------------------------------
    def _sync(self):
        """Avance la position du temps écoulé, en passant les morceaux terminés."""
        now = self._clock()
        elapsed, self._at = (now - self._at) * self.speed, now
        if not self._playing:
            return
        self._position += elapsed
        if self._radio:  # la file tourne en boucle : les tours complets ne changent rien
            total = sum(t["duration"] for t in self._queue)
            if self._position >= total:
                self._position %= total
        while self._position >= self._queue[self._index]["duration"]:
            self._position -= self._queue[self._index]["duration"]
            following = self._following()
            if following is None:
                self._playing, self._position = False, 0.0
                return
            self._index = following

    def _following(self):
        if self._index + 1 < len(self._queue):
            return self._index + 1
        return 0 if self._radio else None

    def _go(self, index):
        self._index, self._position, self._playing = index, 0.0, True

    def _start(self, tracks, index=0, radio=False):
        queue = [t for t in tracks if t["id"] not in self._unavailable]
        if not queue:
            raise RuntimeError("aucun titre jouable")
        self._queue, self._radio, self._at = queue, radio, self._clock()
        self._go(min(max(index, 0), len(queue) - 1))

    def _shuffled(self, tracks):
        return self._rng.sample(tracks, len(tracks))

    def _tracks_of(self, key, item_id):
        return [t for t in self._tracks if t[key] == str(item_id)]

    def _list(self, kind, item_id):
        if kind == "album":
            return self._tracks_of("album_id", _by_id(self._albums, item_id)["id"])
        if kind == "loved" or item_id == "loved":
            return self._loved["tracks"]
        if kind == "playlist":
            return _by_id([self._loved] + self._playlists, item_id)["tracks"]
        raise RuntimeError(f"type inconnu : {kind}")

    # -- Appels du script de la page (mêmes noms, mêmes arguments) ----------
    def state(self):
        track, n = self._queue[self._index], len(self._queue)
        if self._radio:
            following = [(self._index + k) % n for k in range(1, n)]
        else:
            following = range(self._index + 1, n)
        return {
            "ready": True, "playing": self._playing, "position": self._position,
            "duration": track["duration"], "track": track, "liked": track in self._loved["tracks"],
            "quality": "lossless", "flow": self._radio,
            "upnext": [dict(self._queue[i], index=i) for i in following[:UPNEXT]],
        }

    def control(self, action):
        if action == "toggle":
            self._playing = not self._playing
        elif action in ("play", "pause"):
            self._playing = action == "play"
        elif action == "next":
            following = self._following()
            if following is not None:
                self._go(following)
        elif action == "prev":
            self._go(max(self._index - 1, 0))
        else:
            raise RuntimeError(f"commande inconnue : {action}")
        return True

    def seek(self, seconds):
        if not math.isfinite(seconds):
            raise ValueError("position invalide")
        duration = self._queue[self._index]["duration"]
        self._position = min(max(float(seconds), 0.0), duration * 0.999)
        return True

    def jump(self, index):
        if not 0 <= index < len(self._queue):
            raise RuntimeError(f"pas de titre à la place {index} de la file")
        self._go(index)
        return True

    def play(self, kind, item_id, index=None, radio=False):
        if kind == "track":
            tracks = [_by_id(self._tracks, item_id)]
        elif kind == "artist":
            tracks = self._tracks_of("artist_id", _by_id(self._artists, item_id)["id"])
            if radio:  # le mix part de l'artiste, puis va voir ailleurs
                tracks = self._shuffled(tracks) + self._shuffled([t for t in self._tracks if t not in tracks])
        elif kind in ("user", "multi_flow"):
            tracks = self._shuffled(self._tracks)
        else:
            tracks = self._list(kind, item_id)
        self._start(tracks, int(index or 0), bool(radio))
        return True

    def playIn(self, kind, item_id, track_id=None, shuffle=False):
        tracks, index = self._list(kind, item_id), 0
        if shuffle:
            tracks = self._shuffled(tracks)
        elif track_id:
            ids = [t["id"] for t in tracks]
            before = ids[:ids.index(str(track_id))] if str(track_id) in ids else []
            index = sum(i not in self._unavailable for i in before)
        self._start(tracks, index)
        return True

    def playParty(self, track_id, playlist_id, after_id):
        if track_id in self._unavailable:
            return None
        first = [_by_id(self._tracks, track_id)] if track_id else []
        rest = [t for t in self._list("playlist", playlist_id) if t["id"] not in self._unavailable]
        ids = [t["id"] for t in rest]
        cut = ids.index(after_id) + 1 if after_id in ids else 0
        self._start(first + rest[cut:] + rest[:cut])
        return {"track": self._queue[0], "background": ids}

    def playlist(self, item_id):
        p = self._loved if item_id == "loved" else _by_id([self._loved] + self._playlists, item_id)
        return {
            "id": p["id"], "title": p["title"], "owner": "Démo", "count": len(p["tracks"]),
            "duration": sum(t["duration"] for t in p["tracks"]), "cover": p["cover"],
            "tracks": [dict(t, available=t["id"] not in self._unavailable) for t in p["tracks"]],
        }

    def library(self):
        return {
            "loved_id": LOVED_ID,
            "playlists": [dict(_pick(p, "id", "title", "cover"), count=len(p["tracks"]))
                          for p in [self._loved] + self._playlists],
            "albums": [_pick(a, "id", "title", "artist", "cover") for a in self._albums],
            "artists": [_pick(a, "id", "name", "picture") for a in self._artists],
        }

    def toggleLike(self):
        track, loved = self._queue[self._index], self._loved["tracks"]
        if track in loved:
            loved.remove(track)
        else:
            loved.insert(0, track)
        return True

    # -- Recherche et pages, sinon demandées à l'API publique de Deezer ------
    @staticmethod
    def _track_item(t):
        return _pick(t, "id", "title", "artist", "album", "album_id", "cover", "duration")

    @staticmethod
    def _album_item(a):
        return _pick(a, "id", "title", "artist", "artist_id", "cover", "year")

    def search(self, q):
        words = _fold(q).split()

        def found(items, *keys):
            return [i for i in items if all(w in _fold(" ".join(i[k] for k in keys)) for w in words)]
        return {
            "tracks": [self._track_item(t) for t in found(self._tracks, "title", "artist", "album")[:15]],
            "albums": [self._album_item(a) for a in found(self._albums, "title", "artist")[:12]],
            "artists": [dict(a) for a in found(self._artists, "name")[:8]],
            "playlists": [dict(_pick(p, "id", "title", "cover"), count=len(p["tracks"]), owner="Démo")
                          for p in found(self._playlists, "title")[:8]],
        }

    def track_info(self, track_id):
        return self._track_item(_by_id(self._tracks, track_id))

    def album(self, album_id):
        a = _by_id(self._albums, album_id)
        tracks = self._tracks_of("album_id", a["id"])
        return dict(self._album_item(a), label=a["label"], duration=sum(t["duration"] for t in tracks),
                    tracks=[_pick(t, "id", "title", "duration", "artist") for t in tracks])

    def artist(self, artist_id):
        a = _by_id(self._artists, artist_id)
        return dict(a, top=[self._track_item(t) for t in self._tracks_of("artist_id", a["id"])[:10]],
                    albums=[self._album_item(x) for x in self._albums if x["artist_id"] == a["id"]])


class DemoMpris:
    """Le même lecteur vu par MPRIS : mêmes méthodes et mêmes formes que Mpris (server.py)."""

    def __init__(self, player):
        self.player = player

    def state(self):
        s = self.player.call("state")
        t = s["track"]
        return {"status": "Playing" if s["playing"] else "Paused", "position": s["position"],
                "duration": s["duration"], "trackid": t["id"], "title": t["title"], "artist": t["artist"],
                "album": t["album"], "art_file": ""}

    def command(self, action, value=None):
        if action == "seek":
            self.player.call("seek", float(value))
        else:
            self.player.call("control", action)
