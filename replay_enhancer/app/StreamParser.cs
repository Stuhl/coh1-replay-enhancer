using System;
using System.Buffers.Binary;
using System.Collections.Generic;
using System.Text;

namespace ReplayEnhancer;

/// <summary>
/// Demuxes the CoH1 marker-based tick/chat stream.
/// Ported from coh_stream.py / @fknoobs/replay-parser (ISC).
/// </summary>
public static class StreamParser
{
    public const int TicksPerSecond = 8;
    private const int MaxTickLength = 10_000_000;
    private const int MaxActionLength = 1000;
    private const int MaxActionBlock = 65536;
    private const int MaxActionsPerBlock = 10_000;

    private static uint U32(byte[] d, int o) => BinaryPrimitives.ReadUInt32LittleEndian(d.AsSpan(o, 4));
    private static ushort U16(byte[] d, int o) => (ushort)(d[o] | (d[o + 1] << 8));

    public sealed class StreamResult
    {
        public List<ActionRecord> Actions { get; } = new();
        public List<ChatMessage> Chat { get; } = new();
        public int TickPackets { get; set; }
        public int LastTick { get; set; }
        public double DurationSeconds { get; set; }
        public List<string> Warnings { get; } = new();
        public int TrailingBytes { get; set; }
    }

    private static List<ActionRecord> ParseActionsInBlock(int tick, byte[] block, int start, int end, int absoluteBase)
    {
        var actions = new List<ActionRecord>();
        var index = start;
        var count = 0;
        while (index + 2 <= end && index + 2 <= block.Length && count < MaxActionsPerBlock)
        {
            var actionLength = U16(block, index);
            if (actionLength <= 0 || actionLength > MaxActionLength) break;
            if (index + actionLength > end || index + actionLength > block.Length) break;
            var packet = new byte[actionLength];
            Array.Copy(block, index, packet, 0, actionLength);
            actions.Add(Decoder.DecodeAction(tick, packet, absoluteBase + index, actionLength));
            index += actionLength;
            count++;
        }
        return actions;
    }

    private static List<ActionRecord> ParseTick(byte[] tickData, int absoluteBase)
    {
        var actions = new List<ActionRecord>();
        if (tickData.Length < 16) return actions;
        var rawTickId = U32(tickData, 0);
        var tickId = rawTickId >= 4_000_000_000 ? -1 : (int)rawTickId;
        var bundleCount = (int)U32(tickData, 12);
        var offset = 16;
        for (var i = 0; i < bundleCount; i++)
        {
            if (offset + 12 > tickData.Length) break;
            offset += 12;
            if (offset + 4 > tickData.Length) break;
            var actionBlockSize = (int)U32(tickData, offset);
            offset += 4;
            if (actionBlockSize > 0 && actionBlockSize < MaxActionBlock)
            {
                offset += 1;
                var actionEnd = offset + actionBlockSize;
                if (actionEnd > tickData.Length) break;
                actions.AddRange(ParseActionsInBlock(tickId, tickData, offset, actionEnd, absoluteBase));
                offset = actionEnd;
            }
            else
            {
                offset += 1;
            }
        }
        return actions;
    }

    private static string ReadUtf16(byte[] payload, int offset, int chars)
    {
        var start = offset;
        var end = Math.Min(payload.Length, offset + chars * 2);
        if (start >= payload.Length || end <= start) return "";
        return Encoding.Unicode.GetString(payload, start, end - start).TrimEnd('\0');
    }

    private static bool PlausibleText(string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return false;
        var printable = 0;
        foreach (var ch in text) if (!char.IsControl(ch)) printable++;
        return printable / (double)Math.Max(1, text.Length) > 0.85;
    }

    private static ChatMessage? ParseMessage(byte[] payload, int tick)
    {
        var size = payload.Length;

        ChatMessage? Attempt(int nameOffset)
        {
            var pos = nameOffset;
            if (pos + 4 > size) return null;
            var nameChars = (int)U32(payload, pos);
            pos += 4;
            if (nameChars > 256) return null;
            string sender;
            int playerId;
            if (nameChars > 0)
            {
                if (pos + nameChars * 2 + 2 > size) return null;
                sender = ReadUtf16(payload, pos, nameChars);
                pos += nameChars * 2;
                playerId = U16(payload, pos);
                pos += 2;
            }
            else
            {
                sender = "System";
                playerId = 0;
                if (pos + 2 <= size) pos += 2;
            }
            if (pos + 10 > size) return null;
            pos += 6;
            var recipient = (int)U32(payload, pos);
            pos += 4;
            if (pos + 4 > size) return null;
            var textChars = (int)U32(payload, pos);
            pos += 4;
            if (textChars > 2048 || pos + textChars * 2 > size) return null;
            var content = ReadUtf16(payload, pos, textChars);
            if (!PlausibleText(content)) return null;
            var readableSender = sender == "System" || PlausibleText(sender) ? sender : "System";
            return new ChatMessage
            {
                Tick = tick,
                Sender = readableSender,
                PlayerId = playerId,
                Recipient = recipient,
                Content = content,
            };
        }

        if (size >= 28 && U32(payload, 0) == 1)
        {
            var textChars = (int)U32(payload, 24);
            if (textChars > 0 && textChars <= 2048 && 28 + textChars * 2 == size)
            {
                var content = ReadUtf16(payload, 28, textChars);
                if (PlausibleText(content))
                    return new ChatMessage
                    {
                        Tick = tick,
                        Sender = "System",
                        PlayerId = 0,
                        Recipient = size >= 20 ? (int)U32(payload, 16) : 0,
                        Content = content,
                    };
            }
            var result = Attempt(24);
            if (result != null) return result;
        }
        if (size >= 20) return Attempt(16);
        return null;
    }

    public static StreamResult Parse(byte[] data, int start)
    {
        var result = new StreamResult();
        var position = start;
        var tickIndex = 0;
        var tickCount = 0;
        var skippedMarkers = 0;

        while (position + 4 <= data.Length)
        {
            var marker = U32(data, position);
            if (marker == 0)
            {
                if (position + 8 > data.Length)
                {
                    result.Warnings.Add($"Truncated tick header at 0x{position:X}");
                    break;
                }
                var tickLength = (int)U32(data, position + 4);
                if (tickLength == 0 || tickLength > MaxTickLength)
                {
                    result.Warnings.Add($"Implausible tick length {tickLength} at 0x{position:X}");
                    break;
                }
                if (position + 8 + tickLength > data.Length)
                {
                    result.Warnings.Add($"Final tick at 0x{position:X} declares {tickLength} bytes; only {data.Length - position - 8} remain");
                    break;
                }
                var tickStart = position + 8;
                var tickData = new byte[tickLength];
                Array.Copy(data, tickStart, tickData, 0, tickLength);
                foreach (var action in ParseTick(tickData, tickStart))
                {
                    if (action.Tick < 0) action.Tick = tickCount;
                    result.Actions.Add(action);
                }
                tickCount++;
                if (tickData.Length >= 4)
                {
                    var newIndex = U32(tickData, 0);
                    if (newIndex < 4_000_000_000) tickIndex = (int)newIndex;
                }
                position = tickStart + tickLength;
            }
            else if (marker == 1)
            {
                if (position + 8 > data.Length)
                {
                    result.Warnings.Add($"Truncated chat header at 0x{position:X}");
                    break;
                }
                var messageLength = (int)U32(data, position + 4);
                if (messageLength < 0 || position + 8 + messageLength > data.Length)
                {
                    result.Warnings.Add($"Chat record at 0x{position:X} exceeds file boundary");
                    break;
                }
                var payload = new byte[messageLength];
                Array.Copy(data, position + 8, payload, 0, messageLength);
                var message = ParseMessage(payload, tickIndex);
                if (message != null) result.Chat.Add(message);
                position = position + 8 + messageLength;
            }
            else
            {
                skippedMarkers++;
                if (skippedMarkers <= 3)
                    result.Warnings.Add($"Unknown stream marker {marker} at 0x{position:X}");
                position += 1;
            }
        }

        result.TickPackets = tickCount;
        result.LastTick = tickIndex;
        result.DurationSeconds = Math.Round((tickIndex != 0 ? tickIndex : tickCount) / (double)TicksPerSecond, 3);
        result.TrailingBytes = data.Length - position;
        return result;
    }
}
