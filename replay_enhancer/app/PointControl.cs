using System;
using System.Collections.Generic;
using System.Linq;

namespace ReplayEnhancer;

/// <summary>
/// Strategic point control timeline from capture packets (0x31).
/// Ported from coh_points.py.
/// </summary>
public sealed class PointControl
{
    public const int CaptureOpcode = 0x31;

    private readonly Dictionary<int, List<int>> _pointTicks = new();
    private readonly Dictionary<int, List<PointEvent>> _pointChanges = new();
    private readonly Dictionary<int, string> _nameById;

    public List<PointEvent> Events { get; } = new();
    public List<PointEvent> Changes { get; } = new();
    public List<int> PointIds { get; } = new();
    public double DurationSeconds { get; }

    public PointControl(ReplayData replay)
    {
        DurationSeconds = replay.DurationSeconds;
        _nameById = replay.Players.Where(p => p.Id != null)
            .ToDictionary(p => p.Id!.Value, p => p.Name);

        foreach (var action in replay.Actions)
        {
            if (action.CommandId != CaptureOpcode || action.PointId == null) continue;
            // A capture packet with flag bit 7 set is an in-progress capture
            // order, not a completed capture; it must not change ownership.
            if (!action.CaptureComplete) continue;
            Events.Add(new PointEvent
            {
                Tick = action.Tick,
                TimeSeconds = Math.Round(action.Tick / 8.0, 2),
                TimeLabel = Timeline.FormatTick(action.Tick),
                PlayerId = action.PlayerId,
                PointId = action.PointId.Value,
            });
        }
        Events.Sort((a, b) => a.Tick.CompareTo(b.Tick));

        var owner = new Dictionary<int, int?>();
        foreach (var ev in Events)
        {
            var previous = owner.TryGetValue(ev.PointId, out var prev) ? prev : null;
            if (previous == ev.PlayerId) continue;
            owner[ev.PointId] = ev.PlayerId;
            var change = new PointEvent
            {
                Tick = ev.Tick,
                TimeSeconds = ev.TimeSeconds,
                TimeLabel = ev.TimeLabel,
                PlayerId = ev.PlayerId,
                PointId = ev.PointId,
                PreviousPlayerId = previous,
                IsFirstCapture = previous == null,
            };
            Changes.Add(change);
            if (!_pointTicks.TryGetValue(ev.PointId, out var ticks))
            {
                _pointTicks[ev.PointId] = ticks = new List<int>();
                _pointChanges[ev.PointId] = new List<PointEvent>();
            }
            ticks.Add(change.Tick);
            _pointChanges[ev.PointId].Add(change);
        }
        PointIds.AddRange(_pointTicks.Keys.OrderBy(x => x));
    }

    public string PlayerName(int? playerId) =>
        playerId == null ? "neutral" : _nameById.GetValueOrDefault(playerId.Value, $"Player {playerId}");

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

    public int? OwnerAt(int pointId, int tick)
    {
        if (!_pointTicks.TryGetValue(pointId, out var ticks)) return null;
        var index = BisectRight(ticks, tick);
        if (index == 0) return null;
        return _pointChanges[pointId][index - 1].PlayerId;
    }

    public Dictionary<int, List<int>> HeldAt(int tick)
    {
        var held = new Dictionary<int, List<int>>();
        foreach (var pointId in PointIds)
        {
            var owner = OwnerAt(pointId, tick);
            if (owner == null) continue;
            if (!held.TryGetValue(owner.Value, out var list))
                held[owner.Value] = list = new List<int>();
            list.Add(pointId);
        }
        return held;
    }

    public Dictionary<string, int> CountsAt(int tick)
    {
        var held = HeldAt(tick);
        return held.ToDictionary(kv => PlayerName(kv.Key), kv => kv.Value.Count);
    }

    public int TotalPoints => PointIds.Count;
    public int ContestedPoints => Changes.GroupBy(c => c.PointId).Count(g => g.Count() > 1);
}
