"""Minuterie d'arrêt : met la lecture en pause au bout d'un certain temps.

Elle vit dans le processus du serveur : un redémarrage l'efface. Module à part,
sans D-Bus ni Chromium, pour être testé seul.
"""
import math
import sys
import threading
import time


class SleepTimer:
    """Une seule minuterie à la fois ; `pause` est appelée à l'échéance."""

    def __init__(self, pause, clock=time.monotonic, timer=threading.Timer):
        self.pause = pause
        self.clock = clock
        self.timer = timer
        self.lock = threading.Lock()
        self.current = None   # jeton de la minuterie en cours
        self.pending = None   # son threading.Timer
        self.deadline = 0.0

    def set(self, minutes):
        """Arme la minuterie, à la place de l'éventuelle précédente ; 0 l'annule."""
        if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) \
                or not 0 <= minutes * 60 <= threading.TIMEOUT_MAX:
            raise ValueError(f"durée de minuterie invalide : {minutes}")
        seconds = minutes * 60
        with self.lock:
            if self.pending is not None:
                self.pending.cancel()
            self.current = self.pending = None
            if not seconds:
                return
            token = object()
            pending = self.timer(seconds, self._expire, args=(token,))
            pending.daemon = True
            pending.start()
            self.current, self.pending, self.deadline = token, pending, self.clock() + seconds

    def remaining(self):
        """Secondes restantes, ou None sans minuterie."""
        with self.lock:
            if self.current is None:
                return None
            return max(0, math.ceil(self.deadline - self.clock()))

    def _expire(self, token):
        with self.lock:
            # cancel() n'arrête pas un fil déjà réveillé : le jeton dit si cette
            # minuterie a été remplacée ou annulée entre-temps.
            if token is not self.current:
                return
            self.current = self.pending = None
        try:
            self.pause()
        except Exception as exc:  # personne à qui répondre : on le note dans le journal
            print(f"Minuterie : pause impossible : {exc}", file=sys.stderr, flush=True)
