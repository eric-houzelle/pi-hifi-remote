"""Recherche des paroles sur un faux LRCLIB : ni réseau, ni attente, ni vraies chansons."""
import contextlib
import email.message
import http.client
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import lyrics

DAY = 86400
TRACK = {"id": "1", "title": "Le Seau percé", "artist": "Les Brouettes", "album": "Jardinage", "duration": 200}
NOTHING = {"kind": "none", "lines": [], "source": None}


def record(**changes):
    return {"id": 5, "trackName": "Le Seau percé", "artistName": "Les Brouettes", "albumName": "Jardinage",
            "duration": 200.0, "instrumental": False, "plainLyrics": "Le seau fuit\n\nLa pluie rit",
            "syncedLyrics": "[00:01.00]Le seau fuit\n[00:04.50]La pluie rit", **changes}


class FakeLrclib:
    """Répond `exact` à /api/get et `found` à /api/search ; une exception est levée."""

    def __init__(self, exact=None, found=()):
        self.exact, self.found, self.calls = exact, list(found), []

    def __call__(self, path, params):
        self.calls.append((path, params))
        answer = self.exact if path == "/api/get" else self.found
        if callable(answer):
            answer = answer(params)
        if isinstance(answer, Exception):
            raise answer
        return answer


class LyricsCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = os.path.join(folder.name, "lyrics")
        self.now = 1_800_000_000.0

    def finder(self, fetch, **options):
        return lyrics.LyricsFinder(self.folder, fetch=fetch, wall=lambda: self.now, **options)

    def find(self, fetch, **changes):
        return self.finder(fetch).find({**TRACK, **changes})


class KindsTest(LyricsCase):
    def test_synced(self):
        lrclib = FakeLrclib(record())
        self.assertEqual(self.find(lrclib), {"kind": "synced", "source": "lrclib", "lines": [
            {"at": 1.0, "text": "Le seau fuit"}, {"at": 4.5, "text": "La pluie rit"}]})
        self.assertEqual(lrclib.calls, [("/api/get", {
            "track_name": "Le Seau percé", "artist_name": "Les Brouettes", "album_name": "Jardinage",
            "duration": 200})])

    def test_plain(self):
        plain = {"kind": "plain", "source": "lrclib", "lines": [
            {"at": None, "text": "Le seau fuit"}, {"at": None, "text": ""}, {"at": None, "text": "La pluie rit"}]}
        for synced in (None, "", "rien de lisible", "[00:01.00]"):
            with self.subTest(synced=synced), tempfile.TemporaryDirectory() as self.folder:
                self.assertEqual(self.find(FakeLrclib(record(syncedLyrics=synced))), plain)

    def test_instrumental(self):
        found = self.find(FakeLrclib(record(instrumental=True, plainLyrics=None, syncedLyrics=None)))
        self.assertEqual(found, {"kind": "instrumental", "lines": [], "source": "lrclib"})

    def test_none(self):
        self.assertEqual(self.find(FakeLrclib()), NOTHING)

    def test_an_entry_without_lyrics_does_not_stop_the_search(self):
        found = self.find(FakeLrclib(record(plainLyrics=None, syncedLyrics=None), [record()]))
        self.assertEqual(found["kind"], "synced")

    def test_not_enough_to_identify_the_track(self):
        lrclib = FakeLrclib(record(), [record()])
        for missing in ({"title": ""}, {"artist": " "}, {"duration": 0}, {"duration": None}):
            self.assertEqual(self.find(lrclib, **missing), NOTHING)
        self.assertEqual(lrclib.calls, [])


class MatchingTest(LyricsCase):
    def kind(self, found, **changes):
        with tempfile.TemporaryDirectory() as self.folder:
            return self.find(FakeLrclib(None, [record(**found)]), **changes)["kind"]

    def test_mentions_do_not_prevent_finding(self):
        for title in ("Le Seau percé (Remastered 2011)", "Le Seau percé (2011 Remaster)", "Le Seau percé [Remastered]",
                      "Le Seau percé - Remastered 2011", "Le Seau percé - 2009 Digital Remaster",
                      "Le Seau percé (2011 - Remaster)", "Le Seau percé (Remastered Version)",
                      "Le Seau percé (Remasterisé en 2011)", "Le Seau percé (Version remasterisée)",
                      "Le Seau percé (feat. Mme Pelle)", "Le Seau percé feat. Mme Pelle", "Le Seau percé ft. Mme Pelle",
                      "Le Seau percé (feat. Mme Pelle) [Remastered 2011]", "LE SEAU PERCE"):
            with self.subTest(title=title):
                self.assertEqual(self.kind({}, title=title), "synced")
                self.assertEqual(self.kind({"trackName": title}), "synced")

    def test_the_cleaned_title_is_also_asked_exactly(self):
        lrclib = FakeLrclib(lambda p: record() if p["track_name"] == "Le Seau percé" else None)
        self.assertEqual(self.find(lrclib, title="Le Seau percé (Remastered 2011)")["kind"], "synced")
        self.assertEqual([path for path, _ in lrclib.calls], ["/api/get"] * 2)

    def test_other_versions_are_refused(self):
        for title in ("Le Seau percé (Live)", "Le Seau percé - Live", "Le Seau percé (Live / Remastered 2011)",
                      "Le Seau percé (Live) [Remastered 2011]", "Le Seau percé feat. Mme Pelle (Live)",
                      "Le Seau percé feat. Mme Pelle - Live", "Le Seau percé (Remix)", "Le Seau percé (Acoustique)",
                      "Le Seau percé, partie 2", "Le Seau"):
            with self.subTest(title=title):
                self.assertEqual(self.kind({"trackName": title}), "none")
                self.assertEqual(self.kind({}, title=title), "none")
                self.assertEqual(self.kind({"trackName": title}, title=title), "synced")

    def test_an_album_can_tell_another_version(self):
        self.assertEqual(self.kind({"albumName": "Jardinage (Live)"}), "none")
        self.assertEqual(self.kind({}, album="Live au potager"), "none")
        self.assertEqual(self.kind({"albumName": "Le Meilleur des Brouettes"}), "synced")

    def test_same_artist_only(self):
        for name in ("Les Brouettes feat. Mme Pelle", "Les Brouettes, Mme Pelle", "Les Brouettes; Mme Pelle",
                     "les brouettes"):
            self.assertEqual(self.kind({"artistName": name}), "synced", name)
        for name in ("Les Râteaux", "Les Brouettes Tribute Band", "", None):
            self.assertEqual(self.kind({"artistName": name}), "none", name)

    def test_a_comma_in_the_name_is_not_always_a_list(self):
        self.assertEqual(self.kind({"artistName": "Pelle, Râteau"}, artist="Pelle, Seau"), "none")

    def test_duration_within_3_seconds(self):
        for duration, kind in ((197, "synced"), (203.0, "synced"), (196.9, "none"), (204, "none"), (None, "none"),
                               ("200", "none")):
            self.assertEqual(self.kind({"duration": duration}), kind, duration)

    def test_a_track_longer_than_an_hour_is_asked_without_its_duration(self):
        def exact(params):  # LRCLIB répond par une erreur 400 au-delà de 3600 s
            return lyrics.LyricsUnavailable("erreur 400") if params.get("duration", 0) > 3600 else None
        for theirs, kind in ((4000, "synced"), (3000, "none")):
            with self.subTest(theirs=theirs), tempfile.TemporaryDirectory() as self.folder:
                self.assertEqual(self.find(FakeLrclib(exact, [record(duration=theirs)]), duration=4001)["kind"], kind)

    def test_the_exact_answer_is_checked_too(self):
        self.assertEqual(self.find(FakeLrclib(record(duration=230))), NOTHING)

    def test_titles_in_other_scripts_stay_distinct(self):
        self.assertEqual(self.kind({"trackName": "???"}, title="!!!"), "none")
        self.assertEqual(self.kind({"trackName": "か"}, title="が"), "none")
        self.assertEqual(self.kind({"trackName": "Cœur d’eau"}, title="Coeur d'eau"), "synced")

    def test_synced_lyrics_first_then_the_same_album(self):
        def synced(text, **changes):
            return record(syncedLyrics=f"[00:01.00]{text}", **changes)
        found = self.find(FakeLrclib(None, [
            record(syncedLyrics=None), synced("ailleurs", albumName="Compilation"), synced("ici", duration=202)]))
        self.assertEqual(found["lines"], [{"at": 1.0, "text": "ici"}])

    def test_unexpected_entries_are_skipped(self):
        self.assertEqual(self.find(FakeLrclib("?", [None, 3, {}, record(trackName=7), record()]))["kind"], "synced")


class CacheTest(LyricsCase):
    def test_found_lyrics_are_kept_on_disk(self):
        first = self.find(FakeLrclib(record()))
        self.now += 400 * DAY
        self.assertEqual(self.find(FakeLrclib(AssertionError("appel"))), first)

    def test_an_absence_is_kept_a_week(self):
        self.find(FakeLrclib())
        self.now += 7 * DAY - 1
        self.assertEqual(self.find(FakeLrclib(record())), NOTHING)
        self.now += 1
        self.assertEqual(self.find(FakeLrclib(record()))["kind"], "synced")

    def test_an_absence_dated_in_the_future_is_asked_again(self):
        self.find(FakeLrclib())  # le Raspberry n'a pas d'horloge sauvegardée
        self.now -= DAY
        self.assertEqual(self.find(FakeLrclib(record()))["kind"], "synced")

    def test_an_error_is_not_kept(self):
        for lrclib in (FakeLrclib(lyrics.LyricsUnavailable("panne")), FakeLrclib(None, [])):
            if lrclib.exact is None:
                lrclib.found = lyrics.LyricsUnavailable("panne")
            with self.assertRaisesRegex(lyrics.LyricsUnavailable, "panne"):
                self.find(lrclib)
        self.assertEqual(self.find(FakeLrclib(record()))["kind"], "synced")

    def test_tracks_do_not_share_an_entry(self):
        self.find(FakeLrclib(record()))
        self.assertEqual(self.find(FakeLrclib(), title="Autre chose"), NOTHING)
        self.assertEqual(self.find(FakeLrclib(), duration=300), NOTHING)

    def test_a_damaged_entry_is_replaced(self):
        for damage in ("{", "[]", "{}", '{"kind": "synced"}', '{"kind": "none", "lines": [], "saved_at": "hier"}'):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as self.folder:
                self.find(FakeLrclib(record()))
                name, = os.listdir(self.folder)
                with open(os.path.join(self.folder, name), "w", encoding="utf-8") as f:
                    f.write(damage)
                self.assertEqual(self.find(FakeLrclib(record()))["kind"], "synced")
                self.assertEqual(self.find(FakeLrclib(AssertionError("appel")))["kind"], "synced")

    def test_an_unusable_folder_only_costs_the_cache(self):
        with open(self.folder, "w", encoding="utf-8"):
            pass  # un fichier à la place du dossier
        with contextlib.redirect_stderr(io.StringIO()) as journal:
            self.assertEqual(self.find(FakeLrclib(record()))["kind"], "synced")
        self.assertIn("Paroles", journal.getvalue())


class SlowTest(LyricsCase):
    def test_a_slow_answer_is_given_up_then_served_from_the_cache(self):
        gate, calls = threading.Event(), []
        self.addCleanup(gate.set)

        def slow(path, params):
            calls.append(path)
            gate.wait()
            return record()
        finder = self.finder(slow, wait=0)
        for _ in range(2):  # la seconde demande suit la première au lieu d'en lancer une autre
            with self.assertRaisesRegex(lyrics.LyricsUnavailable, "LRCLIB"):
                finder.find(TRACK)
        job, = finder.jobs.values()
        gate.set()
        self.assertEqual(job.result(timeout=10)["kind"], "synced")
        self.assertEqual(calls, ["/api/get"])
        self.assertEqual(self.find(FakeLrclib(AssertionError("appel")))["kind"], "synced")
        self.assertEqual(finder.jobs, {})

    def test_the_wait_leaves_time_to_answer_within_5_seconds(self):
        self.assertLess(lyrics.WAIT, 5)


class FetchTest(unittest.TestCase):
    def fetch(self, answer, **options):
        with mock.patch("urllib.request.urlopen", side_effect=[answer]) as urlopen:
            try:
                return lyrics.fetch_json("/api/get", {"track_name": "Été & Cie"}, **options)
            finally:
                self.request = urlopen.call_args[0][0]

    @staticmethod
    def http_error(status):
        return urllib.error.HTTPError("https://exemple", status, "", email.message.Message(), io.BytesIO(b"{}"))

    def test_answer(self):
        self.assertEqual(self.fetch(io.BytesIO(json.dumps({"a": "é"}).encode())), {"a": "é"})
        self.assertEqual(self.request.full_url, "https://lrclib.net/api/get?track_name=%C3%89t%C3%A9+%26+Cie")

    def test_not_found_is_not_an_error(self):
        self.assertIsNone(self.fetch(self.http_error(404)))

    def test_failures_have_a_clear_message(self):
        for failure in (self.http_error(503), urllib.error.URLError("pas de réseau"), TimeoutError("lent"),
                        http.client.IncompleteRead(b""), io.BytesIO(b"<html>")):
            with self.subTest(failure=failure), self.assertRaisesRegex(lyrics.LyricsUnavailable, "LRCLIB"):
                self.fetch(failure)

    def test_an_endless_answer_is_given_up(self):
        times = iter(range(0, 1000, 4))
        endless = mock.MagicMock()
        endless.__enter__.return_value.read1.return_value = b" "
        with self.assertRaisesRegex(lyrics.LyricsUnavailable, "LRCLIB"):
            self.fetch(endless, clock=lambda: next(times))


if __name__ == "__main__":
    unittest.main()
