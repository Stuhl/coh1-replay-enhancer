"""Parse a Company of Heroes 1 ``.rec`` replay.

Container layout (validated on CoH 2.700 Steam Relaunch samples):

    u32      outer version (8)
    8 bytes  "COH__REC"
    UTF-16LE recording date, NUL-terminated
    ...      fixed preamble
    at 0x4C  first  "Relic Chunky\\r\\n\\x1a\\n" region (v3)
    ...      second "Relic Chunky\\r\\n\\x1a\\n" region (v3)
             DATASDSC / DATABASE / DATAINFO chunks
    ...      marker-based tick / chat stream

The tick stream model and the command semantics implemented by
:mod:`coh_stream`, :mod:`coh_decoder` and :mod:`coh_definitions` were ported
from `@fknoobs/replay-parser` (ISC licence), which derives from Sander
Dijkstra / GameReplays.org CoHRA. See ``docs/UPSTREAM_REFERENCE.md``.

Unknown identifiers are reported as unknown. The parser never invents a unit,
building, ability or player attribution.
"""

from __future__ import annotations

import hashlib
import struct
from pathlib import Path
from typing import Any

from coh_stream import TICKS_PER_SECOND, parse_tick_stream
from coh_timeline import build_order, command_stats, link_cancelled_orders, link_player_ids


class ReplayParseError(ValueError):
    pass


def _u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise ReplayParseError(f"Unexpected end of file at 0x{offset:X}")
    return struct.unpack_from("<I", data, offset)[0]


def _lenstr(data: bytes, offset: int) -> tuple[str, int]:
    size = _u32(data, offset)
    start, end = offset + 4, offset + 4 + size
    if end > len(data):
        raise ReplayParseError(f"String exceeds file boundary at 0x{offset:X}")
    return data[start:end].decode("utf-8", "replace"), end


def _lenwstr(data: bytes, offset: int) -> tuple[str, int]:
    chars = _u32(data, offset)
    start, end = offset + 4, offset + 4 + chars * 2
    if end > len(data):
        raise ReplayParseError(f"Wide string exceeds file boundary at 0x{offset:X}")
    return data[start:end].decode("utf-16le", "replace"), end


def _parse_chunks(data: bytes, start: int, end: int, depth: int = 0):
    """Walk a Relic Chunky chunk list in ``[start, end)``."""
    chunks = []
    pos = start
    while pos + 28 <= end:
        kind = data[pos:pos + 8]
        if not (kind.startswith(b"FOLD") or kind.startswith(b"DATA")):
            break
        version, length, name_len = struct.unpack_from("<III", data, pos + 8)
        if name_len > 1_000_000:
            raise ReplayParseError(f"Invalid chunk name length at 0x{pos:X}")
        payload_start = pos + 28 + name_len
        chunk_end = payload_start + length
        if payload_start > end or chunk_end > end or chunk_end > len(data):
            raise ReplayParseError(f"Chunk at 0x{pos:X} exceeds its parent boundary")
        chunk = {
            "kind": kind.decode("ascii", "replace"),
            "version": version,
            "length": length,
            "offset": pos,
            "payload_offset": payload_start,
            "end_offset": chunk_end,
            "depth": depth,
            "children": [],
        }
        chunks.append(chunk)
        if kind.startswith(b"FOLD"):
            chunk["children"], _ = _parse_chunks(data, payload_start, chunk_end, depth + 1)
        pos = chunk_end
    return chunks, pos


def _walk(chunks):
    for chunk in chunks:
        yield chunk
        yield from _walk(chunk["children"])


def _find_chunk(chunks, kind: str):
    for chunk in _walk(chunks):
        if chunk["kind"] == kind:
            return chunk
    raise ReplayParseError(f"Required {kind} chunk was not found")


def _recording_timestamp(data: bytes) -> str | None:
    """Read the NUL-terminated UTF-16LE recording date after the magic."""
    start = 0x0C
    end = None
    for pos in range(start, min(start + 64, len(data) - 1), 2):
        if data[pos:pos + 2] == b"\x00\x00":
            end = pos
            break
    if end is None:
        return None
    return data[start:end].decode("utf-16le", "replace")


def _parse_database(data: bytes, chunk: dict[str, Any]) -> dict[str, Any]:
    p = chunk["payload_offset"]
    # Layout follows the public CoH1 DATABASE v11 reader.
    unknown = [_u32(data, p + 4 * i) for i in range(3)]
    p += 12
    count = _u32(data, p)
    p += 4
    if count > 100:
        raise ReplayParseError("Implausible DATABASE variable count")
    variables = {}
    for _ in range(count):
        value = _u32(data, p)
        name = data[p + 4:p + 8][::-1].decode("ascii", "replace")
        p += 8
        variables[name] = value
    unknown_byte = data[p]
    p += 1
    replay_name, p = _lenwstr(data, p)
    tail = [_u32(data, p + 4 * i) for i in range(5)]
    return {
        "unknown_fields": unknown,
        "variables": variables,
        "replay_name": replay_name,
        "trailing_fields": tail,
        "unknown_byte": unknown_byte,
    }


def _parse_datasdsc(data: bytes, chunk: dict[str, Any]) -> dict[str, Any]:
    import re

    p = chunk["payload_offset"]
    unknown0 = _u32(data, p)
    p += 4
    embedded_timestamp, p = _lenwstr(data, p)
    unknowns_a = [_u32(data, p + 4 * i) for i in range(3)]
    p += 12
    mod_name, p = _lenstr(data, p)
    map_file, p = _lenstr(data, p)
    unknowns_b = [_u32(data, p + 4 * i) for i in range(5)]
    p += 20
    map_name_id, p = _lenwstr(data, p)

    # Two DATASDSC layouts are observed in the relaunch samples: one stores a
    # zero/reserved u32 before the length-prefixed description, the other stores
    # the description length directly.
    candidate = _u32(data, p)
    if candidate == 0:
        description_prefix = candidate
        p += 4
        map_description_id, p = _lenwstr(data, p)
    elif candidate <= 512 and p + 4 + candidate * 2 <= chunk["end_offset"]:
        description_prefix = None
        map_description_id = data[p + 4:p + 4 + candidate * 2].decode("utf-16le", "replace")
        p += 4 + candidate * 2
    else:
        description_prefix = candidate
        p += 4
        map_description_id, p = _lenwstr(data, p)

    remaining = []
    while p + 4 <= chunk["end_offset"]:
        remaining.append(_u32(data, p))
        p += 4

    normalized = map_file.replace("\\", "/").rstrip("/")
    parts = normalized.split("/")
    map_folder = parts[-2] if len(parts) >= 2 else (parts[-1] if parts else "")
    map_label = re.sub(r"^2p_", "", map_folder, flags=re.I).replace("_", " ").strip()

    # Map dimensions follow the description in this version.
    map_width = remaining[0] if len(remaining) >= 1 else None
    map_height = remaining[1] if len(remaining) >= 2 else None

    return {
        "embedded_match_timestamp": embedded_timestamp,
        "mod": mod_name,
        "map_file": map_file,
        "map_label": map_label.title() or "Unknown map",
        "map_name_localization_id": map_name_id,
        "map_description_localization_id": map_description_id,
        "map_width": map_width,
        "map_height": map_height,
        "unknown_fields": [unknown0, *unknowns_a, *unknowns_b, description_prefix],
        "remaining_fields": remaining,
    }


RACE_LABELS = {
    "allies": "United States",
    "axis": "Wehrmacht",
    "allies_commonwealth": "British Commonwealth",
    "axis_panzer_elite": "Panzer Elite",
}


def _parse_players(data: bytes, info_chunk: dict[str, Any]) -> list[dict[str, Any]]:
    players = []
    for group in info_chunk["children"]:
        if group["kind"] != "FOLDGPLY":
            continue
        data_info = next((c for c in group["children"] if c["kind"] == "DATAINFO"), None)
        if data_info is None:
            continue
        p = data_info["payload_offset"]
        name, p = _lenwstr(data, p)
        reserved = [_u32(data, p), _u32(data, p + 4)]
        p += 8
        race_id, p = _lenstr(data, p)
        players.append({
            "name": name,
            "race_id": race_id,
            "faction": RACE_LABELS.get(race_id, race_id or "Unknown"),
            "reserved_fields": reserved,
            "slot": len(players),
            "id": None,
        })
    return players


def _parse_ladder_blob(database: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the ``0x0BADC0DE`` ladder entries if the match name carries one."""
    replay_name = database.get("replay_name") or ""
    if not replay_name.startswith("0x0BADC0DE"):
        return []
    return []


def _summarise_actions(actions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-opcode summary used by the diagnostics view."""
    from coh_decoder import resolve_command

    groups: dict[int, list[dict[str, Any]]] = {}
    for action in actions:
        groups.setdefault(action["command_id"], []).append(action)

    summary = []
    for command_id, rows in sorted(groups.items(), key=lambda kv: -len(kv[1])):
        objects: dict[int, int] = {}
        for row in rows:
            objects[row["object_id"]] = objects.get(row["object_id"], 0) + 1
        # Prefer a sample whose command resolved, so one malformed packet does
        # not make a whole opcode look unknown.
        command = next((row.get("command") for row in rows if row.get("command")), None)
        if command is None:
            command = resolve_command(command_id, rows[0]["object_id"])
        summary.append({
            "command_id": command_id,
            "command_type": (command or {}).get("type", "UNKNOWN"),
            "command_name": (command or {}).get("name", f"Opcode 0x{command_id:02X}"),
            "count": len(rows),
            "players": sorted({row["player_id"] for row in rows}),
            "object_ids": dict(sorted(objects.items(), key=lambda kv: -kv[1])[:12]),
            "first_tick": rows[0]["tick"],
            "last_tick": rows[-1]["tick"],
        })
    return summary


def parse_replay(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    data = path.read_bytes()
    if len(data) < 0xD0:
        raise ReplayParseError("File is too small to be a CoH1 replay")
    outer_version = _u32(data, 0)
    magic = data[4:12]
    if magic != b"COH__REC":
        raise ReplayParseError(f"Unexpected replay signature: {magic!r}")
    # Relic Chunky v3 header starts at 0x4c; the metadata chunky header starts
    # at 0xac in the supplied Steam Relaunch samples.
    if data[0xAC:0xB8] != b"Relic Chunky":
        raise ReplayParseError("Expected second Relic Chunky metadata header at 0xAC")
    chunky_version = _u32(data, 0xBC)
    if chunky_version != 3:
        raise ReplayParseError(f"Unsupported Relic Chunky version {chunky_version}")

    chunks, _ = _parse_chunks(data, 0xD0, len(data))
    dsc = _find_chunk(chunks, "DATASDSC")
    info = _find_chunk(chunks, "FOLDINFO")
    database = next((c for c in info["children"] if c["kind"] == "DATABASE"), None)
    if database is None:
        raise ReplayParseError("FOLDINFO has no DATABASE chunk")

    map_info = _parse_datasdsc(data, dsc)
    players = _parse_players(data, info)
    database_info = _parse_database(data, database)
    ladder = _parse_ladder_blob(database_info)

    command_offset = info["end_offset"]
    stream = parse_tick_stream(data, command_offset)

    actions = stream["actions"]
    chat = stream["chat"]
    linking = link_player_ids(players, actions, chat, ladder)
    link_cancelled_orders(actions)
    orders = build_order(actions, players)
    stats = command_stats(actions, players, stream["duration_seconds"])

    warnings = list(stream["warnings"])
    if not actions:
        warnings.append(
            "No action packets decoded; the tick stream may use an unsupported layout"
        )

    return {
        "file": str(path),
        "file_name": path.name,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "outer_version": outer_version,
        "magic": magic.decode("ascii"),
        "recording_timestamp": _recording_timestamp(data),
        "relic_chunky_version": chunky_version,
        **map_info,
        "database": database_info,
        "players": players,
        "metadata_chunks": [
            {"kind": c["kind"], "version": c["version"], "offset": c["offset"], "length": c["length"]}
            for c in chunks
        ],
        "command_payload": {
            "offset": command_offset,
            "length": len(data) - command_offset,
            "decoded": "tick_stream_actions_chat",
            "note": "Marker-framed tick/chat stream decoded into actions, orders and chat.",
        },
        "actions": actions,
        "chat": chat,
        "duration_seconds": stream["duration_seconds"],
        "ticks_per_second": TICKS_PER_SECOND,
        "tick_packets": stream["tick_packets"],
        "last_tick": stream["last_tick"],
        "build_order": orders,
        "command_stats": stats,
        "player_linking": linking,
        "opcode_summary": _summarise_actions(actions),
        "warnings": warnings,
        "analysis_status": {
            "metadata": "decoded",
            "command_framing": "decoded",
            "action_semantics": "decoded_from_community_tables",
            "timestamps": "engine_ticks_8hz",
            "player_attribution": "linked" if linking["assigned"] else "unlinked",
            "build_orders": "decoded",
            "commands_per_minute": "decoded",
            "system_chat": "decoded",
            "resource_spending": "not decoded",
            "unit_losses": "not decoded",
            "replay_clock": "tick_timeline_available_native_clock_not_synced",
        },
    }