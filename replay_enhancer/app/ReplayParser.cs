using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace ReplayEnhancer;

/// <summary>
/// Parses a CoH1 .rec container and its tick/chat stream.
/// Ported from coh_parser.py (validated on CoH 2.700 Steam Relaunch).
/// </summary>
public static class ReplayParser
{
    public sealed class ReplayParseException : Exception
    {
        public ReplayParseException(string message) : base(message) { }
    }

    private sealed class Chunk
    {
        public string Kind = "";
        public uint Version;
        public int Length;
        public int Offset;
        public int PayloadOffset;
        public int EndOffset;
        public List<Chunk> Children = new();
    }

    private static uint U32(byte[] d, int o)
    {
        if (o < 0 || o + 4 > d.Length) throw new ReplayParseException($"Unexpected end of file at 0x{o:X}");
        return BinaryPrimitives.ReadUInt32LittleEndian(d.AsSpan(o, 4));
    }

    private static (string Value, int Next) LenStr(byte[] d, int o)
    {
        var size = (int)U32(d, o);
        var start = o + 4;
        var end = start + size;
        if (end > d.Length) throw new ReplayParseException($"String exceeds file boundary at 0x{o:X}");
        return (Encoding.UTF8.GetString(d, start, size), end);
    }

    private static (string Value, int Next) LenWStr(byte[] d, int o)
    {
        var chars = (int)U32(d, o);
        var start = o + 4;
        var end = start + chars * 2;
        if (end > d.Length) throw new ReplayParseException($"Wide string exceeds file boundary at 0x{o:X}");
        return (Encoding.Unicode.GetString(d, start, chars * 2), end);
    }

    private static (List<Chunk> Chunks, int Pos) ParseChunks(byte[] data, int start, int end)
    {
        var chunks = new List<Chunk>();
        var pos = start;
        while (pos + 28 <= end)
        {
            var kind = Encoding.ASCII.GetString(data, pos, 8);
            if (!(kind.StartsWith("FOLD") || kind.StartsWith("DATA"))) break;
            var version = U32(data, pos + 8);
            var length = (int)U32(data, pos + 12);
            var nameLen = (int)U32(data, pos + 16);
            if (nameLen > 1_000_000) throw new ReplayParseException($"Invalid chunk name length at 0x{pos:X}");
            var payloadStart = pos + 28 + nameLen;
            var chunkEnd = payloadStart + length;
            if (payloadStart > end || chunkEnd > end || chunkEnd > data.Length)
                throw new ReplayParseException($"Chunk at 0x{pos:X} exceeds its parent boundary");
            var chunk = new Chunk
            {
                Kind = kind,
                Version = version,
                Length = length,
                Offset = pos,
                PayloadOffset = payloadStart,
                EndOffset = chunkEnd,
            };
            chunks.Add(chunk);
            if (kind.StartsWith("FOLD"))
            {
                var (children, _) = ParseChunks(data, payloadStart, chunkEnd);
                chunk.Children = children;
            }
            pos = chunkEnd;
        }
        return (chunks, pos);
    }

    private static IEnumerable<Chunk> Walk(IEnumerable<Chunk> chunks)
    {
        foreach (var c in chunks)
        {
            yield return c;
            foreach (var child in Walk(c.Children)) yield return child;
        }
    }

    private static Chunk FindChunk(List<Chunk> chunks, string kind)
    {
        foreach (var c in Walk(chunks))
            if (c.Kind == kind) return c;
        throw new ReplayParseException($"Required {kind} chunk was not found");
    }

    private static string? RecordingTimestamp(byte[] data)
    {
        const int start = 0x0C;
        int? end = null;
        for (var pos = start; pos < Math.Min(start + 64, data.Length - 1); pos += 2)
        {
            if (data[pos] == 0 && data[pos + 1] == 0) { end = pos; break; }
        }
        if (end == null) return null;
        return Encoding.Unicode.GetString(data, start, end.Value - start);
    }

    private static (string ReplayName, int Next) ParseDatabase(byte[] data, Chunk chunk)
    {
        var p = chunk.PayloadOffset;
        p += 12;
        var count = (int)U32(data, p);
        p += 4;
        if (count > 100) throw new ReplayParseException("Implausible DATABASE variable count");
        p += count * 8;
        p += 1;
        var (replayName, next) = LenWStr(data, p);
        return (replayName, next);
    }

    private static (string Mod, string MapFile, string MapLabel, int Next) ParseDatasdsc(byte[] data, Chunk chunk)
    {
        var p = chunk.PayloadOffset;
        p += 4;
        var (_, p2) = LenWStr(data, p);
        p = p2 + 12;
        var (modName, p3) = LenStr(data, p);
        p = p3;
        var (mapFile, p4) = LenStr(data, p);
        p = p4 + 20;
        var (_, p5) = LenWStr(data, p);
        p = p5;
        var candidate = U32(data, p);
        if (candidate == 0)
        {
            p += 4;
            var (_, p6) = LenWStr(data, p);
            p = p6;
        }
        else if (candidate <= 512 && p + 4 + candidate * 2 <= chunk.EndOffset)
        {
            p += 4 + (int)candidate * 2;
        }
        else
        {
            p += 4;
            var (_, p6) = LenWStr(data, p);
            p = p6;
        }
        var normalized = mapFile.Replace('\\', '/').TrimEnd('/');
        var parts = normalized.Split('/');
        var mapFolder = parts.Length >= 2 ? parts[^2] : (parts.Length > 0 ? parts[^1] : "");
        var label = Regex.Replace(mapFolder, "^2p_", "", RegexOptions.IgnoreCase).Replace('_', ' ').Trim();
        var title = string.IsNullOrEmpty(label) ? "Unknown map" : System.Globalization.CultureInfo.InvariantCulture.TextInfo.ToTitleCase(label.ToLowerInvariant());
        return (modName, mapFile, title, p);
    }

    private static readonly Dictionary<string, string> RaceLabels = new()
    {
        ["allies"] = "United States",
        ["axis"] = "Wehrmacht",
        ["allies_commonwealth"] = "British Commonwealth",
        ["axis_panzer_elite"] = "Panzer Elite",
    };

    private static List<PlayerRecord> ParsePlayers(byte[] data, Chunk info)
    {
        var players = new List<PlayerRecord>();
        foreach (var group in info.Children)
        {
            if (group.Kind != "FOLDGPLY") continue;
            var dataInfo = group.Children.FirstOrDefault(c => c.Kind == "DATAINFO");
            if (dataInfo == null) continue;
            var p = dataInfo.PayloadOffset;
            var (name, p2) = LenWStr(data, p);
            p = p2 + 8;
            var (raceId, _) = LenStr(data, p);
            players.Add(new PlayerRecord
            {
                Name = name,
                RaceId = raceId,
                Faction = RaceLabels.GetValueOrDefault(raceId, string.IsNullOrEmpty(raceId) ? "Unknown" : raceId),
                Slot = players.Count,
            });
        }
        return players;
    }

    public static ReplayData Parse(string path)
    {
        var data = File.ReadAllBytes(path);
        if (data.Length < 0xD0) throw new ReplayParseException("File is too small to be a CoH1 replay");
        var outerVersion = U32(data, 0);
        var magic = Encoding.ASCII.GetString(data, 4, 8);
        if (magic != "COH__REC") throw new ReplayParseException($"Unexpected replay signature: {magic}");
        if (Encoding.ASCII.GetString(data, 0xAC, 12) != "Relic Chunky")
            throw new ReplayParseException("Expected second Relic Chunky metadata header at 0xAC");
        var chunkyVersion = U32(data, 0xBC);
        if (chunkyVersion != 3) throw new ReplayParseException($"Unsupported Relic Chunky version {chunkyVersion}");

        var (chunks, _) = ParseChunks(data, 0xD0, data.Length);
        var dsc = FindChunk(chunks, "DATASDSC");
        var info = FindChunk(chunks, "FOLDINFO");
        var database = info.Children.FirstOrDefault(c => c.Kind == "DATABASE")
            ?? throw new ReplayParseException("FOLDINFO has no DATABASE chunk");

        var (mod, mapFile, mapLabel, _) = ParseDatasdsc(data, dsc);
        var players = ParsePlayers(data, info);
        var (replayName, _) = ParseDatabase(data, database);

        var commandOffset = info.EndOffset;
        var stream = StreamParser.Parse(data, commandOffset);

        var replay = new ReplayData
        {
            File = path,
            FileName = Path.GetFileName(path),
            SizeBytes = data.Length,
            Sha256 = Convert.ToHexString(SHA256.HashData(data)).ToLowerInvariant(),
            RecordingTimestamp = RecordingTimestamp(data) ?? "",
            Mod = mod,
            MapFile = mapFile,
            MapLabel = mapLabel,
            ReplayName = replayName,
            Players = players,
            Actions = stream.Actions,
            Chat = stream.Chat,
            DurationSeconds = stream.DurationSeconds,
            TickPackets = stream.TickPackets,
            LastTick = stream.LastTick,
            Warnings = stream.Warnings,
        };

        Timeline.LinkPlayerIds(replay);
        Timeline.LinkCancelledOrders(replay);
        Timeline.BuildOrder(replay);
        Timeline.CommandStats(replay);
        return replay;
    }
}
