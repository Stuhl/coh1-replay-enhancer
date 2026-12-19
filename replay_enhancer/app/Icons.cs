using System;
using System.Collections.Generic;
using System.IO;
using System.Text.Json;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace ReplayEnhancer;

/// <summary>
/// Unit/building/upgrade icons extracted from the local CoH1 installation by
/// tools/extract_icons.py. Maps an order name (as it appears in the replay) to
/// a PNG under Data/icons/. Missing names simply return null so the UI falls
/// back to text only.
/// </summary>
public static class Icons
{
    private static Dictionary<string, string> _byName = new(StringComparer.OrdinalIgnoreCase);
    private static readonly Dictionary<string, ImageSource?> _cache = new(StringComparer.OrdinalIgnoreCase);
    private static bool _loaded;

    public static void Load()
    {
        if (_loaded) return;
        _loaded = true;
        var path = Path.Combine(AppContext.BaseDirectory, "Data", "icons.json");
        if (!File.Exists(path)) return;
        try
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(path));
            foreach (var category in doc.RootElement.EnumerateObject())
            {
                foreach (var entry in category.Value.EnumerateObject())
                {
                    var file = entry.Value.GetString();
                    if (!string.IsNullOrEmpty(file)) _byName[entry.Name] = file;
                }
            }
        }
        catch
        {
            // A missing or malformed mapping must not break the app.
        }
    }

    /// <summary>Returns the icon for an order name, or null when none exists.</summary>
    public static ImageSource? ForName(string? name)
    {
        if (string.IsNullOrEmpty(name)) return null;
        Load();
        if (_cache.TryGetValue(name, out var cached)) return cached;
        ImageSource? image = null;
        if (_byName.TryGetValue(name, out var file))
        {
            var path = Path.Combine(AppContext.BaseDirectory, "Data", "icons", file);
            if (File.Exists(path))
            {
                try
                {
                    var bitmap = new BitmapImage();
                    bitmap.BeginInit();
                    bitmap.UriSource = new Uri(path, UriKind.Absolute);
                    bitmap.CacheOption = BitmapCacheOption.OnLoad;
                    bitmap.EndInit();
                    bitmap.Freeze();
                    image = bitmap;
                }
                catch
                {
                    image = null;
                }
            }
        }
        _cache[name] = image;
        return image;
    }
}
