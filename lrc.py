"""Lecture du format LRC : des lignes de paroles précédées de leur temps, [mm:ss.cc]."""
import re

_TAG = re.compile(r"\s*\[([0-9]+:[^\[\]]*)\]")
_TIME = re.compile(r"([0-9]{1,3}):([0-5]?[0-9])(?:[.:,]([0-9]{1,3}))?")
_OFFSET = re.compile(r"\[offset:\s*([+-]?[0-9]{1,9})\s*\]", re.IGNORECASE)
_WORD_TIME = re.compile(r"<[0-9]+:[0-9.:]+>")


def _seconds(tag):
    m = _TIME.fullmatch(tag.strip())
    if not m:
        return None
    minutes, seconds, fraction = m.groups()
    return int(minutes) * 60 + int(seconds) + (int(fraction) / 10 ** len(fraction) if fraction else 0)


def parse(text):
    """Lignes `{"at": secondes, "text": …}` dans l'ordre du temps.

    Une ligne qui n'a qu'un temps est gardée, vide : elle marque un silence. Ce qui n'a
    pas de temps lisible (étiquettes, lignes mal formées) est ignoré.
    """
    offset, lines = 0.0, []
    for raw in text.lstrip("\ufeff").splitlines():
        found = _OFFSET.fullmatch(raw.strip())
        if found:
            offset = int(found[1]) / 1000
            continue
        times, end = [], 0
        while tag := _TAG.match(raw, end):
            times.append(_seconds(tag[1]))
            end = tag.end()
        words = " ".join(_WORD_TIME.sub(" ", raw[end:]).split())
        lines += [(at, words) for at in times if at is not None]
    # Un décalage positif avance les paroles.
    return [{"at": round(max(at - offset, 0), 3), "text": words}
            for at, words in sorted(lines, key=lambda line: line[0])]
