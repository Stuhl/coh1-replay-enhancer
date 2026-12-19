# Income modelling — feasibility research

Question: can income be derived from the replay in real time, so that capturing a
munitions point raises income and building units lowers manpower income through
upkeep?

Short answer: **partially, and not to the accuracy you're describing.** The
capture half is genuinely recoverable. The upkeep half is not, because the replay
does not record unit survival.

This document records what was measured, so the decision is based on evidence
rather than optimism.

## What the replay does contain

### Capture orders identify the strategic point

This was the key discovery. A capture packet (`0x31`) is 22 bytes:

```
+0  u16  packet length (22)
+2  u8   command id (0x31)
+3  u8   flags
+4  u16  player id
+6  u16  ?
+8  u32  ?
+12 u32  ?
+16 u16  ?
+18 u32  strategic point entity id   <-- the useful field
```

Measured on the two supplied replays:

| Map | Capture orders | Distinct points | Points taken by both players |
|---|---:|---:|---:|
| Angoville Farms | 139 | 21 | 16 |
| Langres | 190 | 21 | 18 |

The point IDs are stable entity handles, clustered in ranges
(`121893…121912`, `126673…126681`, `16794…16818`, `21335…21443`). The same point
appears repeatedly as it is contested and recaptured, and the timeline is
coherent:

```
point 16798 (Langres)
  19.4s  player 1001
  37.2s  player 1001
 128.9s  player 1000   <- recaptured
 149.5s  player 1000
 193.1s  player 1001   <- recaptured
 ...
```

So **who holds which point, and when, is recoverable.** That is the input an
income model needs.

### Move orders carry world positions

98–99% of move orders (`0x2D`) carry a float32 `(x, y, z)` triple. Measured
extents:

| Map | x range | z range |
|---|---|---|
| Angoville Farms | −209.3 … 98.6 | −218.1 … 98.2 |
| Langres | −124.6 … 103.9 | −123.1 … 121.9 |

These are the real playable extents, and they are what a map overlay would use.

## What the replay does not contain

### No unit survival

There are no death, kill or despawn events in the command stream. The stream is
player input only. So the number of live units at time *T* is unknown, and
**upkeep cannot be computed**.

This is the blocker for the specific mechanic you described. CoH1 manpower income
is reduced by population upkeep, which depends on live units. Without survival
data, any upkeep figure would be invented.

### No resource values

No packet carries a manpower, munitions or fuel balance. The unknown opcodes
(`0x51`, `0x53`, `0x40`, `0x3C`, `0x2B`, `0x02`) were scanned for plausible
resource floats and contain none — their payloads are entity handles, flags and
occasional coordinates.

### No map metadata for point locations

`DATASDSC` map dimensions parse incorrectly (`2 x 256` for Angoville,
`6 x 3538980` for Langres), so the field layout differs from the assumed one.
Point *positions* are therefore not directly available. They could be
approximated from the move order that precedes a capture (82/139 and 76/190
captures had one within 3 s), but that is inference, not data.

## What is therefore buildable

### Tier 1 — Point control timeline (honest, achievable) — **SHIPPED in 2.5**

Implemented in `coh_points.py`, surfaced in the **Map control** tab and the
in-game HUD. See the verification results at the end of this document.

From capture packets alone:

- which player captured which point, at what tick;
- a running "points held" count per player;
- contested points (captured by both) and recapture frequency;
- a per-point ownership timeline.

This is real data, not an estimate. It is also the most useful strategic view in
a replay: it shows map control over time, which is what actually drives income.

### Tier 2 — Income *model* (estimate, clearly labelled) — **SHIPPED in 2.6**

Implemented in `coh_points.py` (`income_at`, `income_timeline`), with point
types and positions read from the map files via `coh_sga.py` and `coh_map.py`.
See `docs/SGA_AND_MAPS.md` for the formats and verification.

Combine Tier 1 with a per-map point-value table:

```
income(player, T) = base_income
                  + sum(value(point) for point in points_held(player, T))
```

Requirements:

- a per-map table of point positions and values (fuel/munitions/victory points);
- a base income constant;
- an explicit statement that upkeep is **not** modelled.

This produces a plausible income curve. It is a model, not a measurement, and
must be labelled as such everywhere it appears.

### Tier 3 — Upkeep (not possible from the replay)

Requires live unit counts. Two routes exist and neither is available today:

1. **In-game entity enumeration.** During playback the engine simulates the
   match, so live entities exist. A CoHFramework Lua mod could enumerate them.
   But the current Lua API exposes no entity list — only `get_players()`.
2. **Memory reading.** Out of scope and anti-cheat hostile.

## Recommendation

Build **Tier 1** now: a point-control timeline. It is exact, it needs no cost
table, and it answers "who controlled the map and when" — which is the question
income modelling is really trying to answer.

Then build **Tier 2** as an explicitly-labelled model, with the point-value table
editable the same way the cost table is.

Do **not** attempt upkeep until entity enumeration exists. A number that silently
ignores upkeep is worse than no number, because it looks authoritative.

## Data needed for Tier 2

To turn point control into income, the following is required per map:

- the list of strategic points with their world positions;
- each point's resource type (manifold / fuel / munitions / victory);
- each point's income value.

That data lives in the map's `.sga` archive, not in the replay. It would need
extraction from the user's own installation (the same constraint CoHFramework
documents for its unit catalogue). It must not be redistributed.

### Resolution (2.6)

Two of the three are now extracted from the user's own installation:

- **positions** — `MapEntity.position`, decoded from the map's `DATAENTI` chunks;
- **resource type** — `MapEntity.resource`, from the blueprint name in
  `DATAEBPT` (`fuel_point_medium` → fuel, medium tier).

The third — the per-point **income value** — is still not extracted. It lives in
the game's tuning data, which has not been decoded. `POINT_INCOME` therefore
holds model constants calibrated to CoH1's known income bands, and the UI labels
the result as an estimate.

## Verification plan for Tier 1

1. Point IDs are stable across a replay — assert the same ID never maps to two
   different positions.
2. Ownership transitions alternate sensibly (a point is not captured by the same
   player twice in a row without an intervening enemy capture).
3. Total distinct points per map matches the map's known point count
   (Angoville: 21 observed; Langres: 21 observed).
4. Points held over time never exceeds the total point count.
5. Cross-check against the native replay viewer's map at a known timestamp.

## Tier 1 results (2.5)

Packet layout, verified byte-by-byte on both sample replays: capture packets are
22 bytes, the point entity ID is a `u32` at offset `+18`, it is never zero, and
there are exactly 21 distinct IDs per 2-player map.

| Map | Points | Attempts | Changes | Contested | Peak held |
| --- | --- | --- | --- | --- | --- |
| Angoville Farms | 21 | 139 | 49 | 16 | 19 / 13 |
| Langres | 21 | 190 | 66 | 18 | 17 / 14 |

Checks 1–4 pass as automated tests in `tests/test_points.py`. Check 5 (visual
cross-check against the native viewer) is still outstanding.

**The collapsing step is essential.** A capture packet is an order, and the game
re-sends it while a unit works the point: 90 of 118 Angoville transitions and
124 of 169 Langres transitions were the *same player* capturing the *same point*
repeatedly. Treating each packet as an ownership change would have inflated the
change count roughly threefold and produced a nonsense timeline. Only a packet
from a *different* player than the current owner counts as a change.

A residual limitation: a player re-capturing a point they already own is
invisible, because the packet is indistinguishable from the repeats above. This
is why the UI says "ownership changes", not "captures".

### Known data quirk

A handful of capture packets carry point IDs far outside the plausible range
(e.g. `1763705027` on Angoville, `23803` on Langres). These are almost certainly
a different packet subtype sharing opcode `0x31`, or a malformed record. They do
not affect the timeline because they are treated as their own single points, but
a future version should filter IDs to the map's known point set once that set is
extractable from the `.sga` archives.