"""Écoutes : lecteur de démonstration, horloge avancée à la main, base dans un dossier temporaire."""
import contextlib
import io
import os
import random
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import demo_player
import plays
from player_watch import PlayerWatcher

EPOCH = 1_700_000_000  # 2023-11-14T22:13:20Z


class PlaysTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = os.path.join(folder.name, "sous", "dossier", "test.db")
        self.now = 0.0
        self.player = demo_player.DemoPlayer(clock=lambda: self.now, rng=random.Random(1))
        self.journal = io.StringIO()
        redirect = contextlib.redirect_stderr(self.journal)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)
        self.unreachable = False
        self.start_server()

    def start_server(self):
        """Nouveau processus : rien n'est gardé de l'ancien, sauf la base."""
        self.recorder = plays.PlayRecorder(plays.PlayStore(self.path), wall=lambda: EPOCH + self.now)
        self.watcher = PlayerWatcher(self.read, clock=lambda: self.now)
        self.watcher.follow(self.recorder.observe)

    def read(self):
        if self.unreachable:
            raise OSError("Chromium absent")
        s = self.player.call("state")
        return dict(s, status="Playing" if s["playing"] else "Paused")

    def listen(self, seconds):
        """Observe toutes les 2 s pendant ce temps."""
        end = self.now + seconds
        self.watcher.poll()
        while self.now < end:
            self.now = min(self.now + 2, end)
            self.watcher.poll()

    def rows(self, columns="track_id, listened"):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            return db.execute(f"SELECT {columns} FROM plays ORDER BY id").fetchall()

    def heard(self):
        return [listened for _, listened in self.rows()]

    def use(self, *durations):
        """Une file de morceaux de ces durées, le premier étant lancé."""
        tracks = [dict(t, duration=d) for t, d in zip(self.player._tracks, durations)]
        self.player._start(tracks)
        return [t["id"] for t in tracks]

    # -- Ce qui est gardé ---------------------------------------------------
    def test_everything_expected_is_kept(self):
        track = self.player.call("state")["track"]
        self.listen(40)
        self.assertEqual(
            self.rows("track_id, title, artist, album, artist_id, album_id, cover, duration, started_at"),
            [(track["id"], track["title"], track["artist"], track["album"], track["artist_id"],
              track["album_id"], track["cover"], track["duration"], "2023-11-14T22:13:20Z")])

    def test_counts_from_30_seconds(self):
        self.listen(28)
        self.assertEqual(self.rows(), [])
        self.listen(2)
        self.assertEqual(self.heard(), [30])

    def test_a_short_track_counts_from_half_of_it(self):
        self.use(40, 200)
        self.listen(18)
        self.assertEqual(self.rows(), [])
        self.listen(2)
        self.assertEqual(self.heard(), [20])

    def test_a_track_skipped_at_10_seconds_is_not_kept(self):
        first, second = self.use(200, 200)
        self.listen(10)
        self.player.call("control", "next")
        self.listen(60)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.rows(), [(second, 60)])

    # -- Temps écouté -------------------------------------------------------
    def test_pause(self):
        self.listen(20)
        self.player.call("control", "pause")
        self.listen(600)
        self.assertEqual(self.rows(), [])
        self.player.call("control", "play")
        self.listen(20)
        self.player.call("control", "pause")
        self.listen(4)
        self.assertEqual(self.heard(), [40])

    def test_pause_shorter_than_two_observations(self):
        self.listen(40)
        self.now += 0.5
        self.player.call("control", "pause")
        self.now += 1
        self.player.call("control", "play")
        self.now += 0.5
        self.watcher.poll()
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.heard(), [41])

    def test_seek_forward_is_not_listened(self):
        self.listen(10)
        self.player.call("seek", 120)
        self.listen(10)
        self.assertEqual(self.rows(), [])
        self.listen(20)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.heard(), [40])

    def test_seek_backward_keeps_the_same_play(self):
        self.listen(60)
        self.player.call("seek", 30)
        self.listen(20)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.heard(), [80])

    def test_seek_while_paused(self):
        self.listen(40)
        self.player.call("control", "pause")
        self.listen(2)
        self.player.call("seek", 100)
        self.listen(30)
        self.assertEqual(self.heard(), [40])

    # -- Enchaînements ------------------------------------------------------
    def test_replayed_track_is_a_new_play(self):
        track_id, = self.use(200)
        self.listen(50)
        self.player.call("control", "prev")  # premier de la file : il repart du début
        self.listen(35)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.rows(), [(track_id, 50), (track_id, 35)])
        self.assertEqual(self.rows("started_at")[1], ("2023-11-14T22:14:10Z",))

    def test_same_track_twice_in_the_queue(self):
        track = dict(self.player._tracks[0], duration=71)
        self.player._start([track, track])
        self.listen(150)
        self.assertEqual(self.heard(), [71, 71])

    def test_track_change_between_two_observations(self):
        first, second = self.use(61, 200)
        self.listen(101)  # le premier finit 1 s après une observation
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.rows(), [(first, 61), (second, 40)])
        self.assertEqual(self.rows("started_at")[1], ("2023-11-14T22:14:21Z",))

    def test_end_of_the_queue(self):
        self.use(61)
        self.listen(300)
        self.assertEqual(self.heard(), [61])

    def test_first_observation_in_the_middle_of_a_track(self):
        self.now = 100
        self.listen(40)
        self.assertGreaterEqual(self.heard()[0], 30)
        self.assertLessEqual(self.heard()[0], 40)

    # -- Historique ---------------------------------------------------------
    def test_pages_from_the_latest_to_the_oldest(self):
        first, second, third = self.use(60, 60, 60)
        self.listen(200)
        store = self.recorder.store
        page = store.page(limit=2)
        self.assertEqual([p["track_id"] for p in page["plays"]], [third, second])
        self.assertTrue(page["more"])
        rest = store.page(before=page["plays"][-1]["id"], limit=2)
        self.assertEqual([p["track_id"] for p in rest["plays"]], [first])
        self.assertFalse(rest["more"])
        self.assertFalse(store.page(limit=3)["more"])  # une page juste pleine
        self.assertEqual(store.page(before=rest["plays"][0]["id"]), {"plays": [], "more": False})

    def test_a_page_goes_on_from_a_removed_play(self):
        first, _, _ = self.use(60, 60, 60)
        self.listen(200)
        store = self.recorder.store
        middle = store.page()["plays"][1]["id"]
        self.assertTrue(store.remove(middle))
        self.assertFalse(store.remove(middle))
        self.assertEqual([p["track_id"] for p in store.page(before=middle)["plays"]], [first])

    def test_what_a_page_says_of_a_play(self):
        track = self.player.call("state")["track"]
        self.listen(40)
        play, = self.recorder.store.page()["plays"]
        kept = ("title", "artist", "album", "artist_id", "album_id", "cover", "duration")
        self.assertEqual(play, {"id": 1, "track_id": track["id"], "started_at": "2023-11-14T22:13:20Z",
                                "listened": 30, **{k: track[k] for k in kept}})

    def test_the_play_in_progress_does_not_come_back_once_removed(self):
        first, second = self.use(200, 200)
        self.listen(40)
        self.assertTrue(self.recorder.store.remove(1))
        self.listen(60)
        self.assertEqual(self.rows(), [])
        self.start_server()
        self.listen(60)
        self.assertEqual(self.rows(), [])
        self.listen(80)  # le morceau suivant compte normalement
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.rows(), [(second, 40)])

    # -- Pannes -------------------------------------------------------------
    def test_brutal_stop_loses_at_most_30_seconds(self):
        self.use(3000)
        self.listen(32)
        for _ in range(40):
            self.listen(2)
            self.assertGreaterEqual(self.heard()[0], self.now - 30)

    def test_restart_in_the_middle_of_a_track(self):
        track_id, = self.use(400)
        for stopped in (20, 50, 110):  # avant puis après le seuil
            self.listen(stopped - self.now)
            self.now += 7  # le serveur est arrêté, la musique continue
            self.start_server()
        self.listen(23)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.rows(), [(track_id, 140)])
        self.assertEqual(self.rows("started_at"), [("2023-11-14T22:13:20Z",)])

    def test_restart_while_paused(self):
        self.listen(40)
        self.player.call("control", "pause")
        self.listen(2)
        self.now += 86400
        self.start_server()
        self.listen(10)
        self.player.call("control", "play")
        self.listen(30)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.heard(), [70])

    def test_resumed_during_a_restart_after_a_long_pause(self):
        track_id, = self.use(200)
        self.listen(40)
        self.player.call("control", "pause")
        self.listen(600)
        self.player.call("control", "play")  # le serveur est arrêté à ce moment
        self.now += 5
        self.start_server()
        self.listen(35)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.rows(), [(track_id, 80)])

    def test_restart_then_the_same_track_another_day(self):
        track_id, = self.use(200)
        self.listen(40)
        self.now += 86400
        self.player._start(self.player._tracks[:1])
        self.now += 60
        self.start_server()
        self.listen(40)
        self.assertEqual(len(self.rows()), 2)

    def test_restart_on_another_track(self):
        first, second = self.use(200, 200)
        self.listen(40)
        self.player.call("control", "next")
        self.now += 5
        self.start_server()
        self.listen(35)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.rows(), [(first, 40), (second, 40)])

    def test_player_unreachable_for_a_while(self):
        self.listen(40)
        self.unreachable = True
        self.listen(20)
        self.unreachable = False
        self.listen(10)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.heard(), [70])

    def test_track_change_while_the_player_is_unreachable(self):
        first, second = self.use(200, 200)
        self.listen(58)
        self.unreachable = True
        self.listen(60)
        self.player.call("control", "next")
        self.unreachable = False
        self.listen(40)
        self.assertEqual(self.rows()[0], (first, 58))
        self.assertEqual(self.rows()[1][0], second)

    def test_unreadable_database(self):
        with open(self.path, "wb") as f:
            f.write(b"pas une base" * 100)
        self.start_server()
        self.listen(60)
        self.assertEqual(self.journal.getvalue().count("\n"), 1)
        self.assertIn("coutes", self.journal.getvalue())
        with open(self.path, "rb") as f:
            self.assertTrue(f.read().startswith(b"pas une base"))
        os.remove(self.path)  # réparée : l'écoute en cours n'est pas perdue
        self.listen(20)
        self.assertGreaterEqual(self.heard()[0], 60)

    def test_database_moved_away_during_a_play(self):
        self.listen(40)
        os.rename(self.path, self.path + ".old")
        self.listen(40)
        self.player.call("control", "pause")
        self.listen(2)
        self.assertEqual(self.heard(), [80])

    def test_folder_that_cannot_be_created(self):
        self.path = os.path.join(__file__, "test.db")
        self.start_server()
        self.listen(60)
        self.assertEqual(self.journal.getvalue().count("\n"), 1)

    # -- Base ---------------------------------------------------------------
    def version(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            return db.execute("PRAGMA user_version").fetchone()[0]

    def test_created_at_launch_with_a_schema_version(self):
        self.assertTrue(os.path.isfile(self.path))
        self.assertEqual(self.version(), plays.SCHEMA_VERSION)

    def test_a_newer_schema_is_left_alone(self):
        with contextlib.closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA user_version = 99")
        self.start_server()
        self.listen(60)
        self.assertEqual((self.version(), self.rows()), (99, []))
        self.assertIn("99", self.journal.getvalue())


if __name__ == "__main__":
    unittest.main()
