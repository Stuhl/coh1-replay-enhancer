"""Estimated resource spending from decoded orders.

The replay records *orders*, not a resource ledger. There is no income figure, no
balance, and no completion event in the file. So this module does the only honest
thing available: it prices the orders that were issued, using a community cost
table, and reports the result as an **estimate** with explicit accounting.

Three numbers are kept separate, because conflating them is how replay analysers
end up lying:

``gross``
    Every order issued, priced. Includes orders that were later cancelled.

``cancelled``
    Orders matched to a cancel packet (``0x35`` cancel-queue, ``0x2F``
    cancel-construction). Their cost is subtracted.

``net``
    ``gross - cancelled``. This is the best available proxy for "resources
    committed to things the player kept".

None of these is "resources earned". Income is not modelled.

Cost data is community-sourced and versioned. Every number carries the table
version so a stale table is visible rather than silently wrong.
"""

from __future__ import annotations

import collections
import json
from pathlib import Path
from typing import Any

#: Bumped whenever the cost table changes materially.
COST_TABLE_VERSION = "1"

#: Resource kinds, in the order they are reported.
RESOURCES = ("manpower", "munitions", "fuel")

#: Opcodes that place an order with a cost.
COSTED_CATEGORIES = frozenset({"UNIT", "BUILDING", "UPGRADE", "SPECIAL_ABILITY"})

#: Cancel opcodes.
CANCEL_QUEUE_OPCODE = 0x35
CANCEL_CONSTRUCTION_OPCODE = 0x2F

#: Default cost table. Values are ``(manpower, munitions, fuel)``.
#:
#: These are community figures for CoH 1.x/2.700 balance and are deliberately
#: conservative: where a cost is uncertain the entry is omitted rather than
#: guessed, and the order is then reported as "unpriced" instead of free.
DEFAULT_COSTS: dict[str, dict[str, tuple[int, int, int]]] = {
    "UNIT": {
        # United States
        "Engineers": (140, 0, 0),
        "Riflemen": (270, 0, 0),
        "Jeep": (220, 0, 0),
        "Heavy Machine Gun Team": (240, 0, 0),
        "Mortar Team": (300, 0, 0),
        "Sniper": (340, 0, 0),
        "M1 57mm Anti-Tank Gun": (280, 0, 0),
        "M3 Halftrack": (240, 0, 25),
        "M8 Armored Car": (220, 0, 30),
        "M4 Sherman": (340, 0, 90),
        "M10 Tank Destroyer": (300, 0, 90),
        "M18 Hellcat": (300, 0, 90),
        "M26 Pershing Heavy Tank": (600, 0, 160),
        "Captain": (0, 0, 0),
        "Lieutenant": (0, 0, 0),
        # Wehrmacht
        "Pioneers": (120, 0, 0),
        "Volksgrenadiers": (280, 0, 0),
        "Grenadiers": (300, 0, 0),
        "MG42 Heavy Machine Gun": (240, 0, 0),
        "Gr. 34 8cm Mortar Team": (300, 0, 0),
        "Sniper (Wehrmacht)": (340, 0, 0),
        "Pak 38 50mm Anti-Tank Gun": (280, 0, 0),
        "Sdkfz 251 Halftrack": (240, 0, 25),
        "Sdkfz 234 Armored Car": (220, 0, 30),
        "Panzer IV": (340, 0, 90),
        "Stug IV": (300, 0, 90),
        "Panther": (600, 0, 160),
        "Officer": (0, 0, 0),
        # British Commonwealth
        "Infantry Section": (270, 0, 0),
        "Sappers": (140, 0, 0),
        "Bren Carrier": (220, 0, 0),
        "Stuart Light Tank": (220, 0, 30),
        "Staghound Armoured Car": (220, 0, 30),
        "Cromwell": (340, 0, 90),
        "Sherman Firefly": (340, 0, 90),
        "Kangaroo Carrier": (240, 0, 25),
        # Panzer Elite
        "Panzer Grenadiers": (300, 0, 0),
        "Assault Grenadier Heavy Infantry": (300, 0, 0),
        "Tank Buster Heavy Infantry": (300, 0, 0),
        "Scout Car": (220, 0, 0),
        "Armored Car": (220, 0, 30),
        "Infantry Halftrack": (240, 0, 25),
        "Mortar Halftrack": (300, 0, 25),
        "Marder III Tank Hunter": (300, 0, 90),
        "Hotchkiss Light Tank": (220, 0, 30),
    },
    "BUILDING": {
        "Barracks": (240, 0, 0),
        "Weapons Support Center": (240, 0, 0),
        "Motor Pool": (240, 0, 45),
        "Tank Depot": (240, 0, 90),
        "Supply Yard": (240, 0, 0),
        "Medic Station": (240, 0, 0),
        "Triage Center": (240, 0, 0),
        "Observation Post": (0, 0, 0),
        "Machine Gun Emplacement": (240, 0, 0),
        "Wehrmacht Quarters": (240, 0, 0),
        "Krieg Barracks": (240, 0, 0),
        "Sturm Armory": (240, 0, 45),
        "Panzer Command": (240, 0, 90),
        "Kampfkraft Centre": (240, 0, 0),
        "Kampfgruppe Kompanie": (240, 0, 0),
        "Logistik Kompanie": (240, 0, 0),
        "Panzer-Support Kommand": (240, 0, 45),
        "Panzer-Jäger Kommand": (240, 0, 45),
        "Bunker": (0, 0, 0),
        "Sandbags(Engineers)": (0, 0, 0),
        "Barbed Wire": (0, 0, 0),
        "Tank Traps": (0, 0, 0),
        "Mines": (0, 25, 0),
        "Mines(Sappers)": (0, 25, 0),
        "Mines(Riflemen)": (0, 25, 0),
        "Teller Mines": (0, 25, 0),
        "25 Pounder Howitzer Gun": (240, 0, 0),
        "Bofors 40mm Cannon": (240, 0, 0),
        "17 Pounder AT Gun": (240, 0, 0),
        "Vickers Machine Gun Emplacement": (240, 0, 0),
        "Casualty Clearing Station": (240, 0, 0),
        "Slit Trench": (0, 0, 0),
        "88mm Flak 36 AT/AA": (240, 0, 45),
    },
    "UPGRADE": {
        "Become Mobile": (0, 0, 0),
        "Level 1 Production": (0, 0, 0),
        "Level 2 Production": (0, 0, 0),
        "M1918 Browning Automatic Rifle (BAR)": (0, 60, 0),
        "M2 Flamethrower": (0, 50, 0),
        "Sticky Bombs": (0, 35, 0),
        "Mk2 Grenades": (0, 25, 0),
        "Demolitions": (0, 50, 0),
        "M1A1C 76mm Gun": (0, 0, 60),
        "Armor Skirts": (0, 0, 30),
        "M2HB .50 cal Machine Gun": (0, 50, 0),
        "Thompson SMG": (0, 40, 0),
        "RPzB 54 Panzerschreck": (0, 50, 0),
        "MP40 Sub-Machine Gun": (0, 40, 0),
        "MP44 Sturmgewehr (Assault Rifles)": (0, 60, 0),
        "MG42 Light Machine Gun": (0, 50, 0),
        "Bren Light Machine Gun": (0, 50, 0),
        "PIAT": (0, 45, 0),
        "Rifle Grenades": (0, 25, 0),
        "Veteran Infantry": (0, 0, 0),
        "Crack Infantry": (0, 0, 0),
        "Elite Infantry": (0, 0, 0),
        "Veteran Tanks": (0, 0, 0),
        "Crack Tanks": (0, 0, 0),
        "Elite Tanks": (0, 0, 0),
        "Secured Resourcing": (0, 0, 0),
        "Expert Engineers": (0, 0, 0),
        "Tank Crew Commander": (0, 0, 0),
        "Convert to MMG Carrier (BC)": (0, 25, 0),
        "Escalate to Skirmish Phase": (0, 0, 0),
        "Escalate to Assault Phase": (0, 0, 0),
        "Escalate to Battle Phase": (0, 0, 0),
    },
    "SPECIAL_ABILITY": {
        "Bombing Run": (0, 150, 0),
        "Strafing Run": (0, 100, 0),
        "Air Reconnaissance": (0, 50, 0),
        "Paratroopers": (0, 0, 0),
        "Supply Drops": (0, 50, 0),
        "Call in Rangers": (0, 0, 0),
        "Call in King Tiger": (0, 0, 0),
        "V1 Rocket Attack": (0, 250, 0),
        "Firestorm": (0, 150, 0),
        "Propaganda War": (0, 150, 0),
        "Sector Artillery": (0, 150, 0),
        "Registered Artillery": (0, 150, 0),
        "Manpower Blitz": (0, 0, 0),
        "Inspired Assault": (0, 0, 0),
        "For the Fatherland": (0, 0, 0),
        "Blitzkrieg": (0, 0, 0),
        "Allied War Machine": (0, 0, 0),
    },
}


def _cost_table_path() -> Path:
    return Path(__file__).resolve().parent / "costs.json"


def load_cost_table(path: Path | None = None) -> dict[str, Any]:
    """Load the cost table, falling back to the built-in defaults.

    A user-editable ``costs.json`` next to this module overrides the defaults, so
    balance changes can be corrected without touching code.
    """
    target = path or _cost_table_path()
    table: dict[str, Any] = {
        "version": COST_TABLE_VERSION,
        "source": "built-in community estimates",
        "costs": {category: dict(entries) for category, entries in DEFAULT_COSTS.items()},
    }
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return table
        if isinstance(loaded, dict) and isinstance(loaded.get("costs"), dict):
            table["version"] = str(loaded.get("version", COST_TABLE_VERSION))
            table["source"] = str(loaded.get("source", "costs.json"))
            merged = {category: dict(entries) for category, entries in DEFAULT_COSTS.items()}
            for category, entries in loaded["costs"].items():
                if not isinstance(entries, dict):
                    continue
                bucket = merged.setdefault(category, {})
                for name, value in entries.items():
                    if isinstance(value, (list, tuple)) and len(value) == 3:
                        bucket[name] = tuple(int(v) for v in value)
            table["costs"] = merged
    return table


def _lookup(table: dict[str, Any], category: str, name: str) -> tuple[int, int, int] | None:
    entries = table["costs"].get(category)
    if not entries:
        return None
    value = entries.get(name)
    if value is None:
        return None
    return tuple(value)  # type: ignore[return-value]


def _cancelled_order_keys(actions: list[dict[str, Any]]) -> set[tuple[int, int]]:
    """Identify orders that were cancelled.

    A cancel packet names the queue owner (``entity_id``) and the 1-based order
    index on that queue. The replay does not carry a direct pointer to the
    cancelled order, so this returns the set of ``(player_id, tick)`` pairs that
    are *known* to be cancels, and the caller excludes the most recent matching
    order on the same entity.

    Returns a set of ``(entity_id, order_index)`` keys.
    """
    keys: set[tuple[int, int]] = set()
    for action in actions:
        if action["command_id"] not in (CANCEL_QUEUE_OPCODE, CANCEL_CONSTRUCTION_OPCODE):
            continue
        entity_id = action.get("entity_id")
        if entity_id is None:
            continue
        keys.add((int(entity_id), int(action["object_id"])))
    return keys


def estimate(
    replay: dict[str, Any],
    table: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Price the orders in a replay and return an explicit estimate.

    The result separates ``gross``, ``cancelled`` and ``net`` per player and per
    resource, and lists every order that could not be priced so the estimate's
    coverage is visible.
    """
    table = table or load_cost_table()
    build_order = replay.get("build_order", {})
    # Cancelled orders are excluded from ``entries`` but kept in
    # ``all_entries`` so gross/cancelled/net stay accurate.
    entries = build_order.get("all_entries", build_order.get("entries", []))
    actions = replay.get("actions", [])
    players = replay.get("players", [])

    cancel_keys = _cancelled_order_keys(actions)

    per_player: dict[str, dict[str, Any]] = {}
    for player in players:
        per_player[player["name"]] = {
            "player_id": player.get("id"),
            "faction": player.get("faction"),
            "gross": collections.Counter(),
            "cancelled": collections.Counter(),
            "net": collections.Counter(),
            "orders_priced": 0,
            "orders_unpriced": 0,
            "unpriced_names": collections.Counter(),
            "cancelled_orders": [],
        }

    totals = {
        "gross": collections.Counter({r: 0 for r in RESOURCES}),
        "cancelled": collections.Counter({r: 0 for r in RESOURCES}),
        "net": collections.Counter({r: 0 for r in RESOURCES}),
    }
    unpriced: collections.Counter = collections.Counter()

    for entry in entries:
        category = entry["category"]
        if category not in COSTED_CATEGORIES:
            continue
        player_row = per_player.get(entry["player_name"])
        if player_row is None:
            continue

        cost = _lookup(table, category, entry["name"])
        if cost is None:
            player_row["orders_unpriced"] += 1
            player_row["unpriced_names"][entry["name"]] += 1
            unpriced[f"{category}: {entry['name']}"] += 1
            continue

        player_row["orders_priced"] += 1
        for resource, amount in zip(RESOURCES, cost):
            if amount:
                player_row["gross"][resource] += amount
                totals["gross"][resource] += amount

        # A cancel is matched by entity + order index when the replay exposes
        # them; otherwise the order is treated as kept. Orders already linked
        # by ``link_cancelled_orders`` carry ``cancelled`` directly.
        entity_id = entry.get("entity_id")
        if entry.get("cancelled") or (
            entity_id is not None and (int(entity_id), 1) in cancel_keys
        ):
            player_row["cancelled_orders"].append({
                "time_label": entry["time_label"],
                "name": entry["name"],
                "category": category,
            })
            for resource, amount in zip(RESOURCES, cost):
                if amount:
                    player_row["cancelled"][resource] += amount
                    totals["cancelled"][resource] += amount

    for player_row in per_player.values():
        for resource in RESOURCES:
            player_row["net"][resource] = (
                player_row["gross"][resource] - player_row["cancelled"][resource]
            )
    for resource in RESOURCES:
        totals["net"][resource] = totals["gross"][resource] - totals["cancelled"][resource]

    players_out = []
    for name, row in per_player.items():
        players_out.append({
            "name": name,
            "faction": row["faction"],
            "gross": {r: row["gross"][r] for r in RESOURCES},
            "cancelled": {r: row["cancelled"][r] for r in RESOURCES},
            "net": {r: row["net"][r] for r in RESOURCES},
            "orders_priced": row["orders_priced"],
            "orders_unpriced": row["orders_unpriced"],
            "unpriced_names": dict(row["unpriced_names"].most_common(10)),
            "cancelled_orders": row["cancelled_orders"],
        })

    priced = sum(p["orders_priced"] for p in players_out)
    total_orders = priced + sum(p["orders_unpriced"] for p in players_out)
    coverage = (priced / total_orders) if total_orders else 0.0

    return {
        "table_version": table["version"],
        "table_source": table["source"],
        "resources": list(RESOURCES),
        "totals": {
            "gross": {r: totals["gross"][r] for r in RESOURCES},
            "cancelled": {r: totals["cancelled"][r] for r in RESOURCES},
            "net": {r: totals["net"][r] for r in RESOURCES},
        },
        "players": players_out,
        "unpriced": dict(unpriced.most_common(20)),
        "coverage": round(coverage, 3),
        "orders_priced": priced,
        "orders_unpriced": total_orders - priced,
        "limits": [
            "Estimated from issued orders, not from a resource ledger.",
            "Income is not modelled; these are spending estimates, not balances.",
            "Cancelled orders are only detected when the replay exposes the "
            "queue owner and order index.",
            "Unpriced orders are excluded from totals, not counted as free.",
        ],
    }


def format_estimate(estimate_result: dict[str, Any]) -> str:
    """Render an estimate as plain text for the diagnostics view."""
    lines = [
        f"Cost table v{estimate_result['table_version']} ({estimate_result['table_source']})",
        f"Coverage: {estimate_result['coverage'] * 100:.1f}% "
        f"({estimate_result['orders_priced']} priced, "
        f"{estimate_result['orders_unpriced']} unpriced)",
        "",
        f"{'PLAYER':<24}{'MANPOWER':>12}{'MUNITIONS':>12}{'FUEL':>10}",
        "-" * 60,
    ]
    for player in estimate_result["players"]:
        net = player["net"]
        lines.append(
            f"{player['name'][:23]:<24}{net['manpower']:>12,}"
            f"{net['munitions']:>12,}{net['fuel']:>10,}"
        )
    totals = estimate_result["totals"]["net"]
    lines.append("-" * 60)
    lines.append(
        f"{'TOTAL (net)':<24}{totals['manpower']:>12,}"
        f"{totals['munitions']:>12,}{totals['fuel']:>10,}"
    )
    if estimate_result["unpriced"]:
        lines.append("")
        lines.append("Unpriced orders (excluded from totals):")
        for name, count in estimate_result["unpriced"].items():
            lines.append(f"  {count:>3}x {name}")
    lines.append("")
    for limit in estimate_result["limits"]:
        lines.append(f"  - {limit}")
    return "\n".join(lines)