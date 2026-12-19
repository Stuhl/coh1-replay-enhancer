"""Regression tests for the CoH1 replay decoder.

These tests require the sample replays in the repository root
(``replay_*.rec``). They are skipped when the fixtures are absent, so the
suite still runs on a bare checkout.
"""

import unittest
from pathlib import Path

from coh_parser import parse_replay

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = sorted(ROOT.glob("replay_*.rec"))


class DecoderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SAMPLES:
            raise unittest.SkipTest("Replay fixtures are not included in the distributable package")
        cls.reports = {path.name: parse_replay(path) for path in SAMPLES}

    # ---------------------------------------------------------------- container

    def test_container_metadata(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                self.assertEqual(report["magic"], "COH__REC")
                self.assertEqual(report["outer_version"], 8)
                self.assertEqual(report["relic_chunky_version"], 3)
                self.assertTrue(report["map_label"])
                self.assertEqual(len(report["players"]), 2)
                self.assertGreater(report["size_bytes"], 100_000)

    # ------------------------------------------------------------- tick stream

    def test_tick_stream_is_decoded(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                self.assertGreater(report["tick_packets"], 1000)
                self.assertGreater(len(report["actions"]), 500)
                self.assertGreater(report["duration_seconds"], 60)
                self.assertEqual(report["warnings"], [])

    def test_ticks_are_monotonic(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                ticks = [action["tick"] for action in report["actions"]]
                self.assertEqual(ticks, sorted(ticks))
                self.assertGreaterEqual(ticks[0], 0)
                self.assertLessEqual(ticks[-1], report["last_tick"])

    def test_duration_matches_last_tick(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                expected = report["last_tick"] / report["ticks_per_second"]
                self.assertAlmostEqual(report["duration_seconds"], expected, places=2)

    # ------------------------------------------------------------------ actions

    def test_player_ids_are_engine_ids(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                ids = {action["player_id"] for action in report["actions"]}
                self.assertTrue(ids)
                self.assertTrue(all(1000 <= player_id <= 1007 for player_id in ids), ids)

    def test_every_player_is_linked(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                self.assertTrue(all(player["id"] is not None for player in report["players"]))
                self.assertEqual(report["player_linking"]["unassigned_players"], [])

    def test_move_commands_carry_positions(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                moves = [a for a in report["actions"]
                         if a["command"] and a["command"]["type"] == "MOVE_COMMAND"]
                self.assertTrue(moves)
                positioned = [m for m in moves if m["position"]]
                self.assertGreater(len(positioned) / len(moves), 0.9)

    def test_retreat_commands_carry_no_position(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                for action in report["actions"]:
                    command = action["command"]
                    if command and command["type"] == "RETREAT_COMMAND":
                        self.assertIsNone(action["position"])

    # --------------------------------------------------------------- build order

    def test_build_order_is_chronological_and_typed(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                entries = report["build_order"]["entries"]
                self.assertGreater(len(entries), 20)
                ticks = [entry["tick"] for entry in entries]
                self.assertEqual(ticks, sorted(ticks))
                for entry in entries:
                    self.assertIn(entry["category"],
                                  {"UNIT", "BUILDING", "UPGRADE", "DOCTRINAL", "SPECIAL_ABILITY"})
                    self.assertGreaterEqual(entry["time_seconds"], 0)

    def test_build_order_categories_are_present(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                counts = report["build_order"]["counts"]
                self.assertGreater(counts.get("UNIT", 0), 0)
                self.assertGreater(counts.get("BUILDING", 0), 0)

    def test_doctrines_are_attached_to_players(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                self.assertTrue(any(p.get("doctrine_names") for p in report["players"]))

    # --------------------------------------------------------------------- cpm

    def test_command_stats_are_plausible(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                stats = report["command_stats"]
                self.assertTrue(stats)
                for player_name, row in stats.items():
                    self.assertGreater(row["cpm"], 0, player_name)
                    self.assertLess(row["cpm"], 400, player_name)
                    self.assertGreater(row["commands"], 0, player_name)

    # -------------------------------------------------------------------- chat

    def test_chat_records_decode(self):
        total = sum(len(r["chat"]) for r in self.reports.values())
        self.assertGreater(total, 0, "expected at least one decoded chat/system record")
        for report in self.reports.values():
            for message in report["chat"]:
                self.assertTrue(message["content"].strip())
                self.assertGreaterEqual(message["tick"], 0)

    def test_system_catch_up_message_is_readable(self):
        messages = [m for r in self.reports.values() for m in r["chat"]]
        catch_up = [m for m in messages if "catch up" in m["content"].lower()]
        self.assertTrue(catch_up, "expected the lag/catch-up system notice")
        self.assertTrue(all(m["sender"] == "System" for m in catch_up))

    # -------------------------------------------------------------- diagnostics

    def test_opcode_summary_covers_all_actions(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                self.assertEqual(sum(row["count"] for row in report["opcode_summary"]),
                                 len(report["actions"]))
                self.assertTrue(all(row["command_name"] for row in report["opcode_summary"]))

    def test_unknown_object_ids_are_not_invented(self):
        for name, report in self.reports.items():
            with self.subTest(replay=name):
                for entry in report["build_order"]["entries"]:
                    if not entry["known"]:
                        self.assertTrue(entry["name"].startswith("Unknown "))


class DecoderUnitTests(unittest.TestCase):
    """Tests that do not need replay fixtures."""

    def test_static_commands_resolve(self):
        from coh_decoder import resolve_command

        self.assertEqual(resolve_command(0x2D, 0x2)["name"], "Move")
        self.assertEqual(resolve_command(0x3F, 0x0)["name"], "Retreat")
        self.assertEqual(resolve_command(0x31, 0x0)["name"], "Capture")
        self.assertEqual(resolve_command(0x36, 0x2)["name"], "Attack Move")
        self.assertIsNone(resolve_command(0xFE, 0x0))

    def test_dynamic_commands_use_definition_tables(self):
        from coh_decoder import resolve_command

        self.assertEqual(resolve_command(0x3, 0xBC)["name"], "Pioneers")
        self.assertEqual(resolve_command(0x57, 0x6A3)["name"], "Wehrmacht Quarters")
        self.assertEqual(resolve_command(0x62, 0xBA)["name"], "Blitzkrieg Doctrine")
        unknown = resolve_command(0x3, 0xFFFF)
        self.assertFalse(unknown["known"])
        self.assertTrue(unknown["name"].startswith("Unknown "))

    def test_definitions_are_loaded(self):
        import coh_definitions as definitions

        self.assertGreater(len(definitions.UNITS), 50)
        self.assertGreater(len(definitions.BUILDINGS), 50)
        self.assertGreater(len(definitions.UPGRADES), 50)
        self.assertGreater(len(definitions.UNIT_COMMANDS), 100)


class CancelLinkingTests(unittest.TestCase):
    """Cancel packets remove the order they cancelled from the build order."""

    @staticmethod
    def _action(tick, command_id, object_id, player_id=1000, entity_id=None, command=None):
        return {
            "tick": tick,
            "player_id": player_id,
            "command_id": command_id,
            "object_id": object_id,
            "entity_id": entity_id,
            "command": command,
        }

    def test_cancel_queue_removes_indexed_order(self):
        from coh_timeline import build_order, link_cancelled_orders

        actions = [
            self._action(8, 0x03, 0x30, entity_id=42,
                         command={"type": "UNIT", "name": "Riflemen", "known": True}),
            self._action(16, 0x03, 0x30, entity_id=42,
                         command={"type": "UNIT", "name": "Riflemen", "known": True}),
            self._action(24, 0x35, 2, entity_id=42,
                         command={"type": "CANCEL_QUEUE", "name": "Cancel order", "known": True}),
        ]
        link_cancelled_orders(actions)
        players = [{"id": 1000, "name": "Alpha"}]
        orders = build_order(actions, players)
        self.assertEqual(len(orders["all_entries"]), 2)
        self.assertEqual(len(orders["entries"]), 1)
        self.assertEqual(orders["entries"][0]["tick"], 8)
        self.assertTrue(orders["all_entries"][1]["cancelled"])
        self.assertEqual(orders["all_entries"][1]["cancel_tick"], 24)

    def test_cancel_queue_falls_back_to_latest_order(self):
        from coh_timeline import build_order, link_cancelled_orders

        actions = [
            self._action(8, 0x34, 0x67, entity_id=42,
                         command={"type": "UPGRADE", "name": "BAR", "known": True}),
            # Index 5 points past the known orders, so the latest order is used.
            self._action(24, 0x35, 5, entity_id=42,
                         command={"type": "CANCEL_QUEUE", "name": "Cancel order", "known": True}),
        ]
        link_cancelled_orders(actions)
        orders = build_order(actions, [{"id": 1000, "name": "Alpha"}])
        self.assertEqual(len(orders["entries"]), 0)
        self.assertTrue(orders["all_entries"][0]["cancelled"])

    def test_cancel_construction_removes_latest_building(self):
        from coh_timeline import build_order, link_cancelled_orders

        actions = [
            self._action(8, 0x57, 0x5E1,
                         command={"type": "BUILDING", "name": "Barracks", "known": True}),
            self._action(16, 0x57, 0x5E1,
                         command={"type": "BUILDING", "name": "Barracks", "known": True}),
            self._action(24, 0x2F, 0, entity_id=99,
                         command={"type": "CANCEL_CONSTRUCTION", "name": "Cancel construction", "known": True}),
        ]
        link_cancelled_orders(actions)
        orders = build_order(actions, [{"id": 1000, "name": "Alpha"}])
        self.assertEqual(len(orders["entries"]), 1)
        self.assertEqual(orders["entries"][0]["tick"], 8)
        self.assertTrue(orders["all_entries"][1]["cancelled"])

    def test_repeated_construction_cancel_links_once(self):
        from coh_timeline import build_order, link_cancelled_orders

        actions = [
            self._action(8, 0x57, 0x5E1,
                         command={"type": "BUILDING", "name": "Barracks", "known": True}),
            self._action(16, 0x57, 0x5E1,
                         command={"type": "BUILDING", "name": "Barracks", "known": True}),
            self._action(24, 0x2F, 0, entity_id=99,
                         command={"type": "CANCEL_CONSTRUCTION", "name": "Cancel construction", "known": True}),
            self._action(32, 0x2F, 0, entity_id=99,
                         command={"type": "CANCEL_CONSTRUCTION", "name": "Cancel construction", "known": True}),
        ]
        link_cancelled_orders(actions)
        orders = build_order(actions, [{"id": 1000, "name": "Alpha"}])
        self.assertEqual(len(orders["entries"]), 1)
        self.assertEqual(orders["entries"][0]["tick"], 8)

    def test_uncancelled_orders_are_kept(self):
        from coh_timeline import build_order, link_cancelled_orders

        actions = [
            self._action(8, 0x03, 0x30, entity_id=42,
                         command={"type": "UNIT", "name": "Riflemen", "known": True}),
            self._action(24, 0x35, 1, entity_id=999,
                         command={"type": "CANCEL_QUEUE", "name": "Cancel order", "known": True}),
        ]
        link_cancelled_orders(actions)
        orders = build_order(actions, [{"id": 1000, "name": "Alpha"}])
        self.assertEqual(len(orders["entries"]), 1)
        self.assertFalse(orders["all_entries"][0]["cancelled"])


if __name__ == "__main__":
    unittest.main()