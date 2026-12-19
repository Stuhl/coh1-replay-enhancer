"""Decode Company of Heroes 1 command packets into semantic actions.

The byte layout implemented here is the one used by the CoH1 tick stream:

    [u16 packet_length][u8 ?][u8 command_id][u16 player_id][...][object_id]

`object_id` sits at payload offset 14 for simple packets. Multi-entity packets
begin with `0x40 | entity_count` at offset 8, followed by `entity_count`
little-endian u32 entity handles; the count/size/object_id triplet then follows
and a trailing `0xff` means object_id 0.

Structure and command rules are ported from @fknoobs/replay-parser
(`src/actions/decode.ts`, ISC licence), which derives from Sander Dijkstra /
GameReplays.org CoHRA. See docs/UPSTREAM_REFERENCE.md.
"""

from __future__ import annotations

import struct
from typing import Any

from coh_definitions import (
    COMMANDS_WITHOUT_POSITION,
    DYNAMIC_BY_COMMAND_ID,
    ENTITY_OPCODES,
    FALLBACK_LABEL,
    TABLES,
)

# --- Opcodes with dedicated behaviour ----------------------------------------

REINFORCE_OPCODE = 0x33
CANCEL_QUEUE_OPCODE = 0x35
CANCEL_CONSTRUCTION_OPCODE = 0x2F
CAPTURE_OPCODE = 0x31

#: Byte offset of the strategic point entity ID inside a capture packet.
#: Verified against CoH 2.700 replays: 22-byte packets, u32 at +18, never zero,
#: 21 distinct values per 2-player map, stable across recaptures.
CAPTURE_POINT_OFFSET = 18

#: Declared payload size of a Commonwealth placed-production order (`0x52`).
PLACED_PRODUCTION_SIZE = 0x28
#: Byte offset of the squad blueprint inside that placed-production payload.
PLACED_PRODUCTION_SQUAD = 32

#: Valid world coordinates stay inside this magnitude on every shipped map.
MAX_COORD = 2048.0


def _u16(data: bytes, offset: int) -> int:
    return data[offset] | (data[offset + 1] << 8)


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def resolve_command(command_id: int, object_id: int) -> dict[str, str] | None:
    """Resolve a command label from the opcode and its object ID.

    Returns ``None`` when the opcode is not recognised at all. When the opcode
    is known but the object ID is not in the table, the name is reported as
    ``Unknown <category>`` rather than guessed.
    """
    dynamic = DYNAMIC_BY_COMMAND_ID.get(command_id)
    if dynamic is not None:
        table_name, command_type = dynamic
        name = TABLES[table_name].get(object_id)
        return {
            "type": command_type,
            "name": name or FALLBACK_LABEL[command_type],
            "known": name is not None,
        }
    return _resolve_static_command(command_id, object_id)


def _resolve_static_command(command_id: int, object_id: int) -> dict[str, str] | None:
    """Resolve opcode-only commands (move, capture, retreat, halt, ...)."""

    def cmd(c_type: str, name: str, description: str) -> dict[str, str]:
        return {"type": c_type, "name": name, "description": description, "known": True}

    if command_id == 0x2D:
        # 0x2 = move to a position, 0x4 = move to / interact with an entity.
        if object_id in (0x2, 0x4):
            return cmd("MOVE_COMMAND", "Move", "Ordered a unit to move")
    elif command_id == 0x31:
        return cmd("CAPTURE_COMMAND", "Capture", "Ordered a unit to capture a point")
    elif command_id == 0x0F:
        # 0x3 is a rally point placed on a capture point.
        if object_id in (0x2, 0x3):
            return cmd("RALLY_POINT_COMMAND", "Rally Point", "Set a rally point")
    elif command_id == 0x2E:
        if object_id == 0x0:
            return cmd("HALT_COMMAND", "Halt", "Ordered a unit to halt")
    elif command_id == 0x36:
        if object_id == 0x2:
            return cmd("ATTACK_MOVE_COMMAND", "Attack Move", "Ordered a unit to attack move")
    elif command_id == 0x32:
        # Ground attack. The reference tables gate this on object IDs 2 and 4,
        # but CoH 2.700 emits 0x32 with object ID 3 as well, so the opcode is
        # treated as ground attack unconditionally.
        return cmd("GROUND_ATTACK_COMMAND", "Ground Attack", "Ordered a unit to ground attack")
    elif command_id == 0x3F:
        if object_id == 0x0:
            return cmd("RETREAT_COMMAND", "Retreat", "Ordered a unit to retreat")
    elif command_id == 0x3A:
        if object_id == 0x3:
            return cmd(
                "GET_IN_STRUCTURE_COMMAND",
                "Get In Structure",
                "Ordered a unit to get in structure",
            )
    elif command_id == 0x19:
        # Leave structure. 2.700 emits object ID 2 here as well as 0.
        return cmd(
            "GET_OUT_OF_STRUCTURE_COMMAND",
            "Get Out Of Structure",
            "Ordered a unit to get out of structure",
        )
    elif command_id == REINFORCE_OPCODE:
        name = TABLES["UNITS"].get(object_id, "Squad")
        return cmd("REINFORCE", name, f"Reinforced {name}")
    elif command_id == CANCEL_QUEUE_OPCODE:
        return cmd("CANCEL_QUEUE", "Cancel order", "Cancelled a queued order")
    elif command_id == CANCEL_CONSTRUCTION_OPCODE:
        if object_id == 0x0:
            return cmd(
                "CANCEL_CONSTRUCTION",
                "Cancel construction",
                "Cancelled a building under construction",
            )
    elif command_id == 0x6A:
        if object_id == 0x4:
            return cmd("AI_TAKEOVER", "AI Takeover", "Player has been taken over by AI")
    return None


def extract_object_id(data: bytes, command_id: int, packet_length: int) -> int:
    """Resolve the action subtype / object ID from a command packet."""
    length = min(len(data), packet_length)
    if length < 15:
        return 0

    object_offset = 14

    # Multi-entity packets: 0x40 | count at offset 8, then count u32 handles.
    if length > 8 and (data[8] & 0xF0) == 0x40:
        entity_count = data[8] & 0x0F
        after_entities = 9 + entity_count * 4
        if after_entities >= length:
            return 0
        if data[after_entities] == 0xFF:
            return 0  # trailing 0xff means object ID 0 (halt / retreat)
        object_offset = after_entities + 2

    # Capture packets store the object ID as a single byte.
    if command_id == 0x31:
        return data[object_offset] if object_offset < length else 0

    # Commonwealth command trucks are ordered at a spot to drive to and set
    # up: a 40-byte payload of subtype, position, a u32, facing, then the
    # squad blueprint.
    if (
        command_id == 0x52
        and data[object_offset - 1] == PLACED_PRODUCTION_SIZE
        and object_offset + PLACED_PRODUCTION_SQUAD + 4 <= length
    ):
        return _u32(data, object_offset + PLACED_PRODUCTION_SQUAD)

    if object_offset + 4 <= length:
        return _u32(data, object_offset)
    return data[object_offset] if object_offset < length else 0


def extract_entity_id(data: bytes, packet_length: int) -> int | None:
    """Read the first entity handle of a command packet, if present."""
    length = min(len(data), packet_length)
    offset = 9 if length > 8 and (data[8] & 0xF0) == 0x40 else 8
    if offset + 4 > length:
        return None
    return _u32(data, offset)


def _is_valid_coord(value: float) -> bool:
    if value != value or value in (float("inf"), float("-inf")):
        return False
    magnitude = abs(value)
    if magnitude > MAX_COORD:
        return False
    if 0.0 < magnitude < 0.01:
        return False
    return True


def extract_position(data: bytes, packet_length: int) -> dict[str, float] | None:
    """Scan a command packet for a plausible world-space ``{x, y, z}`` triple.

    Prefers offsets after the typical object-ID triplet, then falls back to a
    full scan. Non-finite, out-of-range and near-zero triples are rejected.
    """
    length = min(len(data), packet_length)
    if length < 12:
        return None

    def try_at(offset: int) -> dict[str, float] | None:
        try:
            x, y, z = struct.unpack_from("<fff", data, offset)
        except struct.error:
            return None
        if not (_is_valid_coord(x) and _is_valid_coord(y) and _is_valid_coord(z)):
            return None
        if abs(x) > 0.01 or abs(y) > 0.01 or abs(z) > 0.01:
            return {"x": x, "y": y, "z": z}
        return None

    preferred_start = min(18, max(0, length - 12))
    for offset in range(preferred_start, length - 12 + 1):
        hit = try_at(offset)
        if hit is not None:
            return hit
    for offset in range(0, preferred_start):
        hit = try_at(offset)
        if hit is not None:
            return hit
    return None


def decode_action(
    tick: int,
    data: bytes,
    absolute_offset: int,
    packet_length: int,
) -> dict[str, Any]:
    """Decode one raw action packet into a lean action dictionary."""
    command_id = data[2] if packet_length >= 3 else 0
    player_id = _u16(data, 4) if packet_length >= 6 else 0
    object_id = extract_object_id(data, command_id, packet_length)

    command = resolve_command(command_id, object_id)
    position = None
    if command is None or command["type"] not in COMMANDS_WITHOUT_POSITION:
        position = extract_position(data, packet_length)

    action: dict[str, Any] = {
        "tick": tick,
        "player_id": player_id,
        "command_id": command_id,
        "object_id": object_id,
        "offset": absolute_offset,
        "packet_length": packet_length,
        "command": command,
        "position": position,
    }
    if command_id in ENTITY_OPCODES:
        action["entity_id"] = extract_entity_id(data, packet_length)
    if command_id == CAPTURE_OPCODE:
        # Multi-entity capture packets (0x40|count at offset 8) store the point
        # ID after the entity handles, not at the fixed offset 18.
        point_offset = CAPTURE_POINT_OFFSET
        if packet_length > 8 and (data[8] & 0xF0) == 0x40:
            point_offset = 9 + (data[8] & 0x0F) * 4 + 6
        if packet_length >= point_offset + 4:
            action["point_id"] = _u32(data, point_offset)
        # Flag bit 7 marks a capture still in progress; only a completed
        # capture (bit 7 clear) changes point ownership.
        action["capture_complete"] = packet_length < 4 or (data[3] & 0x80) == 0
    return action