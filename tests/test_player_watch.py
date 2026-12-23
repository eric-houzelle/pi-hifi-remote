"""Observation du lecteur : lectures et horloge simulées, sans fil ni attente."""
import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from player_watch import PlayerWatcher


def state(track_id="1", status="Playing", position=0.0):
    return {"status": status, "position": position, "track": track_id and {"id": track_id, "duration": 200}}


class PlayerWatcherTest(unittest.TestCase):
    def setUp(self):
        self.next = state()
        self.now = 0.0
        self.watcher = PlayerWatcher(self.read, clock=lambda: self.now)
        self.changes, self.seen = [], []
        self.watcher.subscribe(lambda before, after: self.changes.append((before, after)))
        self.watcher.follow(self.seen.append)
        self.journal = io.StringIO()
        redirect = contextlib.redirect_stderr(self.journal)
        redirect.__enter__()
        self.addCleanup(redirect.__exit__, None, None, None)

    def read(self):
        if isinstance(self.next, Exception):
            raise self.next
        return self.next

    def poll(self, following):
        self.next = following
        self.now += 2
        self.watcher.poll()

    def test_only_track_and_status_changes_are_announced(self):
        self.poll(state(position=0))
        self.poll(state(position=2))
        self.poll(state(position=90))
        self.poll(state(position=90, status="Paused"))
        self.poll(state("2", position=1))
        self.assertEqual([(b and (b.track["id"], b.status), (a.track["id"], a.status)) for b, a in self.changes],
                         [(None, ("1", "Playing")), (("1", "Playing"), ("1", "Paused")),
                          (("1", "Paused"), ("2", "Playing"))])

    def test_followers_get_every_observation_with_its_time(self):
        self.poll(state(position=0))
        self.poll(state(position=2))
        self.assertEqual([(o.at, o.position, o.playing) for o in self.seen], [(2, 0, True), (4, 2, True)])

    def test_player_missing_is_logged_once_then_found_again(self):
        self.poll(state())
        for _ in range(3):
            self.poll(OSError("Chromium absent"))
        self.poll(None)
        self.assertEqual(self.journal.getvalue().count("\n"), 1)
        self.assertIn("Chromium absent", self.journal.getvalue())
        self.assertIsNone(self.changes[-1][1])
        self.assertEqual(len(self.seen), 1)
        self.poll(state())
        self.assertIsNone(self.changes[-1][0])
        self.assertEqual(self.journal.getvalue().count("\n"), 2)

    def test_reads_again_right_after_the_end_of_the_track(self):
        self.assertEqual(self.watcher.delay(), 2)
        for position, status, expected in ((100, "Playing", 2), (199, "Playing", 1.2), (199, "Paused", 2),
                                           (200, "Playing", 2)):
            self.poll(state(position=position, status=status))
            self.assertAlmostEqual(self.watcher.delay(), expected)
        self.watcher.speed = 2
        self.poll(state(position=199))
        self.assertAlmostEqual(self.watcher.delay(), 0.6)  # la marge aussi est dans le temps du lecteur

    def test_empty_player(self):
        self.poll(state(None, "Stopped"))
        self.assertIsNone(self.watcher.last.track)

    def test_a_failing_subscriber_does_not_stop_the_others(self):
        others = []
        self.watcher.subscribe(lambda before, after: 1 / 0)
        self.watcher.subscribe(lambda before, after: others.append(after))
        self.poll(state())
        self.assertEqual(len(others), 1)
        self.assertIn("division by zero", self.journal.getvalue())


if __name__ == "__main__":
    unittest.main()
