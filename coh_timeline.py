"""Derive player attribution, build orders and command analytics from actions.

Player IDs in the action stream (1000-1007) are *not* stored in the lobby
player records (DATAINFO). They are linked conservatively, in this order:

1. The ``0x0BADC0DE`` ladder blob in the DATABASE chunk, when present.
2. Chat messages, whose sender name maps to a known lobby player.
3. Doctrine picks: a doctrine is faction-specific, so the faction of the
   doctrine constrains which lobby player issued it.
4. Fixed start: ``id = 1000 + lobby slot`` when the slot scheme fits.

Same-faction teammates are never assigned by sorted lobby order: that swaps
doctrines on random start and is a known source of bad data.
"""

from __future__ import annotations

import collections
from typing import Any

from coh_definitions import DOCTRINES

#: Opcodes that represent a player order rather than engine bookkeeping.
PRODUCTION_OPCODES = {0x03, 0x52}
BUILDING_OPCODES = {0x57, 0x64}
UPGRADE_OPCODES = {0x34, 0x14}
DOCTRINE_OPCODE = 0x62
ABILITY_OPCODE = 0x5F

#: Queue / construction cancel opcodes.
REINFORCE_OPCODE = 0x33
CANCEL_QUEUE_OPCODE = 0x35
CANCEL_CONSTRUCTION_OPCODE = 0x2F

#: How far back (ticks) a cancel-queue fallback may look for its order.
FALLBACK_WINDOW_TICKS = 8 * 120
#: How far back (ticks) a construction cancel may look for its building.
CONSTRUCTION_WINDOW_TICKS = 8 * 300

#: Faction -> doctrine object IDs, used to disambiguate player linking.
DOCTRINE_FACTION_HINTS: dict[str, set[int]] = {
    "allies": {0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08,
               0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F,
               0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17},
    "axis": {0xBA, 0xBB, 0xBC, 0xBD, 0xBE, 0xBF, 0xC0,
             0xC2, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7, 0xC8,
             0x109, 0x10A, 0x10B, 0x10C, 0x10D, 0x10E, 0x10F,
             0x127, 0x128, 0x129, 0x12A, 0x12B, 0x12C, 0x12D,
             0x12E, 0x12F, 0x130, 0x131, 0x132, 0x133, 0x134},
    "allies_commonwealth": {0x13C, 0x13D, 0x13E, 0x13F, 0x140, 0x141, 0x142,
                            0x143, 0x144, 0x145, 0x146, 0x147, 0x148, 0x149,
                            0x14A, 0x14B, 0x14C, 0x14D, 0x14E, 0x14F, 0x150},
    "axis_panzer_elite": {0x135, 0x136, 0x137, 0x138, 0x139, 0x13A, 0x13B},
}


def link_player_ids(
    players: list[dict[str, Any]],
    actions: list[dict[str, Any]],
    chat: list[dict[str, Any]],
    ladder: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Attach action player IDs to lobby players as far as evidence allows.

    Mutates ``players`` in place by setting ``id`` (or leaving it ``None``) and
    returns a report describing how each ID was resolved.
    """
    by_name = {p["name"]: p for p in players}
    assigned: dict[int, dict[str, Any]] = {}
    method: dict[int, str] = {}

    # 1. Ladder blob: the authoritative source when present.
    for entry in ladder or []:
        name = entry.get("name")
        mpn = entry.get("mpn")
        if name in by_name and isinstance(mpn, int):
            player_id = 1000 + mpn
            assigned[player_id] = by_name[name]
            method[player_id] = "ladder blob"

    # 2. Chat senders name their own player ID.
    for message in chat:
        player_id = message.get("player_id")
        sender = message.get("sender")
        if not player_id or sender not in by_name:
            continue
        if player_id in assigned and assigned[player_id] is not by_name[sender]:
            continue
        if player_id not in assigned:
            assigned[player_id] = by_name[sender]
            method[player_id] = "chat sender"

    # 3. Doctrine picks: faction-specific, so they constrain the owner.
    doctrine_by_player: dict[int, set[int]] = collections.defaultdict(set)
    for action in actions:
        if action["command_id"] == DOCTRINE_OPCODE:
            doctrine_by_player[action["player_id"]].add(action["object_id"])

    for player_id, doctrine_ids in doctrine_by_player.items():
        if player_id in assigned:
            continue
        factions = {
            faction
            for faction, hint_ids in DOCTRINE_FACTION_HINTS.items()
            if doctrine_ids & hint_ids
        }
        if not factions:
            continue
        candidates = [
            p for p in players
            if p.get("race_id") in factions and p not in assigned.values()
        ]
        if len(candidates) == 1:
            assigned[player_id] = candidates[0]
            method[player_id] = "doctrine faction"

    # 4. Fixed start: slot + 1000 when that leaves no contradiction.
    unassigned_players = [p for p in players if p not in assigned.values()]
    if len(assigned) == 0 and len(unassigned_players) == len(players):
        looks_fixed = all(
            (1000 + p.get("slot", index)) not in assigned
            for index, p in enumerate(players)
        )
        if looks_fixed:
            for index, player in enumerate(players):
                player_id = 1000 + player.get("slot", index)
                assigned[player_id] = player
                method[player_id] = "fixed slot"

    for player in players:
        player["id"] = None
    for player_id, player in assigned.items():
        player["id"] = player_id

    # Attach the doctrine name of the linked player.
    for player_id, doctrine_ids in doctrine_by_player.items():
        player = assigned.get(player_id)
        if player is None:
            continue
        player["doctrine_ids"] = sorted(doctrine_ids)
        names = [DOCTRINES.get(i, f"Unknown Doctrinal 0x{i:X}") for i in sorted(doctrine_ids)]
        player["doctrine_names"] = names

    return {
        "assigned": {
            player_id: {
                "name": player["name"],
                "method": method[player_id],
            }
            for player_id, player in sorted(assigned.items())
        },
        "unassigned_players": [p["name"] for p in players if p.get("id") is None],
        "unclaimed_ids": sorted(
            set(a["player_id"] for a in actions if a["player_id"]) - set(assigned)
        ),
    }


def _label_for(action: dict[str, Any]) -> str | None:
    """Human label for an order-producing action, or ``None`` if not one."""
    command = action.get("command")
    if command is None:
        return None
    command_type = command["type"]
    if command_type in ("UNIT", "BUILDING", "UPGRADE", "DOCTRINAL", "SPECIAL_ABILITY"):
        return command["name"]
    return None


def link_cancelled_orders(actions: list[dict[str, Any]]) -> None:
    """Mark orders removed by cancel packets (mutates actions in place).

    Ported from the upstream ``@fknoobs/replay-parser`` cancel linking:

    * ``0x35`` (cancel queue) names the queue owner (``entity_id``) and the
      1-based order index on that owner, counted over production and upgrade
      orders. When the index points past the known orders, the most recent
      production/upgrade order or reinforce on the same entity within two
      minutes is used instead.
    * ``0x2F`` (cancel construction) names the building site, which no
      placement packet carries, so it is matched to the player's most recent
      placed building that was not cancelled yet, within five minutes.
      Repeated cancels of the same site are linked once.

    Each cancelled action gets ``cancelled = True`` and ``cancel_tick`` set to
    the tick of the cancel packet.
    """
    orders_by_entity: dict[int, list[dict[str, Any]]] = {}
    last_reinforce_by_entity: dict[int, dict[str, Any]] = {}

    def recent(cancel: dict[str, Any], order: dict[str, Any] | None) -> dict[str, Any] | None:
        if order is not None and cancel["tick"] - order["tick"] <= FALLBACK_WINDOW_TICKS:
            return order
        return None

    for action in actions:
        entity_id = action.get("entity_id")
        if entity_id is None:
            continue
        command_id = action["command_id"]

        if command_id in PRODUCTION_OPCODES or command_id in UPGRADE_OPCODES:
            orders_by_entity.setdefault(entity_id, []).append(action)
            continue

        if command_id == REINFORCE_OPCODE:
            last_reinforce_by_entity[entity_id] = action
            continue

        if command_id != CANCEL_QUEUE_OPCODE:
            continue

        orders = orders_by_entity.get(entity_id, [])
        last_order = recent(action, orders[-1] if orders else None)
        last_reinforce = recent(action, last_reinforce_by_entity.get(entity_id))
        if last_order is not None and last_reinforce is not None:
            latest = last_reinforce if last_reinforce["tick"] > last_order["tick"] else last_order
        else:
            latest = last_order if last_order is not None else last_reinforce

        index = action["object_id"] - 1
        target = orders[index] if 0 <= index < len(orders) else latest
        if target is None:
            continue
        target["cancelled"] = True
        target["cancel_tick"] = action["tick"]

    placed_by_player: dict[int, list[dict[str, Any]]] = {}
    cancelled_sites: set[tuple[int, int]] = set()

    for action in actions:
        command_id = action["command_id"]
        if command_id in BUILDING_OPCODES:
            placed_by_player.setdefault(action["player_id"], []).append(action)
            continue

        if command_id != CANCEL_CONSTRUCTION_OPCODE or action["object_id"] != 0:
            continue

        entity_id = action.get("entity_id")
        if entity_id is not None:
            site = (action["player_id"], entity_id)
            if site in cancelled_sites:
                continue
            cancelled_sites.add(site)

        placed = placed_by_player.get(action["player_id"])
        if not placed:
            continue
        target = placed[-1]
        if action["tick"] - target["tick"] > CONSTRUCTION_WINDOW_TICKS:
            continue

        placed.pop()
        target["cancelled"] = True
        target["cancel_tick"] = action["tick"]


def build_order(
    actions: list[dict[str, Any]],
    players: list[dict[str, Any]],
) -> dict[str, Any]:
    """Group order-producing actions into per-player chronological build orders.

    Only orders that create or improve something are included: unit production,
    building placement, upgrades, doctrine picks and special abilities. Movement
    and control orders are intentionally excluded. Orders removed by a cancel
    packet are kept in ``all_entries`` but excluded from ``entries``.
    """
    name_by_id = {p["id"]: p["name"] for p in players if p.get("id") is not None}

    all_entries: list[dict[str, Any]] = []
    for action in actions:
        label = _label_for(action)
        if label is None:
            continue
        command = action["command"]
        all_entries.append({
            "tick": action["tick"],
            "time_seconds": round(action["tick"] / 8.0, 2),
            "time_label": _format_tick(action["tick"]),
            "player_id": action["player_id"],
            "player_name": name_by_id.get(action["player_id"], f"Player {action['player_id']}"),
            "category": command["type"],
            "name": label,
            "known": bool(command.get("known", True)),
            "object_id": action["object_id"],
            "entity_id": action.get("entity_id"),
            "position": action.get("position"),
            "cancelled": bool(action.get("cancelled", False)),
            "cancel_tick": action.get("cancel_tick"),
        })

    entries = [entry for entry in all_entries if not entry["cancelled"]]

    by_player: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for entry in entries:
        by_player[entry["player_name"]].append(entry)

    return {
        "entries": entries,
        "all_entries": all_entries,
        "by_player": dict(by_player),
        "counts": dict(collections.Counter(e["category"] for e in entries)),
    }


def _format_tick(tick: int) -> str:
    """Format an engine tick as ``mm:ss``."""
    total_seconds = tick / 8.0
    minutes = int(total_seconds // 60)
    seconds = total_seconds - minutes * 60
    return f"{minutes:02d}:{seconds:05.2f}"


def command_stats(
    actions: list[dict[str, Any]],
    players: list[dict[str, Any]],
    duration_seconds: float,
) -> dict[str, Any]:
    """Commands-per-minute per player using the Replay Manager / C2A definition.

    Counts unique ``(tick, command_id, object_id)`` per player, stops at the
    player's first AI takeover, and excludes engine aura commands.
    """
    from coh_definitions import CPM_EXCLUDED_UNIT_COMMAND_IDS

    def is_takeover(action: dict[str, Any]) -> bool:
        return action["command_id"] == 0x6A and action["object_id"] == 0x4

    def is_excluded(action: dict[str, Any]) -> bool:
        if is_takeover(action):
            return True
        return (
            action["command_id"] == 0x37
            and action["object_id"] in CPM_EXCLUDED_UNIT_COMMAND_IDS
        )

    by_player: dict[int, list[dict[str, Any]]] = collections.defaultdict(list)
    for action in actions:
        by_player[action["player_id"]].append(action)

    result: dict[str, Any] = {}
    for player in players:
        player_id = player.get("id")
        if player_id is None:
            continue
        player_actions = by_player.get(player_id, [])
        takeover_index = next(
            (i for i, a in enumerate(player_actions) if is_takeover(a)), None
        )
        eligible = player_actions if takeover_index is None else player_actions[:takeover_index + 1]
        eligible = [a for a in eligible if not is_excluded(a)]

        keys = {(a["tick"], a["command_id"], a["object_id"]) for a in eligible}
        if takeover_index is not None:
            minutes = max(player_actions[takeover_index]["tick"] / 8.0 / 60.0, 1 / 60)
        else:
            minutes = max(duration_seconds / 60.0, 1 / 60)

        result[player["name"]] = {
            "player_id": player_id,
            "commands": len(keys),
            "minutes": round(minutes, 3),
            "cpm": round(len(keys) / minutes) if keys else 0,
            "ai_takeover_tick": (
                player_actions[takeover_index]["tick"] if takeover_index is not None else None
            ),
        }
    return result