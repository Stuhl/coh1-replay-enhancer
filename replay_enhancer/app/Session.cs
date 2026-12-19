using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;

namespace ReplayEnhancer;

public enum SessionState
{
    NoGame,
    GameOnly,
    Attached,
    Armed,
    Playing,
    Paused,
    Ended,
}

public sealed class GameWindowInfo
{
    public IntPtr Handle { get; set; }
    public int Left { get; set; }
    public int Top { get; set; }
    public int Right { get; set; }
    public int Bottom { get; set; }
    public int Width => Right - Left;
    public int Height => Bottom - Top;
}

/// <summary>
/// Watches RelicCOH.exe, connects to the shim, and drives the session state machine.
/// </summary>
public sealed class SessionMonitor : IDisposable
{
    private readonly IpcReader _ipc = new();
    private Process? _gameProcess;
    private DateTime _lastTickChange = DateTime.MinValue;
    private uint _lastTick;
    private uint _lastSessionSeq;
    private string _replayPath = "";

    public SessionMonitor()
    {
        Live = new LiveMetrics(_ipc.BlueprintNames);
    }

    public SessionState State { get; private set; } = SessionState.NoGame;
    public ReplayData? Replay { get; private set; }
    public SnapshotData? LatestSnapshot { get; private set; }
    public ReplayEnhancerControl? Control { get; private set; }
    public GameWindowInfo? GameWindow { get; private set; }
    public string ReplayPath => _replayPath;
    public IReadOnlyDictionary<uint, string> BlueprintNames => _ipc.BlueprintNames;
    /// <summary>Latest live strategic point ownership from the simulation.</summary>
    public PointSnapshotData? LatestPoints => _ipc.LatestPoints;
    /// <summary>Latest live player-owned buildings from the simulation.</summary>
    public BuildingSnapshotData? LatestBuildings => _ipc.LatestBuildings;
    public LiveMetrics Live { get; }
    public event Action<SessionState>? StateChanged;
    public event Action<ReplayData>? ReplayLoaded;

    public void Poll()
    {
        var process = FindGameProcess();
        if (process == null)
        {
            if (State != SessionState.NoGame)
            {
                _gameProcess = null;
                _ipc.Dispose();
                Replay = null;
                LatestSnapshot = null;
                Control = null;
                GameWindow = null;
                Live.Reset();
                SetState(SessionState.NoGame);
            }
            return;
        }
        _gameProcess = process;
        GameWindow = FindGameWindow(process);

        if (!_ipc.Connected && !_ipc.TryConnect(process.Id))
        {
            SetState(SessionState.GameOnly);
            return;
        }

        var control = _ipc.ReadControl();
        if (control == null)
        {
            SetState(SessionState.GameOnly);
            return;
        }
        Control = control;

        // A new session_seq means a fresh replay session: drop the old timeline
        // and force the replay to be reloaded even if the path is unchanged
        // (the game reuses temp.rec for every replay).
        if (control.Value.SessionSeq != _lastSessionSeq)
        {
            _lastSessionSeq = control.Value.SessionSeq;
            Replay = null;
            LatestSnapshot = null;
            _lastTick = 0;
            _lastTickChange = DateTime.MinValue;
            _replayPath = "";
            Live.Reset();
        }

        var path = _ipc.ReadReplayPath(control.Value);
        if (!string.IsNullOrEmpty(path) && path != _replayPath)
        {
            if (TryLoadReplay(path)) _replayPath = path;
        }

        var snapshots = _ipc.DrainSnapshots(control.Value);
        if (snapshots.Count > 0)
        {
            foreach (var snapshot in snapshots) Live.Apply(snapshot);
            LatestSnapshot = snapshots[^1];
            if (LatestSnapshot.Tick != _lastTick)
            {
                _lastTick = LatestSnapshot.Tick;
                _lastTickChange = DateTime.UtcNow;
            }
        }

        var status = control.Value.Status;
        var replayActive = (status & ReplayEnhancerStatus.ReplayActive) != 0;
        var paused = (status & ReplayEnhancerStatus.Paused) != 0;
        var attached = (status & ReplayEnhancerStatus.Attached) != 0;

        if ((status & ReplayEnhancerStatus.Ended) != 0)
        {
            SetState(SessionState.Ended);
            return;
        }
        if (!attached)
        {
            SetState(SessionState.GameOnly);
            return;
        }
        if (!replayActive)
        {
            SetState(Replay != null ? SessionState.Ended : SessionState.Attached);
            return;
        }
        if (Replay == null)
        {
            SetState(SessionState.Armed);
            return;
        }
        if (paused || (DateTime.UtcNow - _lastTickChange).TotalSeconds > 2.0)
        {
            SetState(SessionState.Paused);
            return;
        }
        SetState(SessionState.Playing);
    }

    private bool TryLoadReplay(string path)
    {
        try
        {
            if (!File.Exists(path)) return false;
            // The game may report temp.rec (a copy of the chosen replay) rather
            // than the original file. Match by content hash to recover the
            // replay the user actually picked.
            var resolved = ReplayLocator.Resolve(path);
            var replay = ReplayParser.Parse(resolved);
            Replay = replay;
            ReplayLoaded?.Invoke(replay);
            return true;
        }
        catch
        {
            // A malformed or partially written replay must not break the session.
            return false;
        }
    }

    private void SetState(SessionState state)
    {
        if (State == state) return;
        State = state;
        StateChanged?.Invoke(state);
    }

    private static Process? FindGameProcess()
    {
        try
        {
            return Process.GetProcessesByName("RelicCOH").FirstOrDefault(p => !p.HasExited);
        }
        catch
        {
            return null;
        }
    }

    // --- Win32 window lookup -------------------------------------------------

    private delegate bool EnumWindowsProc(IntPtr hWnd, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern bool EnumWindows(EnumWindowsProc callback, IntPtr lParam);

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint processId);

    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr hWnd);

    [DllImport("user32.dll")]
    private static extern bool GetWindowRect(IntPtr hWnd, out RECT rect);

    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr hWnd, StringBuilder text, int maxCount);

    [StructLayout(LayoutKind.Sequential)]
    private struct RECT { public int Left, Top, Right, Bottom; }

    private static GameWindowInfo? FindGameWindow(Process process)
    {
        GameWindowInfo? best = null;
        var bestArea = 0;
        EnumWindows((hWnd, _) =>
        {
            GetWindowThreadProcessId(hWnd, out var pid);
            if (pid != process.Id || !IsWindowVisible(hWnd)) return true;
            if (!GetWindowRect(hWnd, out var rect)) return true;
            var width = rect.Right - rect.Left;
            var height = rect.Bottom - rect.Top;
            var area = width * height;
            if (area > bestArea)
            {
                bestArea = area;
                best = new GameWindowInfo
                {
                    Handle = hWnd,
                    Left = rect.Left,
                    Top = rect.Top,
                    Right = rect.Right,
                    Bottom = rect.Bottom,
                };
            }
            return true;
        }, IntPtr.Zero);
        return best;
    }

    public void Dispose()
    {
        _ipc.Dispose();
    }
}
