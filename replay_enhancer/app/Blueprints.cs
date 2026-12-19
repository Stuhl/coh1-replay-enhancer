using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace ReplayEnhancer;

/// <summary>
/// One squad blueprint extracted from the local game installation.
/// </summary>
public sealed class BlueprintInfo
{
    public string Path { get; set; } = "";
    public string Name { get; set; } = "";
    public string Faction { get; set; } = "";
    public int Manpower { get; set; }
    public int Munitions { get; set; }
    public int Fuel { get; set; }
    public int Pop { get; set; }
    public double BuildTime { get; set; }
    public int Hitpoints { get; set; }
    public List<string> Entities { get; set; } = new();

    /// <summary>Total resource cost as a single scalar (manpower-weighted).</summary>
    public int TotalCost => Manpower + Munitions * 2 + Fuel * 4;
}

/// <summary>
/// Blueprint catalogue generated from the user's own CoH installation by
/// tools/build_blueprints.py. Maps live BP_GetName paths to display names and
/// costs. Nothing here is redistributed game data: the JSON is produced
/// locally from the user's installation.
/// </summary>
public static class Blueprints
{
    private static Dictionary<string, BlueprintInfo> _byPath = new();
    private static Dictionary<uint, BlueprintInfo> _byHash = new();
    private static bool _loaded;

    public static int Count => _byPath.Count;
    public static bool Loaded => _loaded;

    public static void Load()
    {
        if (_loaded) return;
        _loaded = true;
        var path = Path.Combine(AppContext.BaseDirectory, "Data", "blueprints.json");
        if (!File.Exists(path)) return;
        try
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(path));
            if (!doc.RootElement.TryGetProperty("squads", out var squads)) return;
            foreach (var entry in squads.EnumerateObject())
            {
                var value = entry.Value;
                var info = new BlueprintInfo
                {
                    Path = entry.Name,
                    Name = value.TryGetProperty("name", out var n) ? n.GetString() ?? "" : "",
                    Faction = value.TryGetProperty("faction", out var f) ? f.GetString() ?? "" : "",
                    Manpower = value.TryGetProperty("manpower", out var mp) ? mp.GetInt32() : 0,
                    Munitions = value.TryGetProperty("munitions", out var mu) ? mu.GetInt32() : 0,
                    Fuel = value.TryGetProperty("fuel", out var fu) ? fu.GetInt32() : 0,
                    Pop = value.TryGetProperty("pop", out var pop) ? pop.GetInt32() : 0,
                    BuildTime = value.TryGetProperty("build_time", out var bt) ? bt.GetDouble() : 0,
                    Hitpoints = value.TryGetProperty("hitpoints", out var hp) ? hp.GetInt32() : 0,
                };
                if (value.TryGetProperty("entities", out var entities))
                    foreach (var e in entities.EnumerateArray())
                        info.Entities.Add(e.GetString() ?? "");
                _byPath[entry.Name] = info;
            }
        }
        catch
        {
            // A missing or malformed catalogue must not break the app; metrics
            // simply fall back to unknown blueprints.
        }
    }

    /// <summary>Normalises a BP_GetName path to the catalogue key form.</summary>
    public static string Normalise(string path)
    {
        var value = path.Replace('\\', '/').ToLowerInvariant();
        if (value.EndsWith(".lua") || value.EndsWith(".rgd")) value = value[..^4];
        if (value.StartsWith("attrib/")) value = value[7..];
        return value;
    }

    /// <summary>FNV-1a 32-bit hash, matching the shim's hashBlueprint.</summary>
    public static uint Hash(string text)
    {
        uint hash = 2166136261u;
        foreach (var c in text)
        {
            hash ^= c;
            hash *= 16777619u;
        }
        return hash;
    }

    public static BlueprintInfo? ByPath(string path)
    {
        Load();
        return _byPath.GetValueOrDefault(Normalise(path));
    }

    private static List<(string Leaf, BlueprintInfo Info)>? _orderCandidates;

    private static string Stem(string text)
    {
        var value = text.ToLowerInvariant();
        var builder = new System.Text.StringBuilder(value.Length);
        foreach (var c in value)
            if (char.IsLetterOrDigit(c)) builder.Append(c);
        value = builder.ToString();
        if (value.EndsWith("s")) value = value[..^1];
        return value;
    }

    /// <summary>
    /// Resolves a replay order name (e.g. "Riflemen", "Engineers") to a squad
    /// blueprint. Order names are English while blueprint names are localised,
    /// so matching uses the blueprint path leaf with a common-prefix score.
    /// Used to attach build times to orders for the production bar.
    /// </summary>
    public static BlueprintInfo? ByOrderName(string orderName)
    {
        Load();
        if (_orderCandidates == null)
        {
            _orderCandidates = new List<(string, BlueprintInfo)>();
            foreach (var info in _byPath.Values)
            {
                var leaf = info.Path.Split('/')[^1];
                _orderCandidates.Add((Stem(leaf), info));
                if (info.Name.Length > 0) _orderCandidates.Add((Stem(info.Name), info));
            }
        }
        var stem = Stem(orderName);
        if (stem.Length < 3) return null;
        BlueprintInfo? best = null;
        var bestScore = 0;
        foreach (var (candidate, info) in _orderCandidates)
        {
            if (candidate.Length < 3) continue;
            var limit = Math.Min(stem.Length, candidate.Length);
            var common = 0;
            while (common < limit && stem[common] == candidate[common]) common++;
            if (common < 5) continue;
            // Prefer the longest shared prefix, then the closest length.
            var score = common * 100 - Math.Abs(stem.Length - candidate.Length);
            if (score > bestScore)
            {
                bestScore = score;
                best = info;
            }
        }
        return best;
    }

    /// <summary>
    /// Resolves a live blueprint hash. The shim emits the raw BP_GetName string
    /// in EV_BLUEPRINT records, so the hash is computed over that raw string.
    /// </summary>
    public static BlueprintInfo? ByHash(uint hash, IReadOnlyDictionary<uint, string>? names)
    {
        Load();
        if (_byHash.TryGetValue(hash, out var cached)) return cached;
        if (names == null || !names.TryGetValue(hash, out var raw)) return null;
        var info = ByPath(raw);
        if (info != null) _byHash[hash] = info;
        return info;
    }

    /// <summary>Display name for a live blueprint, falling back to the raw path.</summary>
    public static string DisplayName(uint hash, IReadOnlyDictionary<uint, string>? names)
    {
        var info = ByHash(hash, names);
        if (info != null && info.Name.Length > 0) return info.Name;
        if (names != null && names.TryGetValue(hash, out var raw))
        {
            var leaf = Normalise(raw).Split('/')[^1].Replace('_', ' ');
            return leaf.Length > 0 ? char.ToUpperInvariant(leaf[0]) + leaf[1..] : raw;
        }
        return $"Blueprint {hash:X8}";
    }
}
