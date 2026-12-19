using System;
using System.Buffers.Binary;

namespace ReplayEnhancer;

/// <summary>
/// Decodes CoH1 command packets into semantic actions.
/// Ported from coh_decoder.py / @fknoobs/replay-parser (ISC).
/// </summary>
public static class Decoder
{
    public const int ReinforceOpcode = 0x33;
    public const int CancelQueueOpcode = 0x35;
    public const int CancelConstructionOpcode = 0x2F;
    public const int CaptureOpcode = 0x31;
    public const int CapturePointOffset = 18;
    public const int PlacedProductionSize = 0x28;
    public const int PlacedProductionSquad = 32;
    public const float MaxCoord = 2048.0f;

    private static ushort U16(byte[] d, int o) => (ushort)(d[o] | (d[o + 1] << 8));
    private static uint U32(byte[] d, int o) => BinaryPrimitives.ReadUInt32LittleEndian(d.AsSpan(o, 4));

    public static CommandInfo? ResolveCommand(int commandId, int objectId)
    {
        if (Definitions.DynamicByCommandId.TryGetValue(commandId, out var dyn))
        {
            var (tableName, commandType) = dyn;
            var table = Definitions.Table(tableName);
            var known = table.TryGetValue(objectId, out var name);
            return new CommandInfo
            {
                Type = commandType,
                Name = known ? name! : Definitions.FallbackLabel.GetValueOrDefault(commandType, "Unknown"),
                Known = known,
            };
        }
        return ResolveStatic(commandId, objectId);
    }

    private static CommandInfo? ResolveStatic(int commandId, int objectId)
    {
        static CommandInfo Cmd(string type, string name, string desc) =>
            new() { Type = type, Name = name, Description = desc, Known = true };

        switch (commandId)
        {
            case 0x2D when objectId is 0x2 or 0x4:
                return Cmd("MOVE_COMMAND", "Move", "Ordered a unit to move");
            case 0x31:
                return Cmd("CAPTURE_COMMAND", "Capture", "Ordered a unit to capture a point");
            case 0x0F when objectId is 0x2 or 0x3:
                return Cmd("RALLY_POINT_COMMAND", "Rally Point", "Set a rally point");
            case 0x2E when objectId == 0:
                return Cmd("HALT_COMMAND", "Halt", "Ordered a unit to halt");
            case 0x36 when objectId == 0x2:
                return Cmd("ATTACK_MOVE_COMMAND", "Attack Move", "Ordered a unit to attack move");
            case 0x32:
                return Cmd("GROUND_ATTACK_COMMAND", "Ground Attack", "Ordered a unit to ground attack");
            case 0x3F when objectId == 0:
                return Cmd("RETREAT_COMMAND", "Retreat", "Ordered a unit to retreat");
            case 0x3A when objectId == 0x3:
                return Cmd("GET_IN_STRUCTURE_COMMAND", "Get In Structure", "Ordered a unit to get in structure");
            case 0x19:
                return Cmd("GET_OUT_OF_STRUCTURE_COMMAND", "Get Out Of Structure", "Ordered a unit to get out of structure");
            case ReinforceOpcode:
            {
                var name = Definitions.Units.GetValueOrDefault(objectId, "Squad");
                return Cmd("REINFORCE", name, $"Reinforced {name}");
            }
            case CancelQueueOpcode:
                return Cmd("CANCEL_QUEUE", "Cancel order", "Cancelled a queued order");
            case CancelConstructionOpcode when objectId == 0:
                return Cmd("CANCEL_CONSTRUCTION", "Cancel construction", "Cancelled a building under construction");
            case 0x6A when objectId == 0x4:
                return Cmd("AI_TAKEOVER", "AI Takeover", "Player has been taken over by AI");
            default:
                return null;
        }
    }

    public static int ExtractObjectId(byte[] data, int commandId, int packetLength)
    {
        var length = Math.Min(data.Length, packetLength);
        if (length < 15) return 0;
        var objectOffset = 14;
        if (length > 8 && (data[8] & 0xF0) == 0x40)
        {
            var entityCount = data[8] & 0x0F;
            var afterEntities = 9 + entityCount * 4;
            if (afterEntities >= length) return 0;
            if (data[afterEntities] == 0xFF) return 0;
            objectOffset = afterEntities + 2;
        }
        if (commandId == 0x31)
            return objectOffset < length ? data[objectOffset] : 0;
        if (commandId == 0x52 && data[objectOffset - 1] == PlacedProductionSize &&
            objectOffset + PlacedProductionSquad + 4 <= length)
            return (int)U32(data, objectOffset + PlacedProductionSquad);
        if (objectOffset + 4 <= length)
            return (int)U32(data, objectOffset);
        return objectOffset < length ? data[objectOffset] : 0;
    }

    public static int? ExtractEntityId(byte[] data, int packetLength)
    {
        var length = Math.Min(data.Length, packetLength);
        var offset = length > 8 && (data[8] & 0xF0) == 0x40 ? 9 : 8;
        if (offset + 4 > length) return null;
        return (int)U32(data, offset);
    }

    private static bool IsValidCoord(float v)
    {
        if (float.IsNaN(v) || float.IsInfinity(v)) return false;
        var mag = Math.Abs(v);
        if (mag > MaxCoord) return false;
        if (mag > 0.0f && mag < 0.01f) return false;
        return true;
    }

    public static Position? ExtractPosition(byte[] data, int packetLength)
    {
        var length = Math.Min(data.Length, packetLength);
        if (length < 12) return null;

        Position? TryAt(int offset)
        {
            if (offset + 12 > length) return null;
            var x = BinaryPrimitives.ReadSingleLittleEndian(data.AsSpan(offset, 4));
            var y = BinaryPrimitives.ReadSingleLittleEndian(data.AsSpan(offset + 4, 4));
            var z = BinaryPrimitives.ReadSingleLittleEndian(data.AsSpan(offset + 8, 4));
            if (!(IsValidCoord(x) && IsValidCoord(y) && IsValidCoord(z))) return null;
            if (Math.Abs(x) > 0.01f || Math.Abs(y) > 0.01f || Math.Abs(z) > 0.01f)
                return new Position { X = x, Y = y, Z = z };
            return null;
        }

        var preferredStart = Math.Min(18, Math.Max(0, length - 12));
        for (var offset = preferredStart; offset <= length - 12; offset++)
        {
            var hit = TryAt(offset);
            if (hit != null) return hit;
        }
        for (var offset = 0; offset < preferredStart; offset++)
        {
            var hit = TryAt(offset);
            if (hit != null) return hit;
        }
        return null;
    }

    public static ActionRecord DecodeAction(int tick, byte[] data, int absoluteOffset, int packetLength)
    {
        var commandId = packetLength >= 3 ? data[2] : 0;
        var playerId = packetLength >= 6 ? U16(data, 4) : 0;
        var objectId = ExtractObjectId(data, commandId, packetLength);
        var command = ResolveCommand(commandId, objectId);
        Position? position = null;
        if (command == null || !Definitions.CommandsWithoutPosition.Contains(command.Type))
            position = ExtractPosition(data, packetLength);

        var action = new ActionRecord
        {
            Tick = tick,
            PlayerId = playerId,
            CommandId = commandId,
            ObjectId = objectId,
            Offset = absoluteOffset,
            PacketLength = packetLength,
            Command = command,
            Position = position,
        };
        if (Definitions.EntityOpcodes.Contains(commandId))
            action.EntityId = ExtractEntityId(data, packetLength);
        if (commandId == CaptureOpcode)
        {
            // Multi-entity capture packets (0x40|count at offset 8) store the
            // point ID after the entity handles, not at the fixed offset 18.
            var pointOffset = CapturePointOffset;
            if (packetLength > 8 && (data[8] & 0xF0) == 0x40)
                pointOffset = 9 + (data[8] & 0x0F) * 4 + 6;
            if (packetLength >= pointOffset + 4)
                action.PointId = (int)U32(data, pointOffset);
            // Flag bit 7 marks a capture still in progress; only a completed
            // capture (bit 7 clear) changes point ownership.
            action.CaptureComplete = packetLength < 4 || (data[3] & 0x80) == 0;
        }
        return action;
    }
}
