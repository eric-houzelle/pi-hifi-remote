"""Mode soirée : les invités proposent des morceaux et votent, le mieux classé passe ensuite.

Party tient la soirée (invités, file commune, votes) et enchaîne les morceaux d'après les
observations du lecteur (player_watch.py) ; PartyStore la garde dans un fichier, pour qu'elle
survive à un redémarrage. Module à part, sans D-Bus ni Chromium : le lancement d'un morceau,
la recherche de sa fiche et les horloges lui sont donnés.

Le code et les jetons ne doivent jamais entrer dans un message d'erreur ni dans le journal.
"""
import hmac
import json
import math
import os
import secrets
import sys
import threading
import time
import unicodedata

VERSION = 1            # du fichier
MAX_PENDING = 3        # propositions en attente par invité
MAX_NAME = 20
REPLAY_AFTER = 3600    # secondes avant de pouvoir reproposer un morceau passé
MIN_HEARD = 30         # secondes entendues pour qu'un morceau interrompu compte comme passé
CODE_LENGTH = 5
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # sans I, L, O, 0 ni 1, qui se confondent

SLACK = 1.5            # écart toléré entre la fin prévue d'un morceau et sa fin observée
MAX_LATE = 5           # une fin vue plus tard que ça : le morceau suivant est en cours, on le laisse
SETTLE = 10            # temps laissé au lecteur pour montrer le morceau qu'on vient de lancer


class PartyError(Exception):
    """Refus à expliquer à la personne ; `status` est le code HTTP de la réponse."""
    status = 409


class AccessError(PartyError):
    """Mauvais code, ou jeton qui ne vaut pas pour la soirée en cours."""
    status = 403


class PartyStore:
    """Un fichier JSON, remplacé d'un coup à chaque changement. Il contient les jetons."""

    def __init__(self, path):
        self.path = path
        self._failing = False

    def load(self):
        """Ce qui a été gardé, ou None. Un fichier illisible est mis de côté, jamais écrasé."""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
            if data["version"] != VERSION:
                raise ValueError(f"version {data['version']} inconnue")
            return {key: data[key] for key in ("party", "current", "played")}
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            # Le type seulement : le message pourrait citer le contenu du fichier.
            log(f"fichier illisible ({self.path}) : {type(exc).__name__}")
            try:
                os.replace(self.path, f"{self.path}.illisible")
            except OSError:
                pass
            return None

    def save(self, data):
        """Un disque en panne ne coûte que la reprise après un redémarrage."""
        temporary = f"{self.path}.tmp"
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w",
                      encoding="utf-8") as f:
                json.dump(dict(data, version=VERSION), f, ensure_ascii=False)
                f.flush()
                os.fsync(f.fileno())
            os.replace(temporary, self.path)
        except OSError as exc:
            if not self._failing:
                log(f"soirée non enregistrée : {exc}")
            self._failing = True
        else:
            self._failing = False


class Party:
    """Une seule soirée à la fois.

    `launch(morceau ou None, playlist, après)` lance ce morceau suivi de la playlist de fond,
    reprise après le morceau `après`. Elle renvoie {"track", "background"} (la fiche de ce qui joue
    vraiment, et les ids de la playlist), ou None si Deezer refuse ce morceau. Une RuntimeError est
    un raté dont la cause est peut-être ailleurs ; toute autre erreur, un lecteur injoignable.
    `lookup(id)` renvoie la fiche d'un morceau, `playlist(id)` celle d'une playlist.
    """

    def __init__(self, launch, lookup, playlist, store, clock=time.monotonic, wall=time.time):
        self.launch = launch
        self.lookup = lookup
        self.playlist = playlist
        self.store = store
        self.clock = clock      # la même que celle des observations
        self.wall = wall
        self._turn = threading.RLock()       # un seul enchaînement à la fois, le temps d'un appel au lecteur
        self._changed = threading.Condition()  # protège tout ce qui suit ; jamais tenu pendant un appel
        self._version = 0
        self.party = None
        self.current = None     # {"id", "track", "by"} ; `id` est celui que montre le lecteur
        self.played = {}        # id -> heure à laquelle le morceau est passé
        self._seen = None       # dernière observation
        self._heard = False     # le morceau en cours a-t-il assez joué pour compter comme passé ?
        self._due = False       # rien ne joue : un morceau est à lancer dès que possible
        self._awaited = None    # morceau lancé, que le lecteur n'a pas encore montré
        self._launched_at = -math.inf
        self._failing = False

    def restore(self):
        """Reprend la soirée du processus précédent, s'il y en avait une."""
        saved = self.store.load()
        if saved:
            with self._changed:
                self.party, self.current, self.played = saved["party"], saved["current"], saved["played"]
                self._bump()

    # -- Hôte --------------------------------------------------------------
    def start(self, playlist_id):
        playlist_id = str(playlist_id or "")
        if playlist_id != "loved" and not is_id(playlist_id):
            raise ValueError("playlist de fond inconnue")
        self._refuse_second()
        info = self.playlist(playlist_id)
        tracks = [t["id"] for t in info["tracks"] if t.get("available", True)]
        if not tracks:
            raise PartyError("Cette playlist n'a aucun morceau jouable")
        with self._changed:
            self._refuse_second()
            self.party = {
                "code": "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH)),
                "background": {"id": playlist_id, "title": info.get("title") or "", "tracks": tracks},
                "after": None,   # dernier morceau de la playlist de fond à être passé
                "guests": {},    # jeton -> {"id", "name"}
                "queue": [],     # {"id", "track", "guest", "by", "votes": [invités]}, par ancienneté
                "last_id": 0,    # numéro du dernier invité ou de la dernière proposition
            }
            if self.current and self.current["id"] in tracks:
                self.party["after"] = self.current["id"]
            # Ce qui joue déjà finit normalement ; sinon la prochaine observation lance la playlist.
            self._due = True
            self._commit()
            return self.host_view()

    def _refuse_second(self):
        if self.party:
            raise PartyError("Une soirée est déjà en cours")

    def stop(self):
        """Le morceau en cours et la playlist continuent ; les jetons ne valent plus rien."""
        with self._changed:
            self._require()
            self.party, self._due = None, False
            if self.current:
                self.current["by"] = None  # un prénom ne passe pas d'une soirée à l'autre
            self._commit()

    def remove(self, entry_id):
        with self._changed:
            self._require()["queue"].remove(self._entry(entry_id))
            self._commit()

    def skip(self):
        """Passe au morceau suivant tout de suite, à la demande de l'hôte."""
        with self._turn:
            with self._changed:
                self._require()
            self._launch_next()

    @property
    def active(self):
        return self.party is not None

    # -- Invités -----------------------------------------------------------
    def join(self, code, name):
        if not isinstance(code, str) or not isinstance(name, str):
            raise ValueError("il faut un code et un prénom")
        # Un demi-caractère UTF-16 ne peut pas être réécrit : il bloquerait la file de tout le monde.
        name = " ".join("".join(c for c in name if c.isspace() or unicodedata.category(c) not in ("Cc", "Cs"))
                        .split())
        code = "".join(code.split()).upper()
        with self._changed:
            party = self._require(AccessError)
            if not hmac.compare_digest(code.encode("utf-8", "replace"), party["code"].encode()):
                raise AccessError("Ce code n'est pas le bon")
            if not name:
                raise ValueError("Il faut un prénom")
            if len(name) > MAX_NAME:
                raise ValueError(f"Le prénom est limité à {MAX_NAME} caractères")
            token = secrets.token_urlsafe(24)
            party["guests"][token] = {"id": self._next_id(), "name": name}
            self._commit()
        return {"token": token, "name": name}

    def propose(self, token, track_id):
        """Ajoute le morceau à la file, ou vote pour lui s'il y est déjà."""
        track_id = str(track_id or "")
        if not is_id(track_id):
            raise ValueError("morceau inconnu")
        with self._changed:
            done = self._vote_if_pending(token, track_id)
        if not done:
            track = self.lookup(track_id)
            with self._changed:
                # Tout a pu changer pendant la recherche : un autre invité a pu le proposer aussi.
                if not self._vote_if_pending(token, track_id):
                    guest = self._guest(token)
                    self.party["queue"].append({"id": self._next_id(), "track": dict(track, id=track_id),
                                                "guest": guest["id"], "by": guest["name"],
                                                "votes": [guest["id"]]})
                    self._commit()
        return self.view(token)

    def _vote_if_pending(self, token, track_id):
        """Vrai si le morceau attendait déjà ; lève une erreur s'il ne peut pas être ajouté."""
        guest = self._guest(token)
        entry = self._pending(track_id)
        if entry:
            self._set_vote(entry, guest, True)
            return True
        if self.current and track_id in (self.current["id"], self.current["track"]["id"]):
            raise PartyError("Ce morceau passe en ce moment")
        age = self.wall() - self.played.get(track_id, -math.inf)
        if 0 <= age < REPLAY_AFTER:
            raise PartyError(f"Ce morceau est déjà passé il y a {int(age // 60)} min : "
                             f"il pourra être proposé dans {math.ceil((REPLAY_AFTER - age) / 60)} min")
        if sum(e["guest"] == guest["id"] for e in self.party["queue"]) >= MAX_PENDING:
            raise PartyError(f"Tu as déjà {MAX_PENDING} propositions en attente : attends que l'une d'elles passe")
        return False

    def vote(self, token, entry_id, value):
        if not isinstance(value, bool):
            raise ValueError("vote invalide")
        with self._changed:
            guest = self._guest(token)
            self._set_vote(self._entry(entry_id), guest, value)
        return self.view(token)

    def _set_vote(self, entry, guest, value):
        if (guest["id"] in entry["votes"]) == value:
            return
        (entry["votes"].append if value else entry["votes"].remove)(guest["id"])
        self._commit()

    # -- Ce que chacun voit --------------------------------------------------
    def view(self, token=None):
        """La file, sans code ni jeton. Avec un jeton, dit aussi ce que cet invité a proposé et voté."""
        with self._changed:
            guest = self._guest(token)["id"] if token is not None else None
            if not self.party:
                return {"active": False}
            queue = []
            for e in self._ranked():
                item = {"id": e["id"], "track": e["track"], "by": e["by"], "votes": len(e["votes"])}
                if guest is not None:
                    item.update(mine=e["guest"] == guest, voted=guest in e["votes"])
                queue.append(item)
            background = self.party["background"]
            return {"active": True, "background": {"id": background["id"], "title": background["title"]},
                    "current": self.current and {"track": self.current["track"], "by": self.current["by"]},
                    "guests": len(self.party["guests"]), "queue": queue}

    def host_view(self):
        with self._changed:
            view = self.view()
            if self.party:
                view["code"] = self.party["code"]
            return view

    def next_view(self, token, version, timeout=15.0):
        """Attend un changement depuis `version` : (vue ou None, version).

        La vue est None s'il ne s'est rien passé. Un jeton de la soirée terminée ne lève
        pas d'erreur ici : son dernier message est {"active": false}.
        """
        with self._changed:
            if not self._changed.wait_for(lambda: self._version != version, timeout):
                return None, version
            try:
                return self.view(token), self._version
            except AccessError:
                return {"active": False}, self._version

    def check(self, token):
        with self._changed:
            self._guest(token)

    # -- Enchaînement --------------------------------------------------------
    def observe(self, seen):
        """À abonner aux observations du lecteur : lance le mieux classé à la fin d'un morceau."""
        with self._turn:
            with self._changed:
                if seen.at < self._launched_at:
                    return  # lue avant le dernier lancement
                launch = self._follow(seen)
            if not launch:
                return
            try:
                self._launch_next()
                self._failing = False
            except Exception as exc:
                if not self._failing:  # une ligne par panne, pas une toutes les 2 s
                    log(f"enchaînement impossible : {exc}")
                self._failing = True
                with self._changed:
                    self._due = not (seen.playing and seen.track)
                    if not self._due:
                        self._settle(seen)  # le lecteur a enchaîné seul : on laisse finir ce morceau

    def _follow(self, seen):
        """Suit le morceau en cours ; vrai s'il faut en lancer un autre."""
        before = self._seen
        if seen.track is None:  # file vide, ou page qui se recharge
            return self.active and (self._due or before is not None and before.playing
                                    and seen.at - before.at >= left(before) - SLACK)
        if self._awaited is not None:
            if seen.track_id != self._awaited and seen.at - self._launched_at < SETTLE:
                return False  # le lecteur n'a pas encore changé de morceau
            self._awaited = None
        self._seen = seen
        ended = before is not None and has_ended(before, seen)
        if ended or before is not None and before.track_id != seen.track_id:
            self._left(before.track_id, ended)
        if self.active and (ended or self._due and not seen.playing):
            best = self._best()
            wanted = best["track"]["id"] == seen.track_id if best else \
                seen.track_id in self.party["background"]["tracks"]
            # Déjà lancé par le lecteur lui-même, qui a la suite de la playlist dans sa file ?
            if not (wanted and seen.playing):
                return True
        if seen.playing:
            self._due = False
        if ended or self.current is None or self.current["id"] != seen.track_id:
            self._settle(seen)
        if seen.position >= MIN_HEARD and not self._heard:
            self._heard = True
            self._mark(seen.track_id)
            if self.active:
                self._commit()
        return False

    def _settle(self, seen):
        """Un morceau que la soirée n'a pas lancé : la suite de la playlist, ou un choix à la main."""
        entry = self._pending(seen.track_id) if self.active else None
        self.current = {"id": seen.track_id, "track": card(seen.track), "by": entry and entry["by"]}
        if self.active:
            if entry:
                self.party["queue"].remove(entry)
            if seen.track_id in self.party["background"]["tracks"]:
                self.party["after"] = seen.track_id
            self._commit()

    def _left(self, track_id, ended):
        """Le lecteur est passé à autre chose."""
        if ended or self._heard:
            self._mark(track_id)
        self._heard = False

    def _mark(self, track_id):
        now = self.wall()
        self.played = {k: t for k, t in self.played.items() if 0 <= now - t < REPLAY_AFTER}
        self.played[track_id] = now
        # Deezer remplace parfois une version par une autre : les deux sont passées.
        if self.current and self.current["id"] == track_id:
            self.played[self.current["track"]["id"]] = now

    def _launch_next(self):
        """Lance le mieux classé que Deezer accepte, sinon la playlist de fond ; lève la dernière erreur.

        `_turn` est tenu, mais pas `_changed` : on continue de voter pendant l'appel au lecteur.
        """
        failed = set()
        while True:
            with self._changed:
                party = self.party
                if party is None:
                    return
                entry = self._best(failed)
                track_id = entry and entry["track"]["id"]
                playlist_id, after = party["background"]["id"], party["after"]
            try:
                started = self.launch(track_id, playlist_id, after)
            except RuntimeError as exc:
                if entry is None:
                    raise
                # Peut-être pas la faute du morceau : il reste en attente, pour la prochaine fois.
                if not self._failing:
                    log(f"morceau {track_id} non lancé : {exc}")
                failed.add(entry["id"])
                continue
            if started is None and entry is None:
                raise RuntimeError("la playlist de fond n'a aucun morceau jouable")
            with self._changed:
                if self.party is party and entry in party["queue"]:
                    party["queue"].remove(entry)
                if started is None:
                    log(f"morceau {track_id} refusé par Deezer")
                    if self.party is party:
                        self._commit()
                    continue
                self._started(party, entry, started)
                return

    def _started(self, party, entry, started):
        if self._seen is not None and self._heard:  # morceau interrompu par l'hôte
            self._left(self._seen.track_id, False)
        self._seen, self._heard, self._due = None, False, False
        self._awaited, self._launched_at = started["track"]["id"], self.clock()
        if self.party is not party:
            return  # arrêtée entre-temps
        party["background"]["tracks"] = started["background"] or party["background"]["tracks"]
        if entry:
            self.current = {"id": self._awaited, "track": entry["track"], "by": entry["by"]}
        else:
            self.current = {"id": self._awaited, "track": card(started["track"]), "by": None}
            party["after"] = self._awaited
        self._commit()

    # -- Outils, `_changed` étant tenu -----------------------------------------
    def _require(self, error=PartyError):
        if not self.party:
            raise error("Aucune soirée en cours")
        return self.party

    def _guest(self, token):
        party = self._require(AccessError)
        guest = party["guests"].get(token) if isinstance(token, str) else None
        if guest is None:
            raise AccessError("Tu n'es pas dans cette soirée : entre son code pour la rejoindre")
        return guest

    def _entry(self, entry_id):
        for entry in self._require()["queue"]:
            if entry["id"] == entry_id:
                return entry
        raise PartyError("Ce morceau n'est plus en attente")

    def _pending(self, track_id):
        return next((e for e in self.party["queue"] if e["track"]["id"] == track_id), None)

    def _ranked(self):
        return sorted(self.party["queue"], key=lambda e: (-len(e["votes"]), e["id"]))

    def _best(self, without=()):
        return next((e for e in self._ranked() if e["id"] not in without), None)

    def _next_id(self):
        self.party["last_id"] += 1
        return self.party["last_id"]

    def _commit(self):
        self.store.save({"party": self.party, "current": self.current, "played": self.played})
        self._bump()

    def _bump(self):
        self._version += 1
        self._changed.notify_all()


def left(seen):
    """Secondes jusqu'à la fin du morceau observé ; 0 si sa durée est inconnue."""
    duration = seen.track.get("duration") or 0
    return max(duration - seen.position, 0)


def has_ended(before, seen):
    """Le morceau de `before` est-il allé au bout, à l'instant, quand on observe `seen` ?

    Faux s'il a été changé à la main avant sa fin, ou s'il a fini il y a longtemps : le
    morceau suivant est alors en cours, et n'a pas à être coupé.
    """
    late = seen.at - before.at - left(before)
    if not before.playing or late < -SLACK:
        return False
    if seen.track_id != before.track_id:
        return late <= MAX_LATE
    if seen.playing:  # le même, reparti du début
        return late <= MAX_LATE and seen.position <= late + SLACK and seen.position < before.position
    # Arrêté au début ou à la fin : la file du lecteur est finie.
    return seen.position < 1 or 0 < (seen.track.get("duration") or 0) <= seen.position + 1


def card(track):
    """La fiche d'un morceau, réduite à ce qui s'affiche."""
    return {k: track.get(k) for k in ("id", "title", "artist", "album", "album_id", "cover", "duration")}


def is_id(text):
    return text.isascii() and text.isdigit()


def log(message):
    print(f"Soirée : {message}", file=sys.stderr, flush=True)
