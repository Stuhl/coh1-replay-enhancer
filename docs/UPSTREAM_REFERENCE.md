# Upstream reference and attribution

This project's command decoding is a Python port of an existing, maintained
open-source implementation. Credit belongs upstream.

## Primary reference: `@fknoobs/replay-parser`

- Repository: https://github.com/fknoobs/replay-analyzer
- Package: `@fknoobs/replay-parser`
- Licence: **ISC**
- Hosted playground: https://fknoobs.github.io/replay-analyzer/

Files ported:

| Upstream file | Ported to | What was taken |
|---|---|---|
| `src/ticks/demux.ts` | `coh_stream.py` | Marker-based tick/chat stream framing, tick block and bundle layout, action packet splitting |
| `src/actions/decode.ts` | `coh_decoder.py` | Object-ID extraction, entity handle extraction, float32 position scan, static opcode rules |
| `src/actions/definitions.ts` | `coh_definitions.py` | Object-ID → name tables for units, buildings, upgrades, doctrines, abilities, unit commands |
| `src/analytics/cpm.ts` | `coh_timeline.py` | Commands-per-minute definition (unique tick/command/object, AI takeover cutoff, aura exclusion) |
| `src/players/link-ids.ts` | `coh_timeline.py` | Conservative player-ID linking strategy |

The tables themselves ultimately derive from **Sander Dijkstra / GameReplays.org
CoHRA** (`cohra_ids.txt`, `cohra_helper.zip`), the historical CoH Replay Analyzer
by dyxtra (https://dyxtra.github.io/coh/), which documented CoH/OF/ToV 1.0–2.600.

## Deviations from upstream

The port is deliberately not a literal translation. Differences are documented
here so intent is clear:

1. **Ground attack (`0x32`)** — upstream gates this opcode on object IDs `0x2`
   and `0x4`. CoH 2.700 emits `0x32` with object ID `0x3` as well, so the
   opcode is resolved unconditionally.
2. **Leave structure (`0x19`)** — upstream gates this on object ID `0`.
   CoH 2.700 emits object ID `2`, so the opcode is resolved unconditionally.
3. **Chat layout** — the supplied 2.700 samples use a record layout where the
   field at `+24` is the message length for **system messages** with no sender
   record. `coh_stream.py` detects that shape before falling back to the
   sender-first layout. A system message decodes as
   *(28-byte header + 2 × character count)*, which is exact for the observed
   lag/catch-up notices.
4. **Per-opcode diagnostics** — the UI summary samples a packet whose command
   actually resolved, so one malformed packet cannot mark a whole opcode as
   unknown.
5. **No TS runtime** — the decoder runs in pure Python with no dependencies,
   keeping the app a single-runtime desktop tool.

## Secondary reference: `company-of-heroes/app`

- Repository: https://github.com/company-of-heroes/app
- Site: https://coh1stats.com/

Not ported, but used to confirm the companion-app pattern for later phases:

- `packages/app/src/lib/core/game/log/parser.ts` — `warnings.log` trigger
  regexes (`GAME -- Beginning playback`, `GAME -- Starting mission`,
  `GameObj::DoGameOverPopup`, `APP -- Game Stop`, `PopulateGameInfoInternal`).
  These are the basis for planned replay-clock detection.
- `packages/app/src-tauri/src/capture.rs` — Windows Graphics Capture of the game
  window, relevant to clock OCR fallback.

## In-game overlay reference: CoHFramework

- Repository: https://github.com/thomascahir/CoHFramework
- Licence: **MIT**
- A DLL-proxy (`dsound.dll`) modding framework for 32-bit CoH Relaunch with a
  **Lua 5.4** API and a **Direct3D 10 ImGui overlay**.
- Its supported build fingerprint is CoH **2.700.3.43**, matching the replays
  validated here.

Not used yet. It is the intended route for the in-game HUD phase, replacing a
bespoke Direct3D hook. Any such use must be gated to **replay playback only**
and presented as opt-in, because loading a proxy DLL into the game process has
anti-cheat implications even in single-player.

## Reference: ReShade

- Repository: https://github.com/crosire/reshade
- Licence: **BSD-3-Clause**

Fallback option for rendering an overlay if CoHFramework does not fit. Requires
building an add-on against the ReShade API and shipping a ReShade install step.

## Data that must not be redistributed

Community object-ID tables are redistributed here as factual identifiers. Do not
add extracted game attribute data (RGD/`.sga` contents, unit stats, weapon
tables) to this repository; those must be read from the user's own installation.

## Licence notice

The tables in `coh_definitions.py` are derived from ISC-licensed source:

```
Copyright (c) the @fknoobs/replay-parser contributors
Copyright (c) Sander Dijkstra / GameReplays.org CoHRA contributors

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
```