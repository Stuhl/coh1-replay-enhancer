using System;
using System.IO;
using System.Text.Json;

namespace ReplayEnhancer;

/// <summary>Normalized placement of one overlay panel inside the game window.</summary>
public sealed class PanelPlacement
{
    /// <summary>Left edge as a fraction of the game window width (0..1).</summary>
    public double X { get; set; }
    /// <summary>Top edge as a fraction of the game window height (0..1).</summary>
    public double Y { get; set; }
    /// <summary>Panel width in pixels.</summary>
    public double Width { get; set; } = 700;
}

/// <summary>
/// User-adjustable overlay layout. Positions are stored normalized so the
/// panels land in the same relative spot regardless of the game resolution.
/// </summary>
public sealed class OverlayLayout
{
    public double ScreenWidth { get; set; } = 1920;
    public double ScreenHeight { get; set; } = 1080;
    public PanelPlacement PagePanel { get; set; } = new() { X = 16.0 / 1920, Y = 96.0 / 1080, Width = 700 };
    public PanelPlacement ArmyBar { get; set; } = new() { X = (1920 - 780 - 16) / 1920.0, Y = 96.0 / 1080, Width = 780 };

    public static string FilePath => Path.Combine(AppContext.BaseDirectory, "layout.json");

    public static OverlayLayout Current { get; set; } = LoadFromDisk();

    public static OverlayLayout LoadFromDisk()
    {
        try
        {
            if (File.Exists(FilePath))
            {
                var loaded = JsonSerializer.Deserialize<OverlayLayout>(File.ReadAllText(FilePath));
                if (loaded != null)
                {
                    loaded.PagePanel ??= new PanelPlacement { X = 16.0 / 1920, Y = 96.0 / 1080, Width = 700 };
                    loaded.ArmyBar ??= new PanelPlacement { X = (1920 - 780 - 16) / 1920.0, Y = 96.0 / 1080, Width = 780 };
                    if (loaded.ScreenWidth < 320) loaded.ScreenWidth = 1920;
                    if (loaded.ScreenHeight < 240) loaded.ScreenHeight = 1080;
                    return loaded;
                }
            }
        }
        catch
        {
            // A corrupt layout file must never stop the app from starting.
        }
        return new OverlayLayout();
    }

    public void Save()
    {
        try
        {
            File.WriteAllText(FilePath, JsonSerializer.Serialize(this, new JsonSerializerOptions { WriteIndented = true }));
        }
        catch
        {
            // Ignore write failures; the in-memory layout still applies.
        }
        Current = this;
    }
}
