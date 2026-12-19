"""Tests for strategic point control."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coh_points import (  # noqa: E402
    BASE_INCOME,
    CAPTURE_OPCODE,
    INCOME_MODEL_VERSION,
    INCOME_RESOURCES,
    POINT_INCOME,
    PointControl,
    capture_events,
    format_summary,
    ownership_changes,
)

SAMPLES = sorted(ROOT.glob("replay_*.rec"))


def _capture(tick, player_id, point_id):
    return {
        "tick": tick,
        "player_id": player_id,
        "command_id": CAPTURE_OPCODE,
        "point_id": point_id,
        "object_id": 3,
        "command": {"type": "CAPTURE_COMMAND", "name": "Capture", "known": True},
        "position": None,
    }


def _replay(actions, duration=600.0):
    return {
        "duration_seconds": duration,
        "players": [
            {"name": "Alpha", "id": 1000, "faction": "United States"},
            {"name": "Bravo", "id": 1001, "faction": "Wehrmacht"},
        ],
        "actions": actions,
    }


class CaptureEventTests(unittest.TestCase):
    def test_only_capture_packets_are_extracted(self):
        actions = [
            _capture(8, 1000, 100),
            {"tick": 16, "player_id": 1000, "command_id": 0x2D, "point_id": None},
            _capture(24, 1001, 100),
        ]
        events = capture_events(actions)
        self.assertEqual(len(events), 2)
        self.assertEqual([e["point_id"] for e in events], [100, 100])

    def test_events_are_tick_sorted(self):
        actions = [_capture(80, 1000, 1), _capture(8, 1000, 2), _capture(40, 1000, 3)]
        events = capture_events(actions)
        self.assertEqual([e["tick"] for e in events], [8, 40, 80])

    def test_missing_point_id_is_skipped(self):
        actions = [{"tick": 8, "player_id": 1000, "command_id": CAPTURE_OPCODE}]
        self.assertEqual(capture_events(actions), [])


class OwnershipTests(unittest.TestCase):
    def test_repeated_captures_by_same_player_collapse(self):
        events = capture_events([
            _capture(8, 1000, 100),
            _capture(16, 1000, 100),
            _capture(24, 1000, 100),
        ])
        changes = ownership_changes(events)
        self.assertEqual(len(changes), 1)
        self.assertTrue(changes[0]["is_first_capture"])

    def test_enemy_capture_is_a_change(self):
        events = capture_events([
            _capture(8, 1000, 100),
            _capture(16, 1000, 100),
            _capture(24, 1001, 100),
        ])
        changes = ownership_changes(events)
        self.assertEqual(len(changes), 2)
        self.assertEqual(changes[1]["previous_player_id"], 1000)
        self.assertEqual(changes[1]["player_id"], 1001)

    def test_recapture_by_original_owner_is_a_change(self):
        events = capture_events([
            _capture(8, 1000, 100),
            _capture(16, 1001, 100),
            _capture(24, 1000, 100),
        ])
        self.assertEqual(len(ownership_changes(events)), 3)

    def test_points_are_tracked_independently(self):
        events = capture_events([
            _capture(8, 1000, 100),
            _capture(16, 1000, 200),
            _capture(24, 1001, 100),
        ])
        changes = ownership_changes(events)
        self.assertEqual(len(changes), 3)


class PointControlTests(unittest.TestCase):
    def setUp(self):
        self.control = PointControl(_replay([
            _capture(8, 1000, 100),
            _capture(80, 1000, 200),
            _capture(160, 1001, 100),
            _capture(240, 1001, 300),
        ]))

    def test_owner_at(self):
        self.assertIsNone(self.control.owner_at(100, 0))
        self.assertEqual(self.control.owner_at(100, 8), 1000)
        self.assertEqual(self.control.owner_at(100, 159), 1000)
        self.assertEqual(self.control.owner_at(100, 160), 1001)

    def test_held_at(self):
        held = self.control.held_at(240)
        self.assertEqual(sorted(held[1000]), [200])
        self.assertEqual(sorted(held[1001]), [100, 300])

    def test_counts_at(self):
        counts = self.control.counts_at(240)
        self.assertEqual(counts["Alpha"], 1)
        self.assertEqual(counts["Bravo"], 2)

    def test_snapshot_reports_neutral(self):
        snapshot = self.control.snapshot(240)
        self.assertEqual(snapshot["total_points"], 3)
        self.assertEqual(snapshot["neutral_points"], 0)
        snapshot = self.control.snapshot(0)
        self.assertEqual(snapshot["neutral_points"], 3)

    def test_snapshot_clamps(self):
        self.assertEqual(self.control.snapshot(-100)["tick"], 0)
        self.assertLessEqual(self.control.snapshot(10 ** 9)["tick"],
                             int(self.control.duration_seconds * 8))

    def test_summary_counts(self):
        summary = self.control.summary()
        self.assertEqual(summary["total_points"], 3)
        self.assertEqual(summary["total_capture_attempts"], 4)
        self.assertEqual(summary["total_ownership_changes"], 4)
        self.assertEqual(summary["contested_points"], 1)
        self.assertTrue(summary["limits"])

    def test_peak_points_held(self):
        summary = self.control.summary()
        self.assertEqual(summary["peak_points_held"]["Bravo"], 2)
        self.assertEqual(summary["peak_points_held"]["Alpha"], 2)

    def test_timeline_is_monotonic_in_total(self):
        rows = self.control.timeline(60)
        self.assertTrue(rows)
        previous = 0
        for row in rows:
            total = sum(row["counts"].values())
            self.assertGreaterEqual(total, previous)
            previous = total

    def test_point_history(self):
        history = self.control.point_history(100)
        self.assertEqual(len(history), 2)
        self.assertTrue(history[0]["first_capture"])
        self.assertEqual(history[1]["previous"], "Alpha")
        self.assertEqual(history[1]["player"], "Bravo")

    def test_format_summary_is_text(self):
        text = format_summary(self.control)
        self.assertIn("Strategic points", text)
        self.assertIn("Captures per player", text)

    def test_empty_replay_is_safe(self):
        control = PointControl(_replay([]))
        self.assertEqual(control.point_ids, [])
        self.assertEqual(control.snapshot(0)["neutral_points"], 0)
        # A replay with a duration but no captures still yields empty buckets.
        for row in control.timeline(60):
            self.assertEqual(row["counts"], {})
        self.assertEqual(PointControl(_replay([], duration=0.0)).timeline(60), [])


class _FakePoint:
    def __init__(self, entity_id, name, resource, tier):
        self.entity_id = entity_id
        self.name = name
        self.resource = resource
        self.tier = tier
        self.position = (0.0, 0.0, 0.0)


class _FakeMap:
    def __init__(self, points):
        self.points = points


class IncomeModelTests(unittest.TestCase):
    """Income is a model, so these tests pin the model's arithmetic."""

    def _control(self):
        map_file = _FakeMap([
            _FakePoint(100, "fuel_point", "fuel", "low"),
            _FakePoint(101, "fuel_point_high", "fuel", "high"),
            _FakePoint(102, "munition_point_medium", "munitions", "medium"),
            _FakePoint(103, "victory_point", None, None),
        ])
        return PointControl(_replay([
            _capture(8, 1000, 100),
            _capture(16, 1000, 101),
            _capture(24, 1000, 102),
            _capture(32, 1000, 103),
        ]), map_file)

    def test_has_map(self):
        self.assertTrue(self._control().has_map)
        self.assertFalse(PointControl(_replay([])).has_map)

    def test_point_info_is_exposed(self):
        info = self._control().point_info(101)
        self.assertEqual(info["resource"], "fuel")
        self.assertEqual(info["tier"], "high")

    def test_income_includes_base(self):
        income = self._control().income_at(100)["Alpha"]
        self.assertGreaterEqual(income["manpower"], BASE_INCOME["manpower"])

    def test_income_sums_point_rates(self):
        income = self._control().income_at(100)["Alpha"]
        expected_fuel = (POINT_INCOME[("fuel", "low")]
                         + POINT_INCOME[("fuel", "high")])
        self.assertAlmostEqual(income["fuel"], expected_fuel)
        self.assertAlmostEqual(income["munitions"],
                               POINT_INCOME[("munitions", "medium")])

    def test_victory_point_yields_no_resource(self):
        control = self._control()
        # Only the victory point is held at tick 32..39.
        income = control.income_at(36)["Alpha"]
        self.assertAlmostEqual(income["fuel"],
                               POINT_INCOME[("fuel", "low")]
                               + POINT_INCOME[("fuel", "high")])

    def test_income_is_empty_without_a_map(self):
        control = PointControl(_replay([_capture(8, 1000, 100)]))
        self.assertEqual(control.income_at(100), {})
        self.assertEqual(control.income_timeline(60), [])

    def test_resource_counts_bucket_unknown_points(self):
        control = PointControl(_replay([_capture(8, 1000, 999)]),
                               _FakeMap([]))
        counts = control.resource_counts_at(100)["Alpha"]
        self.assertEqual(counts["unknown"], 1)

    def test_income_timeline_is_sampled(self):
        rows = self._control().income_timeline(60)
        self.assertTrue(rows)
        self.assertIn("income", rows[0])

    def test_model_version_is_declared(self):
        self.assertTrue(INCOME_MODEL_VERSION)

    def test_every_resource_has_a_base(self):
        for resource in INCOME_RESOURCES:
            self.assertIn(resource, BASE_INCOME)


@unittest.skipUnless(SAMPLES, "Replay fixtures not included")
class RealReplayPointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from coh_parser import parse_replay

        cls.replays = [parse_replay(path) for path in SAMPLES]
        cls.controls = [PointControl(replay) for replay in cls.replays]

    def test_point_ids_are_extracted(self):
        for replay, control in zip(self.replays, self.controls):
            with self.subTest(map=replay["map_label"]):
                self.assertGreater(len(control.point_ids), 10)
                self.assertLess(len(control.point_ids), 40)

    def test_point_ids_are_never_zero(self):
        for control in self.controls:
            self.assertNotIn(0, control.point_ids)

    def test_ownership_never_exceeds_total(self):
        for control in self.controls:
            for row in control.timeline(60):
                held = sum(row["counts"].values())
                self.assertLessEqual(held, len(control.point_ids))

    def test_ownership_changes_fewer_than_attempts(self):
        """Repeated capture packets must collapse, or the model is wrong."""
        for replay, control in zip(self.replays, self.controls):
            with self.subTest(map=replay["map_label"]):
                self.assertLess(len(control.changes), len(control.events))
                self.assertGreater(len(control.changes), 10)

    def test_both_players_capture_points(self):
        for control in self.controls:
            summary = control.summary()
            self.assertEqual(len(summary["captures_per_player"]), 2)
            for count in summary["captures_per_player"].values():
                self.assertGreater(count, 5)

    def test_points_are_contested(self):
        for control in self.controls:
            self.assertGreater(control.summary()["contested_points"], 5)


if __name__ == "__main__":
    unittest.main()