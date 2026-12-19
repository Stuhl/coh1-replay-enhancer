# CoH1 Replay Enhancer — native CoH1 replay overlay

A standalone native 64-bit app (`replay_enhancer.exe`) plus our own 32-bit read-only
shim (`dsound.dll` proxy) that injects into `RelicCOH.exe`, reads live
simulation state, combines it with the validated `.rec` parser, and renders a
native layered overlay HUD over the game.

**No CoHFramework runtime dependency.** The shim owns the proxy DLL, hooks,
SCAR access, and IPC. CoHFramework source was used only as a reference for
proven patterns (proxy DLL forwarding, export-name resolution, `Scar::GetState`
capture, `Plat::Input::Poll` game-thread hook, SHA-256 build gate).

> **Alpha version.** This project is still in early development. Some values
> shown in the panels (production progress, economy estimates, army value,
> casualties, map control) may be inaccurate or incomplete. Treat the numbers
> as estimates, not ground truth.

## Requirements

- **Windows 10 or 11** (64-bit). The app targets .NET 8 WPF, which does not run
  on Windows 7/8.1.
- **Company of Heroes Relaunch** (Steam, 2.700 build). The shim resolves the
  game's own `LuaConfig.dll`, `Platform.dll` and `SimEngine.dll` exports, so a
  different game build will load the shim but not sample state.
- No .NET runtime install is needed for the published single-file build.
- The game can be installed anywhere: the app finds `RelicCOH.exe` by process
  name and the shim is loaded from the game folder, so no install path is
  hardcoded at runtime.

## Quick start (end user)

1. Download `replay_enhancer-win64.zip` from the latest GitHub release and
   extract it (it contains `replay_enhancer.exe`, `Data/`, `dsound.dll` and
   `README.txt`).
2. Copy `dsound.dll` beside `RelicCOH.exe` (keep a backup of the original as
   `dsound.dll.original`), or run `replay_enhancer/deploy_shim.ps1 -GameDir
   "<your CoH1 folder>"`.
3. Run `replay_enhancer.exe`, start Company of Heroes Relaunch and open a
   replay (Playback).
4. The app connects automatically; turn the overlay on with the **Overlay**
   button and switch pages with `Ctrl+1` … `Ctrl+7`.

The **Overview** tab in the app repeats these steps and lists the overlay
hotkeys.

## Layout

```
replay_enhancer/
  shared/replay_enhancer_ipc.h     versioned shared-memory contract (C/C++)
  shim/                   32-bit C++ proxy DLL (dsound.dll)
    src/proxy.cpp         dsound export forwarding + DllMain
    src/shim.cpp          hooks, SCAR reads, state sampling
    src/ipc.cpp           control block + 8 MB seqlock ring writer
    src/probe.cpp         diagnostic probe suite
    vendor/minhook/       MinHook (BSD-2-Clause)
  app/                    64-bit .NET 8 WPF app (replay_enhancer.exe)
    Models.cs             data models
    Definitions.cs        community ID tables (Data/definitions.json)
    Decoder.cs            command packet decoder
    StreamParser.cs       tick/chat stream demux
    ReplayParser.cs       .rec container parser
    Timeline.cs           player linking, build order, CPM
    ReplayState.cs        point-in-time state queries
    PointControl.cs       strategic point ownership timeline
    Economy.cs            estimated resource spending
    Blueprints.cs         blueprint catalogue (names + costs from local game)
    BuildTimes.cs         building/upgrade build times (from local game)
    Metrics.cs            replay metrics + live metrics (army value, income)
    Ipc.cs                shared-memory reader (mirrors replay_enhancer_ipc.h)
    Session.cs            process watcher + session state machine
    OverlayWindow.cs      layered click-through overlay window
    MainWindow.xaml(.cs)  app shell
    Data/                 definitions.json, costs.json, blueprints.json,
                          buildtimes.json, icons.json, icons/
  tools/
    build_blueprints.py   builds Data/blueprints.json from the local install
    build_buildtimes.py   builds Data/buildtimes.json (buildings + upgrades)
    extract_icons.py      extracts Data/icons/ + icons.json from WW2Art.sga
```

## Build

Shim (32-bit MSVC, CMake >= 3.24):

```powershell
cmake -S replay_enhancer/shim -B replay_enhancer/shim/build-msvc -G "Visual Studio 16 2019" -A Win32
cmake --build replay_enhancer/shim/build-msvc --config Release
```

App (.NET 8 SDK):

```powershell
dotnet build replay_enhancer/app -c Release
```

Deploy the shim as `dsound.dll` beside `RelicCOH.exe` (keep a backup of the
original). The framework DLL is backed up as `dsound.dll.cohframework`; the
original is `dsound.dll.original`.

### Single-file release build

```powershell
dotnet publish replay_enhancer/app -c Release -r win-x64 --self-contained true `
  -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true `
  -p:EnableCompressionInSingleFile=true -o dist
```

This produces one self-contained `replay_enhancer.exe` (no .NET runtime needed
on the user's machine). The `Data/` folder is copied beside the exe; the shim
(`dsound.dll`) is shipped alongside it in the release.

> Note: the app currently reads `Data/` from `AppContext.BaseDirectory`, so
> `Data/` must sit next to the exe. Embedding `Data/` as resources is a
> follow-up if you want a truly single-file download.

### GitHub Actions

`.github/workflows/release.yml` builds the shim (Win32), publishes the
single-file app, and attaches `replay_enhancer.exe`, `dsound.dll`, `README.md`
and a `replay_enhancer-win64.zip` bundle to a GitHub Release when a tag like
`v1.0.0` is pushed. See the workflow file for the exact steps.

## Run

```powershell
replay_enhancer\app\bin\Release\net8.0-windows\replay_enhancer.exe
```

The app watches for `RelicCOH.exe`, connects to the shim's shared memory, and
drives the session state machine:

```
NoGame -> GameOnly -> Attached -> Armed -> Playing -> Paused -> Ended
```

Open a replay in the game; the shim detects the `.rec` open, publishes the
path, and the app parses it and starts sampling live state.

## Verification modes

```powershell
replay_enhancer.exe --verify <replay.rec> [--dump]   # parse + print summary + metrics
replay_enhancer.exe --selftest                       # IPC layout + blueprint + live metrics
replay_enhancer.exe --status                         # live shim/session dump
```

`--verify` output matches the Python reference parser on both sample replays
(Angoville Farms and Langres): map, players, factions, duration, tick packets,
actions, chat, build order, CPM, point control, economy estimate, and metrics.

## Troubleshooting

- **"Waiting for RelicCOH.exe…"** — start the game; the app polls for the
  process every 100 ms.
- **Game running but no session** — the shim (`dsound.dll`) is missing or
  stale. Re-run `deploy_shim.ps1` (or copy the release `dsound.dll` beside
  `RelicCOH.exe`). Check `replay_enhancer_shim.log` in the game folder.
- **Overlay not visible** — press the **Overlay** button in the app; the
  overlay only shows while a replay is playing or paused.
- **Buildings show replay timing instead of live progress** — the shim is an
  older ABI (no `EV_BUILDINGS`); redeploy the current `dsound.dll`.

## Metrics engine

Two layers, both derived from data the app already has:

**Replay metrics** (`Metrics.Compute`, from the `.rec` command stream):

- CPM (commands per minute) and APM (all decoded packets per minute)
- Production ledger: units / buildings / upgrades / abilities ordered
- Estimated spending in manpower, munitions and fuel (cost table), with
  cancelled orders refunded
- Tech timings: first time each upgrade was ordered
- Territory: points captured, lost, and held at the end
- Sampled timelines (5 s) for charts and point-in-time queries: cumulative
  spending, units/buildings/upgrades, points held, rolling CPM/APM
- Event log: every order with its cost, every capture, and chat
- Production composition: per-player counts and spend by item

**Live metrics** (`LiveMetrics`, from the shim's simulation snapshots):

- Army value: live squads × blueprint cost × health fraction
- Casualties: squads that vanished between snapshots, by blueprint
- Production: units first seen in the squad list, with their cost
- Floating resources and population
- Effective income per minute (60 s rolling window, positive deltas only)
- Live composition and one-second history samples

Blueprint names and costs come from `Data/blueprints.json`, generated from the
user's own installation by `tools/build_blueprints.py` (reads the loose RGD
cache that CoHFramework extracts from `AttribArchive.sga`, resolves blueprint
inheritance, and maps `ScreenName` through the installed locale). Nothing
extracted from the game is redistributed.

```powershell
py replay_enhancer/tools/build_blueprints.py
```

Building and upgrade build times (used by the production panel) come from
`Data/buildtimes.json`, generated the same way:

```powershell
py replay_enhancer/tools/build_buildtimes.py --attrib <extracted AttribArchive dir>
```

## Overlay pages and hotkeys

The overlay is click-through and follows the game window. Pages are switched
with global hotkeys (polled, so the game keeps focus):

| Key | Page |
| --- | --- |
| `Ctrl+1` | Production (default) — units, buildings and upgrades in progress |
| `Ctrl+2` | Units built (total per unit type) |
| `Ctrl+3` | Units lost (live casualties per unit type) |
| `Ctrl+4` | Army value (manpower, munitions, fuel breakdown) |
| `Ctrl+5` | Map control (combined graph, share %, upper hand) |
| `Ctrl+6` | Build order (sequential timeline) |
| `Ctrl+7` | Economy (spending, income, army value) |
| `Ctrl+Tab` | Cycle pages |

The same hotkeys are listed in the app's **Overview** tab, along with a short
getting-started guide.

The page panel is always visible and shows the selected page's title in large
type above its stats. `Ctrl+N` switches to page N. Panel positions and the
assumed screen size are editable in the app's **Config** tab (drag the panels
on the preview, set width/height, save to `layout.json`).

The main window uses the same `Ctrl+1..9` / `Ctrl+Tab` shortcuts for its tabs.

A global **army bar** sits top-right (SC2-style scoreboard): one row per
player with supply, manpower, munitions, fuel, army value and unit count.

**Map control** uses live ownership from the simulation when available
(`World_GetNumEntities` / `World_GetEntity` / `Entity_IsStrategicPoint` /
`Entity_GetPlayerOwner` / `Entity_GetGameID`), because the replay only records
capture *orders* and cannot tell whether a capture completed. The graph only
draws the past and present, never the future. When no live snapshot is
available it falls back to the replay-derived timeline.

**Production** shows the unit currently being built per building with a
progress bar. Queued units are serialized: a unit only starts when the one
ahead of it finishes, so a queue of two engineers shows one bar, not two.
Buildings are read from the simulation (`EV_BUILDINGS`: `Entity_GetHealth` /
`Entity_GetHealthMax` / `Entity_GetBlueprint`), because the replay only records
placement orders: a building under construction shows its live health fraction,
a finished building disappears, and a cancelled or ghost placement (no matching
entity) is hidden. Duplicate placement orders for the same site are shown once.

## Replay detection

The game scans the playback folder (opening every `.rec` to list them), then
opens the chosen replay for playback. The scan only reads each file's header;
the chosen replay is read fully and its handle stays open. The shim therefore:

- hooks `CreateFileW`, `ReadFile` and `CloseHandle` to track bytes read per
  replay path and which handles remain open
- picks the replay with the most bytes read (preferring a still-open handle)
  when the simulation is actually running (sim time near 0)
- restarts the session when a different replay is chosen while one is active
- logs the top candidates by bytes read at session start, so a wrong pick can
  be diagnosed from `replay_enhancer_shim.log`

The app additionally resolves the reported path by **SHA-256 content hash**
against the playback folder (`ReplayLocator`), so a copy of a replay maps back
to the original file. No manual selection is needed: pick a replay in-game and
the app follows it.

## Data contract

`shared/replay_enhancer_ipc.h` is the single source of truth. The C# side mirrors it in
`Ipc.cs`; both sides assert the struct sizes (600 / 16 / 36 / 36 / 16 / 8 / 36 bytes).
Bump `REPLAY_ENHANCER_ABI` and update both sides together if the layout changes.

- Control block: `Local\replay_enhancer.<pid>.shm` (control + 8 MB ring)
- Events: `Local\replay_enhancer.<pid>.session`, `Local\replay_enhancer.<pid>.heartbeat`
- Record types: session start/end, replay state, snapshot (10 Hz), squad
  spawn/death, damage, resource, command, upgrade, points, buildings.

## Stability notes

- The overlay renders in **software** (`RenderOptions.ProcessRenderMode =
  SoftwareOnly`) and is a top strip rather than a full-screen layered window.
  A full-screen layered surface occludes the game's swapchain and can fast-fail
  the AMD D3D driver (`amdxx32.dll`, `0xc0000409`) when the game recreates its
  presentation, e.g. on a replay speed change.
- The overlay refreshes at 4 Hz, skips unchanged frames, and only moves/resizes
  when the game window geometry actually changes.
- The shim waits 1.5 s after the simulation Lua state is recreated before
  sampling it, and uses `try_lock` in the `ReadFile`/`CloseHandle` hooks so the
  game's file I/O is never blocked.

## Honesty contract

- The replay records orders, not a resource ledger. Economy is an estimate.
- Point ownership is inferred from capture orders (attempts, not confirmed
  captures).
- Live metrics are only shown for what the sim-state probe proves.
- Army value is a cost-weighted health estimate, not a damage model.
- Income is the sum of positive resource deltas over a 60 s window; spending
  inside the window is ignored, so it approximates gross income.
- Casualties are squads that disappeared from the snapshot list; a squad that
  merges or is removed by a script also counts.
- The shim is read-only and replay-gated; no live-match path.

## Attribution

Command semantics and object-ID tables are ported from
`@fknoobs/replay-parser` (ISC), deriving from Sander Dijkstra /
GameReplays.org CoHRA. MinHook is BSD-2-Clause. See the parent project's
`docs/UPSTREAM_REFERENCE.md`.

## License

[MIT](../LICENSE)
