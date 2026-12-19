"""Demux the Company of Heroes 1 tick/chat stream.

After the two Relic Chunky header regions the body is a marker-based stream:

    marker = u32
      0 -> tick packet : [u32 length][tick data]
      1 -> chat message: [u32 length][message data]
      other            -> skipped without aborting (older / unknown format)

Tick data layout:

    u32 tick_id            (engine tick counter, 8 ticks = 1 second)
    u32 seconds
    u32 microseconds
    u32 bundle_count
    per bundle:
        12 bytes of bundle header
        u32 action_block_size
        1 byte (0)
        action packets, each [u16 packet_length][packet bytes]

Ported from @fknoobs/replay-parser `src/ticks/demux.ts` (ISC licence).
See docs/UPSTREAM_REFERENCE.md.
"""

from __future__ import annotations

import struct
from typing import Any

from coh_decoder import decode_action

#: Engine simulation rate. Ticks are 1/8 second.
TICKS_PER_SECOND = 8

#: Guard rails against corrupted length fields.
_MAX_TICK_LENGTH = 10_000_000
_MAX_ACTION_LENGTH = 1000
_MAX_ACTION_BLOCK = 65536
_MAX_ACTIONS_PER_BLOCK = 10_000


def _u32(data: bytes, offset: int) -> int:
    return struct.unpack_from("<I", data, offset)[0]


def _u16(data: bytes, offset: int) -> int:
    return data[offset] | (data[offset + 1] << 8)


def parse_actions_in_block(
    tick: int,
    block: bytes,
    start: int,
    end: int,
    absolute_base: int,
) -> list[dict[str, Any]]:
    """Decode the length-prefixed action packets inside one action block."""
    actions: list[dict[str, Any]] = []
    index = start
    count = 0
    while index + 2 <= end and index + 2 <= len(block) and count < _MAX_ACTIONS_PER_BLOCK:
        action_length = _u16(block, index)
        if action_length <= 0 or action_length > _MAX_ACTION_LENGTH:
            break
        if index + action_length > end or index + action_length > len(block):
            break
        actions.append(
            decode_action(
                tick,
                block[index:index + action_length],
                absolute_base + index,
                action_length,
            )
        )
        index += action_length
        count += 1
    return actions


def parse_tick(tick_data: bytes, absolute_base: int) -> list[dict[str, Any]]:
    """Decode every action in a single tick packet."""
    if len(tick_data) < 16:
        return []

    tick_id = _u32(tick_data, 0)
    if tick_id >= 4_000_000_000:
        # Sentinel value: derive the tick from packet order instead.
        tick_id = -1
    bundle_count = _u32(tick_data, 12)

    actions: list[dict[str, Any]] = []
    offset = 16
    for _ in range(bundle_count):
        if offset + 12 > len(tick_data):
            break
        offset += 12

        if offset + 4 > len(tick_data):
            break
        action_block_size = _u32(tick_data, offset)
        offset += 4

        if 0 < action_block_size < _MAX_ACTION_BLOCK:
            offset += 1
            action_end = offset + action_block_size
            if action_end > len(tick_data):
                break
            actions.extend(
                parse_actions_in_block(tick_id, tick_data, offset, action_end, absolute_base)
            )
            offset = action_end
        else:
            offset += 1
    return actions


def _read_utf16(payload: bytes, offset: int, chars: int) -> str:
    start, end = offset, offset + chars * 2
    return payload[start:end].decode("utf-16le", "replace").rstrip("\x00")


def _plausible_text(text: str) -> bool:
    if not text.strip():
        return False
    printable = sum(1 for ch in text if ch.isprintable())
    return printable / max(1, len(text)) > 0.85


def parse_message(payload: bytes, tick: int) -> dict[str, Any] | None:
    """Decode one chat record.

    CoH 2.700 layout (validated on supplied replays)::

        +0  u32  record type (1)
        +4  u32  record length       (payload length - 8)
        +8  u32  0
        +12 u32  0
        +16 u32  ? (2)
        +20 u32  ? (2)
        +24 u32  sender name length in UTF-16 chars (0 = system message)
        +28 ...  sender name, then a u16 sender ID
        ...      6 bytes, u32 recipient, then a length-prefixed UTF-16 message

    Older layouts place a length prefix at +0 and gate on a non-zero value at
    +12; both are attempted so the parser tolerates either.
    """
    size = len(payload)

    def attempt(name_offset: int) -> dict[str, Any] | None:
        pos = name_offset
        if pos + 4 > size:
            return None
        name_chars = _u32(payload, pos)
        pos += 4
        if name_chars > 256:
            return None
        if name_chars > 0:
            if pos + name_chars * 2 + 2 > size:
                return None
            sender = _read_utf16(payload, pos, name_chars)
            pos += name_chars * 2
            player_id = _u16(payload, pos)
            pos += 2
        else:
            sender = "System"
            player_id = 0
            if pos + 2 <= size:
                pos += 2

        if pos + 10 > size:
            return None
        pos += 6
        recipient = _u32(payload, pos)
        pos += 4

        if pos + 4 > size:
            return None
        text_chars = _u32(payload, pos)
        pos += 4
        if text_chars > 2048 or pos + text_chars * 2 > size:
            return None
        content = _read_utf16(payload, pos, text_chars)
        if not _plausible_text(content):
            return None

        readable_sender = sender if sender == "System" or _plausible_text(sender) else "System"
        return {
            "tick": tick,
            "sender": readable_sender,
            "player_id": player_id,
            "recipient": recipient,
            "content": content,
        }

    # 2.700 layout first, then the older gated layout.
    if size >= 28 and _u32(payload, 0) == 1:
        # System messages store the message length at +24 with no sender
        # record, so they are handled before the sender-first layout.
        text_chars = _u32(payload, 24)
        if 0 < text_chars <= 2048 and 28 + text_chars * 2 == size:
            content = _read_utf16(payload, 28, text_chars)
            if _plausible_text(content):
                return {
                    "tick": tick,
                    "sender": "System",
                    "player_id": 0,
                    "recipient": _u32(payload, 16) if size >= 20 else 0,
                    "content": content,
                }
        result = attempt(24)
        if result is not None:
            return result
    if size >= 20:
        return attempt(16)
    return None


def parse_tick_stream(data: bytes, start: int) -> dict[str, Any]:
    """Parse the tick/chat stream beginning at ``start``.

    Never raises on malformed input: a truncated or unrecognised tail stops the
    walk and is recorded in ``warnings``.
    """
    actions: list[dict[str, Any]] = []
    chat: list[dict[str, Any]] = []
    warnings: list[str] = []

    position = start
    tick_index = 0
    tick_count = 0
    skipped_markers = 0

    while position + 4 <= len(data):
        marker = _u32(data, position)

        if marker == 0:
            if position + 8 > len(data):
                warnings.append(f"Truncated tick header at 0x{position:X}")
                break
            tick_length = _u32(data, position + 4)
            if tick_length == 0 or tick_length > _MAX_TICK_LENGTH:
                warnings.append(f"Implausible tick length {tick_length} at 0x{position:X}")
                break
            if position + 8 + tick_length > len(data):
                warnings.append(
                    f"Final tick at 0x{position:X} declares {tick_length} bytes; "
                    f"only {len(data) - position - 8} remain"
                )
                break

            tick_start = position + 8
            tick_data = data[tick_start:tick_start + tick_length]
            for action in parse_tick(tick_data, tick_start):
                if action["tick"] < 0:
                    action["tick"] = tick_count
                actions.append(action)

            tick_count += 1
            if len(tick_data) >= 4:
                new_index = _u32(tick_data, 0)
                if new_index < 4_000_000_000:
                    tick_index = new_index
            position = tick_start + tick_length

        elif marker == 1:
            if position + 8 > len(data):
                warnings.append(f"Truncated chat header at 0x{position:X}")
                break
            message_length = _u32(data, position + 4)
            if message_length < 0 or position + 8 + message_length > len(data):
                warnings.append(f"Chat record at 0x{position:X} exceeds file boundary")
                break
            payload = data[position + 8:position + 8 + message_length]
            message = parse_message(payload, tick_index)
            if message is not None:
                chat.append(message)
            position = position + 8 + message_length

        else:
            # Unknown marker: skip a single byte and continue rather than
            # aborting, matching the reference demuxer's tolerance.
            skipped_markers += 1
            if skipped_markers <= 3:
                warnings.append(f"Unknown stream marker {marker} at 0x{position:X}")
            position += 1

    duration_seconds = (tick_index if tick_index else tick_count) / TICKS_PER_SECOND

    return {
        "actions": actions,
        "chat": chat,
        "tick_packets": tick_count,
        "last_tick": tick_index,
        "duration_seconds": round(duration_seconds, 3),
        "warnings": warnings,
        "trailing_bytes": len(data) - position,
    }