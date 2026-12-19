using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Windows;

namespace ReplayEnhancer;

public partial class App : Application
{
    protected override void OnStartup(StartupEventArgs e)
    {
        // Render the app (including the layered overlay) in software. The game
        // owns the GPU; sharing the D3D driver with a layered overlay can
        // fast-fail the AMD driver when the game recreates its presentation
        // (e.g. on a replay speed change).
        System.Windows.Media.RenderOptions.ProcessRenderMode =
            System.Windows.Interop.RenderMode.SoftwareOnly;
        Definitions.Load();
        if (e.Args.Length >= 2 && e.Args[0] == "--verify")
        {
            RunVerify(e.Args[1], e.Args.Length >= 3 && e.Args[2] == "--dump");
            Shutdown();
            return;
        }
        if (e.Args.Length >= 1 && e.Args[0] == "--selftest")
        {
            RunSelfTest();
            Shutdown();
            return;
        }
        if (e.Args.Length >= 1 && e.Args[0] == "--status")
        {
            RunStatus();
            Shutdown();
            return;
        }
        base.OnStartup(e);
    }

    private static void RunStatus()
    {
        var output = new StringBuilder();
        var process = System.Diagnostics.Process.GetProcessesByName("RelicCOH").FirstOrDefault();
        if (process == null)
        {
            output.AppendLine("RelicCOH.exe: not running");
        }
        else
        {
            output.AppendLine($"RelicCOH.exe: pid={process.Id}");
            using var ipc = new IpcReader();
            if (!ipc.TryConnect(process.Id))
            {
                output.AppendLine($"shim: not connected (no Local\\replay_enhancer.{process.Id}.shm)");
            }
            else
            {
                var control = ipc.ReadControl();
                if (control == null)
                {
                    output.AppendLine($"shim: connected but control block unreadable ({ipc.LastError})");
                }
                else
                {
                    var c = control.Value;
                    output.AppendLine($"shim: connected abi={c.Abi} struct={c.StructSize}");
                    output.AppendLine($"status: 0x{c.Status:X} (attached={(c.Status & ReplayEnhancerStatus.Attached) != 0} " +
                                      $"replay={(c.Status & ReplayEnhancerStatus.ReplayActive) != 0} " +
                                      $"paused={(c.Status & ReplayEnhancerStatus.Paused) != 0} " +
                                      $"sim={(c.Status & ReplayEnhancerStatus.SimState) != 0})");
                    output.AppendLine($"tick: {c.Tick} ({c.Tick / 8.0:0.000}s) sim_time_ms={c.SimTimeMs} frames={c.FrameCount}");
                    output.AppendLine($"session_seq: {c.SessionSeq} ring_write: {c.RingWrite} ring_seq: {c.RingSeq}");
                    var path = ipc.ReadReplayPath(c);
                    output.AppendLine($"replay_path: {(string.IsNullOrEmpty(path) ? "(none)" : path)}");
                    var snapshots = ipc.DrainSnapshots(c);
                    output.AppendLine($"snapshots_drained: {snapshots.Count}");
                    if (snapshots.Count > 0)
                    {
                        var snap = snapshots[^1];
                        output.AppendLine($"latest_snapshot: tick={snap.Tick} players={snap.Players.Count} squads={snap.Squads.Count}");
                        foreach (var p in snap.Players)
                            output.AppendLine($"  player {p.PlayerId}: {p.Manpower:0}mp {p.Munitions:0}mu {p.Fuel:0}f pop {p.Pop:0}/{p.PopCap:0} cp {p.CommandPoints:0}");
                        foreach (var s in snap.Squads)
                        {
                            var bp = ipc.BlueprintNames.GetValueOrDefault(s.BlueprintId, "");
                            output.AppendLine($"  squad {s.RuntimeId} owner={s.OwnerId} bp={s.BlueprintId:X8} {bp} hp={s.HealthFraction:0.00} vet={s.Veterancy} pos=({s.X:0.0},{s.Y:0.0},{s.Z:0.0})");
                        }
                        output.AppendLine($"blueprints_known: {ipc.BlueprintNames.Count}");
                    }
                }
            }
        }
        var outPath = Path.Combine(AppContext.BaseDirectory, "replay_enhancer_status.txt");
        File.WriteAllText(outPath, output.ToString(), Encoding.UTF8);
        Console.WriteLine(output.ToString());
    }

    private static void RunSelfTest()
    {
        var lines = new System.Collections.Generic.List<string>
        {
            $"ReplayEnhancerControl={System.Runtime.InteropServices.Marshal.SizeOf<ReplayEnhancerControl>()} (expect 600)",
            $"ReplayEnhancerRecHdr={System.Runtime.InteropServices.Marshal.SizeOf<ReplayEnhancerRecHdr>()} (expect 16)",
            $"ReplayEnhancerPlayerSnap={System.Runtime.InteropServices.Marshal.SizeOf<ReplayEnhancerPlayerSnap>()} (expect 36)",
            $"ReplayEnhancerSquadSnap={System.Runtime.InteropServices.Marshal.SizeOf<ReplayEnhancerSquadSnap>()} (expect 36)",
            $"ReplayEnhancerSnapshot={System.Runtime.InteropServices.Marshal.SizeOf<ReplayEnhancerSnapshot>()} (expect 16)",
            $"ReplayEnhancerBuildingsHdr={System.Runtime.InteropServices.Marshal.SizeOf<ReplayEnhancerBuildingsHdr>()} (expect 8)",
            $"ReplayEnhancerBuildingSnap={System.Runtime.InteropServices.Marshal.SizeOf<ReplayEnhancerBuildingSnap>()} (expect 36)",
        };

        // Blueprint catalogue: the shim emits BP_GetName paths, so the hash is
        // computed over the raw path string.
        Blueprints.Load();
        lines.Add($"blueprints={Blueprints.Count} (expect > 0)");
        const string engineerPath = @"sbps\races\allies\soldiers\engineer_infantry";
        var engineerHash = Blueprints.Hash(engineerPath);
        var names = new System.Collections.Generic.Dictionary<uint, string> { [engineerHash] = engineerPath };
        var engineer = Blueprints.ByHash(engineerHash, names);
        lines.Add($"blueprint_lookup={(engineer != null ? engineer.Name : "MISSING")} " +
                  $"mp={engineer?.Manpower} pop={engineer?.Pop} (expect 140 / 3)");
        var byOrder = Blueprints.ByOrderName("Riflemen");
        lines.Add($"order_name_lookup={(byOrder != null ? byOrder.Name : "MISSING")} " +
                  $"build_time={byOrder?.BuildTime:0} (expect > 0)");
        BuildTimes.Load();
        lines.Add($"build_times={BuildTimes.Count} (expect > 0) " +
                  $"barracks={BuildTimes.ForOrder("BUILDING", "Barracks"):0}s " +
                  $"bar={BuildTimes.ForOrder("UPGRADE", "M1918 Browning Automatic Rifle (BAR)"):0}s");

        // Live metrics: feed two synthetic snapshots and check army value,
        // income and casualty detection.
        var live = new LiveMetrics(names);
        var first = new SnapshotData { Tick = 80 };
        first.Players.Add(new ReplayEnhancerPlayerSnap { PlayerId = 1000, Manpower = 100, Munitions = 10, Fuel = 5, Pop = 3, PopCap = 33 });
        first.Squads.Add(new ReplayEnhancerSquadSnap { RuntimeId = 1, BlueprintId = engineerHash, OwnerId = 1000, HealthFraction = 1f });
        live.Apply(first);
        var second = new SnapshotData { Tick = 560 }; // 60s later
        second.Players.Add(new ReplayEnhancerPlayerSnap { PlayerId = 1000, Manpower = 200, Munitions = 20, Fuel = 15, Pop = 0, PopCap = 33 });
        live.Apply(second);
        live.TryGet(1000, out var metrics);
        lines.Add($"live_army_value={metrics.ArmyValue:0} (expect 0 after squad vanished)");
        lines.Add($"live_casualties={metrics.Casualties} (expect 1)");
        lines.Add($"live_income_mp={metrics.IncomeManpower:0} (expect 100)");

        // Replay locator: hashing is deterministic and a file resolves to itself.
        var temp = Path.Combine(Path.GetTempPath(), "replay_enhancer_locator_test.rec");
        File.WriteAllBytes(temp, new byte[] { 1, 2, 3, 4, 5 });
        var resolved = ReplayLocator.Resolve(temp);
        lines.Add($"locator_resolve={(resolved == temp ? "OK" : "MISMATCH")} (self)");
        File.Delete(temp);

        var outPath = Path.Combine(AppContext.BaseDirectory, "replay_enhancer_selftest.txt");
        File.WriteAllText(outPath, string.Join("\n", lines), Encoding.UTF8);
        Console.WriteLine(string.Join("\n", lines));
    }

    private static void RunVerify(string path, bool dump = false)
    {
        var output = new StringBuilder();
        try
        {
            var replay = ReplayParser.Parse(path);
            output.AppendLine($"file: {replay.FileName}");
            output.AppendLine($"map: {replay.MapLabel} ({replay.MapFile})");
            output.AppendLine($"players: {replay.Players.Count}");
            foreach (var p in replay.Players)
                output.AppendLine($"  {p.Name} | {p.Faction} | id={p.Id} | doctrines={string.Join(",", p.DoctrineNames)}");
            output.AppendLine($"duration: {replay.DurationSeconds:0.000}s");
            output.AppendLine($"tick_packets: {replay.TickPackets}");
            output.AppendLine($"last_tick: {replay.LastTick}");
            output.AppendLine($"actions: {replay.Actions.Count}");
            output.AppendLine($"chat: {replay.Chat.Count}");
            output.AppendLine($"build_order: {replay.BuildOrder.Count}");
            output.AppendLine($"warnings: {replay.Warnings.Count}");
            foreach (var w in replay.Warnings) output.AppendLine($"  ! {w}");
            foreach (var (name, stats) in replay.CommandStats)
                output.AppendLine($"cpm: {name} = {stats.Cpm} ({stats.Commands} cmds / {stats.Minutes:0.0} min)");
            var points = new PointControl(replay);
            output.AppendLine($"points: {points.TotalPoints} total, {points.Changes.Count} changes, {points.ContestedPoints} contested");
            var economy = Economy.Estimate(replay);
            output.AppendLine($"economy: coverage {economy.Coverage * 100:0.0}%");
            foreach (var row in economy.Players)
                output.AppendLine($"  {row.Name}: net {row.Manpower}mp {row.Munitions}mu {row.Fuel}f | gross {row.GrossManpower}/{row.GrossMunitions}/{row.GrossFuel} | cancelled {row.CancelledManpower}/{row.CancelledMunitions}/{row.CancelledFuel} (priced {row.PricedOrders}, unpriced {row.UnpricedOrders})");
            var state = new ReplayState(replay);
            var snap = state.GetSnapshot(replay.DurationSeconds * 8 * 0.5);
            output.AppendLine($"midpoint: {snap.TimeLabel} players={snap.Players.Count}");
            var metrics = Metrics.Compute(replay, state, points, economy);
            output.AppendLine($"metrics: {metrics.Players.Count} players, {metrics.TotalCommands} commands, {metrics.TotalOrders} orders");
            foreach (var m in metrics.Players)
                output.AppendLine($"  {m.Name}: cpm={m.Cpm} apm={m.Apk} units={m.UnitsOrdered} bldgs={m.BuildingsOrdered} " +
                                  $"upgr={m.UpgradesOrdered} spent={m.SpentManpower}mp/{m.SpentMunitions}mu/{m.SpentFuel}f " +
                                  $"caps={m.PointsCaptured} lost={m.PointsLost} held={m.PointsHeldAtEnd} " +
                                  $"tech={m.TechTimings.Count}");
            foreach (var note in metrics.Notes) output.AppendLine($"  note: {note}");
            output.AppendLine($"events: {metrics.Events.Count} (orders + captures + chat)");
            output.AppendLine($"timelines: {metrics.Timelines.Count} players, {metrics.Timelines.FirstOrDefault()?.Samples.Count ?? 0} samples each");
            foreach (var timeline in metrics.Timelines)
            {
                var mid = timeline.SampleAt((int)(replay.DurationSeconds * 8 * 0.5));
                if (mid != null)
                    output.AppendLine($"  {timeline.Name} @50%: spent={mid.SpentManpower}mp/{mid.SpentMunitions}mu/{mid.SpentFuel}f " +
                                      $"units={mid.UnitsBuilt} bldgs={mid.BuildingsBuilt} upgr={mid.UpgradesBuilt} " +
                                      $"held={mid.PointsHeld} cpm={mid.Cpm} apm={mid.Apm}");
            }
            foreach (var (playerId, entries) in metrics.Composition)
            {
                var name = metrics.Players.FirstOrDefault(p => p.PlayerId == playerId)?.Name ?? playerId.ToString();
                var top = entries.Take(3).Select(e => $"{e.Name} x{e.Count}");
                output.AppendLine($"  composition {name}: {string.Join(", ", top)}");
            }
            // Production queue: queued units must not overlap on the same building.
            var queued = metrics.Events.Where(e => e.Kind == "UNIT" && e.BuildTimeSeconds > 0).ToList();
            var overlaps = 0;
            foreach (var group in queued.GroupBy(e => (e.PlayerId, e.EntityId)))
            {
                var ordered = group.OrderBy(e => e.StartSeconds).ToList();
                for (var i = 1; i < ordered.Count; i++)
                    if (ordered[i].StartSeconds < ordered[i - 1].EndSeconds - 0.01) overlaps++;
            }
            output.AppendLine($"production_queue: {queued.Count} timed units, {overlaps} overlaps (expect 0)");
            if (dump)
            {
                foreach (var entry in replay.BuildOrder)
                    output.AppendLine($"order: {entry.PlayerName}|{entry.Category}|{entry.Name}|{entry.ObjectId}|{entry.EntityId}");
            }
        }
        catch (Exception ex)
        {
            output.AppendLine($"ERROR: {ex}");
        }
        var outPath = Path.Combine(Path.GetDirectoryName(path) ?? ".", "replay_enhancer_verify.txt");
        File.WriteAllText(outPath, output.ToString(), Encoding.UTF8);
        Console.WriteLine(output.ToString());
    }
}
