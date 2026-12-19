using System;
using System.Collections.Generic;
using System.Linq;

namespace ReplayEnhancer;

/// <summary>
/// Player attribution, build orders and command analytics.
/// Ported from coh_timeline.py.
/// </summary>
public static class Timeline
{
    public const int DoctrineOpcode = 0x62;
    public const int ReinforceOpcode = 0x33;
    public const int CancelQueueOpcode = 0x35;
    public const int CancelConstructionOpcode = 0x2F;

    /// <summary>How far back (ticks) a cancel-queue fallback may look for its order.</summary>
    private const int FallbackWindowTicks = 8 * 120;
    /// <summary>How far back (ticks) a construction cancel may look for its building.</summary>
    private const int ConstructionWindowTicks = 8 * 300;

    private static bool IsUnitOpcode(int id) => id is 0x03 or 0x52;
    private static bool IsUpgradeOpcode(int id) => id is 0x34 or 0x14;
    private static bool IsBuildingOpcode(int id) => id is 0x57 or 0x64;

    private static readonly Dictionary<string, HashSet<int>> DoctrineFactionHints = new()
    {
        ["allies"] = new HashSet<int> { 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09, 0x0A, 0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x11, 0x12, 0x13, 0x14, 0x15, 0x16, 0x17 },
        // Wehrmacht doctrines are 0xBA-0xC8 and 0x109-0x10F. The 0x127-0x13B
        // range is Panzer Elite (Luftwaffe Tactics, Scorched Earth, Tank
        // Destroyer Tactics, ...); misclassifying it as Wehrmacht left Panzer
        // Elite players unlinked.
        ["axis"] = new HashSet<int> { 0xBA, 0xBB, 0xBC, 0xBD, 0xBE, 0xBF, 0xC0, 0xC2, 0xC3, 0xC4, 0xC5, 0xC6, 0xC7, 0xC8, 0x109, 0x10A, 0x10B, 0x10C, 0x10D, 0x10E, 0x10F },
        ["allies_commonwealth"] = new HashSet<int> { 0x13C, 0x13D, 0x13E, 0x13F, 0x140, 0x141, 0x142, 0x143, 0x144, 0x145, 0x146, 0x147, 0x148, 0x149, 0x14A, 0x14B, 0x14C, 0x14D, 0x14E, 0x14F, 0x150 },
        ["axis_panzer_elite"] = new HashSet<int> { 0x127, 0x128, 0x129, 0x12A, 0x12B, 0x12C, 0x12D, 0x12E, 0x12F, 0x130, 0x131, 0x132, 0x133, 0x134, 0x135, 0x136, 0x137, 0x138, 0x139, 0x13A, 0x13B },
    };

    public static void LinkPlayerIds(ReplayData replay)
    {
        var players = replay.Players;
        var byName = players.ToDictionary(p => p.Name, p => p);
        var assigned = new Dictionary<int, PlayerRecord>();

        // 1. Chat senders name their own player ID.
        foreach (var message in replay.Chat)
        {
            if (message.PlayerId == 0 || !byName.TryGetValue(message.Sender, out var player)) continue;
            if (assigned.TryGetValue(message.PlayerId, out var existing) && !ReferenceEquals(existing, player)) continue;
            assigned.TryAdd(message.PlayerId, player);
        }

        // 2. Doctrine picks: faction-specific, constrains the owner.
        var doctrineByPlayer = new Dictionary<int, HashSet<int>>();
        foreach (var action in replay.Actions)
        {
            if (action.CommandId != DoctrineOpcode) continue;
            if (!doctrineByPlayer.TryGetValue(action.PlayerId, out var set))
                doctrineByPlayer[action.PlayerId] = set = new HashSet<int>();
            set.Add(action.ObjectId);
        }
        foreach (var (playerId, doctrineIds) in doctrineByPlayer)
        {
            if (assigned.ContainsKey(playerId)) continue;
            var factions = DoctrineFactionHints
                .Where(kv => doctrineIds.Overlaps(kv.Value))
                .Select(kv => kv.Key)
                .ToHashSet();
            if (factions.Count == 0) continue;
            var candidates = players
                .Where(p => factions.Contains(p.RaceId) && !assigned.Values.Contains(p))
                .ToList();
            if (candidates.Count == 1) assigned[playerId] = candidates[0];
        }

        // 3. Fixed start: slot + 1000 when nothing else was assigned.
        if (assigned.Count == 0)
        {
            for (var i = 0; i < players.Count; i++)
                assigned[1000 + players[i].Slot] = players[i];
        }

        // 4. Fallback: if a player is still unlinked and exactly one action
        // player ID is unassigned, pair them. This keeps every player visible
        // in the overlay even when doctrine evidence is missing.
        var actionIds = replay.Actions.Select(a => a.PlayerId).Distinct().OrderBy(id => id).ToList();
        var unlinked = players.Where(p => !assigned.Values.Contains(p)).ToList();
        var freeIds = actionIds.Where(id => !assigned.ContainsKey(id)).ToList();
        if (unlinked.Count > 0 && unlinked.Count == freeIds.Count)
        {
            for (var i = 0; i < unlinked.Count; i++)
                assigned[freeIds[i]] = unlinked[i];
        }

        foreach (var player in players) player.Id = null;
        foreach (var (playerId, player) in assigned) player.Id = playerId;

        foreach (var (playerId, doctrineIds) in doctrineByPlayer)
        {
            if (!assigned.TryGetValue(playerId, out var player)) continue;
            player.DoctrineIds = doctrineIds.OrderBy(x => x).ToList();
            player.DoctrineNames = player.DoctrineIds
                .Select(id => Definitions.Doctrines.GetValueOrDefault(id, $"Unknown Doctrinal 0x{id:X}"))
                .ToList();
        }

        replay.PlayerNames = players
            .Where(p => p.Id != null)
            .ToDictionary(p => p.Id!.Value, p => p.Name);
    }

    private static string? LabelFor(ActionRecord action)
    {
        var command = action.Command;
        if (command == null) return null;
        return command.Type is "UNIT" or "BUILDING" or "UPGRADE" or "DOCTRINAL" or "SPECIAL_ABILITY"
            ? command.Name
            : null;
    }

    public static string FormatTick(int tick)
    {
        var total = tick / 8.0;
        var minutes = (int)(total / 60);
        var seconds = total - minutes * 60;
        return $"{minutes:00}:{seconds:00.00}";
    }

    /// <summary>
    /// Marks orders removed by cancel packets. Ported from the upstream
    /// @fknoobs/replay-parser cancel linking:
    /// <list type="bullet">
    /// <item><c>0x35</c> (cancel queue) names the queue owner and the 1-based
    /// order index on that owner; when the index points past the known orders
    /// the most recent production/upgrade order or reinforce on the same
    /// entity within two minutes is used instead.</item>
    /// <item><c>0x2F</c> (cancel construction) names the building site, which
    /// no placement packet carries, so it is matched to the player's most
    /// recent placed building that was not cancelled yet, within five minutes.</item>
    /// </list>
    /// </summary>
    public static void LinkCancelledOrders(ReplayData replay)
    {
        var actions = replay.Actions;
        var ordersByEntity = new Dictionary<int, List<ActionRecord>>();
        var lastReinforceByEntity = new Dictionary<int, ActionRecord>();

        static ActionRecord? Recent(ActionRecord cancel, ActionRecord? order) =>
            order != null && cancel.Tick - order.Tick <= FallbackWindowTicks ? order : null;

        foreach (var action in actions)
        {
            if (action.EntityId == null) continue;
            var entityId = action.EntityId.Value;

            if (IsUnitOpcode(action.CommandId) || IsUpgradeOpcode(action.CommandId))
            {
                if (!ordersByEntity.TryGetValue(entityId, out var list))
                    ordersByEntity[entityId] = list = new List<ActionRecord>();
                list.Add(action);
                continue;
            }

            if (action.CommandId == ReinforceOpcode)
            {
                lastReinforceByEntity[entityId] = action;
                continue;
            }

            if (action.CommandId != CancelQueueOpcode) continue;

            var orders = ordersByEntity.GetValueOrDefault(entityId) ?? new List<ActionRecord>();
            var lastOrder = Recent(action, orders.Count > 0 ? orders[^1] : null);
            var lastReinforce = Recent(action, lastReinforceByEntity.GetValueOrDefault(entityId));
            ActionRecord? latest;
            if (lastOrder != null && lastReinforce != null)
                latest = lastReinforce.Tick > lastOrder.Tick ? lastReinforce : lastOrder;
            else
                latest = lastOrder ?? lastReinforce;

            ActionRecord? target = null;
            var index = action.ObjectId - 1;
            if (index >= 0 && index < orders.Count) target = orders[index];
            target ??= latest;
            if (target == null) continue;

            target.Cancelled = true;
            target.CancelTick = action.Tick;
        }

        // Construction cancels: the cancel names the building site, but the
        // placement packet does not, so match the player's most recent placed
        // building that was not cancelled yet, within five minutes. Repeated
        // cancels of the same site are linked once.
        var placedByPlayer = new Dictionary<int, List<ActionRecord>>();
        var cancelledSites = new HashSet<(int PlayerId, int EntityId)>();

        foreach (var action in actions)
        {
            if (IsBuildingOpcode(action.CommandId))
            {
                if (!placedByPlayer.TryGetValue(action.PlayerId, out var placed))
                    placedByPlayer[action.PlayerId] = placed = new List<ActionRecord>();
                placed.Add(action);
                continue;
            }

            if (action.CommandId != CancelConstructionOpcode || action.ObjectId != 0) continue;

            if (action.EntityId != null)
            {
                var site = (action.PlayerId, action.EntityId.Value);
                if (!cancelledSites.Add(site)) continue;
            }

            if (!placedByPlayer.TryGetValue(action.PlayerId, out var placedList) || placedList.Count == 0)
                continue;
            var target = placedList[^1];
            if (action.Tick - target.Tick > ConstructionWindowTicks) continue;

            placedList.RemoveAt(placedList.Count - 1);
            target.Cancelled = true;
            target.CancelTick = action.Tick;
        }
    }

    public static void BuildOrder(ReplayData replay)
    {
        var nameById = replay.PlayerNames;
        var entries = new List<BuildOrderEntry>();
        foreach (var action in replay.Actions)
        {
            var label = LabelFor(action);
            if (label == null) continue;
            entries.Add(new BuildOrderEntry
            {
                Tick = action.Tick,
                TimeSeconds = Math.Round(action.Tick / 8.0, 2),
                TimeLabel = FormatTick(action.Tick),
                PlayerId = action.PlayerId,
                PlayerName = nameById.GetValueOrDefault(action.PlayerId, $"Player {action.PlayerId}"),
                Category = action.Command!.Type,
                Name = label,
                Known = action.Command.Known,
                ObjectId = action.ObjectId,
                EntityId = action.EntityId,
                Position = action.Position,
                Cancelled = action.Cancelled,
                CancelTick = action.CancelTick,
            });
        }
        // Cancelled orders are kept in AllOrders for the economy breakdown but
        // removed from the build order the UI and metrics consume.
        replay.AllOrders = entries;
        replay.BuildOrder = entries.Where(e => !e.Cancelled).ToList();
    }

    public static void CommandStats(ReplayData replay)
    {
        var byPlayer = new Dictionary<int, List<ActionRecord>>();
        foreach (var action in replay.Actions)
        {
            if (!byPlayer.TryGetValue(action.PlayerId, out var list))
                byPlayer[action.PlayerId] = list = new List<ActionRecord>();
            list.Add(action);
        }

        static bool IsTakeover(ActionRecord a) => a.CommandId == 0x6A && a.ObjectId == 0x4;
        static bool IsExcluded(ActionRecord a) =>
            IsTakeover(a) || (a.CommandId == 0x37 && Definitions.CpmExcludedUnitCommandIds.Contains(a.ObjectId));

        foreach (var player in replay.Players)
        {
            if (player.Id == null) continue;
            var playerActions = byPlayer.GetValueOrDefault(player.Id.Value) ?? new List<ActionRecord>();
            var takeoverIndex = playerActions.FindIndex(IsTakeover);
            var eligible = takeoverIndex >= 0 ? playerActions.Take(takeoverIndex + 1) : playerActions;
            var keys = new HashSet<(int, int, int)>();
            foreach (var a in eligible)
            {
                if (IsExcluded(a)) continue;
                keys.Add((a.Tick, a.CommandId, a.ObjectId));
            }
            var minutes = takeoverIndex >= 0
                ? Math.Max(playerActions[takeoverIndex].Tick / 8.0 / 60.0, 1 / 60.0)
                : Math.Max(replay.DurationSeconds / 60.0, 1 / 60.0);
            replay.CommandStats[player.Name] = new PlayerStats
            {
                PlayerId = player.Id.Value,
                Commands = keys.Count,
                Minutes = Math.Round(minutes, 3),
                Cpm = keys.Count > 0 ? (int)Math.Round(keys.Count / minutes) : 0,
                AiTakeoverTick = takeoverIndex >= 0 ? playerActions[takeoverIndex].Tick : null,
            };
        }
    }
}
