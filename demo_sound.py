"""Remplace sound.py en mode démonstration : aucun son, donc rien à régler ni à mesurer.

Le mode démonstration doit tourner sur une machine sans PipeWire, EasyEffects, GSettings
ni numpy. Rien n'est simulé : l'égaliseur se dit arrêté et le spectre reste vide.
"""
import time


class SoundError(Exception):
    pass


def dac_sink():
    return None


def dac_format():
    return None


class EasyEffects:
    def state(self):
        return {"running": False, "enabled": False, "preset": "", "presets": [], "eq": None}

    def _unavailable(self, *args):
        raise SoundError("pas d'égaliseur en mode démonstration")

    start = set_enabled = load_preset = set_band = set_preamp = flatten = save_preset = _unavailable


class Spectrum:
    centers = []

    def __init__(self, sink_name):
        pass

    def watch(self):
        pass

    def unwatch(self):
        pass

    def next_frame(self, last_seq, timeout=5.0):
        time.sleep(timeout)
        return None, last_seq
