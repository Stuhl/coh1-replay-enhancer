using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;

namespace ReplayEnhancer;

/// <summary>
/// Community object-ID name tables, loaded from Data/definitions.json.
/// Ported from @fknoobs/replay-parser (ISC) / CoHRA.
/// </summary>
public static class Definitions
{
    public static Dictionary<int, string> Units { get; private set; } = new();
    public static Dictionary<int, string> UnitCommands { get; private set; } = new();
    public static Dictionary<int, string> Buildings { get; private set; } = new();
    public static Dictionary<int, string> Doctrines { get; private set; } = new();
    public static Dictionary<int, string> Upgrades { get; private set; } = new();
    public static Dictionary<int, string> SpecialAbilities { get; private set; } = new();
    public static HashSet<int> EntityOpcodes { get; private set; } = new();
    public static HashSet<string> CommandsWithoutPosition { get; private set; } = new();
    public static HashSet<int> CpmExcludedUnitCommandIds { get; private set; } = new();
    public static Dictionary<int, (string Table, string Type)> DynamicByCommandId { get; private set; } = new();
    public static Dictionary<string, string> FallbackLabel { get; private set; } = new();

    private static bool _loaded;

    public static void Load()
    {
        if (_loaded) return;
        var path = Path.Combine(AppContext.BaseDirectory, "Data", "definitions.json");
        if (!File.Exists(path))
            throw new FileNotFoundException("definitions.json not found", path);
        using var doc = JsonDocument.Parse(File.ReadAllText(path));
        var root = doc.RootElement;
        Units = ReadIntMap(root, "units");
        UnitCommands = ReadIntMap(root, "unit_commands");
        Buildings = ReadIntMap(root, "buildings");
        Doctrines = ReadIntMap(root, "doctrines");
        Upgrades = ReadIntMap(root, "upgrades");
        SpecialAbilities = ReadIntMap(root, "special_abilities");
        EntityOpcodes = ReadIntSet(root, "entity_opcodes");
        CommandsWithoutPosition = ReadStringSet(root, "commands_without_position");
        CpmExcludedUnitCommandIds = ReadIntSet(root, "cpm_excluded");
        FallbackLabel = new Dictionary<string, string>();
        if (root.TryGetProperty("fallback", out var fb))
            foreach (var p in fb.EnumerateObject())
                FallbackLabel[p.Name] = p.Value.GetString() ?? "";
        DynamicByCommandId = new Dictionary<int, (string, string)>();
        if (root.TryGetProperty("dynamic", out var dyn))
            foreach (var p in dyn.EnumerateObject())
            {
                var arr = p.Value;
                DynamicByCommandId[int.Parse(p.Name)] = (arr[0].GetString() ?? "", arr[1].GetString() ?? "");
            }
        _loaded = true;
    }

    private static Dictionary<int, string> ReadIntMap(JsonElement root, string name)
    {
        var result = new Dictionary<int, string>();
        if (!root.TryGetProperty(name, out var obj)) return result;
        foreach (var p in obj.EnumerateObject())
            result[int.Parse(p.Name)] = p.Value.GetString() ?? "";
        return result;
    }

    private static HashSet<int> ReadIntSet(JsonElement root, string name)
    {
        var result = new HashSet<int>();
        if (!root.TryGetProperty(name, out var arr)) return result;
        foreach (var item in arr.EnumerateArray()) result.Add(item.GetInt32());
        return result;
    }

    private static HashSet<string> ReadStringSet(JsonElement root, string name)
    {
        var result = new HashSet<string>();
        if (!root.TryGetProperty(name, out var arr)) return result;
        foreach (var item in arr.EnumerateArray()) result.Add(item.GetString() ?? "");
        return result;
    }

    public static Dictionary<int, string> Table(string name) => name switch
    {
        "UNITS" => Units,
        "UNIT_COMMANDS" => UnitCommands,
        "BUILDINGS" => Buildings,
        "DOCTRINES" => Doctrines,
        "UPGRADES" => Upgrades,
        "SPECIAL_ABILITIES" => SpecialAbilities,
        _ => new Dictionary<int, string>(),
    };
}
