# Sim-state probe (Phase 0)

**Result: the simulation state exposes the exact replay clock and live state.**

Measured during active replay playback (2026-12-15):

| Expression | Sim state | Global state |
|---|---|---|
| `World_GetGameTime()` | `17.375` (seconds) | `<nil>` |
| `Game_CurrentSystemTime()` | `57.95` (process uptime) | `<nil>` |
| `Stats_TotalDuration()` | `17` | `<nil>` |
| `World_GetPlayerCount()` | `2` | `<nil>` |
| `Player_GetResource(p, RT_Manpower)` | `48.19` | `<nil>` |
| `Player_GetResource(p, RT_Munition)` | `0` | `<nil>` |
| `Player_GetResource(p, RT_Fuel)` | `1.45` | `<nil>` |
| `SGroup_CountSpawned(Player_GetSquads(p))` | `21` | `<nil>` |
| `Player_GetRaceName(World_GetPlayerAt(1))` | `axis_panzer_elite` | `<nil>` |
| `type(Scar_DoString)` | `nil` | `nil` |

`World_GetGameTime()` is the exact replay position in **seconds** (confirmed
against the game's own `.scar` scripts, which add `2000` to mean "2 seconds
later"). Tick = `seconds * 8`.

## Correct API names (verified in `WW2Mod.dll` / `SimEngine.dll` / game scripts)

- Resources: `RT_Manpower`, `RT_Munition`, `RT_Fuel`, `RT_Command` (not
  `RT_CommandPoints`).
- Population: `Player_GetCurrentPopulation(p, CT_Personnel)` and
  `Player_GetMaxPopulation(p, CT_Personnel)` (not `RT_Population`).
- Squads: `Player_GetSquads(p)` → `SGroup_CountSpawned(g)` /
  `SGroup_GetSpawnedSquadAt(g, i)` → `Squad_GetPosition`, `Squad_GetHealthPercentage`,
  `Squad_GetVeterancyRank`, `Squad_GetGameID`, `Squad_GetBlueprint`,
  `Squad_GetPlayerOwner`.
- Blueprint name: `BP_GetName(Squad_GetBlueprint(s))`.
- Entities: `Player_GetEntities(p)` → `EGroup_CountSpawned` /
  `EGroup_GetSpawnedEntityAt` → `Entity_GetPosition`, `Entity_GetHealth`,
  `Entity_GetHealthMax`, `Entity_GetBlueprint`.

## How the probe works

The shim captures the simulation `LuaConfig*` by hooking
`?GetState@Scar@@QAEPAVLuaConfig@@XZ` in `SimEngine.dll` and evaluates probe
expressions in that state (not the global state the old framework used).

## What to check

Run the game with the shim deployed (`dsound.dll` beside `RelicCOH.exe`), open a
replay, and read `replay_enhancer_probe.txt` beside the game executable. The probe runs
once every 60 game-thread frames while a simulation state is captured.

The report has one row per expression with two columns:

```
expression | sim_raw | global_raw
```

- `sim_raw` — evaluated directly in the captured simulation state.
- `global_raw` — the same in the global state (for comparison).

**Important:** `Scar_DoString` does not exist in the simulation Lua state. Calling
it there raises a fatal SCAR error (`attempt to call global 'Scar_DoString' (a nil
value)`) and exits the game. The shim therefore always evaluates raw Lua in the
simulation state and only uses the `Scar_DoString` wrapper in the global state.
The probe includes `type(Scar_DoString)` so this is visible in the report.

## Questions the probe answers

1. **Exact clock** — does `World_GetGameTime()` return a non-zero value in the
   simulation state, advance at 1x, stop on pause, and scale with playback
   speed? (It returned `0.000` in the global state.)
2. **Pause/speed** — does any candidate change on pause or speed change?
3. **Resources** — do `Player_GetResource(...)` calls return live values?
4. **Squads** — does `Player_GetEntities` / `EGroup_CountSpawned` enumerate
   live squads?
5. **Stability** — is the captured state stable across frames during playback?

## Fallback

If the simulation state does not expose time, the shim falls back to:

- signature-scanning the playback controller (start/stop/pause/speed) in
  `RelicCOH.exe`, or
- `.rec` tick + manual anchor + wall-clock integration.

The shim already publishes `World_GetGameTime()`-derived ticks when available
(`REPLAY_ENHANCER_STATUS_SIM_STATE`), and marks the session paused when the tick stalls
for more than 2 seconds.
