using System;
using System.IO;
using System.Security.Cryptography;

namespace ReplayEnhancer;

/// <summary>
/// Identifies which replay file is actually being played. The game scans the
/// playback folder (opening every .rec), then opens the chosen replay and/or
/// copies it to temp.rec for playback, so the path the shim sees is not always
/// the file the user picked. Matching by content hash against the playback
/// folder recovers the original replay.
/// </summary>
public static class ReplayLocator
{
    private static string? _playbackFolder;

    public static string PlaybackFolder
    {
        get
        {
            if (_playbackFolder != null) return _playbackFolder;
            var docs = Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments);
            _playbackFolder = Path.Combine(docs, "My Games", "Company of Heroes Relaunch", "playback");
            return _playbackFolder;
        }
    }

    public static string HashFile(string path)
    {
        using var stream = File.OpenRead(path);
        using var sha = SHA256.Create();
        return Convert.ToHexString(sha.ComputeHash(stream));
    }

    /// <summary>
    /// Resolves the path the shim reported to the original replay file in the
    /// playback folder, matching by SHA-256. Returns the input path when no
    /// match is found (e.g. a replay outside the playback folder).
    /// </summary>
    public static string Resolve(string path)
    {
        try
        {
            if (!File.Exists(path)) return path;
            var hash = HashFile(path);
            var folder = PlaybackFolder;
            if (!Directory.Exists(folder)) return path;
            foreach (var candidate in Directory.EnumerateFiles(folder, "*.rec"))
            {
                if (string.Equals(candidate, path, StringComparison.OrdinalIgnoreCase)) continue;
                try
                {
                    if (HashFile(candidate) == hash) return candidate;
                }
                catch
                {
                    // A file being written by the game must not break the scan.
                }
            }
        }
        catch
        {
            // Fall back to the reported path.
        }
        return path;
    }
}
