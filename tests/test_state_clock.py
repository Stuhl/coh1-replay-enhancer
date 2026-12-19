"""Tests for replay state reconstruction and the replay clock."""

import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coh_clock import (  # noqa: E402
    LiveTickSource,
    ManualClockSource,
    ReplayClock,
    SimulatedClock,
    TICKS_PER_SECOND,
)
from coh_state import ReplayState, format_time  # noqa: E402

SAMPLES = sorted(ROOT.glob("replay_*.rec"))

#: Small synthetic replay so the state logic is tested without fixtures.
SYNTHETIC = {
    "duration_seconds": 120.0,
    "players": [
        {"name": "Alpha", "id": 1000, "faction": "United States", "doctrine_names": ["Armor Company"]},
        {"name": "Bravo", "id": 1001, "faction": "Wehrmacht", "doctrine_names": []},
    ],
    "actions": [
        {"tick": tick, "player_id": 1000 if i % 2 == 0 else 1001,
         "command_id": 0x2D, "object_id": 2}
        for i, tick in enumerate(range(0, 960, 8))
    ],
    "build_order": {
        "entries": [
            {"tick": 8, "time_seconds": 1.0, "time_label": "00:01.00", "player_id": 1000,
             "player_name": "Alpha", "category": "BUILDING", "name": "Barracks", "known": True},
            {"tick": 80, "time_seconds": 10.0, "time_label": "00:10.00", "player_id": 1000,
             "player_name": "Alpha", "category": "UNIT", "name": "Riflemen", "known": True},
            {"tick": 160, "time_seconds": 20.0, "time_label": "00:20.00", "player_id": 1001,
             "player_name": "Bravo", "category": "UNIT", "name": "Grenadiers", "known": True},
            {"tick": 240, "time_seconds": 30.0, "time_label": "00:30.00", "player_id": 1000,
             "player_name": "Alpha", "category": "DOCTRINAL", "name": "Armor Company", "known": True},
        ]
    },
}


class ReplayStateTests(unittest.TestCase):
    def setUp(self):
        self.state = ReplayState(SYNTHETIC)

    def test_orders_are_time_scoped(self):
        self.assertEqual(len(self.state.orders_until(1000, 0)), 0)
        self.assertEqual(len(self.state.orders_until(1000, 8)), 1)
        self.assertEqual(len(self.state.orders_until(1000, 239)), 2)
        self.assertEqual(len(self.state.orders_until(1000, 240)), 3)

    def test_counts_are_per_player(self):
        counts = self.state.counts_until(1000, 240)
        self.assertEqual(counts["BUILDING"]["Barracks"], 1)
        self.assertEqual(counts["UNIT"]["Riflemen"], 1)
        self.assertEqual(counts["UNIT"]["Grenadiers"], 0)
        self.assertEqual(sum(counts["DOCTRINAL"].values()), 1)

    def test_upcoming_orders_look_forward(self):
        upcoming = self.state.upcoming_orders(1000, 8)
        self.assertEqual([entry["name"] for entry in upcoming], ["Riflemen", "Armor Company"])

    def test_recent_orders_respect_window(self):
        recent = self.state.recent_orders(240, window_seconds=15)
        names = {entry["name"] for entry in recent}
        self.assertIn("Armor Company", names)
        self.assertNotIn("Barracks", names)

    def test_rolling_rate_is_bounded(self):
        # Alpha issues one unique command every 2 seconds in the synthetic
        # stream, i.e. about 30 commands per minute. Window edge effects move
        # the rounded figure by a few cpm, so assert a band rather than a value.
        for window in (60, 30):
            rate = self.state.rolling_command_rate(1000, 480, window_seconds=window)
            self.assertGreaterEqual(rate, 25, f"window={window}")
            self.assertLessEqual(rate, 35, f"window={window}")
        # The very first window contains the tick-0 command only.
        self.assertEqual(self.state.rolling_command_rate(9999, 0), 0)

    def test_clamping(self):
        self.assertEqual(self.state.clamp_tick(-50), 0)
        self.assertLessEqual(self.state.clamp_tick(10 ** 9), self.state.total_ticks)

    def test_snapshot_shape(self):
        snapshot = self.state.snapshot(160)
        self.assertEqual(snapshot["tick"], 160)
        self.assertAlmostEqual(snapshot["seconds"], 20.0)
        self.assertEqual(len(snapshot["players"]), 2)
        self.assertTrue(snapshot["limits"])
        for player in snapshot["players"]:
            self.assertIn("orders_by_category", player)
            self.assertIn("cpm", player)
            self.assertIn("upcoming", player)

    def test_snapshot_filters_single_player(self):
        snapshot = self.state.snapshot(160, player_id=1001)
        self.assertEqual(len(snapshot["players"]), 1)
        self.assertEqual(snapshot["players"][0]["name"], "Bravo")

    def test_format_time(self):
        self.assertEqual(format_time(0), "00:00.00")
        self.assertEqual(format_time(90.5), "01:30.50")
        self.assertEqual(format_time(-5), "00:00.00")


class ClockTests(unittest.TestCase):
    def test_simulated_clock(self):
        simulated = SimulatedClock(12.0)
        simulated.advance(2.0)
        reading = simulated.poll()
        self.assertAlmostEqual(reading.seconds, 14.0)
        self.assertTrue(reading.exact)
        self.assertEqual(reading.tick, 14 * TICKS_PER_SECOND)

    def test_manual_clock_integrates_and_resyncs(self):
        manual = ManualClockSource(start_seconds=10.0, rate=2.0)
        self.assertIsNone(manual.poll())
        manual.start(at_seconds=0.0)
        time.sleep(0.05)
        position = manual.position
        self.assertGreater(position, 0.0)
        manual.resync(42.0)
        self.assertAlmostEqual(manual.position, 42.0, places=3)
        manual.pause()
        frozen = manual.position
        self.assertIsNone(manual.poll())
        self.assertAlmostEqual(manual.position, frozen)

    def test_manual_clock_rate_change_does_not_jump(self):
        manual = ManualClockSource(start_seconds=5.0)
        manual.start(at_seconds=5.0)
        before = manual.position
        manual.set_rate(4.0)
        self.assertAlmostEqual(manual.position, before, places=2)

    def test_live_tick_source(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tick.txt"
            # anchor=False keeps the raw value, which is what this test pins:
            # unit conversion and the exact flag.
            source = LiveTickSource(path, anchor=False)
            self.assertIsNone(source.poll())
            path.write_text("480\n", encoding="utf-8")
            reading = source.poll()
            self.assertTrue(reading.exact)
            self.assertAlmostEqual(reading.seconds, 480.0)
            # Values beyond any plausible replay length are ticks.
            path.write_text("175472\n", encoding="utf-8")
            self.assertAlmostEqual(source.poll().seconds, 21934.0, places=1)

    def test_live_tick_source_reports_a_position_by_default(self):
        # The mod publishes a monotonic counter, so the default is a position
        # measured from the first reading. Both HUDs rely on this.
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tick.txt"
            source = LiveTickSource(path)
            path.write_text("480\n", encoding="utf-8")
            self.assertAlmostEqual(source.poll().seconds, 0.0)
            path.write_text("485\n", encoding="utf-8")
            reading = source.poll()
            self.assertAlmostEqual(reading.seconds, 5.0)
            self.assertAlmostEqual(reading.raw, 485.0)

    def test_live_tick_source_rejects_garbage(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tick.txt"
            source = LiveTickSource(path)
            path.write_text("not a number", encoding="utf-8")
            self.assertIsNone(source.poll())

    def test_replay_clock_prefers_first_available_source(self):
        dead = LiveTickSource(Path("does/not/exist.txt"))
        simulated = SimulatedClock(30.0)
        clock = ReplayClock(sources=[dead, simulated], duration_seconds=120.0)
        reading = clock.poll()
        self.assertIsNotNone(reading)
        self.assertEqual(reading.source, "simulated")
        self.assertAlmostEqual(clock.progress, 0.25)

    def test_replay_clock_survives_a_throwing_source(self):
        class Exploding:
            name = "boom"

            def poll(self):
                raise RuntimeError("capture failed")

        clock = ReplayClock(sources=[Exploding(), SimulatedClock(8.0)])
        self.assertIsNotNone(clock.poll())
        self.assertEqual(clock.source, "simulated")

    def test_replay_clock_with_no_sources(self):
        clock = ReplayClock()
        self.assertIsNone(clock.poll())
        self.assertTrue(clock.stale)
        self.assertEqual(clock.progress, 0.0)


@unittest.skipUnless(SAMPLES, "Replay fixtures are not included")
class RealReplayStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from coh_parser import parse_replay

        cls.replay = parse_replay(SAMPLES[0])
        cls.state = ReplayState(cls.replay)

    def test_state_covers_whole_replay(self):
        entries = self.replay["build_order"]["entries"]
        final = self.state.snapshot(self.state.total_ticks)
        total_orders = sum(p["order_total"] for p in final["players"])
        self.assertEqual(total_orders, len(entries))

    def test_state_is_monotonic(self):
        previous = 0
        for seconds in range(0, int(self.state.duration_seconds), 60):
            snapshot = self.state.snapshot(seconds)
            total = sum(p["order_total"] for p in snapshot["players"])
            self.assertGreaterEqual(total, previous)
            previous = total

    def test_hud_snapshot_is_renderable(self):
        snapshot = self.state.snapshot(self.state.duration_seconds / 2)
        for player in snapshot["players"]:
            self.assertIsInstance(player["name"], str)
            self.assertIsInstance(player["cpm"], int)
            for order in player["upcoming"]:
                self.assertIn("in_seconds", order)


if __name__ == "__main__":
    unittest.main()