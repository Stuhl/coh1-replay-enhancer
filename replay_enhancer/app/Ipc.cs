using System;
using System.Collections.Generic;
using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices;
using System.Text;

namespace ReplayEnhancer;

/// <summary>
/// Mirrors replay_enhancer_ipc.h. Keep field order/size in sync with the shim.
/// </summary>
[StructLayout(LayoutKind.Sequential, Pack = 8, CharSet = CharSet.Unicode)]
public struct ReplayEnhancerControl
{
    public uint Abi;
    public uint StructSize;
    public ulong ShimGit;
    public ulong ProfileHash;
    public uint GameBuild;
    public uint Status;
    public uint ErrorCode;
    public uint ErrorHook;
    public uint Tick;
    public uint SessionSeq;
    public uint TickMs;
    public uint ReplayPathLen;
    [MarshalAs(UnmanagedType.ByValArray, SizeConst = 260, ArraySubType = UnmanagedType.U2)]
    public char[] ReplayPath;
    public uint RingWrite;
    public uint RingSeq;
    public uint RingReadHint;
    public uint FrameCount;
    public uint SimTimeMs;
    public uint Flags;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerRecHdr
{
    public uint Type;
    public uint Size;
    public uint Tick;
    public uint Seq;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerPlayerSnap
{
    public uint PlayerId;
    public float Manpower;
    public float Munitions;
    public float Fuel;
    public float Pop;
    public float PopCap;
    public float CommandPoints;
    public float VictoryPoints;
    public uint Flags;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerSquadSnap
{
    public uint RuntimeId;
    public uint BlueprintId;
    public uint OwnerId;
    public float X, Y, Z;
    public float HealthFraction;
    public uint Veterancy;
    public uint Flags;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerSnapshot
{
    public uint PlayerCount;
    public uint SquadCount;
    public uint Tick;
    public uint Flags;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerBlueprint
{
    public uint Hash;
    [MarshalAs(UnmanagedType.ByValArray, SizeConst = 128)]
    public byte[] Name;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerPointsHdr
{
    public uint Count;
    public uint Tick;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerPointSnap
{
    public uint EntityId;
    public uint OwnerId;
    public uint Flags;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerBuildingsHdr
{
    public uint Count;
    public uint Tick;
}

[StructLayout(LayoutKind.Sequential, Pack = 4)]
public struct ReplayEnhancerBuildingSnap
{
    public uint EntityId;
    public uint OwnerId;
    public uint BlueprintId;
    public float Health;
    public float HealthMax;
    public float X, Y, Z;
    public uint Flags;
}

public sealed class PointSnapshotData
{
    public uint Tick { get; set; }
    public List<ReplayEnhancerPointSnap> Points { get; } = new();
}

public sealed class BuildingSnapshotData
{
    public uint Tick { get; set; }
    public List<ReplayEnhancerBuildingSnap> Buildings { get; } = new();
}

public static class ReplayEnhancerStatus
{
    public const uint Attached = 1u << 0;
    public const uint HooksOk = 1u << 1;
    public const uint ReplayActive = 1u << 2;
    public const uint Paused = 1u << 3;
    public const uint Ended = 1u << 4;
    public const uint SimState = 1u << 5;
}

public sealed class SnapshotData
{
    public uint Tick { get; set; }
    public List<ReplayEnhancerPlayerSnap> Players { get; } = new();
    public List<ReplayEnhancerSquadSnap> Squads { get; } = new();
}

/// <summary>
/// Reads the shim's shared-memory control block and record ring.
/// </summary>
public sealed class IpcReader : IDisposable
{
    private const uint RingSize = 8u * 1024u * 1024u;
    // 4+4+8+8 + 4*8 + 260*2 + 4*6 = 600, matching sizeof(ReplayEnhancerControl).
    private const int ControlSize = 600;
    private MemoryMappedFile? _mapping;
    private MemoryMappedViewAccessor? _view;
    private uint _readTotal;
    private uint _lastSeq;
    private int _pid;

    public bool Connected => _view != null;
    public int ProcessId => _pid;
    public string? LastError { get; private set; }
    public Dictionary<uint, string> BlueprintNames { get; } = new();
    /// <summary>Latest strategic point ownership snapshot from the simulation.</summary>
    public PointSnapshotData? LatestPoints { get; private set; }
    /// <summary>Latest player-owned building snapshot from the simulation.</summary>
    public BuildingSnapshotData? LatestBuildings { get; private set; }

    public bool TryConnect(int pid)
    {
        if (_view != null && _pid == pid) return true;
        Dispose();
        try
        {
            var name = $"Local\\replay_enhancer.{pid}.shm";
            _mapping = MemoryMappedFile.OpenExisting(name, MemoryMappedFileRights.ReadWrite);
            _view = _mapping.CreateViewAccessor(0, ControlSize + RingSize, MemoryMappedFileAccess.ReadWrite);
            _pid = pid;
            _readTotal = 0;
            _lastSeq = 0;
            return true;
        }
        catch
        {
            Dispose();
            return false;
        }
    }

    public ReplayEnhancerControl? ReadControl()
    {
        if (_view == null) return null;
        try
        {
            // Read raw bytes: MemoryMappedViewAccessor.Read<T> requires a
            // blittable struct, and the control block contains a char[260].
            var bytes = new byte[ControlSize];
            _view.ReadArray(0, bytes, 0, ControlSize);
            var control = new ReplayEnhancerControl { ReplayPath = new char[260] };
            var offset = 0;
            control.Abi = ReadU32(bytes, ref offset);
            control.StructSize = ReadU32(bytes, ref offset);
            control.ShimGit = ReadU64(bytes, ref offset);
            control.ProfileHash = ReadU64(bytes, ref offset);
            control.GameBuild = ReadU32(bytes, ref offset);
            control.Status = ReadU32(bytes, ref offset);
            control.ErrorCode = ReadU32(bytes, ref offset);
            control.ErrorHook = ReadU32(bytes, ref offset);
            control.Tick = ReadU32(bytes, ref offset);
            control.SessionSeq = ReadU32(bytes, ref offset);
            control.TickMs = ReadU32(bytes, ref offset);
            control.ReplayPathLen = ReadU32(bytes, ref offset);
            for (var i = 0; i < 260; i++)
            {
                control.ReplayPath[i] = (char)System.Buffers.Binary.BinaryPrimitives.ReadUInt16LittleEndian(bytes.AsSpan(offset, 2));
                offset += 2;
            }
            control.RingWrite = ReadU32(bytes, ref offset);
            control.RingSeq = ReadU32(bytes, ref offset);
            control.RingReadHint = ReadU32(bytes, ref offset);
            control.FrameCount = ReadU32(bytes, ref offset);
            control.SimTimeMs = ReadU32(bytes, ref offset);
            control.Flags = ReadU32(bytes, ref offset);
            return control;
        }
        catch (Exception ex)
        {
            LastError = ex.Message;
            return null;
        }
    }

    private static uint ReadU32(byte[] bytes, ref int offset)
    {
        var value = System.Buffers.Binary.BinaryPrimitives.ReadUInt32LittleEndian(bytes.AsSpan(offset, 4));
        offset += 4;
        return value;
    }

    private static ulong ReadU64(byte[] bytes, ref int offset)
    {
        var value = System.Buffers.Binary.BinaryPrimitives.ReadUInt64LittleEndian(bytes.AsSpan(offset, 8));
        offset += 8;
        return value;
    }

    public string ReadReplayPath(ReplayEnhancerControl control)
    {
        if (control.ReplayPathLen == 0 || control.ReplayPath == null) return "";
        var len = (int)Math.Min(control.ReplayPathLen, 259u);
        return new string(control.ReplayPath, 0, len);
    }

    /// <summary>
    /// Drains new records from the ring. Returns snapshots and the latest tick.
    /// </summary>
    public List<SnapshotData> DrainSnapshots(ReplayEnhancerControl control)
    {
        var result = new List<SnapshotData>();
        if (_view == null) return result;
        var writeTotal = control.RingWrite;
        if (writeTotal < _readTotal) _readTotal = 0; // ring reset
        if (writeTotal == _readTotal) return result;

        var headerSize = Marshal.SizeOf<ReplayEnhancerRecHdr>();
        var snapshotHeaderSize = Marshal.SizeOf<ReplayEnhancerSnapshot>();
        var playerSize = Marshal.SizeOf<ReplayEnhancerPlayerSnap>();
        var squadSize = Marshal.SizeOf<ReplayEnhancerSquadSnap>();
        var guard = 0;
        while (_readTotal < writeTotal && guard++ < 4096)
        {
            var offset = _readTotal % RingSize;
            if (offset + headerSize > RingSize) { _readTotal += (uint)(RingSize - offset); continue; }
            ReplayEnhancerRecHdr header;
            _view.Read(ControlSize + offset, out header);
            if (header.Size > RingSize / 4) { _readTotal = writeTotal; break; }
            var payloadOffset = offset + (uint)headerSize;
            if (payloadOffset + header.Size > RingSize)
            {
                // Wrapped record: skip to next ring start.
                _readTotal += (uint)(RingSize - offset);
                continue;
            }
            if (header.Type == 4 && header.Size >= snapshotHeaderSize)
            {
                ReplayEnhancerSnapshot snap;
                _view.Read(ControlSize + payloadOffset, out snap);
                var data = new SnapshotData { Tick = snap.Tick };
                var cursor = payloadOffset + (uint)snapshotHeaderSize;
                for (var i = 0; i < snap.PlayerCount && cursor + playerSize <= payloadOffset + header.Size; i++)
                {
                    _view.Read(ControlSize + cursor, out ReplayEnhancerPlayerSnap p);
                    data.Players.Add(p);
                    cursor += (uint)playerSize;
                }
                for (var i = 0; i < snap.SquadCount && cursor + squadSize <= payloadOffset + header.Size; i++)
                {
                    _view.Read(ControlSize + cursor, out ReplayEnhancerSquadSnap s);
                    data.Squads.Add(s);
                    cursor += (uint)squadSize;
                }
                result.Add(data);
            }
            else if (header.Type == 11 && header.Size >= 132)
            {
                // EV_BLUEPRINT: uint32 hash + char[128] name.
                var bytes = new byte[132];
                _view.ReadArray(ControlSize + payloadOffset, bytes, 0, 132);
                var hash = System.Buffers.Binary.BinaryPrimitives.ReadUInt32LittleEndian(bytes.AsSpan(0, 4));
                var end = Array.IndexOf(bytes, (byte)0, 4);
                if (end < 0) end = bytes.Length;
                var name = Encoding.UTF8.GetString(bytes, 4, end - 4);
                if (name.Length > 0) BlueprintNames[hash] = name;
            }
            else if (header.Type == 12 && header.Size >= 8)
            {
                // EV_POINTS: ReplayEnhancerPointsHdr + count ReplayEnhancerPointSnap.
                ReplayEnhancerPointsHdr pointsHdr;
                _view.Read(ControlSize + payloadOffset, out pointsHdr);
                var data = new PointSnapshotData { Tick = pointsHdr.Tick };
                var cursor = payloadOffset + 8u;
                var pointSize = (uint)Marshal.SizeOf<ReplayEnhancerPointSnap>();
                for (var i = 0; i < pointsHdr.Count && cursor + pointSize <= payloadOffset + header.Size; i++)
                {
                    _view.Read(ControlSize + cursor, out ReplayEnhancerPointSnap p);
                    data.Points.Add(p);
                    cursor += pointSize;
                }
                LatestPoints = data;
            }
            else if (header.Type == 13 && header.Size >= 8)
            {
                // EV_BUILDINGS: ReplayEnhancerBuildingsHdr + count ReplayEnhancerBuildingSnap.
                ReplayEnhancerBuildingsHdr buildingsHdr;
                _view.Read(ControlSize + payloadOffset, out buildingsHdr);
                var data = new BuildingSnapshotData { Tick = buildingsHdr.Tick };
                var cursor = payloadOffset + 8u;
                var buildingSize = (uint)Marshal.SizeOf<ReplayEnhancerBuildingSnap>();
                for (var i = 0; i < buildingsHdr.Count && cursor + buildingSize <= payloadOffset + header.Size; i++)
                {
                    _view.Read(ControlSize + cursor, out ReplayEnhancerBuildingSnap b);
                    data.Buildings.Add(b);
                    cursor += buildingSize;
                }
                LatestBuildings = data;
            }
            _readTotal += (uint)headerSize + header.Size;
            _lastSeq = header.Seq;
        }
        return result;
    }

    public void Dispose()
    {
        _view?.Dispose();
        _mapping?.Dispose();
        _view = null;
        _mapping = null;
        _pid = 0;
    }
}
