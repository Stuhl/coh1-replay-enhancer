"""Tests for the economy estimate."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from coh_economy import (  # noqa: E402
    COST_TABLE_VERSION,
    DEFAULT_COSTS,
    RESOURCES,
    estimate,
    format_estimate,
    load_cost_table,
)

SAMPLES = sorted(ROOT.glob("replay_*.rec"))


def _entry(name, category, player="Alpha", tick=8, entity_id=None):
    return {
        "tick": tick,
        "time_seconds": tick / 8.0,
        "time_label": f"00:{tick / 8.0:05.2f}",
        "player_id": 1000,
        "player_name": player,
        "category": category,
        "name": name,
        "known": True,
        "object_id": 0,
        "entity_id": entity_id,
        "position": None,
    }


def _replay(entries, actions=None, duration=600.0):
    return {
        "duration_seconds": duration,
        "players": [
            {"name": "Alpha", "id": 1000, "faction": "United States"},
            {"name": "Bravo", "id": 1001, "faction": "Wehrmacht"},
        ],
        "build_order": {"entries": entries},
        "actions": actions or [],
    }


class CostTableTests(unittest.TestCase):
    def test_defaults_are_loaded(self):
        table = load_cost_table(Path("does-not-exist.json"))
        self.assertEqual(table["version"], COST_TABLE_VERSION)
        self.assertIn("UNIT", table["costs"])
        self.assertIn("Riflemen", table["costs"]["UNIT"])

    def test_every_cost_is_a_triple_of_ints(self):
        for category, entries in DEFAULT_COSTS.items():
            for name, cost in entries.items():
                with self.subTest(category=category, name=name):
                    self.assertEqual(len(cost), 3)
                    self.assertTrue(all(isinstance(v, int) and v >= 0 for v in cost))

    def test_user_table_overrides_defaults(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "costs.json"
            path.write_text(json.dumps({
                "version": "99",
                "source": "test",
                "costs": {"UNIT": {"Riflemen": [1, 2, 3]}},
            }), encoding="utf-8")
            table = load_cost_table(path)
            self.assertEqual(table["version"], "99")
            self.assertEqual(table["costs"]["UNIT"]["Riflemen"], (1, 2, 3))
            # Unspecified entries survive from the defaults.
            self.assertIn("Engineers", table["costs"]["UNIT"])

    def test_corrupt_table_falls_back(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "costs.json"
            path.write_text("{not json", encoding="utf-8")
            table = load_cost_table(path)
            self.assertEqual(table["version"], COST_TABLE_VERSION)


class EstimateTests(unittest.TestCase):
    def test_prices_known_orders(self):
        replay = _replay([
            _entry("Barracks", "BUILDING"),
            _entry("Riflemen", "UNIT", tick=80),
        ])
        result = estimate(replay)
        alpha = result["players"][0]
        self.assertEqual(alpha["net"]["manpower"], 240 + 270)
        self.assertEqual(alpha["orders_priced"], 2)
        self.assertEqual(alpha["orders_unpriced"], 0)
        self.assertEqual(result["coverage"], 1.0)

    def test_unpriced_orders_are_excluded_not_free(self):
        replay = _replay([
            _entry("Riflemen", "UNIT"),
            _entry("Totally Unknown Unit", "UNIT", tick=80),
        ])
        result = estimate(replay)
        alpha = result["players"][0]
        self.assertEqual(alpha["net"]["manpower"], 270)
        self.assertEqual(alpha["orders_unpriced"], 1)
        self.assertIn("Totally Unknown Unit", alpha["unpriced_names"])
        self.assertLess(result["coverage"], 1.0)

    def test_doctrines_are_not_costed(self):
        replay = _replay([_entry("Armor Company", "DOCTRINAL")])
        result = estimate(replay)
        self.assertEqual(result["players"][0]["orders_priced"], 0)
        self.assertEqual(result["totals"]["net"]["manpower"], 0)

    def test_totals_are_sum_of_players(self):
        replay = _replay([
            _entry("Riflemen", "UNIT", player="Alpha"),
            _entry("Grenadiers", "UNIT", player="Bravo", tick=80),
        ])
        result = estimate(replay)
        player_sum = sum(p["net"]["manpower"] for p in result["players"])
        self.assertEqual(result["totals"]["net"]["manpower"], player_sum)

    def test_net_equals_gross_minus_cancelled(self):
        replay = _replay([_entry("Riflemen", "UNIT")])
        result = estimate(replay)
        for player in result["players"]:
            for resource in RESOURCES:
                self.assertEqual(
                    player["net"][resource],
                    player["gross"][resource] - player["cancelled"][resource],
                )

    def test_cancel_packet_marks_order_cancelled(self):
        # A cancel-queue packet naming entity 42.
        actions = [{
            "tick": 100, "player_id": 1000, "command_id": 0x35,
            "object_id": 1, "entity_id": 42, "command": None, "position": None,
        }]
        replay = _replay(
            [_entry("Riflemen", "UNIT", entity_id=42)],
            actions=actions,
        )
        result = estimate(replay)
        alpha = result["players"][0]
        self.assertEqual(alpha["gross"]["manpower"], 270)
        self.assertEqual(alpha["cancelled"]["manpower"], 270)
        self.assertEqual(alpha["net"]["manpower"], 0)
        self.assertEqual(len(alpha["cancelled_orders"]), 1)

    def test_uncancelled_order_is_kept(self):
        actions = [{
            "tick": 100, "player_id": 1000, "command_id": 0x35,
            "object_id": 1, "entity_id": 999, "command": None, "position": None,
        }]
        replay = _replay(
            [_entry("Riflemen", "UNIT", entity_id=42)],
            actions=actions,
        )
        result = estimate(replay)
        self.assertEqual(result["players"][0]["net"]["manpower"], 270)

    def test_limits_are_always_reported(self):
        result = estimate(_replay([]))
        self.assertTrue(result["limits"])
        self.assertTrue(any("resource ledger" in line for line in result["limits"]))

    def test_empty_replay_is_safe(self):
        result = estimate(_replay([]))
        self.assertEqual(result["coverage"], 0.0)
        self.assertEqual(result["totals"]["net"]["manpower"], 0)
        self.assertEqual(len(result["players"]), 2)

    def test_format_estimate_is_text(self):
        text = format_estimate(estimate(_replay([_entry("Riflemen", "UNIT")])))
        self.assertIn("Cost table", text)
        self.assertIn("TOTAL (net)", text)
        self.assertIn("Coverage", text)


@unittest.skipUnless(SAMPLES, "Replay fixtures not included")
class RealReplayEconomyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from coh_parser import parse_replay

        cls.replays = [parse_replay(path) for path in SAMPLES]
        cls.results = [estimate(replay) for replay in cls.replays]

    def test_coverage_is_high(self):
        for replay, result in zip(self.replays, self.results):
            with self.subTest(map=replay["map_label"]):
                self.assertGreater(result["coverage"], 0.8)

    def test_spending_rates_are_plausible(self):
        """CoH1 income is roughly 200-300 manpower/min, so spending must be near it."""
        for replay, result in zip(self.replays, self.results):
            minutes = replay["duration_seconds"] / 60.0
            for player in result["players"]:
                with self.subTest(map=replay["map_label"], player=player["name"]):
                    mp_rate = player["net"]["manpower"] / minutes
                    self.assertGreater(mp_rate, 50)
                    self.assertLess(mp_rate, 400)
                    mu_rate = player["net"]["munitions"] / minutes
                    self.assertLess(mu_rate, 60)
                    fuel_rate = player["net"]["fuel"] / minutes
                    self.assertLess(fuel_rate, 40)

    def test_every_player_is_reported(self):
        for replay, result in zip(self.replays, self.results):
            with self.subTest(map=replay["map_label"]):
                self.assertEqual(len(result["players"]), len(replay["players"]))


if __name__ == "__main__":
    unittest.main()