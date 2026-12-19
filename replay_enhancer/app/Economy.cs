using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace ReplayEnhancer;

/// <summary>
/// Estimated resource spending from decoded orders.
/// Ported from coh_economy.py. Estimates, not a resource ledger.
/// </summary>
public static class Economy
{
    public const int CancelQueueOpcode = 0x35;
    public const int CancelConstructionOpcode = 0x2F;

    private static readonly HashSet<string> CostedCategories =
        new() { "UNIT", "BUILDING", "UPGRADE", "SPECIAL_ABILITY" };

    private static Dictionary<string, Dictionary<string, (int Mp, int Mu, int Fuel)>>? _costs;
    private static string _version = "1";

    private static void LoadCosts()
    {
        if (_costs != null) return;
        _costs = new Dictionary<string, Dictionary<string, (int, int, int)>>();
        var path = Path.Combine(AppContext.BaseDirectory, "Data", "costs.json");
        if (!File.Exists(path)) return;
        using var doc = JsonDocument.Parse(File.ReadAllText(path));
        var root = doc.RootElement;
        if (root.TryGetProperty("version", out var v)) _version = v.GetString() ?? "1";
        if (!root.TryGetProperty("costs", out var costs)) return;
        foreach (var cat in costs.EnumerateObject())
        {
            var table = new Dictionary<string, (int, int, int)>();
            foreach (var item in cat.Value.EnumerateObject())
            {
                var arr = item.Value;
                table[item.Name] = (arr[0].GetInt32(), arr[1].GetInt32(), arr[2].GetInt32());
            }
            _costs[cat.Name] = table;
        }
    }

    /// <summary>Looks up a cost by category and display name, if priced.</summary>
    public static bool TryGetCost(string category, string name, out (int Mp, int Mu, int Fuel) cost)
    {
        LoadCosts();
        cost = default;
        var table = _costs!.GetValueOrDefault(category);
        if (table == null || !table.TryGetValue(name, out cost)) return false;
        return true;
    }

    public static EconomyReport Estimate(ReplayData replay)
    {
        LoadCosts();
        var report = new EconomyReport { TableVersion = _version };
        var rows = new Dictionary<string, EconomyRow>();
        var cancelKeys = new HashSet<(int EntityId, int OrderIndex)>();
        foreach (var action in replay.Actions)
        {
            if (action.CommandId is CancelQueueOpcode or CancelConstructionOpcode && action.EntityId != null)
                cancelKeys.Add((action.EntityId.Value, action.ObjectId));
        }

        int priced = 0, unpriced = 0;
        foreach (var entry in replay.AllOrders)
        {
            if (!CostedCategories.Contains(entry.Category)) continue;
            if (!rows.TryGetValue(entry.PlayerName, out var row))
                rows[entry.PlayerName] = row = new EconomyRow { Name = entry.PlayerName };
            var table = _costs!.GetValueOrDefault(entry.Category);
            if (table == null || !table.TryGetValue(entry.Name, out var cost))
            {
                row.UnpricedOrders++;
                unpriced++;
                if (!row.UnpricedNames.Contains(entry.Name)) row.UnpricedNames.Add(entry.Name);
                continue;
            }
            priced++;
            row.PricedOrders++;
            row.GrossManpower += cost.Mp;
            row.GrossMunitions += cost.Mu;
            row.GrossFuel += cost.Fuel;
            var cancelled = entry.Cancelled ||
                            (entry.EntityId != null && cancelKeys.Contains((entry.EntityId.Value, 1)));
            if (cancelled)
            {
                row.CancelledManpower += cost.Mp;
                row.CancelledMunitions += cost.Mu;
                row.CancelledFuel += cost.Fuel;
            }
            row.Manpower = row.GrossManpower - row.CancelledManpower;
            row.Munitions = row.GrossMunitions - row.CancelledMunitions;
            row.Fuel = row.GrossFuel - row.CancelledFuel;
        }
        report.Players = rows.Values.OrderBy(r => r.Name).ToList();
        report.Coverage = priced + unpriced > 0 ? priced / (double)(priced + unpriced) : 0.0;
        return report;
    }
}
