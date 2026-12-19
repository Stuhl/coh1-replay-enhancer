# Changelog

## 3.0 — Patched framework, working clock, in-game events

Version 2.9 claimed the exact clock was solved with `World_GetGameTime()`. It was
not: that function returns `0.000` in a replay, because the simulation clock is
absent from the Lua state `run_scar` targets. This release replaces the approach
with a framework patch that actually works.

### Added

- **Patched CoHFramework.** The framework is now built from source
  (`REPLAY_ENHANCER/cohframework_src`) with one added function,
  `coh.game.get_scar_value(expression)`, which evaluates a SCAR expression and
  returns the result immediately. Stock 0.1.1 has no way to return a value from
  SCAR to a mod, which is why every earlier attempt failed.
- **`mods/replay_events.lua`** — shows replay events as in-game text titles via
  `Game_TextTitleFade`, so events appear on screen during playback instead of
  only in the desktop HUD.
- **`coh_bridge.EventBridge`** — publishes `events.json` under
  `moddata/replay_events/` for the event mod to read.
- **Health pills in `app.py`** — five indicators (Framework, Mod, Clock, Publish,
  Game) so a broken link in the chain is visible instead of looking like a
  frozen clock.
- **`docs/REALTIME_SYNC.md`** — rewritten to document the patch, the clock
  function choice, units, pacing and known limitations.

### Changed

- **`mods/replay_clock.lua`** — reads `Game_CurrentSystemTime()` through
  `get_scar_value` every ~100 ms. No log smuggling, no name encoding, no offset
  arithmetic.
- **`mods/replay_hud.lua`** — paces by frame count, not `os.clock()`. `os.clock()`
  returns CPU time, so a "0.25 s" interval produced samples several real seconds
  apart and the clock looked stuck.
- **HUD auto-starts** with the app; the manual start/stop toggles are gone.
- **`cohframework_tool.py`** — `SHIPPED_MODS` now lists all three mods, and the
  deprecated `install-probe` / `install-hud` aliases are removed.

### Removed

- **`ScarLogClockSource`** (250 lines) — the log-smuggling clock, superseded.
- **`mods/replay_clock_probe.lua`** — the scan probe, superseded.
- **`app_v1_backup.py`** — 79 KB, unreferenced.
- **`tests/test_scarlog_clock.py`** — tested the removed class.
- **Dead helpers** — `describe_availability`, `archive_paths`,
  `iter_order_names`, plus unused imports across nine modules.

### Fixed

- **`HudBridge.write()`** — retries `os.replace` three times, then falls back to
  an in-place write. The game holds `state.json` open, which raised WinError 5.
- **`_game_running()`** — searches raw bytes instead of decoding. German
  `tasklist` output contains `\x81`, which is undefined in cp1252 and crashed
  `subprocess` with `text=True`.
- **Tk layout** — bottom bars are packed before the expanding body. Packing the
  body first collapsed them to 1×1 and they never mapped.

### Findings

1. **`run_scar` returns `true` on queue, not on execution.** Treating that as
   success is why earlier probes never retried and never observed a result.
2. **`get_scar_functions` is cached.** The scan runs once per session, so a
   polled value is always stale. It is a one-shot snapshot, not a stream.
3. **SCAR has no `io` in the in-game sandbox.** `luaconstsbuilder.scar` uses
   `io.open`, but that is a build-time developer tool, not available at runtime.
4. **`print` reaches no log.** `warning()` and `bug()` do reach `scarlog.txt`;
   `bug()` adds callstack noise, `warning()` is clean.
5. **Pause cannot be detected.** All seven candidate signals were measured and
   none changes on pause: `Game_GetMode=0`, `Taskbar_IsVisible=1` (104/104
   samples), `UI_IsTacticalMapShown=0`, `Misc_IsSelectionInputEnabled=1`,
   `Game_IsLetterboxed=0`, `Misc_AreDefaultCommandsEnabled=1`,
   `World_IsGameOver=0`. The clock keeps advancing while paused; manual scrub is
   the correction.

## 2.9 — Exact replay clock via SCAR

> **Superseded by 3.0.** The `World_GetGameTime()` approach below does not work:
> it returns `0.000` in a replay. Kept for the record.

### Added

- **`mods/replay_clock.lua`** — asks SCAR for `World_GetGameTime()` and writes it
  to `cohframework/moddata/replay_clock/clock.txt` every 250 ms. This is the
  exact replay position: no screen capture, no OCR, no framework rebuild.
- **`tests/test_replay_clock.py`** — 15 tests pinning the generated SCAR source
  and the file format, including a test that documents why milliseconds must be
  converted to seconds.
- **`app.py`** — `_tick_file_path()` now resolves the mod's output under
  `cohframework/moddata/replay_clock/`, falling back to the old local path when
  the framework is absent.

### Fixed

- **`-dev` launch argument.** Lua mods using `coh.game` SCAR execution require
  `-dev`. The game was being launched without it, which is why every SCAR call
  appeared to fail. `launch_game()` now passes `-dev -nomovies -novsync`.
- **`SHIPPED_MODS`** now lists `replay_clock.lua` instead of the retired probe.

### Findings

Three earlier conclusions were wrong, and the corrections matter:

1. **`run_scar` does execute.** The framework logs `SCAR command from <owner>
   executed`. An earlier probe set its success flag on *queue* acceptance, so it
   never retried and never observed execution.
2. **`World_GetGameTime()` is the simulation clock, in milliseconds.** It is used
   in 12 of the game's own `.scar` files; `camera.scar` adds `2000` to it to mean
   "two seconds later".
3. **SCAR's Lua has `io.open`.** The game's own `luaconstsbuilder.scar` writes
   files with it. This is the channel that carries a value out of SCAR, because
   `run_scar` returns nothing and `get_scar_functions` overwrites the snapshot
   global with its own scan.

The function scan's failure is unrelated to the bridge: it dumps every global
into a 256 KB buffer, which overflows on CoH's large Lua state.

## 2.8 — Anchored clock for real-time sync

### Added

- **`AnchoredClockSource`** — reads the on-screen timer about once a second and
  integrates between reads using wall-clock time scaled by the playback rate.
  This is what makes live sync usable: without it the HUD would step forward in
  one-second jumps, because that is the timer's resolution.
- **Pause detection** — if the timer does not change between two reads, the
  position is held rather than integrated forward, so a paused replay does not
  drift.
- **Graceful degradation** — a failed capture keeps the last known position and
  keeps integrating, so the HUD neither freezes nor jumps when the timer is
  hidden or covered by the overlay.
- **`docs/REALTIME_SYNC.md`** — why SCAR cannot report time, what the four
  candidate routes are, and how the OCR sync works.
- **`tests/test_anchored_clock.py`** — 18 tests with injected time.

### Findings

CoHFramework's own `dev/TODO.md` lists *"Expose stable read-only snapshots for
... simulation state"* as an **unimplemented P1 item**, and `docs/api/game.md`
confirms `run_scar` returns no value. There is therefore **no exact game-time
source on this build**, and screen OCR is the only route that needs neither
memory reading nor injection.

If the framework later ships that snapshot, it becomes the exact source and OCR
becomes a fallback — the clock chain already prefers exact readings, so nothing
else would need to change.

### Validation

198 tests pass. The anchored clock integrates correctly between reads,
re-anchors after the interval, does not jump on rate changes, detects pause, and
survives capture failures.

## 2.7 — Map view and live OCR clock

### Added

- **`coh_mapview.py`** — projects a map's strategic points onto a 2D canvas and
  draws them coloured by current owner, with victory points ringed and marker
  size scaled by point tier. Aspect ratio is preserved so the map is not
  stretched.
- **Point layout panel** — the Map control tab now shows a top-down view of the
  map with every point in its real position.
- **`coh_ocr.py`** — reads the replay timer from the game window by OCR. GDI
  screen capture, digit segmentation, and template matching, with no third-party
  dependencies and no injection.
- **`coh_ocr_tool.py`** — calibration CLI (`probe`, `capture`, `learn`, `test`) so
  the reader can be taught the game's actual timer font.
- **Live clock toggle** — the app can now drive the in-game HUD from the on-screen
  timer instead of the scrubber, falling back automatically when the timer is
  hidden.
- **`docs/LIVE_CLOCK_OCR.md`** — why the other clock routes are dead ends, how
  OCR works, and what is verified.
- **`tests/test_mapview.py`**, **`tests/test_ocr.py`** — 43 new tests.

### Fixed

- **Entity positions were wrong.** The 56-byte entity record holds a 3×3
  orientation matrix followed by the position at offset 44, not a quaternion and
  scale. The previous layout put position at offset 36, which produced
  coordinates where X was always 0 and Y was ±1 — the quaternion, not the
  position. Langres points now decode to real map coordinates spanning roughly
  225 units on the X/Z plane.

### Validation

180 tests pass. Langres decodes to 20 points with real positions; the three
victory points are spread across the map as expected.

The OCR pipeline reads all ten digits correctly and every digit is closer to its
own template than to any other. Well-separated `MM:SS` strips read exactly.

### Limits

- **The OCR reader is not yet calibrated against the real game font.** The
  pipeline is verified against synthetic glyphs; the templates are the unknown.
  Run `py coh_ocr_tool.py learn --time M:SS` with a replay paused to calibrate.
- **Touching digits are imperfect** with synthetic data that has no
  anti-aliasing. Real rendering produces softer edges, which the splitter
  handles better.

## 2.6 — SGA archives, map data, income model

### Added

- **`coh_sga.py`** — reads Relic SGA v4 archives. Indexes 3,497 entries in 2.0
  seconds and extracts files byte-exactly (verified against CoHFramework's own
  extraction: 3,297 files identical, zero differences).
- **`coh_map.py`** — reads Relic Chunky v3 `.sgb` map files. Extracts the
  blueprint table and every placed entity with its position and orientation.
- **`coh_mapdata.py`** — finds the map for a replay, extracts it from the
  archive, and caches it so subsequent loads are instant.
- **Income model** — `PointControl.income_at()` combines held points with a
  per-point rate by resource and tier. `income_timeline()` samples it over time.
- **Map control tab** — now shows an estimated income table per player, with the
  fuel and munitions point counts that drive it.
- **`docs/SGA_AND_MAPS.md`** — both binary formats, the mistakes made while
  reverse-engineering them, and the verification evidence.
- **`tests/test_sga_map.py`** — 40 tests covering archive indexing, extraction,
  chunk parsing, entity decoding, and the map/replay join.

### Validation

137 tests pass. Langres decodes to 20 strategic points: 5 fuel, 7 munitions, 8
no-resource, and **3 victory points** — matching the map's known victory point
count, which independently confirms the entity record layout.

The map/replay join is exact: all 20 map point IDs appear in the replay's
capture packets, and the one replay-only ID (`776`) is provably not a strategic
point.

| Player | MP/min | Mu/min | Fuel/min | Fuel pts | Mu pts |
| --- | --- | --- | --- | --- | --- |
| Majaocamba | 160 | 13.0 | 5.2 | 3 | 5 |
| CCOES COL | 160 | 6.6 | 3.2 | 2 | 2 |

### Limits

- Income is a **model**, not a measurement. Rates are constants calibrated to
  CoH1's known income bands; the map supplies point types, not rates.
- **Upkeep is not modelled.** The replay records orders, not surviving units.
- **Angoville Farms has no map file in the installed archives**, so that replay
  shows exact point counts but no resource breakdown.

## 2.5 — Map control timeline

### Added

- **`coh_points.py`** — decodes strategic point ownership from capture orders.
  Capture packets (`0x31`) carry the point's entity ID as a `u32` at byte offset
  `+18`; verified against both sample replays (21 distinct IDs per 2-player map,
  never zero, stable across recaptures).
- **Ownership collapsing** — a capture packet is an *order*, not a confirmed
  capture, and the game re-sends it while a unit works the point. Consecutive
  packets for the same point by the same player are collapsed, so only genuine
  ownership changes are recorded. Without this, 90 of 118 Angoville transitions
  were phantom "changes" by the same player.
- **Map control tab** — stacked area chart of points held per player over time,
  per-player held/peak/captures table, and per-point ownership history.
- **In-game HUD map control** — `points held: N` per player plus a
  `map control: N points (N neutral, N contested)` line. Mod bumped to v4.
- **`tests/test_points.py`** — 24 tests covering extraction, collapsing,
  `owner_at`/`held_at`/`counts_at`, timeline monotonicity, and real-replay
  assertions.

### Validation

93 tests pass. Both sample replays decode to 21 strategic points, matching the
known point count for these maps.

| Map | Points | Attempts | Changes | Contested | Peak held |
| --- | --- | --- | --- | --- | --- |
| Angoville Farms | 21 | 139 | 49 | 16 | 19 / 13 |
| Langres | 21 | 190 | 66 | 18 | 17 / 14 |

The timelines are coherent with the match outcomes: on Angoville the Wehrmacht
player leads 10–8 at 3:00, the British player takes the lead by 12:00 (16–4) and
holds it to the end; on Langres the US player overtakes at 6:00 and finishes
17–4.

### Limits

- Capture packets record orders, not confirmed captures — a unit killed
  mid-capture still appears as an attempt.
- Ownership changes only when a *different* player attempts the point, so a
  player re-capturing their own point is invisible.
- Point positions and resource values are not in the replay, so the chart shows
  counts, not a map.

## 2.4 — Economy estimate, mod install fix

### Added

- **`coh_economy.py`** — prices issued orders with a community cost table and
  reports `gross`, `cancelled` and `net` separately per player and per resource.
  Income is explicitly not modelled. Unpriced orders are listed and excluded from
  totals rather than counted as free. Coverage is reported so the estimate's
  reliability is visible.
- **Editable cost table** — a `costs.json` next to the module merges over the
  built-in defaults, so balance corrections need no code change. The table
  version is surfaced in the UI and the in-game panel.
- **Economy tab** — per-player net spending, per-minute rates, coverage, unpriced
  orders, cancelled orders and limits.
- **In-game HUD spending** — each player shows `spent: N mp / N mu / N fuel`,
  with the cost-table version and coverage in the footer.
- **`docs/ECONOMY.md`** — method, cancel detection, validation bounds.

### Fixed

- **Stale mod installs.** `install-hud` and `install-probe` each installed only
  one mod, so editing one and reinstalling the other left the first stale — which
  is indistinguishable from a broken mod at runtime. Replaced with
  `install-mods`, which installs every shipped mod. `status` now compares each
  installed mod against the project copy and reports `OK` / `STALE` / `NEW`.
- Both mods now log a version and build tag on load, so a stale install is
  visible in `cohframework.log`.
- The clock probe gave up permanently after one failed SCAR scan; it now retries
  every 240 frames up to 40 attempts, because the scan only works once a mission
  is running.

### Validation

69 tests pass. Economy rates land inside CoH1's known income bands
(200–300 manpower/min, 10–20 munitions/min, 5–15 fuel/min), and the tests assert
those bounds so a future cost-table mistake fails loudly.

| Map | Player | MP | Mu | Fuel | MP/min |
|---|---|---:|---:|---:|---:|
| Angoville Farms | Green Béret | 2,490 | 300 | 180 | 131 |
| Angoville Farms | 张炜林 | 3,340 | 290 | 0 | 176 |
| Langres | Majaocamba | 3,270 | 110 | 105 | 242 |
| Langres | CCOES COL | 2,980 | 100 | 0 | 220 |

## 2.3 — In-game HUD

### Added

- **`coh_bridge.py`** — publishes replay state into
  `cohframework/moddata/replay_hud/state.json` with atomic writes
  (temp file + `os.replace`), so the mod can never read a partial document.
  Orders are flattened into `{category, label}` rows because Lua's
  `json.decode` maps objects to string-keyed tables and arrays to 1-based
  tables.
- **`mods/replay_hud.lua`** — in-game ImGui panel drawn through CoHFramework's
  Direct3D 10 overlay. Shows map, timestamp, progress bar, per-player CPM,
  faction, doctrines, orders by category, next order, and recent orders.
  Display-only: reads one JSON file, mutates nothing.
- **In-game HUD** toolbar button in the app, publishing on a 250 ms timer and
  driven by the point-in-time slider.
- **`cohframework_tool.py install-hud`** — installs the mod and seeds a valid
  inactive state file.
- **`docs/INGAME_HUD.md`** — architecture, schema, troubleshooting.

### Fixed

- The clock probe gave up permanently after one failed SCAR scan. It now retries
  every 240 frames (up to 40 attempts), because the scan only works once a
  mission is running and the front end has no SCAR state.

### Validation

52 tests pass. End-to-end verified against a real replay: the app published
`Angoville Farms`, `00:49.50`, with both players' doctrines, order totals and
next orders, and correctly flipped `active` to `false` on stop.

## 2.2 — CoHFramework overlay diagnosis and repair

### Added

- **`cohframework_tool.py`** — locate the install (Steam library scan or
  `COH_DIR`), report renderer configuration, read and write
  `cohframework/config/framework.json`, and tail the framework log with
  automated problem detection. Commands: `status`, `keys`, `set-key`, `unbind`,
  `reset`, `install-probe`, `launch`.
- **`docs/COHFRAMEWORK_SETUP.md`** — full diagnosis of why the overlay did not
  open, with an ordered fix.

### Root cause

The overlay toggle is stored as a Windows **virtual-key code**, default `0xC0`
(`VK_OEM_3`). That is the physical key above Tab, documented as "tilde" for US
layouts. It is *not* the `ö` key on a German keyboard, so "press tilde" does
nothing on a `de-DE` machine. Separately, Steam's in-game overlay hooks the same
DXGI Present slot and can prevent the framework overlay from drawing; the
framework logs this itself.

Applied fix on this machine: `overlay_toggle_key = 221` (`0xDD`, the right
bracket / plus key), written to `framework.json`. Also documented disabling the
Steam overlay for this title.

### Corrected

- `warnings.log` **does** exist at
  `Documents\My Games\Company of Heroes Relaunch\warnings.log`. The earlier
  claim that it was missing was wrong, and companion-mode clock detection is
  therefore still viable.

### Verified

Framework state at last launch: supported executable hash, `DX10=true`, overlay
backend bound to the main DX10 swapchain, input hooks active, Lua mods loading.
`Local.ini` forces `DirectX10 Rendering Device`, overriding the DX9 line in
`RelicCOH.ini`.

## 2.1 — Point-in-time state, replay clock and HUD

### Added

- **`coh_state.py`** — `ReplayState` answers "what had each player ordered at
  time T" in O(log n). Backs the HUD, the point-in-time preview and any future
  scrubbing feature. Counts are issued orders, never surviving units.
- **`coh_clock.py`** — `ReplayClock` with pluggable sources: exact live tick
  file, OCR of the on-screen timer, manual wall-clock integration, and a
  simulated source for tests. Smooths approximate readings, clamps to duration,
  marks readings stale after 3 s, and never raises.
- **`hud.py`** — borderless always-on-top HUD: position and progress, click-to-
  seek and scrub, per-player factions/doctrines/order totals/rolling CPM, next
  orders, and the last 30 seconds of orders. Prints its own data limits.
- **Point-in-time scrubber** in the **Build order** tab, showing each player's
  buildings, upgrades, doctrines and units at any moment.
- **`mods/replay_clock_probe.lua`** — read-only CoHFramework mod that scans the
  running game for time-like SCAR globals and logs candidates, to determine
  whether an exact in-game tick is reachable on this build.

### Notes

- CoHFramework 0.1.1 is installed and verified against executable fingerprint
  `5f7c07a3450b43a9e0ce5fd56cfd708ac162ea589dfd1963a14b6b632ddf59dc`.
- There is no documented game-time getter in the Lua API. The HUD therefore
  ships with manual scrubbing as the working default until a tick source is
  confirmed. See `docs/HUD_AND_CLOCK.md`.
- Clock readings above four hours are interpreted as engine ticks rather than
  seconds.

### Validation

39 tests pass, covering decoder, state reconstruction, clock sources and real
replay state monotonicity.

## 2.0 — Real command decoding

Replaces the prototype 0.3–1.3 "opaque command body" model, which did not match
the actual CoH 2.700 tick stream.

### Added

- **Marker-based tick/chat stream decoder** (`coh_stream.py`). The previous
  parser assumed a `u32 length` + `u32 record id` frame layout; the real stream
  is a marker record (`0` = tick packet, `1` = chat). This is why earlier builds
  reported thousands of "timestamped events" with unmapped codes.
- **Command decoder** (`coh_decoder.py`): opcode resolution, object-ID
  extraction (including multi-entity packets and Commonwealth placed-production
  orders), entity handle extraction and float32 world-position scanning.
- **Community object-ID tables** (`coh_definitions.py`), 584 entries across
  units, buildings, upgrades, doctrines, special abilities and unit commands,
  ported from `@fknoobs/replay-parser`.
- **Build orders**: per-player chronological units, buildings, upgrades,
  doctrines and abilities with engine-tick timestamps.
- **Player-ID linking**: ladder blob, chat sender, doctrine faction, fixed slot.
- **Commands per minute** using the Replay Manager / C2A definition (unique
  tick/command/object, AI-takeover cutoff, aura exclusion).
- **Chat and system messages**, including the lag/catch-up notices.
- **Replay clock** derived from engine ticks at 8 Hz.

### Changed

- `parse_replay()` now returns `actions`, `chat`, `build_order`,
  `command_stats`, `player_linking`, `opcode_summary`, `duration_seconds` and
  `warnings` instead of the opaque-stream model.
- UI rebuilt around decoded data: **Overview**, **Build order**, **Timeline**,
  **Order breakdown**, **Chat & events**, **Diagnostics**.
- Timeline bars filter the build order by replay minute.
- Build order and report export added (CSV + JSON).

### Removed

- Byte-schema explorer, family comparison, command-body fingerprints, code
  profiles and the raw "timestamped record" stream. These were reverse-engineering
  scaffolding for a model that turned out to be incorrect; keeping them would
  mislead.
- Stale documentation files describing that model.

### Fixed

- Ground attack (`0x32`) and leave structure (`0x19`) now resolve on the object
  IDs CoH 2.700 actually emits.
- System chat records decode via their true 28-byte header layout.

### Validation

Both supplied replays decode with zero warnings:

| Replay | Tick packets | Actions | Chat | Duration |
|---|---:|---:|---:|---:|
| Angoville Farms | 9,064 | 2,284 | 0 | 18:52.9 |
| Langres | 6,478 | 1,958 | 4 | 13:29.9 |

Nineteen regression tests cover container metadata, stream integrity, player
linking, positions, build orders, CPM, chat, opcode coverage and the honesty
contract.

### Not yet implemented

- Resource income and spending totals (orders are counted, not priced).
- Unit loss / kill log.
- In-game HUD and native replay clock synchronization.

## 1.3 and earlier

See `README_v1.md` for the prototype history. Those releases used an opaque
command-body model that has since been replaced.