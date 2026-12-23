"""Minuterie d'arrêt : horloge, déclencheur et pause simulés, sans Chromium ni D-Bus."""
import contextlib
import io
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from sleep_timer import SleepTimer


class FakeTime:
    """Horloge avancée à la main, qui sert aussi de threading.Timer."""

    def __init__(self):
        self.now = 1000.0
        self.timers = []

    def clock(self):
        return self.now

    def timer(self, delay, fn, args=()):
        t = FakeTimer(self.now + delay, fn, args)
        self.timers.append(t)
        return t

    def advance(self, seconds):
        self.now += seconds
        for t in list(self.timers):
            if t.started and not t.cancelled and not t.fired and t.at <= self.now:
                t.fire()


class FakeTimer:
    def __init__(self, at, fn, args):
        self.at, self.fn, self.args = at, fn, args
        self.started = self.cancelled = self.fired = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        self.fired = True
        self.fn(*self.args)


class SleepTimerTest(unittest.TestCase):
    def setUp(self):
        self.time = FakeTime()
        self.pauses = 0
        self.sleep = SleepTimer(self.pause, clock=self.time.clock, timer=self.time.timer)

    def pause(self):
        self.pauses += 1

    def test_no_timer_at_start(self):
        self.assertIsNone(self.sleep.remaining())

    def test_arm_counts_down(self):
        self.sleep.set(15)
        self.assertEqual(self.sleep.remaining(), 900)
        self.time.advance(60.5)
        self.assertEqual(self.sleep.remaining(), 840)
        self.assertEqual(self.pauses, 0)

    def test_expiry_pauses_once(self):
        self.sleep.set(15)
        self.time.advance(899)
        self.assertEqual(self.pauses, 0)
        self.time.advance(1)
        self.assertEqual(self.pauses, 1)
        self.assertIsNone(self.sleep.remaining())
        self.time.advance(3600)
        self.assertEqual(self.pauses, 1)

    def test_new_timer_replaces_the_old_one(self):
        self.sleep.set(15)
        self.time.advance(600)
        self.sleep.set(30)
        self.assertEqual(self.sleep.remaining(), 1800)
        self.time.advance(300)  # échéance de la première
        self.assertEqual(self.pauses, 0)
        self.time.advance(1500)
        self.assertEqual(self.pauses, 1)

    def test_zero_cancels(self):
        self.sleep.set(15)
        self.sleep.set(0)
        self.assertIsNone(self.sleep.remaining())
        self.time.advance(3600)
        self.assertEqual(self.pauses, 0)

    def test_zero_without_timer_is_harmless(self):
        self.sleep.set(0)
        self.assertIsNone(self.sleep.remaining())

    def test_replaced_timer_already_firing_does_not_pause(self):
        # cancel() arrive trop tard : l'ancien fil est déjà parti.
        self.sleep.set(15)
        self.sleep.set(30)
        self.time.timers[0].fire()
        self.assertEqual(self.pauses, 0)
        self.assertEqual(self.sleep.remaining(), 1800)

    def test_invalid_value_keeps_the_current_timer(self):
        self.sleep.set(15)
        for bad in (None, "30", True, -1, float("nan"), float("inf"), 1e300, [15]):
            with self.subTest(value=bad), self.assertRaises(ValueError):
                self.sleep.set(bad)
        self.assertEqual(self.sleep.remaining(), 900)

    def test_failed_pause_is_reported_and_timer_can_be_armed_again(self):
        def broken():
            raise RuntimeError("lecteur fermé")
        sleep = SleepTimer(broken, clock=self.time.clock, timer=self.time.timer)
        sleep.set(15)
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.time.advance(900)
        self.assertIn("lecteur fermé", err.getvalue())
        self.assertIsNone(sleep.remaining())
        sleep.set(30)
        self.assertEqual(sleep.remaining(), 1800)


if __name__ == "__main__":
    unittest.main()
