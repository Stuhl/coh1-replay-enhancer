using System;
using System.Collections.Generic;
using System.Linq;

namespace ReplayEnhancer;

/// <summary>One player's computed metrics for a replay.</summary>
public sealed class PlayerMetrics
{
    public int PlayerId { get; set; }
    public string Name { get; set; } = "";
    public string Faction { get; set; } = "";

    // Command activity
    public int Commands { get; set; }
    public int Cpm { get; set; }
    public int Apk { get; set; } // actions per minute (all decoded packets)

    // Production
    public int UnitsOrdered { get; set; }
    public int BuildingsOrdered { get; set; }
    public int UpgradesOrdered { get; set; }
    public int AbilitiesOrdered { get; set; }
    public int TotalOrders { get; set; }

    // Spending (estimated from the cost table)
    public int SpentManpower { get; set; }
    public int SpentMunitions { get; set; }
    public int SpentFuel { get; set; }
    public int PricedOrders { get; set; }
    public int UnpricedOrders { get; set; }

    // Tech timing: first upgrade per name, in seconds
    public List<(string Name, double Seconds)> TechTimings { get; set; } = new();

    // Territory
    public int PointsCaptured { get; set; }
    public int PointsLost { get; set; }
    public int PointsHeldAtEnd { get; set; }

    // Live-derived (filled by LiveMetrics when a session is running)
    public double ArmyValue { get; set; }
    public double ArmyManpower { get; set; }
    public double ArmyMunitions { get; set; }
    public double ArmyFuel { get; set; }
    public int SquadCount { get; set; }
    public double PopUsed { get; set; }
    public double PopCap { get; set; }
    public double Manpower { get; set; }
    public double Munitions { get; set; }
    public double Fuel { get; set; }
    public double IncomeManpower { get; set; }
    public double IncomeMunitions { get; set; }
    public double IncomeFuel { get; set; }
    public int Casualties { get; set; }

    public string PopLabel => $"{PopUsed:0}/{PopCap:0}";
}

/// <summary>One sample of a player's live economy for charting.</summary>
public sealed class EconomySample
{
    public double Seconds { get; set; }
    public double Manpower { get; set; }
    public double Munitions { get; set; }
    public double Fuel { get; set; }
    public double Pop { get; set; }
    public double PopCap { get; set; }
    public double ArmyValue { get; set; }
}

/// <summary>One point on a player's replay timeline.</summary>
public sealed class MetricSample
{
    public int Tick { get; set; }
    public double Seconds { get; set; }
    public int SpentManpower { get; set; }
    public int SpentMunitions { get; set; }
    public int SpentFuel { get; set; }
    public int UnitsBuilt { get; set; }
    public int BuildingsBuilt { get; set; }
    public int UpgradesBuilt { get; set; }
    public int AbilitiesUsed { get; set; }
    public int PointsHeld { get; set; }
    public int Cpm { get; set; }
    public int Apm { get; set; }
}

/// <summary>A player's sampled timeline across the whole replay.</summary>
public sealed class PlayerTimeline
{
    public int PlayerId { get; set; }
    public string Name { get; set; } = "";
    public List<MetricSample> Samples { get; set; } = new();

    public MetricSample? SampleAt(int tick)
    {
        if (Samples.Count == 0) return null;
        int lo = 0, hi = Samples.Count - 1;
        while (lo < hi)
        {
            var mid = (lo + hi + 1) / 2;
            if (Samples[mid].Tick <= tick) lo = mid; else hi = mid - 1;
        }
        return Samples[lo];
    }
}

/// <summary>One event in the replay event log.</summary>
public sealed class GameEvent
{
    public int Tick { get; set; }
    public double Seconds { get; set; }
    public string TimeLabel { get; set; } = "";
    public int PlayerId { get; set; }
    public string PlayerName { get; set; } = "";
    public string Kind { get; set; } = "";
    public string Label { get; set; } = "";
    public string Detail { get; set; } = "";
    public int Manpower { get; set; }
    public int Munitions { get; set; }
    public int Fuel { get; set; }
    public bool Priced { get; set; }
    public double BuildTimeSeconds { get; set; }
    public int? EntityId { get; set; }
    public int? CancelTick { get; set; }
    /// <summary>When production actually starts (after any queued items ahead).</summary>
    public double StartSeconds { get; set; }
    /// <summary>When production finishes (StartSeconds + BuildTimeSeconds).</summary>
    public double EndSeconds { get; set; }

    public string CostLabel => Priced ? $"{Manpower}mp {Munitions}mu {Fuel}f" : "";
}

/// <summary>One row of a player's production composition.</summary>
public sealed class CompositionEntry
{
    public string PlayerName { get; set; } = "";
    public string Category { get; set; } = "";
    public string Name { get; set; } = "";
    public int Count { get; set; }
    public int Manpower { get; set; }
    public int Munitions { get; set; }
    public int Fuel { get; set; }
}

/// <summary>
/// Replay-wide metrics computed from the parsed timeline plus live snapshots.
/// Everything here is derived from data the app already has: the .rec command
/// stream, the cost table, and the shim's simulation snapshots.
/// </summary>
public sealed class MetricsReport
{
    public List<PlayerMetrics> Players { get; set; } = new();
    public double DurationSeconds { get; set; }
    public double Coverage { get; set; }
    public int TotalCommands { get; set; }
    public int TotalOrders { get; set; }
    public int TotalPoints { get; set; }
    public double SampleIntervalSeconds { get; set; } = 5;
    public List<PlayerTimeline> Timelines { get; set; } = new();
    public List<GameEvent> Events { get; set; } = new();
    public Dictionary<int, List<CompositionEntry>> Composition { get; set; } = new();
    public List<string> Notes { get; set; } = new();

    public PlayerTimeline? TimelineFor(int playerId) =>
        Timelines.FirstOrDefault(t => t.PlayerId == playerId);

    public MetricSample? SampleAt(int playerId, int tick) =>
        TimelineFor(playerId)?.SampleAt(tick);
}

public static class Metrics
{
    private sealed class OrderInfo
    {
        public BuildOrderEntry Entry = null!;
        public bool Priced;
        public int Mp, Mu, Fuel;
        public int? CancelTick;
    }

    /// <summary>
    /// Computes per-player metrics, timelines, events and composition from a
    /// parsed replay. Live-only fields (army value, income, casualties) stay
    /// zero until a session feeds them.
    /// </summary>
    public static MetricsReport Compute(ReplayData replay, ReplayState state, PointControl points, EconomyReport economy)
    {
        var report = new MetricsReport
        {
            DurationSeconds = replay.DurationSeconds,
            Coverage = economy.Coverage,
            TotalPoints = points?.TotalPoints ?? 0,
        };
        var minutes = Math.Max(replay.DurationSeconds / 60.0, 1 / 60.0);

        var byPlayer = new Dictionary<int, PlayerMetrics>();
        foreach (var player in replay.Players)
        {
            if (player.Id == null) continue;
            var stats = replay.CommandStats.GetValueOrDefault(player.Name);
            var row = new PlayerMetrics
            {
                PlayerId = player.Id.Value,
                Name = player.Name,
                Faction = player.Faction,
                Commands = stats?.Commands ?? 0,
                Cpm = stats?.Cpm ?? 0,
            };
            byPlayer[row.PlayerId] = row;
            report.Players.Add(row);
        }

        // Actions per minute: every decoded packet, not just costed orders.
        var actionTicksByPlayer = replay.Actions
            .GroupBy(a => a.PlayerId)
            .ToDictionary(g => g.Key, g => g.Select(a => a.Tick).OrderBy(t => t).ToList());
        foreach (var row in report.Players)
        {
            var actions = actionTicksByPlayer.GetValueOrDefault(row.PlayerId)?.Count ?? 0;
            row.Apk = (int)Math.Round(actions / minutes);
        }

        // Orders with cost. Cancelled orders were already removed from
        // BuildOrder by Timeline.LinkCancelledOrders, so they never reach the
        // aggregates, timelines, events or composition.
        var orders = new List<OrderInfo>();
        foreach (var entry in replay.BuildOrder)
        {
            var priced = Economy.TryGetCost(entry.Category, entry.Name, out var cost);
            orders.Add(new OrderInfo
            {
                Entry = entry,
                Priced = priced,
                Mp = priced ? cost.Mp : 0,
                Mu = priced ? cost.Mu : 0,
                Fuel = priced ? cost.Fuel : 0,
                CancelTick = entry.CancelTick,
            });
        }

        // Final per-player aggregates.
        var techSeen = new Dictionary<int, HashSet<string>>();
        foreach (var order in orders)
        {
            var entry = order.Entry;
            if (!byPlayer.TryGetValue(entry.PlayerId, out var row)) continue;
            row.TotalOrders++;
            switch (entry.Category)
            {
                case "UNIT": row.UnitsOrdered++; break;
                case "BUILDING": row.BuildingsOrdered++; break;
                case "UPGRADE": row.UpgradesOrdered++; break;
                case "SPECIAL_ABILITY": row.AbilitiesOrdered++; break;
            }
            if (order.Priced)
            {
                row.PricedOrders++;
                row.SpentManpower += order.Mp;
                row.SpentMunitions += order.Mu;
                row.SpentFuel += order.Fuel;
            }
            else
            {
                row.UnpricedOrders++;
            }
            if (entry.Category == "UPGRADE")
            {
                if (!techSeen.TryGetValue(entry.PlayerId, out var seen))
                    techSeen[entry.PlayerId] = seen = new HashSet<string>();
                if (seen.Add(entry.Name))
                    row.TechTimings.Add((entry.Name, entry.TimeSeconds));
            }
        }
        // Territory: captures and losses from the point timeline.
        if (points != null)
        {
            foreach (var change in points.Changes)
            {
                if (byPlayer.TryGetValue(change.PlayerId, out var gained)) gained.PointsCaptured++;
                if (change.PreviousPlayerId != null &&
                    byPlayer.TryGetValue(change.PreviousPlayerId.Value, out var lost))
                    lost.PointsLost++;
            }
            var finalTick = points.Changes.Count > 0
                ? points.Changes[^1].Tick
                : (int)(replay.DurationSeconds * 8);
            foreach (var (ownerId, held) in points.HeldAt(finalTick))
                if (byPlayer.TryGetValue(ownerId, out var holder)) holder.PointsHeldAtEnd += held.Count;
        }

        // Sampled timelines for charts and point-in-time queries.
        var totalTicks = (int)(replay.DurationSeconds * 8);
        var stepTicks = Math.Max(1, (int)(report.SampleIntervalSeconds * 8));
        var sampleTicks = new List<int>();
        for (var t = 0; t <= totalTicks; t += stepTicks) sampleTicks.Add(t);
        if (sampleTicks.Count == 0 || sampleTicks[^1] != totalTicks) sampleTicks.Add(totalTicks);

        var ordersByPlayer = orders.GroupBy(o => o.Entry.PlayerId)
            .ToDictionary(g => g.Key, g => g.ToList());
        foreach (var row in report.Players)
        {
            var timeline = new PlayerTimeline { PlayerId = row.PlayerId, Name = row.Name };
            var playerOrders = ordersByPlayer.GetValueOrDefault(row.PlayerId) ?? new List<OrderInfo>();
            foreach (var tick in sampleTicks)
            {
                int mp = 0, mu = 0, fuel = 0, units = 0, buildings = 0, upgrades = 0, abilities = 0;
                foreach (var order in playerOrders)
                {
                    if (order.Entry.Tick > tick) continue;
                    if (order.Priced)
                    {
                        mp += order.Mp;
                        mu += order.Mu;
                        fuel += order.Fuel;
                    }
                    switch (order.Entry.Category)
                    {
                        case "UNIT": units++; break;
                        case "BUILDING": buildings++; break;
                        case "UPGRADE": upgrades++; break;
                        case "SPECIAL_ABILITY": abilities++; break;
                    }
                }
                var held = 0;
                if (points != null)
                {
                    var heldMap = points.HeldAt(tick);
                    if (heldMap.TryGetValue(row.PlayerId, out var list)) held = list.Count;
                }
                timeline.Samples.Add(new MetricSample
                {
                    Tick = tick,
                    Seconds = tick / 8.0,
                    SpentManpower = mp,
                    SpentMunitions = mu,
                    SpentFuel = fuel,
                    UnitsBuilt = units,
                    BuildingsBuilt = buildings,
                    UpgradesBuilt = upgrades,
                    AbilitiesUsed = abilities,
                    PointsHeld = held,
                    Cpm = state.RollingCommandRate(row.PlayerId, tick, 60),
                    Apm = RollingActions(actionTicksByPlayer, row.PlayerId, tick, 60),
                });
            }
            report.Timelines.Add(timeline);
        }

        // Event log: orders, captures and chat, sorted by tick.
        var events = new List<GameEvent>();
        foreach (var order in orders)
        {
            var e = order.Entry;
            var buildTime = 0.0;
            if (e.Category == "UNIT")
            {
                var blueprint = Blueprints.ByOrderName(e.Name);
                if (blueprint != null) buildTime = blueprint.BuildTime;
            }
            else if (e.Category is "BUILDING" or "UPGRADE")
            {
                buildTime = BuildTimes.ForOrder(e.Category, e.Name);
            }
            events.Add(new GameEvent
            {
                Tick = e.Tick,
                Seconds = e.TimeSeconds,
                TimeLabel = e.TimeLabel,
                PlayerId = e.PlayerId,
                PlayerName = e.PlayerName,
                Kind = e.Category,
                Label = e.Name,
                Manpower = order.Mp,
                Munitions = order.Mu,
                Fuel = order.Fuel,
                Priced = order.Priced,
                BuildTimeSeconds = buildTime,
                EntityId = e.EntityId,
                CancelTick = order.CancelTick,
            });
        }
        if (points != null)
        {
            foreach (var change in points.Changes)
            {
                events.Add(new GameEvent
                {
                    Tick = change.Tick,
                    Seconds = change.TimeSeconds,
                    TimeLabel = change.TimeLabel,
                    PlayerId = change.PlayerId,
                    PlayerName = points.PlayerName(change.PlayerId),
                    Kind = "CAPTURE",
                    Label = $"Point {change.PointId}",
                    Detail = change.IsFirstCapture
                        ? "first capture"
                        : $"from {points.PlayerName(change.PreviousPlayerId)}",
                });
            }
        }
        foreach (var chat in replay.Chat)
        {
            events.Add(new GameEvent
            {
                Tick = chat.Tick,
                Seconds = chat.Tick / 8.0,
                TimeLabel = Timeline.FormatTick(chat.Tick),
                PlayerId = chat.PlayerId,
                PlayerName = chat.Sender,
                Kind = "CHAT",
                Label = chat.Sender,
                Detail = chat.Content,
            });
        }
        events.Sort((a, b) => a.Tick.CompareTo(b.Tick));

        // Serialize unit production per building: a queue builds one unit at a
        // time, so a queued unit starts when the one ahead of it finishes.
        // Cancelled orders were removed from the event list already.
        foreach (var group in events
                     .Where(e => e.Kind == "UNIT" && e.BuildTimeSeconds > 0)
                     .GroupBy(e => (e.PlayerId, e.EntityId)))
        {
            var queue = group.OrderBy(e => e.Tick).ToList();
            var cursor = 0.0;
            foreach (var e in queue)
            {
                var start = Math.Max(e.Seconds, cursor);
                var end = start + e.BuildTimeSeconds;
                e.StartSeconds = start;
                e.EndSeconds = end;
                cursor = end;
            }
        }

        // Buildings and upgrades are not queued behind one another: each order
        // starts when it is issued and runs for its own build time.
        foreach (var e in events.Where(e => e.Kind is "BUILDING" or "UPGRADE" && e.BuildTimeSeconds > 0))
        {
            e.StartSeconds = e.Seconds;
            e.EndSeconds = e.Seconds + e.BuildTimeSeconds;
        }
        report.Events = events;

        // Production composition per player.
        foreach (var row in report.Players)
        {
            var groups = orders
                .Where(o => o.Entry.PlayerId == row.PlayerId)
                .GroupBy(o => (o.Entry.Category, o.Entry.Name))
                .Select(g => new CompositionEntry
                {
                    PlayerName = row.Name,
                    Category = g.Key.Category,
                    Name = g.Key.Name,
                    Count = g.Count(),
                    Manpower = g.Sum(x => x.Mp),
                    Munitions = g.Sum(x => x.Mu),
                    Fuel = g.Sum(x => x.Fuel),
                })
                .OrderByDescending(c => c.Count)
                .ThenBy(c => c.Name)
                .ToList();
            report.Composition[row.PlayerId] = groups;
        }

        report.TotalCommands = report.Players.Sum(p => p.Commands);
        report.TotalOrders = report.Players.Sum(p => p.TotalOrders);
        if (report.Players.Count == 0)
            report.Notes.Add("No player IDs could be linked; metrics are unavailable.");
        if (economy.Coverage < 0.8)
            report.Notes.Add($"Cost coverage is {economy.Coverage * 100:0.0}%; spending is an estimate.");
        return report;
    }

    private static int RollingActions(Dictionary<int, List<int>> ticksByPlayer, int playerId, int tick, double windowSeconds)
    {
        if (!ticksByPlayer.TryGetValue(playerId, out var ticks) || ticks.Count == 0) return 0;
        var low = tick - (int)(windowSeconds * 8);
        return UpperBound(ticks, tick) - LowerBound(ticks, low);
    }

    private static int LowerBound(List<int> list, int value)
    {
        int lo = 0, hi = list.Count;
        while (lo < hi)
        {
            var mid = (lo + hi) / 2;
            if (list[mid] < value) lo = mid + 1; else hi = mid;
        }
        return lo;
    }

    private static int UpperBound(List<int> list, int value)
    {
        int lo = 0, hi = list.Count;
        while (lo < hi)
        {
            var mid = (lo + hi) / 2;
            if (list[mid] <= value) lo = mid + 1; else hi = mid;
        }
        return lo;
    }
}

/// <summary>
/// Tracks live metrics from the shim's snapshots: army value, income rates,
/// casualties and floating resources. One instance per replay session.
/// </summary>
public sealed class LiveMetrics
{
    private const double IncomeWindowSeconds = 60.0;

    private sealed class PlayerTrack
    {
        public uint PlayerId;
        public readonly List<(double Seconds, double Manpower, double Munitions, double Fuel)> Resources = new();
        public readonly List<EconomySample> History = new();
        public readonly HashSet<uint> SeenSquads = new();
        public readonly Dictionary<uint, int> AliveByBlueprint = new();
        public readonly Dictionary<uint, int> CasualtyByBlueprint = new();
        public double ArmyValue;
        public double ArmyManpower;
        public double ArmyMunitions;
        public double ArmyFuel;
        public int SquadCount;
        public int Casualties;
        public int UnitsBuilt;
        public int SpentManpower, SpentMunitions, SpentFuel;
        public double Pop, PopCap, Manpower, Munitions, Fuel;
        public double IncomeManpower, IncomeMunitions, IncomeFuel;
        public double LastHistorySeconds = -1;
    }

    private readonly Dictionary<uint, PlayerTrack> _tracks = new();
    private readonly IReadOnlyDictionary<uint, string>? _blueprintNames;
    private double _lastSeconds = -1;

    public LiveMetrics(IReadOnlyDictionary<uint, string>? blueprintNames = null)
    {
        _blueprintNames = blueprintNames;
    }

    public void Reset()
    {
        _tracks.Clear();
        _lastSeconds = -1;
    }

    public void Apply(SnapshotData snapshot)
    {
        var seconds = snapshot.Tick / 8.0;
        if (seconds < _lastSeconds) Reset();
        _lastSeconds = seconds;

        // Resources and population.
        foreach (var player in snapshot.Players)
        {
            var track = Track(player.PlayerId);
            track.Manpower = player.Manpower;
            track.Munitions = player.Munitions;
            track.Fuel = player.Fuel;
            track.Pop = player.Pop;
            track.PopCap = player.PopCap;
            track.Resources.Add((seconds, player.Manpower, player.Munitions, player.Fuel));
            var cutoff = seconds - IncomeWindowSeconds * 2;
            while (track.Resources.Count > 2 && track.Resources[0].Seconds < cutoff)
                track.Resources.RemoveAt(0);
            ComputeIncome(track, seconds);
        }

        // Army value, production and casualties from the squad list.
        var squadsByOwner = snapshot.Squads.GroupBy(s => s.OwnerId)
            .ToDictionary(g => g.Key, g => g.ToList());
        foreach (var (playerId, track) in _tracks)
        {
            var squads = squadsByOwner.GetValueOrDefault(playerId) ?? new List<ReplayEnhancerSquadSnap>();
            var current = new Dictionary<uint, uint>();
            double value = 0, armyMp = 0, armyMu = 0, armyFuel = 0;
            foreach (var squad in squads)
            {
                current[squad.RuntimeId] = squad.BlueprintId;
                var info = Blueprints.ByHash(squad.BlueprintId, _blueprintNames);
                if (info != null)
                {
                    var health = Math.Clamp(squad.HealthFraction, 0f, 1f);
                    value += info.TotalCost * health;
                    armyMp += info.Manpower * health;
                    armyMu += info.Munitions * health;
                    armyFuel += info.Fuel * health;
                }
                if (track.SeenSquads.Add(squad.RuntimeId))
                {
                    track.UnitsBuilt++;
                    if (info != null)
                    {
                        track.SpentManpower += info.Manpower;
                        track.SpentMunitions += info.Munitions;
                        track.SpentFuel += info.Fuel;
                    }
                }
            }

            // A squad that vanished since the previous snapshot is a casualty.
            var currentCounts = current.Values.GroupBy(b => b).ToDictionary(g => g.Key, g => g.Count());
            foreach (var (blueprintId, previous) in track.AliveByBlueprint)
            {
                var now = currentCounts.GetValueOrDefault(blueprintId);
                if (now < previous)
                {
                    var lost = previous - now;
                    track.Casualties += lost;
                    track.CasualtyByBlueprint[blueprintId] =
                        track.CasualtyByBlueprint.GetValueOrDefault(blueprintId) + lost;
                }
            }
            track.AliveByBlueprint.Clear();
            foreach (var (blueprintId, count) in currentCounts)
                track.AliveByBlueprint[blueprintId] = count;
            track.ArmyValue = value;
            track.ArmyManpower = armyMp;
            track.ArmyMunitions = armyMu;
            track.ArmyFuel = armyFuel;
            track.SquadCount = squads.Count;

            // One history sample per second for live charts.
            if (seconds - track.LastHistorySeconds >= 1.0)
            {
                track.LastHistorySeconds = seconds;
                track.History.Add(new EconomySample
                {
                    Seconds = seconds,
                    Manpower = track.Manpower,
                    Munitions = track.Munitions,
                    Fuel = track.Fuel,
                    Pop = track.Pop,
                    PopCap = track.PopCap,
                    ArmyValue = track.ArmyValue,
                });
                if (track.History.Count > 3600) track.History.RemoveAt(0);
            }
        }
    }

    private PlayerTrack Track(uint playerId)
    {
        if (!_tracks.TryGetValue(playerId, out var track))
            _tracks[playerId] = track = new PlayerTrack { PlayerId = playerId };
        return track;
    }

    private static void ComputeIncome(PlayerTrack track, double seconds)
    {
        if (track.Resources.Count < 2)
        {
            track.IncomeManpower = track.IncomeMunitions = track.IncomeFuel = 0;
            return;
        }
        // Sum only the positive deltas inside the window: spending shows up as
        // a drop, which is ignored, so the result approximates gross income
        // rather than the net change in floating resources.
        var windowStart = seconds - IncomeWindowSeconds;
        var samples = track.Resources.Where(s => s.Seconds >= windowStart).ToList();
        if (samples.Count < 2) samples = track.Resources.ToList();
        var span = samples[^1].Seconds - samples[0].Seconds;
        if (span < 1.0)
        {
            track.IncomeManpower = track.IncomeMunitions = track.IncomeFuel = 0;
            return;
        }
        double mp = 0, mu = 0, fuel = 0;
        for (var i = 1; i < samples.Count; i++)
        {
            mp += Math.Max(0, samples[i].Manpower - samples[i - 1].Manpower);
            mu += Math.Max(0, samples[i].Munitions - samples[i - 1].Munitions);
            fuel += Math.Max(0, samples[i].Fuel - samples[i - 1].Fuel);
        }
        var minutes = span / 60.0;
        track.IncomeManpower = mp / minutes;
        track.IncomeMunitions = mu / minutes;
        track.IncomeFuel = fuel / minutes;
    }

    public bool TryGet(uint playerId, out PlayerMetrics metrics)
    {
        metrics = new PlayerMetrics();
        if (!_tracks.TryGetValue(playerId, out var track)) return false;
        metrics = new PlayerMetrics
        {
            PlayerId = (int)track.PlayerId,
            ArmyValue = track.ArmyValue,
            ArmyManpower = track.ArmyManpower,
            ArmyMunitions = track.ArmyMunitions,
            ArmyFuel = track.ArmyFuel,
            SquadCount = track.SquadCount,
            Casualties = track.Casualties,
            UnitsOrdered = track.UnitsBuilt,
            SpentManpower = track.SpentManpower,
            SpentMunitions = track.SpentMunitions,
            SpentFuel = track.SpentFuel,
            PopUsed = track.Pop,
            PopCap = track.PopCap,
            Manpower = track.Manpower,
            Munitions = track.Munitions,
            Fuel = track.Fuel,
            IncomeManpower = track.IncomeManpower,
            IncomeMunitions = track.IncomeMunitions,
            IncomeFuel = track.IncomeFuel,
        };
        return true;
    }

    public IEnumerable<PlayerMetrics> All()
    {
        foreach (var playerId in _tracks.Keys)
            if (TryGet(playerId, out var metrics)) yield return metrics;
    }

    /// <summary>Alive squads by blueprint, for the live composition view.</summary>
    public bool TryGetComposition(uint playerId, out List<CompositionEntry> entries)
    {
        entries = new List<CompositionEntry>();
        if (!_tracks.TryGetValue(playerId, out var track)) return false;
        foreach (var (blueprintId, count) in track.AliveByBlueprint)
        {
            var info = Blueprints.ByHash(blueprintId, _blueprintNames);
            entries.Add(new CompositionEntry
            {
                Category = "UNIT",
                Name = info?.Name ?? Blueprints.DisplayName(blueprintId, _blueprintNames),
                Count = count,
                Manpower = (info?.Manpower ?? 0) * count,
                Munitions = (info?.Munitions ?? 0) * count,
                Fuel = (info?.Fuel ?? 0) * count,
            });
        }
        entries.Sort((a, b) => b.Count.CompareTo(a.Count));
        return true;
    }

    /// <summary>Lost squads by blueprint.</summary>
    public bool TryGetCasualties(uint playerId, out List<CompositionEntry> entries)
    {
        entries = new List<CompositionEntry>();
        if (!_tracks.TryGetValue(playerId, out var track)) return false;
        foreach (var (blueprintId, count) in track.CasualtyByBlueprint)
        {
            var info = Blueprints.ByHash(blueprintId, _blueprintNames);
            entries.Add(new CompositionEntry
            {
                Category = "UNIT",
                Name = info?.Name ?? Blueprints.DisplayName(blueprintId, _blueprintNames),
                Count = count,
                Manpower = (info?.Manpower ?? 0) * count,
                Munitions = (info?.Munitions ?? 0) * count,
                Fuel = (info?.Fuel ?? 0) * count,
            });
        }
        entries.Sort((a, b) => b.Count.CompareTo(a.Count));
        return true;
    }

    /// <summary>Live history samples (one per second) for charts.</summary>
    public bool TryGetHistory(uint playerId, out List<EconomySample> samples)
    {
        samples = new List<EconomySample>();
        if (!_tracks.TryGetValue(playerId, out var track)) return false;
        samples = track.History;
        return true;
    }
}
