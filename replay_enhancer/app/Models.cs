using System.Collections.Generic;

namespace ReplayEnhancer;

public sealed class CommandInfo
{
    public string Type { get; set; } = "UNKNOWN";
    public string Name { get; set; } = "";
    public string Description { get; set; } = "";
    public bool Known { get; set; }
}

public sealed class ActionRecord
{
    public int Tick { get; set; }
    public int PlayerId { get; set; }
    public int CommandId { get; set; }
    public int ObjectId { get; set; }
    public int Offset { get; set; }
    public int PacketLength { get; set; }
    public CommandInfo? Command { get; set; }
    public Position? Position { get; set; }
    public int? EntityId { get; set; }
    public int? PointId { get; set; }
    /// <summary>True when a capture packet reports a completed capture (flag bit 7 clear).</summary>
    public bool CaptureComplete { get; set; } = true;
    /// <summary>True when a cancel packet removed this order.</summary>
    public bool Cancelled { get; set; }
    /// <summary>Tick of the cancel packet that removed this order.</summary>
    public int? CancelTick { get; set; }
}

public sealed class Position
{
    public float X { get; set; }
    public float Y { get; set; }
    public float Z { get; set; }
}

public sealed class ChatMessage
{
    public int Tick { get; set; }
    public string Sender { get; set; } = "System";
    public int PlayerId { get; set; }
    public int Recipient { get; set; }
    public string Content { get; set; } = "";
}

public sealed class PlayerRecord
{
    public string Name { get; set; } = "";
    public string RaceId { get; set; } = "";
    public string Faction { get; set; } = "Unknown";
    public int Slot { get; set; }
    public int? Id { get; set; }
    public List<int> DoctrineIds { get; set; } = new();
    public List<string> DoctrineNames { get; set; } = new();
}

public sealed class BuildOrderEntry
{
    public int Tick { get; set; }
    public double TimeSeconds { get; set; }
    public string TimeLabel { get; set; } = "";
    public int PlayerId { get; set; }
    public string PlayerName { get; set; } = "";
    public string Category { get; set; } = "";
    public string Name { get; set; } = "";
    public bool Known { get; set; }
    public int ObjectId { get; set; }
    public int? EntityId { get; set; }
    public Position? Position { get; set; }
    /// <summary>True when a cancel packet removed this order.</summary>
    public bool Cancelled { get; set; }
    /// <summary>Tick of the cancel packet that removed this order.</summary>
    public int? CancelTick { get; set; }
    /// <summary>Icon for this order, or null when none is available.</summary>
    public System.Windows.Media.ImageSource? Icon => Icons.ForName(Name);
}

public sealed class PlayerStats
{
    public int PlayerId { get; set; }
    public int Commands { get; set; }
    public double Minutes { get; set; }
    public int Cpm { get; set; }
    public int? AiTakeoverTick { get; set; }
}

public sealed class ReplayData
{
    public string File { get; set; } = "";
    public string FileName { get; set; } = "";
    public long SizeBytes { get; set; }
    public string Sha256 { get; set; } = "";
    public string RecordingTimestamp { get; set; } = "";
    public string Mod { get; set; } = "";
    public string MapFile { get; set; } = "";
    public string MapLabel { get; set; } = "Unknown map";
    public string ReplayName { get; set; } = "";
    public List<PlayerRecord> Players { get; set; } = new();
    public List<ActionRecord> Actions { get; set; } = new();
    public List<ChatMessage> Chat { get; set; } = new();
    public double DurationSeconds { get; set; }
    public int TickPackets { get; set; }
    public int LastTick { get; set; }
    public List<BuildOrderEntry> BuildOrder { get; set; } = new();
    /// <summary>Every order, including ones later cancelled.</summary>
    public List<BuildOrderEntry> AllOrders { get; set; } = new();
    public Dictionary<string, PlayerStats> CommandStats { get; set; } = new();
    public List<string> Warnings { get; set; } = new();
    public Dictionary<int, string> PlayerNames { get; set; } = new();
}

public sealed class PointEvent
{
    public int Tick { get; set; }
    public double TimeSeconds { get; set; }
    public string TimeLabel { get; set; } = "";
    public int PlayerId { get; set; }
    public int PointId { get; set; }
    public int? PreviousPlayerId { get; set; }
    public bool IsFirstCapture { get; set; }
}

public sealed class EconomyRow
{
    public string Name { get; set; } = "";
    public int Manpower { get; set; }
    public int Munitions { get; set; }
    public int Fuel { get; set; }
    public int GrossManpower { get; set; }
    public int GrossMunitions { get; set; }
    public int GrossFuel { get; set; }
    public int CancelledManpower { get; set; }
    public int CancelledMunitions { get; set; }
    public int CancelledFuel { get; set; }
    public int PricedOrders { get; set; }
    public int UnpricedOrders { get; set; }
    public List<string> UnpricedNames { get; set; } = new();
}

public sealed class EconomyReport
{
    public string TableVersion { get; set; } = "1";
    public double Coverage { get; set; }
    public List<EconomyRow> Players { get; set; } = new();
}
