"""Paroles : cherche celles d'un morceau sur LRCLIB et les garde sur le disque.

LRCLIB (https://lrclib.net) est publique et sans clé ; elle reçoit le titre, l'artiste,
l'album et la durée. Mieux vaut aucune parole que celles d'une autre version : ce qui
n'est pas sûrement le même morceau est refusé. Module à part, sans D-Bus ni Chromium.
"""
import hashlib
import http.client
import json
import os
import re
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout

import lrc

LRCLIB = "https://lrclib.net"
WAIT = 4.0             # secondes laissées à LRCLIB avant de répondre sans elle
FETCH_TIMEOUT = 10.0   # secondes par demande, qui finit en arrière-plan pour la fois suivante
MISS_TTL = 7 * 86400   # une absence de paroles est redemandée après une semaine
MAX_GAP = 3            # secondes d'écart entre deux durées d'un même morceau
MAX_ASKED = 3600       # secondes : LRCLIB refuse (erreur 400) une demande de durée plus longue

NOTHING = {"kind": "none", "lines": [], "source": None}
KINDS = ("synced", "plain", "instrumental", "none")


class LyricsUnavailable(Exception):
    """LRCLIB n'a pas pu répondre : on ne sait pas si le morceau a des paroles."""


def fetch_json(path, params, clock=time.monotonic):
    """Réponse de LRCLIB, ou None si elle ne connaît pas le morceau."""
    request = urllib.request.Request(f"{LRCLIB}{path}?{urllib.parse.urlencode(params)}",
                                     headers={"User-Agent": "pi-remote/1.0"})
    deadline = clock() + FETCH_TIMEOUT
    try:
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT) as r:
            # Le délai d'urlopen vaut pour chaque lecture : une réponse au compte-gouttes
            # ne s'arrêterait jamais.
            body = bytearray()
            while chunk := r.read1(65536):
                body += chunk
                if clock() > deadline:
                    raise TimeoutError("réponse trop lente")
        return json.loads(body)
    except urllib.error.HTTPError as exc:
        exc.close()
        if exc.code == 404:
            return None
        raise LyricsUnavailable(f"Paroles indisponibles : LRCLIB a répondu par l'erreur {exc.code}") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise LyricsUnavailable("Paroles indisponibles : LRCLIB est injoignable") from exc
    except ValueError as exc:
        raise LyricsUnavailable("Paroles indisponibles : réponse de LRCLIB illisible") from exc


# --------------------------------------------------------------------------
# Est-ce le même morceau ?
# --------------------------------------------------------------------------
_REMASTER = (r"(?:version\s+)?(?:[0-9]{4}\s*-?\s*)?(?:digital(?:ly)?\s+)?remaster(?:ed|is[ée]e?)?"
             r"(?:\s+version)?(?:\s*(?:-|in|en)?\s*[0-9]{4})?(?:\s+version)?")
_FEAT = r"(?:feat|ft|featuring)\b\.?\s+"
_NAMES = r"(?:(?!\s[-–—/]\s)[^()\[\]])+"   # s'arrête avant « (Live) » ou « - Live »
_MENTIONS = [re.compile(p, re.IGNORECASE) for p in (
    rf"\s*[(\[]\s*(?:{_REMASTER}|{_FEAT}{_NAMES})\s*[)\]]",
    rf"\s+[-–—]\s+{_REMASTER}\s*$",
    rf"\s+{_FEAT}{_NAMES}",
)]
_LIST = re.compile(rf"\s*[,;/]\s*|\s+{_FEAT}", re.IGNORECASE)
_VERSIONS = {"live", "unplugged", "acoustic", "acoustique", "karaoke"}


def clean_title(title):
    """Le titre sans ses mentions de remasterisation ni d'invités, qui ne changent pas les paroles."""
    cleaned = title
    for mention in _MENTIONS:
        cleaned = mention.sub("", cleaned)
    return cleaned.strip() or title


def _fold(text):
    """Minuscules, sans accents latins ni ponctuation, pour comparer deux écritures."""
    text = text.casefold().replace("œ", "oe").replace("æ", "ae").replace("&", " and ")
    text = re.sub("[\u0300-\u036f'’‘ʼ]", "", unicodedata.normalize("NFD", text))
    # Les autres signes combinants distinguent des lettres : か n'est pas が.
    kept = "".join(c if c.isalnum() or unicodedata.category(c)[0] == "M" else " " for c in text)
    return " ".join(kept.split()) or text.strip()


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _same_artist(ours, theirs):
    """Le même nom, ou celui qui ouvre une liste (« A, B » ou « A feat. B »)."""
    full, first = _fold(ours), _fold(_LIST.split(ours)[0])
    their_full, their_first = _fold(theirs), _fold(_LIST.split(theirs)[0])
    return bool(their_full) and (full == their_full or full == their_first or first == their_full)


def _version(title, album):
    """Les mots qui annoncent une autre version, même quand seul l'album les porte."""
    return _VERSIONS & set(_fold(f"{title} {album}").split())


class _Wanted:
    """Le morceau cherché."""

    def __init__(self, track):
        self.title, self.artist, self.album = (_text(track.get(k)) for k in ("title", "artist", "album"))
        self.duration = track.get("duration") or 0
        self.cleaned = clean_title(self.title)

    @property
    def known(self):
        """Sans durée, rien ne distingue deux versions."""
        return bool(self.title and self.artist and self.duration > 0)

    @property
    def key(self):
        parts = json.dumps([self.title, self.artist, self.album, round(self.duration)])
        return hashlib.sha1(parts.encode()).hexdigest()

    def accepts(self, record):
        if not isinstance(record, dict):
            return False
        title, artist, album = (_text(record.get(k)) for k in ("trackName", "artistName", "albumName"))
        duration = record.get("duration")
        return (isinstance(duration, (int, float)) and abs(duration - self.duration) <= MAX_GAP
                and _fold(clean_title(title)) == _fold(self.cleaned)
                and _same_artist(self.artist, artist)
                and _version(title, album) == _version(self.title, self.album))

    def rank(self, record, found):
        """Du meilleur au moins bon : synchronisées, du même album, de la durée la plus proche."""
        return (KINDS.index(found["kind"]), _fold(_text(record.get("albumName"))) != _fold(self.album),
                abs(record["duration"] - self.duration))


def _read_record(record):
    """Paroles d'une fiche de LRCLIB, ou None si elle n'en a pas."""
    synced = lrc.parse(_text(record.get("syncedLyrics")))
    if any(line["text"] for line in synced):
        return {"kind": "synced", "lines": synced, "source": "lrclib"}
    plain = _text(record.get("plainLyrics"))
    if plain:
        return {"kind": "plain", "source": "lrclib",
                "lines": [{"at": None, "text": line.strip()} for line in plain.splitlines()]}
    if record.get("instrumental") is True:
        return {"kind": "instrumental", "lines": [], "source": "lrclib"}
    return None


# --------------------------------------------------------------------------
# Recherche et cache
# --------------------------------------------------------------------------
class LyricsFinder:
    """`find` répond en `wait` secondes au plus ; une recherche plus longue continue seule."""

    def __init__(self, folder, fetch=fetch_json, wall=time.time, wait=WAIT):
        self.folder = folder
        self.fetch = fetch
        self.wall = wall
        self.wait = wait
        self.lock = threading.Lock()
        self.jobs = {}   # recherches en cours : une seule par morceau

    def find(self, track):
        """`{"kind", "lines", "source"}` pour ce morceau (title, artist, album, duration)."""
        wanted = _Wanted(track)
        if not wanted.known:
            return NOTHING
        kept = self._load(wanted.key)
        if kept:
            return kept
        with self.lock:
            job = self.jobs.get(wanted.key)
            if job is None:
                job = self.jobs[wanted.key] = Future()
                threading.Thread(target=self._run, args=(wanted, job), name="lyrics", daemon=True).start()
        try:
            return job.result(self.wait)
        except FutureTimeout:
            raise LyricsUnavailable("Paroles indisponibles : LRCLIB met trop de temps à répondre") from None

    def _run(self, wanted, job):
        found = error = None
        try:
            found = self._look_up(wanted)
            self._save(wanted.key, found)
        except Exception as exc:  # rendue à ceux qui attendent
            error = exc
        with self.lock:
            del self.jobs[wanted.key]
        if error:
            job.set_exception(error)
        else:
            job.set_result(found)

    def _look_up(self, wanted):
        for title in dict.fromkeys((wanted.title, wanted.cleaned)):
            params = {"track_name": title, "artist_name": wanted.artist, "album_name": wanted.album}
            if round(wanted.duration) <= MAX_ASKED:
                params["duration"] = round(wanted.duration)
            record = self.fetch("/api/get", {k: v for k, v in params.items() if v})
            found = _read_record(record) if wanted.accepts(record) else None
            if found:
                return found
        records = self.fetch("/api/search", {"track_name": wanted.cleaned, "artist_name": wanted.artist})
        candidates = [(r, _read_record(r)) for r in (records if isinstance(records, list) else [])
                      if wanted.accepts(r)]
        candidates = [c for c in candidates if c[1]]
        return min(candidates, key=lambda c: wanted.rank(*c))[1] if candidates else NOTHING

    def _path(self, key):
        return os.path.join(self.folder, key + ".json")

    def _load(self, key):
        """Ce qui est gardé pour ce morceau, ou None s'il faut le demander."""
        try:
            with open(self._path(key), encoding="utf-8") as f:
                entry = json.load(f)
            found = {k: entry[k] for k in NOTHING}
            # Une date à venir (horloge du Raspberry déréglée) ne prolonge pas une absence.
            fresh = found["kind"] != "none" or 0 <= self.wall() - entry["saved_at"] < MISS_TTL
            return found if fresh and found["kind"] in KINDS else None
        except (OSError, ValueError, KeyError, TypeError):
            return None  # absent ou abîmé : il sera remplacé

    def _save(self, key, found):
        path = self._path(key)
        try:
            os.makedirs(self.folder, exist_ok=True)
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({**found, "saved_at": self.wall()}, f, ensure_ascii=False)
            os.replace(path + ".tmp", path)  # jamais d'entrée à moitié écrite
        except OSError as exc:
            print(f"Paroles : impossible de les garder ({path}) : {exc}", file=sys.stderr, flush=True)
