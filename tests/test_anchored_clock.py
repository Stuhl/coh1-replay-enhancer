"""Tests for the anchored clock source.

The anchored source is what makes live sync usable: it reads the on-screen timer
about once a second and integrates between reads, so the HUD advances smoothly
instead of stepping in one-second jumps.

Time is injected through a fake clock so these tests are deterministic.
"""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import coh_clock  # noqa: E402
from coh_clock import AnchoredClockSource, ReplayClock  # noqa: E402


class FakeTime:
    """Replace ``time.monotonic`` so tests control the passage of time."""

    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class AnchoredClockTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeTime()
        self._real_monotonic = coh_clock.time.monotonic
        coh_clock.time.monotonic = self.fake
        self.timer = 0.0

    def tearDown(self):
        coh_clock.time.monotonic = self._real_monotonic

    def _anchor(self):
        return self.timer

    def _clock(self, **kwargs):
        kwargs.setdefault("interval_seconds", 1.0)
        return AnchoredClockSource(self._anchor, **kwargs)

    # -- basic behaviour ---------------------------------------------------

    def test_returns_none_before_first_anchor(self):
        clock = AnchoredClockSource(lambda: None)
        self.assertIsNone(clock.poll())

    def test_first_reading_is_the_anchor(self):
        self.timer = 42.0
        clock = self._clock()
        reading = clock.poll()
        self.assertIsNotNone(reading)
        self.assertAlmostEqual(reading.seconds, 42.0)

    def test_reading_is_not_marked_exact(self):
        """OCR is a guess, so the clock must not claim exactness."""
        self.timer = 10.0
        self.assertFalse(self._clock().poll().exact)

    def test_source_name_is_anchored(self):
        self.timer = 1.0
        self.assertEqual(self._clock().poll().source, "anchored")

    # -- integration -------------------------------------------------------

    def test_advances_between_reads(self):
        """The whole point: smooth motion between one-second timer reads."""
        self.timer = 10.0
        clock = self._clock(interval_seconds=1.0)
        clock.poll()
        self.fake.advance(0.5)
        reading = clock.poll()
        self.assertAlmostEqual(reading.seconds, 10.5, places=2)

    def test_reanchors_after_the_interval(self):
        self.timer = 10.0
        clock = self._clock(interval_seconds=1.0)
        clock.poll()
        self.fake.advance(1.0)
        self.timer = 11.0
        reading = clock.poll()
        self.assertAlmostEqual(reading.seconds, 11.0, places=2)

    def test_rate_scales_integration(self):
        self.timer = 10.0
        clock = self._clock(interval_seconds=5.0, rate=2.0)
        clock.poll()
        self.fake.advance(1.0)
        self.assertAlmostEqual(clock.poll().seconds, 12.0, places=2)

    def test_set_rate_does_not_jump(self):
        self.timer = 10.0
        clock = self._clock(interval_seconds=5.0)
        clock.poll()
        self.fake.advance(1.0)
        before = clock.poll().seconds
        clock.set_rate(4.0)
        after = clock.poll().seconds
        self.assertAlmostEqual(before, after, places=2)

    def test_resync_forces_position(self):
        self.timer = 10.0
        clock = self._clock(interval_seconds=5.0)
        clock.poll()
        clock.resync(300.0)
        self.assertAlmostEqual(clock.poll().seconds, 300.0, places=2)

    # -- pause detection ---------------------------------------------------

    def test_stationary_timer_is_treated_as_paused(self):
        self.timer = 10.0
        clock = self._clock(interval_seconds=1.0)
        clock.poll()
        self.fake.advance(1.0)
        clock.poll()  # timer unchanged -> paused
        self.assertTrue(clock.paused)
        self.fake.advance(2.0)
        self.assertAlmostEqual(clock.poll().seconds, 10.0, places=2)

    def test_moving_timer_clears_pause(self):
        self.timer = 10.0
        clock = self._clock(interval_seconds=1.0)
        clock.poll()
        self.fake.advance(1.0)
        clock.poll()
        self.assertTrue(clock.paused)
        self.fake.advance(1.0)
        self.timer = 11.0
        clock.poll()
        self.assertFalse(clock.paused)

    def test_small_timer_change_is_not_a_pause(self):
        """A sub-second change must not be mistaken for a pause."""
        self.timer = 10.0
        clock = self._clock(interval_seconds=1.0)
        clock.poll()
        self.fake.advance(1.0)
        self.timer = 10.1
        clock.poll()
        self.assertFalse(clock.paused)

    # -- failure handling --------------------------------------------------

    def test_anchor_failure_keeps_last_position(self):
        self.timer = 10.0
        clock = self._clock(interval_seconds=1.0)
        clock.poll()

        def broken():
            raise RuntimeError("capture failed")

        clock.anchor = broken
        self.fake.advance(1.0)
        reading = clock.poll()
        self.assertIsNotNone(reading)
        self.assertIsNotNone(clock.last_error)

    def test_anchor_returning_none_keeps_last_position(self):
        self.timer = 10.0
        clock = self._clock(interval_seconds=1.0)
        clock.poll()
        clock.anchor = lambda: None
        self.fake.advance(1.0)
        self.assertIsNotNone(clock.poll())

    def test_negative_anchor_is_clamped(self):
        self.timer = -5.0
        self.assertGreaterEqual(self._clock().poll().seconds, 0.0)

    def test_anchored_property(self):
        clock = AnchoredClockSource(lambda: None)
        self.assertFalse(clock.anchored)
        clock.anchor = lambda: 1.0
        clock.poll()
        self.assertTrue(clock.anchored)


class ReplayClockIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.fake = FakeTime()
        self._real_monotonic = coh_clock.time.monotonic
        coh_clock.time.monotonic = self.fake
        self.timer = 0.0

    def tearDown(self):
        coh_clock.time.monotonic = self._real_monotonic

    def test_anchored_source_drives_replay_clock(self):
        """ReplayClock smooths non-exact readings, so it converges over polls."""
        clock = ReplayClock(duration_seconds=600.0)
        clock.add(AnchoredClockSource(lambda: self.timer, interval_seconds=1.0))
        self.timer = 30.0
        for _ in range(40):
            clock.poll()
        self.assertAlmostEqual(clock.seconds, 30.0, places=1)

    def test_progress_is_reported(self):
        clock = ReplayClock(duration_seconds=100.0)
        clock.add(AnchoredClockSource(lambda: self.timer, interval_seconds=1.0))
        self.timer = 50.0
        for _ in range(40):
            clock.poll()
        self.assertAlmostEqual(clock.progress, 0.5, places=1)


if __name__ == "__main__":
    unittest.main()
