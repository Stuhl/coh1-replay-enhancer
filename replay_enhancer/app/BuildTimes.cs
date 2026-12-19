using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace ReplayEnhancer;

/// <summary>
/// Build times for buildings and upgrades, generated from the user's own CoH
/// installation by tools/build_buildtimes.py. Squad build times live in
/// blueprints.json; this covers the other two order categories so the
/// production panel can show progress for them too.
/// </summary>
public static class BuildTimes
{
    private static Dictionary<string, double> _building = new(StringComparer.OrdinalIgnoreCase);
    private static Dictionary<string, double> _upgrade = new(StringComparer.OrdinalIgnoreCase);
    private static bool _loaded;

    public static int Count => _building.Count + _upgrade.Count;

    public static void Load()
    {
        if (_loaded) return;
        _loaded = true;
        var path = Path.Combine(AppContext.BaseDirectory, "Data", "buildtimes.json");
        if (!File.Exists(path)) return;
        try
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(path));
            if (!doc.RootElement.TryGetProperty("build_times", out var times)) return;
            if (times.TryGetProperty("BUILDING", out var buildings))
                _building = ReadTable(buildings);
            if (times.TryGetProperty("UPGRADE", out var upgrades))
                _upgrade = ReadTable(upgrades);
        }
        catch
        {
            // A missing or malformed table must not break the app; the
            // production panel simply skips entries without a build time.
        }
    }

    private static Dictionary<string, double> ReadTable(JsonElement element)
    {
        var table = new Dictionary<string, double>(StringComparer.OrdinalIgnoreCase);
        foreach (var entry in element.EnumerateObject())
        {
            if (entry.Value.ValueKind == JsonValueKind.Number)
                table[entry.Name] = entry.Value.GetDouble();
        }
        return table;
    }

    /// <summary>Build time in seconds for an order, or 0 when unknown.</summary>
    public static double ForOrder(string category, string name)
    {
        Load();
        var table = category switch
        {
            "BUILDING" => _building,
            "UPGRADE" => _upgrade,
            _ => null,
        };
        if (table == null) return 0;
        return table.TryGetValue(name, out var seconds) ? seconds : 0;
    }
}
