using System;
using System.Collections.Generic;
using System.Linq;

namespace ReplayEnhancer;

/// <summary>
/// Point-in-time state queries: what had each player ordered at tick T.
/// Ported from coh_state.py.
/// </summary>
public sealed class ReplayState
{
    public static readonly string[] CategoryOrder =
        { "DOCTRINAL", "BUILDING", "UPGRADE", "UNIT", "SPECIAL_ABILITY" };

    private readonly ReplayData _replay;
    private readonly Dictionary<int, List<int>> _playerTicks = new();
    private readonly Dictionary<int, List<BuildOrderEntry>> _playerEntries = new();
    private readonly List<ActionRecord> _actions;
    private readonly List<int> _actionTicks;

    public double DurationSeconds { get; }
    public int TotalTicks => (int)(DurationSeconds * 8);

    public ReplayState(ReplayData replay)
    {
        _replay = replay;
        DurationSeconds = replay.DurationSeconds;
        var entries = replay.BuildOrder.OrderBy(e => e.Tick).ToList();
        foreach (var entry in entries)
        {
            if (!_playerTicks.TryGetValue(entry.PlayerId, out var ticks))
            {
                _playerTicks[entry.PlayerId] = ticks = new List<int>();
                _playerEntries[entry.PlayerId] = new List<BuildOrderEntry>();
            }
            ticks.Add(entry.Tick);
            _playerEntries[entry.PlayerId].Add(entry);
        }
        _actions = replay.Actions.OrderBy(a => a.Tick).ToList();
        _actionTicks = _actions.Select(a => a.Tick).ToList();
    }

    public int ClampTick(double tick) => Math.Max(0, Math.Min((int)tick, TotalTicks));

    private static int BisectRight(List<int> list, int value)
    {
        int lo = 0, hi = list.Count;
        while (lo < hi)
        {
            var mid = (lo + hi) / 2;
            if (list[mid] <= value) lo = mid + 1; else hi = mid;
        }
        return lo;
    }

    private static int BisectLeft(List<int> list, int value)
    {
        int lo = 0, hi = list.Count;
        while (lo < hi)
        {
            var mid = (lo + hi) / 2;
            if (list[mid] < value) lo = mid + 1; else hi = mid;
        }
        return lo;
    }

    public List<BuildOrderEntry> OrdersUntil(int playerId, int tick)
    {
        if (!_playerTicks.TryGetValue(playerId, out var ticks)) return new List<BuildOrderEntry>();
        var index = BisectRight(ticks, tick);
        return _playerEntries[playerId].Take(index).ToList();
    }

    public Dictionary<string, Dictionary<string, int>> CountsUntil(int playerId, int tick)
    {
        var result = CategoryOrder.ToDictionary(c => c, _ => new Dictionary<string, int>());
        foreach (var entry in OrdersUntil(playerId, tick))
        {
            if (!result.TryGetValue(entry.Category, out var counts)) continue;
            counts[entry.Name] = counts.GetValueOrDefault(entry.Name) + 1;
        }
        return result;
    }

    public List<BuildOrderEntry> RecentOrders(int tick, double windowSeconds = 30.0, int? playerId = null)
    {
        var low = tick - (int)(windowSeconds * 8);
        var recent = new List<BuildOrderEntry>();
        foreach (var (pid, ticks) in _playerTicks)
        {
            if (playerId != null && pid != playerId) continue;
            var start = BisectLeft(ticks, low);
            var end = BisectRight(ticks, tick);
            for (var i = start; i < end; i++) recent.Add(_playerEntries[pid][i]);
        }
        return recent.OrderBy(e => e.Tick).ToList();
    }

    public List<BuildOrderEntry> UpcomingOrders(int playerId, int tick, int limit = 3)
    {
        if (!_playerTicks.TryGetValue(playerId, out var ticks)) return new List<BuildOrderEntry>();
        var index = BisectRight(ticks, tick);
        return _playerEntries[playerId].Skip(index).Take(limit).ToList();
    }

    public int RollingCommandRate(int playerId, int tick, double windowSeconds = 60.0)
    {
        var low = tick - (int)(windowSeconds * 8);
        var start = BisectLeft(_actionTicks, low);
        var end = BisectRight(_actionTicks, tick);
        var keys = new HashSet<(int, int, int)>();
        for (var i = start; i < end; i++)
        {
            var a = _actions[i];
            if (a.PlayerId != playerId) continue;
            keys.Add((a.Tick, a.CommandId, a.ObjectId));
        }
        if (keys.Count == 0) return 0;
        var minutes = Math.Max(windowSeconds / 60.0, 1 / 60.0);
        return (int)Math.Round(keys.Count / minutes);
    }

    public sealed class PlayerSnapshot
    {
        public int PlayerId { get; set; }
        public string Name { get; set; } = "";
        public string Faction { get; set; } = "";
        public List<string> Doctrines { get; set; } = new();
        public Dictionary<string, Dictionary<string, int>> OrdersByCategory { get; set; } = new();
        public int OrderTotal { get; set; }
        public int Cpm { get; set; }
        public List<(string TimeLabel, double InSeconds, string Category, string Name, bool Known)> Upcoming { get; set; } = new();
    }

    public sealed class Snapshot
    {
        public int Tick { get; set; }
        public double Seconds { get; set; }
        public string TimeLabel { get; set; } = "";
        public double Progress { get; set; }
        public List<PlayerSnapshot> Players { get; set; } = new();
        public List<BuildOrderEntry> RecentOrders { get; set; } = new();
    }

    public Snapshot GetSnapshot(double tick, int? playerId = null)
    {
        var clamped = ClampTick(tick);
        var players = new List<PlayerSnapshot>();
        foreach (var player in _replay.Players)
        {
            if (player.Id == null) continue;
            if (playerId != null && player.Id != playerId) continue;
            var counts = CountsUntil(player.Id.Value, clamped);
            var total = counts.Values.Sum(c => c.Values.Sum());
            players.Add(new PlayerSnapshot
            {
                PlayerId = player.Id.Value,
                Name = player.Name,
                Faction = player.Faction,
                Doctrines = player.DoctrineNames.ToList(),
                OrdersByCategory = counts.Where(kv => kv.Value.Count > 0)
                    .ToDictionary(kv => kv.Key, kv => kv.Value),
                OrderTotal = total,
                Cpm = RollingCommandRate(player.Id.Value, clamped),
                Upcoming = UpcomingOrders(player.Id.Value, clamped)
                    .Select(e => (e.TimeLabel, Math.Round(e.TimeSeconds - clamped / 8.0, 1), e.Category, e.Name, e.Known))
                    .ToList(),
            });
        }
        return new Snapshot
        {
            Tick = clamped,
            Seconds = Math.Round(clamped / 8.0, 3),
            TimeLabel = FormatTime(clamped / 8.0),
            Progress = Math.Round(clamped / (double)Math.Max(1, TotalTicks), 4),
            Players = players,
            RecentOrders = RecentOrders(clamped, playerId: playerId),
        };
    }

    public static string FormatTime(double seconds)
    {
        seconds = Math.Max(0, seconds);
        var minutes = (int)(seconds / 60);
        return $"{minutes:00}:{seconds - minutes * 60:00.00}";
    }
}
