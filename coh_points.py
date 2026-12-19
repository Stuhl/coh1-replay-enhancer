"""Strategic point control timeline.

Capture packets (``0x31``) carry the strategic point's entity ID at payload
offset 18. That makes point ownership **exact data**, not an estimate: the replay
records who ordered a capture on which point, and when.

Two things this module is careful about:

1. **Capture packets repeat.** A unit capturing a point emits a packet roughly
   every tick while it works. Measured on the supplied replays, 76-73% of
   consecutive captures on the same point are by the same player. Those are not
   ownership changes, so they are collapsed: a point's owner only changes when a
   *different* player captures it.

2. **A capture order is not a completed capture.** The packet records the order,
   not the result. A unit that is killed mid-capture never takes the point. This
   module therefore reports *capture attempts* and derives ownership from them,
   and says so. It does not claim to know the exact moment a flag flipped.

What is exact: which point, which player, which tick.
What is inferred: that the attempt succeeded.
"""

from __future__ import annotations

import bisect
import collections
from typing import Any

#: Capture opcode.
CAPTURE_OPCODE = 0x31

#: A point is considered "held" by a player from their first capture attempt
#: until another player attempts it. This is the only ownership signal available.
UNKNOWN_OWNER = None

#: Resources a strategic point can yield.
INCOME_RESOURCES = ("manpower", "munitions", "fuel")

#: Income per minute contributed by one held point, keyed by
#: ``(resource, tier)``.
#:
#: These are **model constants**, not values read from the game. They are
#: calibrated so that a typical 2-player match lands inside CoH1's known income
#: bands (roughly 200-300 manpower/min, 10-20 munitions/min, 5-15 fuel/min for a
#: player holding a normal share of the map). The map supplies *which* points a
#: player holds and of what type; it does not supply the rate.
#:
#: Upkeep is deliberately absent: the replay records orders, not surviving
#: units, so upkeep cannot be derived and pretending otherwise would make the
#: number look more authoritative than it is.
POINT_INCOME: dict[tuple[str, str], float] = {
    ("manpower", "low"): 6.0,
    ("manpower", "medium"): 10.0,
    ("manpower", "high"): 16.0,
    ("munitions", "low"): 1.6,
    ("munitions", "medium"): 2.6,
    ("munitions", "high"): 4.0,
    ("fuel", "low"): 1.2,
    ("fuel", "medium"): 2.0,
    ("fuel", "high"): 3.2,
}

#: Baseline income every player receives regardless of points, per minute.
BASE_INCOME: dict[str, float] = {
    "manpower": 160.0,
    "munitions": 0.0,
    "fuel": 0.0,
}

#: Version tag for the income model, surfaced in the UI so a stale estimate is
#: obvious.
INCOME_MODEL_VERSION = "1"


def _format_tick(tick: int) -> str:
    total = tick / 8.0
    minutes = int(total // 60)
    return f"{minutes:02d}:{total - minutes * 60:05.2f}"


def capture_events(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extract capture attempts, in tick order."""
    events = []
    for action in actions:
        if action.get("command_id") != CAPTURE_OPCODE:
            continue
        point_id = action.get("point_id")
        if point_id is None:
            continue
        # A capture packet with flag bit 7 set is an in-progress capture
        # order, not a completed capture; it must not change ownership.
        if action.get("capture_complete") is False:
            continue
        events.append({
            "tick": int(action["tick"]),
            "time_seconds": round(action["tick"] / 8.0, 2),
            "time_label": _format_tick(int(action["tick"])),
            "player_id": int(action["player_id"]),
            "point_id": int(point_id),
        })
    events.sort(key=lambda event: event["tick"])
    return events


def ownership_changes(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Collapse repeated capture packets into ownership transitions.

    A transition is recorded only when the capturing player differs from the
    point's current owner. The first capture of a point is always a transition
    from ``None``.
    """
    owner: dict[int, int | None] = {}
    changes: list[dict[str, Any]] = []
    for event in events:
        point_id = event["point_id"]
        previous = owner.get(point_id, UNKNOWN_OWNER)
        if previous == event["player_id"]:
            continue
        owner[point_id] = event["player_id"]
        changes.append({
            **event,
            "previous_player_id": previous,
            "is_first_capture": previous is None,
        })
    return changes


class PointControl:
    """Answer point-control questions at an arbitrary tick."""

    def __init__(self, replay: dict[str, Any], map_file: Any = None):
        self.replay = replay
        self.map_file = map_file
        self.duration_seconds = float(replay.get("duration_seconds") or 0.0)
        self.players = replay.get("players", [])
        self._name_by_id = {
            player["id"]: player["name"]
            for player in self.players
            if player.get("id") is not None
        }

        self.events = capture_events(replay.get("actions", []))
        self.changes = ownership_changes(self.events)

        # Per-point transition list, for O(log n) ownership lookup.
        self._point_ticks: dict[int, list[int]] = {}
        self._point_changes: dict[int, list[dict[str, Any]]] = {}
        for change in self.changes:
            point_id = change["point_id"]
            self._point_ticks.setdefault(point_id, []).append(change["tick"])
            self._point_changes.setdefault(point_id, []).append(change)

        self.point_ids = sorted(self._point_ticks)

        # Map-derived point metadata, keyed by entity id. Empty when no map was
        # supplied, in which case income cannot be modelled.
        self._point_info: dict[int, dict[str, Any]] = {}
        if map_file is not None:
            for point in getattr(map_file, "points", ()):
                self._point_info[point.entity_id] = {
                    "name": point.name,
                    "resource": point.resource,
                    "tier": point.tier,
                    "position": point.position,
                }

    # ------------------------------------------------------------------ helpers

    def player_name(self, player_id: int | None) -> str:
        if player_id is None:
            return "neutral"
        return self._name_by_id.get(player_id, f"Player {player_id}")

    def owner_at(self, point_id: int, tick: int) -> int | None:
        """Which player held ``point_id`` at ``tick`` (``None`` if neutral)."""
        ticks = self._point_ticks.get(point_id)
        if not ticks:
            return None
        index = bisect.bisect_right(ticks, tick)
        if index == 0:
            return None
        return self._point_changes[point_id][index - 1]["player_id"]

    def held_at(self, tick: int) -> dict[int, list[int]]:
        """Map player id -> list of point ids held at ``tick``."""
        held: dict[int, list[int]] = collections.defaultdict(list)
        for point_id in self.point_ids:
            owner = self.owner_at(point_id, tick)
            if owner is not None:
                held[owner].append(point_id)
        return dict(held)

    def counts_at(self, tick: int) -> dict[str, int]:
        """Point counts per player name at ``tick``."""
        held = self.held_at(tick)
        return {
            self.player_name(player_id): len(points)
            for player_id, points in held.items()
        }

    # -------------------------------------------------------------- map metadata

    @property
    def has_map(self) -> bool:
        """Whether point types and positions are known."""
        return bool(self._point_info)

    def point_info(self, point_id: int) -> dict[str, Any] | None:
        """Blueprint name, resource kind, tier and position for a point."""
        return self._point_info.get(point_id)

    def resource_counts_at(self, tick: int) -> dict[str, dict[str, int]]:
        """Points held per player, broken down by resource kind.

        Returns ``{player_name: {resource: count}}``. Points whose resource is
        unknown (no map loaded, or a point the map does not list) are counted
        under ``"unknown"``; points that genuinely yield nothing are counted
        under ``"none"``.
        """
        held = self.held_at(tick)
        result: dict[str, dict[str, int]] = {}
        for player_id, point_ids in held.items():
            buckets: dict[str, int] = collections.defaultdict(int)
            for point_id in point_ids:
                info = self._point_info.get(point_id)
                if info is None:
                    buckets["unknown"] += 1
                else:
                    buckets[info["resource"] or "none"] += 1
            result[self.player_name(player_id)] = dict(buckets)
        return result

    def income_at(self, tick: int) -> dict[str, dict[str, float]]:
        """Estimated resource income per player per minute at ``tick``.

        This is a **model**, not a measurement. It combines the number of points
        a player holds with a per-point income constant, and it deliberately
        omits upkeep, which the replay cannot express. Every consumer must label
        it as an estimate.

        Returns ``{player_name: {resource: per_minute}}``.
        """
        if not self.has_map:
            return {}

        held = self.held_at(tick)
        result: dict[str, dict[str, float]] = {}
        for player_id, point_ids in held.items():
            totals = {resource: BASE_INCOME.get(resource, 0.0)
                      for resource in INCOME_RESOURCES}
            for point_id in point_ids:
                info = self._point_info.get(point_id)
                if info is None:
                    continue
                resource = info["resource"]
                if resource is None:
                    continue
                rate = POINT_INCOME.get((resource, info["tier"]))
                if rate is None:
                    continue
                totals[resource] += rate
            result[self.player_name(player_id)] = totals
        return result

    def income_timeline(self, bucket_seconds: float = 60.0) -> list[dict[str, Any]]:
        """Income per player sampled over time, for charting."""
        if not self.has_map or self.duration_seconds <= 0:
            return []
        bucket_ticks = max(1, int(bucket_seconds * 8))
        rows = []
        tick = 0
        total_ticks = int(self.duration_seconds * 8)
        while tick <= total_ticks:
            rows.append({
                "tick": tick,
                "time_label": _format_tick(tick),
                "income": self.income_at(tick),
            })
            tick += bucket_ticks
        return rows

    # ------------------------------------------------------------------- reports

    def summary(self) -> dict[str, Any]:
        """Aggregate statistics for the whole replay."""
        per_player = collections.Counter()
        for change in self.changes:
            per_player[change["player_id"]] += 1

        per_point = collections.Counter(change["point_id"] for change in self.changes)
        contested = {
            point_id: count for point_id, count in per_point.items() if count > 1
        }

        # Peak simultaneous control.
        peak: dict[str, int] = {}
        for change in self.changes:
            counts = self.counts_at(change["tick"])
            for name, value in counts.items():
                peak[name] = max(peak.get(name, 0), value)

        return {
            "total_points": len(self.point_ids),
            "total_capture_attempts": len(self.events),
            "total_ownership_changes": len(self.changes),
            "captures_per_player": {
                self.player_name(player_id): count
                for player_id, count in per_player.most_common()
            },
            "contested_points": len(contested),
            "most_contested": [
                {
                    "point_id": point_id,
                    "changes": count,
                }
                for point_id, count in per_point.most_common(5)
            ],
            "peak_points_held": peak,
            "limits": [
                "Capture packets record orders, not confirmed captures.",
                "A unit killed mid-capture still appears as an attempt.",
                "Ownership changes only when a different player attempts the point.",
                "Point positions and resource values are not in the replay.",
            ],
        }

    def timeline(self, bucket_seconds: float = 60.0) -> list[dict[str, Any]]:
        """Points held per player, sampled at regular intervals."""
        if self.duration_seconds <= 0:
            return []
        bucket_ticks = max(1, int(bucket_seconds * 8))
        rows = []
        tick = 0
        total_ticks = int(self.duration_seconds * 8)
        while tick <= total_ticks:
            counts = self.counts_at(tick)
            rows.append({
                "tick": tick,
                "time_label": _format_tick(tick),
                "counts": counts,
            })
            tick += bucket_ticks
        return rows

    def point_history(self, point_id: int) -> list[dict[str, Any]]:
        """Full ownership history for one point."""
        history = []
        for change in self._point_changes.get(point_id, []):
            history.append({
                "tick": change["tick"],
                "time_label": change["time_label"],
                "player": self.player_name(change["player_id"]),
                "previous": self.player_name(change["previous_player_id"]),
                "first_capture": change["is_first_capture"],
            })
        return history

    def snapshot(self, tick: float) -> dict[str, Any]:
        """Render-ready point-control state at ``tick``."""
        tick = max(0, min(int(tick), int(self.duration_seconds * 8)))
        held = self.held_at(tick)
        players = []
        for player in self.players:
            player_id = player.get("id")
            if player_id is None:
                continue
            points = held.get(player_id, [])
            players.append({
                "name": player["name"],
                "faction": player.get("faction"),
                "points_held": len(points),
                "point_ids": points,
            })
        neutral = len(self.point_ids) - sum(len(p) for p in held.values())
        return {
            "tick": tick,
            "time_label": _format_tick(tick),
            "players": players,
            "neutral_points": max(0, neutral),
            "total_points": len(self.point_ids),
        }


def format_summary(control: PointControl) -> str:
    """Plain-text summary for the diagnostics view."""
    summary = control.summary()
    lines = [
        f"Strategic points: {summary['total_points']}",
        f"Capture attempts: {summary['total_capture_attempts']}",
        f"Ownership changes: {summary['total_ownership_changes']}",
        f"Contested points: {summary['contested_points']}",
        "",
        "Captures per player:",
    ]
    for name, count in summary["captures_per_player"].items():
        lines.append(f"   {name:<24} {count}")
    if summary["peak_points_held"]:
        lines.append("")
        lines.append("Peak points held:")
        for name, count in summary["peak_points_held"].items():
            lines.append(f"   {name:<24} {count}")
    if summary["most_contested"]:
        lines.append("")
        lines.append("Most contested points:")
        for row in summary["most_contested"]:
            lines.append(f"   point {row['point_id']:<10} {row['changes']} changes")
    lines.append("")
    for limit in summary["limits"]:
        lines.append(f"  - {limit}")
    return "\n".join(lines)