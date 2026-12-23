"""Statistiques d'écoute : base temporaire, horloge donnée, fuseau de Paris sans zoneinfo."""
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import play_stats
import plays

PARIS = "CET-1CEST,M3.5.0,M10.5.0/3"


def utc(text):
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).timestamp()


def set_timezone(test, name):
    """Le fuseau du système pendant ce test : celui du Pi."""
    env = mock.patch.dict(os.environ, {"TZ": name})
    env.start()
    test.addCleanup(time.tzset)
    test.addCleanup(env.stop)
    time.tzset()


class PlayStatsTest(unittest.TestCase):
    def setUp(self):
        set_timezone(self, PARIS)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = plays.PlayStore(os.path.join(folder.name, "test.db"))
        self.now = utc("2026-12-23 12:00")  # un mercredi
        self.stats = play_stats.PlayStats(self.store, wall=lambda: self.now)

    def heard(self, at, listened=60, track="1", artist="1", album="1", **more):
        t = {"id": track, "title": f"Titre {track}", "duration": 200, "artist": f"Artiste {artist}",
             "artist_id": artist, "album": f"Album {album}", "album_id": album, **more}
        self.store.save(plays.Play(t, listened, True, 0, started_at=utc(at), listened=listened), 0)

    def times(self, period):
        """Les jours ou mois écoutés, sans ceux restés à zéro."""
        return {b["date"]: b["listened"] for b in self.stats.read(period)["buckets"] if b["listened"]}

    def ranking(self, name, period="week"):
        return [(x["id"], x["listened"], x["count"]) for x in self.stats.read(period)[name]]

    def test_the_week_starts_on_monday_at_the_time_of_the_pi(self):
        self.heard("2026-12-20 22:59")  # dimanche 23 h 59 à Paris
        self.heard("2026-12-20 23:00", 70)  # lundi 0 h
        self.heard("2026-12-23 10:00", 80)
        s = self.stats.read("week")
        self.assertEqual([b["date"] for b in s["buckets"]], [f"2026-12-{d}" for d in range(21, 28)])
        self.assertEqual([b["listened"] for b in s["buckets"]], [70, 0, 80, 0, 0, 0, 0])
        self.assertEqual((s["period"], s["unit"], s["current"], s["listened"], s["count"]),
                         ("week", "day", "2026-12-23", 150, 2))

    def test_monday_and_sunday_belong_to_the_same_week(self):
        for now in ("2026-12-20 23:00", "2026-12-27 22:59"):
            self.now = utc(now)
            self.assertEqual(self.stats.read("week")["buckets"][0]["date"], "2026-12-21", now)

    def test_a_week_across_two_years(self):
        self.now = utc("2027-01-01 12:00")
        self.heard("2026-12-28 10:00")
        self.assertEqual(self.times("week"), {"2026-12-28": 60})
        self.assertEqual(self.times("year"), {})

    def test_the_month_starts_on_the_first(self):
        self.heard("2026-11-30 22:59")
        self.heard("2026-11-30 23:00", 70)
        s = self.stats.read("month")
        self.assertEqual((len(s["buckets"]), s["buckets"][0], s["buckets"][-1]["date"]),
                         (31, {"date": "2026-12-01", "listened": 70}, "2026-12-31"))
        self.assertEqual(s["count"], 1)

    def test_the_year_by_month(self):
        self.heard("2025-12-31 22:59")
        self.heard("2025-12-31 23:00", 70)
        self.heard("2026-06-30 21:59", 80)
        self.heard("2026-06-30 22:00", 90)
        s = self.stats.read("year")
        self.assertEqual([b["date"] for b in s["buckets"]], [f"2026-{m:02}" for m in range(1, 13)])
        self.assertEqual((s["unit"], s["current"]), ("month", "2026-12"))
        self.assertEqual(self.times("year"), {"2026-01": 70, "2026-06": 80, "2026-07": 90})

    def test_everything_from_the_first_play(self):
        self.heard("2025-10-31 23:30")
        self.heard("2026-02-10 10:00", 70)
        s = self.stats.read("all")
        self.assertEqual([b["date"] for b in s["buckets"]],
                         ["2025-11", "2025-12"] + [f"2026-{m:02}" for m in range(1, 13)])
        self.assertEqual((s["listened"], s["count"]), (130, 2))

    def test_a_play_dated_ahead_of_the_clock_is_not_lost(self):
        self.heard("2027-01-10 10:00")
        self.assertEqual(self.times("all"), {"2027-01": 60})

    def test_days_of_23_and_25_hours(self):
        self.now = utc("2026-03-27 12:00")
        self.heard("2026-03-28 22:59", 60)  # samedi 23 h 59, encore à l'heure d'hiver
        self.heard("2026-03-28 23:00", 70)  # dimanche 0 h
        self.heard("2026-03-29 21:59", 80)  # dimanche 23 h 59, à l'heure d'été
        self.heard("2026-03-29 22:00", 90)  # lundi
        self.assertEqual(self.times("week"), {"2026-03-28": 60, "2026-03-29": 150})
        self.now = utc("2026-10-20 12:00")
        self.heard("2026-10-24 21:59", 60)
        self.heard("2026-10-24 22:00", 70)
        self.heard("2026-10-25 00:30", 80)  # 2 h 30, une première fois
        self.heard("2026-10-25 01:30", 90)  # 2 h 30 de nouveau
        self.heard("2026-10-25 22:59", 100)
        self.heard("2026-10-25 23:00", 110)
        self.assertEqual(self.times("week"), {"2026-10-24": 60, "2026-10-25": 340})

    def test_a_play_across_midnight_counts_the_day_it_starts(self):
        self.heard("2026-12-21 22:58", 180)
        self.assertEqual(self.times("week"), {"2026-12-21": 180})

    def test_rankings_by_time_then_by_plays(self):
        self.heard("2026-12-21 10:00", 100, track="1", artist="1", album="1")
        self.heard("2026-12-21 11:00", 50, track="2", artist="2", album="2")
        self.heard("2026-12-21 12:00", 50, track="2", artist="2", album="2")
        self.heard("2026-12-21 13:00", 60, track="3", artist="1", album="3")
        self.assertEqual(self.ranking("tracks"), [("2", 100, 2), ("1", 100, 1), ("3", 60, 1)])
        self.assertEqual(self.ranking("artists"), [("1", 160, 2), ("2", 100, 2)])
        self.assertEqual(self.ranking("albums"), [("2", 100, 2), ("1", 100, 1), ("3", 60, 1)])

    def test_full_ties_go_to_the_latest_heard(self):
        for track in "123":
            self.heard("2026-12-21 10:00", 60, track=track)
        self.assertEqual([x[0] for x in self.ranking("tracks")], ["3", "2", "1"])

    def test_equal_times_stay_equal_once_summed(self):
        # En flottants, 30.1 + 30.2 + 30.3 ne vaut pas 90.6 : le nombre d'écoutes doit départager.
        self.heard("2026-12-21 10:00", 90.6, track="1")
        for listened in (30.1, 30.2, 30.3):
            self.heard("2026-12-21 11:00", listened, track="2")
        self.heard("2026-12-21 12:00", 90.6, track="3")
        self.assertEqual(self.ranking("tracks"), [("2", 90.6, 3), ("3", 90.6, 1), ("1", 90.6, 1)])

    def test_ten_at_most(self):
        for i in range(12):
            self.heard("2026-12-21 10:00", 60 + i, track=str(i), artist=str(i), album=str(i))
        s = self.stats.read("week")
        for name in ("tracks", "artists", "albums"):
            self.assertEqual([x["id"] for x in s[name]], [str(i) for i in range(11, 1, -1)], name)
        self.assertEqual(s["count"], 12)

    def test_what_a_ranking_tells(self):
        self.heard("2026-12-21 10:00", title="Ancien titre", cover="a.jpg")
        self.heard("2026-12-21 11:00", title="Titre", cover="b.jpg")
        s = self.stats.read("week")
        self.assertEqual(s["tracks"], [{"id": "1", "title": "Titre", "artist": "Artiste 1", "album_id": "1",
                                        "cover": "b.jpg", "listened": 120, "count": 2}])
        self.assertEqual(s["artists"], [{"id": "1", "name": "Artiste 1", "cover": "b.jpg",
                                         "listened": 120, "count": 2}])
        self.assertEqual(s["albums"], [{"id": "1", "title": "Album 1", "artist": "Artiste 1", "cover": "b.jpg",
                                        "listened": 120, "count": 2}])

    def test_without_an_id_the_name_tells_artists_apart(self):
        self.heard("2026-12-21 10:00", 60, artist="", album="")
        t = {"id": "2", "title": "Sans rien", "duration": 200}
        self.store.save(plays.Play(t, 90, True, 0, started_at=utc("2026-12-21 11:00"), listened=90), 0)
        s = self.stats.read("week")
        self.assertEqual([(a["id"], a["name"]) for a in s["artists"]], [("", "Artiste ")])
        self.assertEqual([(a["id"], a["title"]) for a in s["albums"]], [("", "Album ")])
        self.assertEqual(s["count"], 2)

    def test_personal_files_share_the_id_0_but_not_their_ranking(self):
        for track, name, listened in (("-1", "Un", 60), ("-2", "Deux", 70), ("-3", "Un", 80)):
            t = {"id": track, "title": track, "duration": 200, "artist": name, "artist_id": "0",
                 "album": f"Album {name}", "album_id": "0"}
            self.store.save(plays.Play(t, listened, True, 0, started_at=utc("2026-12-21 10:00"),
                                       listened=listened), 0)
        s = self.stats.read("week")
        self.assertEqual([(a["name"], a["listened"], a["count"]) for a in s["artists"]],
                         [("Un", 140, 2), ("Deux", 70, 1)])
        self.assertEqual([(a["title"], a["listened"], a["count"]) for a in s["albums"]],
                         [("Album Un", 140, 2), ("Album Deux", 70, 1)])

    def test_nothing_heard(self):
        for period, size in (("week", 7), ("month", 31), ("year", 12), ("all", 1)):
            s = self.stats.read(period)
            self.assertEqual((s["listened"], s["count"], s["tracks"], s["artists"], s["albums"]), (0, 0, [], [], []))
            self.assertEqual([b["listened"] for b in s["buckets"]], [0] * size)

    def test_unknown_period(self):
        with self.assertRaises(ValueError):
            self.stats.read("decade")


if __name__ == "__main__":
    unittest.main()
