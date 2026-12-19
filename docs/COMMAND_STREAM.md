# Command stream format — validated on CoH 2.700

Supersedes the earlier prototype 0.3 notes, which described a frame model
(`u32 length` + `u32 record id`) that does not match the actual tick stream. The
"timestamped event codes" those notes reported were misparsed bytes.

## Container

```
u32      outer version         observed: 8
8 bytes  "COH__REC"
UTF-16LE recording date, NUL-terminated
...      fixed preamble
0x4C     "Relic Chunky\r\n\x1a\n" region (version 3)
...      second "Relic Chunky\r\n\x1a\n" region (version 3)
/* walk chunks backwards from here */
0xAC     validated second metadata header in 2.700 samples
DATASDSC v2004   mod name, map path, map name/description, map dimensions
FOLDINFO
  DATABASE v11   replay name, match settings
  FOLDGPLY
    DATAINFO v6  player name, faction
/* end of FOLDINFO == start of the tick stream */
```

## Tick stream

The stream that follows `FOLDINFO` is a sequence of marker-prefixed records:

```
u32 marker
  0 -> tick packet    : u32 length, then `length` bytes of tick data
  1 -> chat record    : u32 length, then `length` bytes of message data
  else                : skip one byte and continue (tolerant of older formats)
```

### Tick data

```
+0   u32  tick_id        engine tick counter (8 ticks = 1 second)
+4   u32  seconds        wall-clock seconds (not used for timing)
+8   u32  microseconds
+12  u32  bundle_count
+16  bundle 0
     ...
```

Each bundle:

```
12 bytes  bundle header
u32       action_block_size
1 byte    (0)
action packets, each: [u16 packet_length][packet bytes]
```

### Action packet

```
+0   u16  packet_length
+2   u8   command_id
+4   u16  player_id      engine player ID, 1000-1007
...
+14  ...  object_id      u32 for simple packets
```

Multi-entity packets begin with `0x40 | entity_count` at offset 8 followed by
`entity_count` little-endian u32 entity handles; the object ID then follows the
count/size triplet, and a trailing `0xff` means object ID 0.

Drag-select packets for Commonwealth command trucks (`0x52`, 40-byte payload)
store the squad blueprint at payload offset 32 within the placed-production
block.

### Timing

All timestamps derive from `tick_id`, not from the seconds/microseconds fields:

```
time_seconds = tick_id / 8
```

The replay duration is `last_tick / 8`. This is what makes a synchronized
external timeline possible.

## Command semantics

Command opcodes and object IDs resolve through community lookup tables ported
from `@fknoobs/replay-parser`. See `docs/UPSTREAM_REFERENCE.md`.

Static opcodes (no lookup table):

| Opcode | Meaning | Object ID condition |
|---|---|---|
| `0x2D` | Move | 2 (position) or 4 (entity) |
| `0x31` | Capture | — |
| `0x0F` | Rally Point | 2 or 3 |
| `0x2E` | Halt | 0 |
| `0x36` | Attack Move | 2 |
| `0x32` | Ground Attack | any (2.700 emits 3 as well) |
| `0x3F` | Retreat | 0 |
| `0x3A` | Get In Structure | 3 |
| `0x19` | Get Out Of Structure | any (2.700 emits 2 as well) |
| `0x33` | Reinforce | squad blueprint |
| `0x35` | Cancel Queue | 1-based order index |
| `0x2F` | Cancel Construction | 0 |
| `0x6A`/`4` | AI Takeover | — |

Table-driven opcodes:

| Opcode | Category | Table |
|---|---|---|
| `0x03`, `0x52` | Unit production | `UNITS` |
| `0x57`, `0x64` | Building | `BUILDINGS` |
| `0x62` | Doctrine pick | `DOCTRINES` |
| `0x34`, `0x14` | Upgrade | `UPGRADES` |
| `0x5F` | Special ability | `SPECIAL_ABILITIES` |
| `0x37` | Unit command | `UNIT_COMMANDS` |

An object ID absent from a table is reported as `Unknown <category>`; it is never
guessed.

## Chat record

Two layouts are handled. The 2.700 system-message layout:

```
+0    u32  record type (1)
+4    u32  record length (payload length - 8)
+8    u32  0
+12   u32  0
+16   u32  channel / recipient
+20   u32  (2)
+24   u32  message length in UTF-16 characters
+28   ...  message body
```

The record size is exactly `28 + 2 * characterCount`, which is used to validate
the layout. Player-authored messages insert a sender record (name length, name,
u16 sender ID) between `+20` and the message length; the decoder attempts that
shape as well.

## Validation status

Verified against two CoH 2.700 Steam Relaunch replays:

| Replay | Map | Tick packets | Actions | Chat | Duration |
|---|---|---:|---:|---:|---:|
| `replay_7wo9322mrd_n15wcigdrm.rec` | Angoville Farms | 9,064 | 2,284 | 0 | 18:52.9 |
| `replay_wwhqfz4erl_w5fd68wv0t.rec` | Langres | 6,478 | 1,958 | 4 | 13:29.9 |

Both replays decode with zero parser warnings, all player IDs link, and the
Langres lag/catch-up notices decode as readable system messages.