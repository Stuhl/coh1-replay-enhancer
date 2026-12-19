"""Replay state reconstruction: "what was true at replay time T".

The action stream tells us what each player *ordered and when*. It does not tell
us what survived: there are no death events and no resource ledger in the file.
This module therefore answers a deliberately narrow question:

    At tick T, which orders had this player already issued?

Every unit count produced here is an **order count**, not a live unit count.
Surviving units, kills and resource balances are explicitly out of scope until a
source for them exists (see ``docs/UPSTREAM_REFERENCE.md``).

This module is pure: no I/O, no globals, fully testable, and it is the
abstraction the HUD, scrubbing and "jump to moment" features share.
"""

from __future__ import annotations

import bisect
import collections
from typing import Any

#: Category order used when rendering a snapshot. Tech and production first,
#: because those are what a viewer reasons about.
CATEGORY_ORDER = ("DOCTRINAL", "BUILDING", "UPGRADE", "UNIT", "SPECIAL_ABILITY")

#: Categories that represent a one-off investment rather than a repeatable unit.
INVESTMENT_CATEGORIES = frozenset({"DOCTRINAL", "BUILDING", "UPGRADE"})

#: Default window used for "what is happening right now".
DEFAULT_ACTIVITY_WINDOW_SECONDS = 30.0


def format_time(seconds: float) -> str:
    """Format replay seconds as ``mm:ss``."""
    seconds = max(0.0, float(seconds))
    minutes = int(seconds // 60)
    return f"{minutes:02d}:{seconds - minutes * 60:05.2f}"


class ReplayState:
    """Answer per-player state queries at an arbitrary engine tick.

    All lookups are O(log n) after construction, so this is safe to call every
    frame from a HUD.
    """

    def __init__(self, replay: dict[str, Any]):
        self.replay = replay
        self.duration_seconds = float(replay.get("duration_seconds") or 0.0)

        entries: list[dict[str, Any]] = list(replay.get("build_order", {}).get("entries", []))
        entries.sort(key=lambda entry: entry["tick"])

        # Per-player ordered tick lists plus parallel entry lists for bisect.
        self._player_ticks: dict[int, list[int]] = {}
        self._player_entries: dict[int, list[dict[str, Any]]] = {}
        for entry in entries:
            player_id = int(entry["player_id"])
            self._player_ticks.setdefault(player_id, []).append(int(entry["tick"]))
            self._player_entries.setdefault(player_id, []).append(entry)

        # All actions, for "recent activity" and rolling command rate.
        actions = sorted(replay.get("actions", []), key=lambda a: a["tick"])
        self._actions = actions
        self._action_ticks = [int(a["tick"]) for a in actions]

        self.players = replay.get("players", [])

    # ------------------------------------------------------------------ helpers

    @property
    def total_ticks(self) -> int:
        return int(self.duration_seconds * 8)

    def clamp_tick(self, tick: float) -> int:
        """Clamp a tick to the valid replay range."""
        return max(0, min(int(tick), self.total_ticks))

    def _entries_until(self, player_id: int, tick: int) -> list[dict[str, Any]]:
        ticks = self._player_ticks.get(player_id)
        if not ticks:
            return []
        index = bisect.bisect_right(ticks, tick)
        return self._player_entries[player_id][:index]

    def _player_name(self, player: dict[str, Any]) -> str:
        return player.get("name") or f"Player {player.get('id')}"

    # ------------------------------------------------------------------- queries

    def orders_until(self, player_id: int, tick: int) -> list[dict[str, Any]]:
        """Every order this player had issued at or before ``tick``."""
        return self._entries_until(player_id, tick)

    def counts_until(self, player_id: int, tick: int) -> dict[str, collections.Counter]:
        """Order counts by category and name at ``tick``."""
        result: dict[str, collections.Counter] = {category: collections.Counter()
                                                 for category in CATEGORY_ORDER}
        for entry in self._entries_until(player_id, tick):
            category = entry["category"]
            if category in result:
                result[category][entry["name"]] += 1
        return result

    def recent_orders(
        self,
        tick: int,
        window_seconds: float = DEFAULT_ACTIVITY_WINDOW_SECONDS,
        player_id: int | None = None,
    ) -> list[dict[str, Any]]:
        """Orders issued in the window ending at ``tick``, newest last."""
        low = tick - int(window_seconds * 8)
        recent: list[dict[str, Any]] = []
        for pid, ticks in self._player_ticks.items():
            if player_id is not None and pid != player_id:
                continue
            start = bisect.bisect_left(ticks, low)
            end = bisect.bisect_right(ticks, tick)
            recent.extend(self._player_entries[pid][start:end])
        recent.sort(key=lambda entry: entry["tick"])
        return recent

    def upcoming_orders(self, player_id: int, tick: int, limit: int = 3) -> list[dict[str, Any]]:
        """The next orders this player will issue after ``tick``."""
        ticks = self._player_ticks.get(player_id, [])
        if not ticks:
            return []
        index = bisect.bisect_right(ticks, tick)
        return self._player_entries[player_id][index:index + limit]

    def rolling_command_rate(
        self,
        player_id: int,
        tick: int,
        window_seconds: float = 60.0,
    ) -> int:
        """Commands per minute for this player over the trailing window.

        Uses the same unique ``(tick, command_id, object_id)`` rule as the
        match-wide figure, so the two numbers are comparable.
        """
        low = tick - int(window_seconds * 8)
        start = bisect.bisect_left(self._action_ticks, low)
        end = bisect.bisect_right(self._action_ticks, tick)
        keys: set[tuple[int, int, int]] = set()
        for action in self._actions[start:end]:
            if action["player_id"] != player_id:
                continue
            keys.add((action["tick"], action["command_id"], action["object_id"]))
        if not keys:
            return 0
        minutes = max(window_seconds / 60.0, 1 / 60)
        return round(len(keys) / minutes)

    def snapshot(self, tick: float, player_id: int | None = None) -> dict[str, Any]:
        """A render-ready description of the replay at ``tick``.

        When ``player_id`` is given, only that player is described; otherwise
        every linked player is.
        """
        tick = self.clamp_tick(tick)
        players: list[dict[str, Any]] = []
        for player in self.players:
            pid = player.get("id")
            if pid is None:
                continue
            if player_id is not None and pid != player_id:
                continue
            counts = self.counts_until(pid, tick)
            players.append({
                "player_id": pid,
                "name": self._player_name(player),
                "faction": player.get("faction"),
                "doctrines": list(player.get("doctrine_names") or []),
                "orders_by_category": {
                    category: dict(counter.most_common())
                    for category, counter in counts.items() if counter
                },
                "order_total": sum(sum(c.values()) for c in counts.values()),
                "cpm": self.rolling_command_rate(pid, tick),
                "upcoming": [
                    {
                        "time_label": entry["time_label"],
                        "in_seconds": round(entry["time_seconds"] - tick / 8.0, 1),
                        "category": entry["category"],
                        "name": entry["name"],
                        "known": entry["known"],
                    }
                    for entry in self.upcoming_orders(pid, tick)
                ],
            })

        recent = [
            {
                "time_label": entry["time_label"],
                "age_seconds": round(tick / 8.0 - entry["time_seconds"], 1),
                "player_name": entry["player_name"],
                "category": entry["category"],
                "name": entry["name"],
                "known": entry["known"],
            }
            for entry in self.recent_orders(tick, player_id=player_id)
        ]

        return {
            "tick": tick,
            "seconds": round(tick / 8.0, 3),
            "time_label": format_time(tick / 8.0),
            "progress": round(tick / max(1, self.total_ticks), 4),
            "recent_orders": recent,
            "players": players,
            "limits": [
                "Counts are issued orders, not surviving units.",
                "No kill or loss data exists in the replay stream.",
                "Resource balance is not modelled.",
            ],
        }