# CoH1 Replay Enhancer

A native overlay and analysis tool for **Company of Heroes 1** replays.

It combines a validated `.rec` replay parser with a small read-only shim that
reads live simulation state from the game, and renders a click-through overlay
HUD on top of replay playback: production queues, build order, economy, army
value, casualties and map control.

> **Alpha version.** This project is still in early development. Some values
> shown in the panels (production progress, economy estimates, army value,
> casualties, map control) may be inaccurate or incomplete. Treat the numbers
> as estimates, not ground truth.

> **Replay playback only.** The shim is read-only and only samples state while
> a replay is playing. It does not touch live matches.

## Preview

![In-game overlay showing the production panel and army bar](assets/preview-1.PNG)

![Desktop app overview with getting started and hotkeys](assets/preview-2.PNG)

## Features

- **Production panel** — units, buildings and upgrades currently in progress,
  with icons and progress bars. Buildings use live health from the simulation,
  so finished, cancelled and ghost placements are handled correctly.
- **Build order** — chronological timeline of every unit, building and upgrade
  ordered, with cancelled orders removed.
- **Units built / Units lost** — per-unit-type totals and live casualties.
- **Army value** — cost-weighted health estimate broken down by manpower,
  munitions and fuel.
- **Map control** — combined points-held graph with share % and who has the
  upper hand, using live point ownership when available.
- **Economy** — estimated spending, income per minute and floating resources.
- **Army bar** — SC2-style scoreboard with supply, resources, army value and
  unit count for every player.
- **Desktop app** — full replay browser with build order, timeline, events,
  composition, chat, metrics and a layout editor for the overlay panels.

## Requirements

- **Windows 10 or 11** (64-bit)
- **Company of Heroes Relaunch** (Steam, 2.700 build)
- No .NET runtime install is needed for the published single-file build.

## Quick start

1. Download `replay_enhancer-win64.zip` from the
   [latest release](../../releases/latest) and extract it (it contains
   `replay_enhancer.exe`, `Data/`, `dsound.dll` and `README.txt`).
2. Copy `dsound.dll` beside `RelicCOH.exe` (keep a backup of the original as
   `dsound.dll.original`), or run `replay_enhancer/deploy_shim.ps1 -GameDir
   "<your CoH1 folder>"`.
3. Run `replay_enhancer.exe`, start Company of Heroes Relaunch and open a
   replay (Playback).
4. The app connects automatically. Turn the overlay on with the **Overlay**
   button and switch pages with the hotkeys below.

## Overlay hotkeys

| Key | Page |
| --- | --- |
| `Ctrl+1` | Production (default) — units, buildings and upgrades in progress |
| `Ctrl+2` | Units built — total per unit type |
| `Ctrl+3` | Units lost — live casualties per unit type |
| `Ctrl+4` | Army value — manpower, munitions, fuel breakdown |
| `Ctrl+5` | Map control — combined graph, share %, upper hand |
| `Ctrl+6` | Build order — sequential timeline |
| `Ctrl+7` | Economy — spending, income, army value |
| `Ctrl+Tab` | Cycle pages |

The main window uses the same `Ctrl+1..9` / `Ctrl+Tab` shortcuts for its tabs.
Overlay panel positions are editable in the app's **Config** tab.

## Project structure

```
replay_enhancer/
  app/        64-bit .NET 8 WPF app (replay_enhancer.exe)
  shim/       32-bit C++ proxy DLL (dsound.dll) — hooks, SCAR reads, IPC
  shared/     versioned shared-memory contract (C/C++)
  tools/      dev-only generators for Data/ (blueprints, build times, icons)
  Data/       generated catalogues + icons (from the user's own install)
coh_*.py      Python reference parser (cross-checks the C# port)
tests/        Python test suite
docs/         command stream, economy and upstream reference notes
```

See [`replay_enhancer/README.md`](replay_enhancer/README.md) for the full
architecture, build instructions, data contract and troubleshooting.

## Building from source

```powershell
# Shim (32-bit MSVC, CMake >= 3.24)
cmake -S replay_enhancer/shim -B replay_enhancer/shim/build-msvc -G "Visual Studio 17 2022" -A Win32
cmake --build replay_enhancer/shim/build-msvc --config Release

# App (.NET 8 SDK)
dotnet build replay_enhancer/app -c Release
```

Single-file release build:

```powershell
dotnet publish replay_enhancer/app -c Release -r win-x64 --self-contained true `
  -p:PublishSingleFile=true -p:IncludeNativeLibrariesForSelfExtract=true `
  -p:EnableCompressionInSingleFile=true -o dist
```

Pushing a `v*` tag runs `.github/workflows/release.yml`, which builds the shim,
publishes the single-file app and attaches the release bundle to a GitHub
Release.

## Data and attribution

- Blueprint names, costs, build times and icons are generated locally from the
  user's own game installation by the scripts in `replay_enhancer/tools/`.
  Nothing extracted from the game is redistributed.
- Command semantics and object-ID tables are ported from
  [`@fknoobs/replay-parser`](https://github.com/fknoobs/replay-analyzer) (ISC),
  deriving from Sander Dijkstra / GameReplays.org CoHRA.
- [MinHook](https://github.com/TsudaKageyu/minhook) is BSD-2-Clause.

## License

[MIT](LICENSE)
