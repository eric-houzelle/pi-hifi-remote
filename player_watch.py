"""Observation du lecteur : lit son état en tâche de fond, même sans page ouverte.

Prévient ses abonnés d'un changement de morceau ou d'état, et donne chaque lecture à ceux
qui suivent le temps qui passe. Ne sait rien de ce qu'ils en font. Module à part, sans
D-Bus ni Chromium : la lecture de l'état et l'horloge lui sont données.
"""
import sys
import threading
import time
from collections import namedtuple

INTERVAL = 2.0
AFTER_END = 0.2   # secondes de `clock` entre la fin prévue d'un morceau et une lecture supplémentaire


class Observation(namedtuple("Observation", "at status position track")):
    """État du lecteur à l'instant `at` de l'horloge ; `track` est None si rien n'est chargé."""
    __slots__ = ()

    @property
    def playing(self):
        return self.status == "Playing"

    @property
    def track_id(self):
        return self.track["id"] if self.track else None


class PlayerWatcher:
    """`read` renvoie l'état (status, position, track), ou None si le lecteur n'est pas prêt."""

    def __init__(self, read, clock=time.monotonic, interval=INTERVAL, speed=1.0):
        self.read = read
        self.clock = clock
        self.interval = interval
        self.speed = speed    # secondes de `clock` par seconde réelle
        self.last = None      # dernière observation, None quand le lecteur ne répond pas
        self._missing = False
        self._on_change = []
        self._on_observation = []

    def subscribe(self, callback):
        """Appelle `callback(avant, après)` quand le morceau ou l'état change.

        L'un des deux vaut None quand le lecteur vient d'être trouvé ou perdu.
        """
        self._on_change.append(callback)

    def follow(self, callback):
        """Appelle `callback(observation)` à chaque lecture réussie."""
        self._on_observation.append(callback)

    def start(self):
        threading.Thread(target=self._run, name="player-watch", daemon=True).start()

    def _run(self):
        while True:
            self.poll()
            time.sleep(self.delay())

    def delay(self):
        """Secondes avant la prochaine lecture, plus tôt si le morceau finit d'ici là.

        Ceux qui enchaînent les morceaux n'ont qu'un instant avant que le suivant soit lancé.
        """
        seen = self.last
        if seen is None or not seen.playing or not seen.track:
            return self.interval
        remaining = (seen.track.get("duration") or 0) - seen.position
        return min((remaining + AFTER_END) / self.speed, self.interval) if remaining > 0 else self.interval

    def poll(self):
        """Une lecture du lecteur. Ne lève jamais d'erreur : elles vont au journal."""
        before, self.last = self.last, self._observe()
        if self.last is not None:
            self._tell(self._on_observation, self.last)
        if self._key(before) != self._key(self.last):
            self._tell(self._on_change, before, self.last)

    @staticmethod
    def _key(observation):
        return observation and (observation.track_id, observation.status)

    def _observe(self):
        try:
            state = self.read()
            if state is None:
                raise RuntimeError("le lecteur Deezer n'est pas prêt")
            # L'heure est prise après la lecture, qui peut avoir attendu Chromium.
            seen = Observation(self.clock(), state["status"], state["position"], state["track"])
        except Exception as exc:
            if not self._missing:  # une ligne par panne, pas une toutes les 2 s
                self._log(f"lecteur injoignable : {exc}")
            self._missing = True
            return None
        if self._missing:
            self._log("lecteur retrouvé")
        self._missing = False
        return seen

    def _tell(self, callbacks, *args):
        for callback in callbacks:
            try:
                callback(*args)
            except Exception as exc:  # un abonné en panne ne prive pas les autres
                self._log(f"erreur d'un abonné : {exc!r}")

    @staticmethod
    def _log(message):
        print(f"Observation : {message}", file=sys.stderr, flush=True)
