using System;
using System.Collections.Generic;
using System.Linq;
using System.Runtime.InteropServices;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Threading;

namespace ReplayEnhancer;

/// <summary>
/// Native layered, click-through overlay window that follows the game window.
/// WS_POPUP | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE.
/// Pages are switched with Ctrl+1..6 (polled globally, so the game keeps focus).
/// </summary>
public sealed class OverlayWindow : Window
{
    private const int GWL_EXSTYLE = -20;
    private const int WS_EX_LAYERED = 0x00080000;
    private const int WS_EX_TRANSPARENT = 0x00000020;
    private const int WS_EX_TOOLWINDOW = 0x00000080;
    private const int WS_EX_NOACTIVATE = 0x08000000;
    private const int WM_MOUSEACTIVATE = 0x0021;
    private const int MA_NOACTIVATE = 3;

    private const int VK_CONTROL = 0x11;
    private const int VK_TAB = 0x09;
    private const int VK_1 = 0x31;

    private const int PageCount = 7;

    private enum OverlayPage
    {
        Production = 0,
        UnitsBuilt = 1,
        UnitsLost = 2,
        ArmyValue = 3,
        MapGraph = 4,
        BuildOrder = 5,
        Economy = 6,
    }

    private static readonly string[] PageTitles =
        { "Production", "Units Built", "Units Lost", "Army Value", "Map Control", "Build Order", "Economy" };

    private static readonly Brush TextBrush = new SolidColorBrush(Color.FromRgb(226, 233, 240));
    private static readonly Brush MutedBrush = new SolidColorBrush(Color.FromRgb(138, 153, 168));
    private static readonly Brush AccentBrush = new SolidColorBrush(Color.FromRgb(214, 179, 106));
    private static readonly Brush PanelBrush = new SolidColorBrush(Color.FromArgb(214, 11, 16, 22));
    private static readonly Brush TrackBrush = new SolidColorBrush(Color.FromRgb(30, 40, 52));

    private readonly DispatcherTimer _timer;
    private readonly DispatcherTimer _hotkeyTimer;
    private readonly Canvas _canvas;
    private readonly Border _pagePanel;
    private readonly TextBlock _title;
    private readonly TextBlock _pageBar;
    private readonly Grid _body;
    private readonly StackPanel _armyPanel;
    private readonly Border _armyBorder;
    private readonly bool[] _keyDown = new bool[PageCount];
    private bool _tabDown;
    private SessionMonitor? _session;
    private ReplayState? _state;
    private MetricsReport? _metrics;
    private OverlayPage _page = OverlayPage.Production;
    private bool _unlocked;
    private int _lastTick = -1;
    private OverlayPage _lastPage = (OverlayPage)(-1);
    private ReplayData? _lastReplay;
    private int _lastLeft = int.MinValue, _lastTop = int.MinValue, _lastWidth = -1, _lastHeight = -1;

    public OverlayWindow()
    {
        WindowStyle = WindowStyle.None;
        AllowsTransparency = true;
        Background = Brushes.Transparent;
        Topmost = true;
        ShowInTaskbar = false;
        ShowActivated = false;
        ResizeMode = ResizeMode.NoResize;
        IsHitTestVisible = false;

        _canvas = new Canvas { Background = Brushes.Transparent };
        Content = _canvas;

        // Page panel: production by default, Ctrl+1..6 switches pages.
        _pagePanel = new Border
        {
            Background = PanelBrush,
            BorderBrush = AccentBrush,
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(6),
            Padding = new Thickness(18, 14, 18, 16),
            Width = 700,
        };
        _title = new TextBlock
        {
            Foreground = AccentBrush,
            FontWeight = FontWeights.Bold,
            FontSize = 34,
            Text = "Production",
        };
        _pageBar = new TextBlock
        {
            Foreground = MutedBrush,
            FontSize = 13,
            Visibility = Visibility.Collapsed,
        };
        _body = new Grid { Margin = new Thickness(0, 10, 0, 0) };
        var stack = new StackPanel();
        stack.Children.Add(_title);
        stack.Children.Add(_pageBar);
        stack.Children.Add(_body);
        _pagePanel.Child = stack;
        _canvas.Children.Add(_pagePanel);

        // Global army bar (SC2-style scoreboard).
        _armyPanel = new StackPanel();
        _armyBorder = new Border
        {
            Background = PanelBrush,
            BorderBrush = new SolidColorBrush(Color.FromArgb(160, 214, 179, 106)),
            BorderThickness = new Thickness(1),
            CornerRadius = new CornerRadius(4),
            Padding = new Thickness(0),
            Width = 780,
            Child = _armyPanel,
        };
        _canvas.Children.Add(_armyBorder);

        ApplyLayout();

        SourceInitialized += OnSourceInitialized;
        // 8 Hz matches the engine's tick resolution so time-based pages
        // (build order, production) track the game without visible lag, while
        // still keeping the layered surface from churning the GPU driver.
        _timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(125) };
        _timer.Tick += (_, _) => Refresh();
        _timer.Start();
        // Poll hotkeys much faster than the render tick so quick Ctrl+N taps
        // are never missed between frames.
        _hotkeyTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(25) };
        _hotkeyTimer.Tick += (_, _) => PollHotkeys();
        _hotkeyTimer.Start();
    }

    /// <summary>Re-reads the user layout and repositions the panels.</summary>
    public void ApplyLayout()
    {
        var layout = OverlayLayout.Current;
        _pagePanel.Width = Math.Max(320, layout.PagePanel.Width);
        _armyBorder.Width = Math.Max(320, layout.ArmyBar.Width);
        Canvas.SetLeft(_pagePanel, layout.PagePanel.X * layout.ScreenWidth);
        Canvas.SetTop(_pagePanel, layout.PagePanel.Y * layout.ScreenHeight);
        Canvas.SetLeft(_armyBorder, layout.ArmyBar.X * layout.ScreenWidth);
        Canvas.SetTop(_armyBorder, layout.ArmyBar.Y * layout.ScreenHeight);
        // Force a rebuild on the next tick.
        _lastTick = -1;
    }

    public void Attach(SessionMonitor session)
    {
        _session = session;
        session.ReplayLoaded += replay => BuildReplayState(replay);
        // The replay may already be loaded when the overlay is switched on.
        if (session.Replay != null) BuildReplayState(session.Replay);
    }

    private void BuildReplayState(ReplayData replay)
    {
        _state = new ReplayState(replay);
        var points = new PointControl(replay);
        var economy = Economy.Estimate(replay);
        _metrics = Metrics.Compute(replay, _state, points, economy);
    }

    public void SetUnlocked(bool unlocked)
    {
        _unlocked = unlocked;
        var hwnd = new WindowInteropHelper(this).Handle;
        if (hwnd == IntPtr.Zero) return;
        var style = GetWindowLong(hwnd, GWL_EXSTYLE);
        if (unlocked) style &= ~WS_EX_TRANSPARENT;
        else style |= WS_EX_TRANSPARENT;
        SetWindowLong(hwnd, GWL_EXSTYLE, style);
    }

    private void OnSourceInitialized(object? sender, EventArgs e)
    {
        var hwnd = new WindowInteropHelper(this).Handle;
        var style = GetWindowLong(hwnd, GWL_EXSTYLE);
        style |= WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE;
        SetWindowLong(hwnd, GWL_EXSTYLE, style);
        var source = HwndSource.FromHwnd(hwnd);
        source?.AddHook(WndProc);
    }

    private IntPtr WndProc(IntPtr hwnd, int msg, IntPtr wParam, IntPtr lParam, ref bool handled)
    {
        if (msg == WM_MOUSEACTIVATE)
        {
            handled = true;
            return new IntPtr(MA_NOACTIVATE);
        }
        return IntPtr.Zero;
    }

    private void PollHotkeys()
    {
        var ctrl = (GetAsyncKeyState(VK_CONTROL) & 0x8000) != 0;
        for (var i = 0; i < PageCount; i++)
        {
            var down = (GetAsyncKeyState(VK_1 + i) & 0x8000) != 0;
            if (ctrl && down && !_keyDown[i])
            {
                // Ctrl+N always switches to page N (production is Ctrl+1).
                _page = (OverlayPage)i;
            }
            _keyDown[i] = down;
        }
        var tab = (GetAsyncKeyState(VK_TAB) & 0x8000) != 0;
        if (ctrl && tab && !_tabDown)
        {
            _page = (OverlayPage)(((int)_page + 1) % PageCount);
        }
        _tabDown = tab;
    }

    private void Refresh()
    {
        if (_session == null) return;
        var window = _session.GameWindow;
        var state = _session.State;
        // Only show while a replay is actually playing or paused.
        if (window == null || state is not (SessionState.Playing or SessionState.Paused))
        {
            if (IsVisible) Hide();
            return;
        }
        if (!IsVisible) Show();
        // Only move/resize the layered window when the game window actually
        // changed; re-setting geometry every tick churns DWM.
        // Keep the layered surface to a strip: a full-screen layered window
        // occludes the game's swapchain and can trip the GPU driver when the
        // game recreates its presentation (e.g. on a replay speed change).
        var layout = OverlayLayout.Current;
        var pageTop = layout.PagePanel.Y * layout.ScreenHeight;
        var armyTop = layout.ArmyBar.Y * layout.ScreenHeight;
        var needed = (int)Math.Max(520, Math.Max(pageTop + 460, armyTop + 200));
        var height = Math.Min(window.Height, needed);
        if (window.Left != _lastLeft || window.Top != _lastTop ||
            window.Width != _lastWidth || height != _lastHeight)
        {
            _lastLeft = window.Left;
            _lastTop = window.Top;
            _lastWidth = window.Width;
            _lastHeight = height;
            Left = window.Left;
            Top = window.Top;
            Width = Math.Max(1, window.Width);
            Height = Math.Max(1, height);
        }

        var replay = _session.Replay;
        var snapshot = _session.LatestSnapshot;
        if (replay == null)
        {
            _title.Text = "CoH1 Replay Enhancer";
            _pageBar.Text = $"{state}  ·  waiting for replay";
            _body.Children.Clear();
            _armyPanel.Children.Clear();
            return;
        }
        if (_state == null || _metrics == null) BuildReplayState(replay);

        // Prefer the shim's live control tick: it is refreshed every few
        // frames, whereas the snapshot tick only advances at the 12-frame
        // snapshot cadence. Fall back to the snapshot when no control block is
        // available yet.
        var tick = (int)(_session.Control?.Tick ?? snapshot?.Tick ?? 0);
        // Skip the visual rebuild when nothing visible changed (paused replay,
        // same page, same replay).
        if (tick == _lastTick && _page == _lastPage && ReferenceEquals(replay, _lastReplay)) return;
        _lastTick = tick;
        _lastPage = _page;
        _lastReplay = replay;
        _title.Text = PageTitles[(int)_page];

        RefreshArmyBar(tick);

        _body.Children.Clear();
        _body.ColumnDefinitions.Clear();
        _body.RowDefinitions.Clear();

        if (_page == OverlayPage.MapGraph)
        {
            RenderMapGraph(tick);
            return;
        }

        var players = replay.Players.Where(p => p.Id != null).ToList();
        if (players.Count == 0) return;
        for (var i = 0; i < players.Count; i++)
            _body.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });

        for (var i = 0; i < players.Count; i++)
        {
            var player = players[i];
            var column = new StackPanel { Margin = new Thickness(i == 0 ? 0 : 12, 0, 0, 0) };
            Grid.SetColumn(column, i);
            column.Children.Add(new TextBlock
            {
                Text = player.Name,
                Foreground = PlayerBrush(i),
                FontWeight = FontWeights.SemiBold,
                FontSize = 17,
                TextTrimming = TextTrimming.CharacterEllipsis,
                Margin = new Thickness(0, 0, 0, 6),
            });
            switch (_page)
            {
                case OverlayPage.Production: ProductionPage(column, player, i, tick); break;
                case OverlayPage.UnitsBuilt: UnitsBuiltPage(column, player, tick); break;
                case OverlayPage.UnitsLost: UnitsLostPage(column, player, tick); break;
                case OverlayPage.BuildOrder: BuildOrderPage(column, player, tick); break;
                case OverlayPage.Economy: EconomyPage(column, player, tick); break;
                case OverlayPage.ArmyValue: ArmyValuePage(column, player, tick); break;
            }
            _body.Children.Add(column);
        }
    }

    private static Brush PlayerBrush(int index) => index switch
    {
        0 => new SolidColorBrush(Color.FromRgb(120, 190, 255)),
        1 => new SolidColorBrush(Color.FromRgb(255, 140, 120)),
        2 => new SolidColorBrush(Color.FromRgb(150, 220, 140)),
        _ => new SolidColorBrush(Color.FromRgb(230, 200, 120)),
    };

    private static TextBlock Line(string text, Brush? brush = null, double size = 15, bool bold = false) => new()
    {
        Text = text,
        Foreground = brush ?? TextBrush,
        FontSize = size,
        FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
        TextWrapping = TextWrapping.Wrap,
        Margin = new Thickness(0, 2, 0, 0),
    };

    /// <summary>Small square icon for an order name, or null when none exists.</summary>
    private static Image? IconImage(string? name, double size = 28)
    {
        var source = Icons.ForName(name);
        if (source == null) return null;
        return new Image
        {
            Source = source,
            Width = size,
            Height = size,
            Stretch = Stretch.UniformToFill,
            VerticalAlignment = VerticalAlignment.Center,
            Margin = new Thickness(0, 0, 8, 0),
        };
    }

    /// <summary>A horizontal row: optional icon followed by a text label.</summary>
    private static StackPanel IconRow(string? iconName, string text, Brush? brush = null,
        double size = 15, bool bold = false, double iconSize = 28)
    {
        var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 2, 0, 0) };
        var image = IconImage(iconName, iconSize);
        if (image != null) row.Children.Add(image);
        row.Children.Add(new TextBlock
        {
            Text = text,
            Foreground = brush ?? TextBrush,
            FontSize = size,
            FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
            VerticalAlignment = VerticalAlignment.Center,
            TextTrimming = TextTrimming.CharacterEllipsis,
        });
        return row;
    }

    private static TextBlock Section(string text) => new()
    {
        Text = text.ToUpperInvariant(),
        Foreground = MutedBrush,
        FontSize = 13,
        FontWeight = FontWeights.SemiBold,
        Margin = new Thickness(0, 12, 0, 3),
    };

    private static TextBlock BigValue(string text, Brush? brush = null) => new()
    {
        Text = text,
        Foreground = brush ?? TextBrush,
        FontSize = 34,
        FontWeight = FontWeights.Bold,
        Margin = new Thickness(0, 0, 0, 2),
    };

    private static Border Bar(double fraction, Brush fill, double width = 260, double height = 10)
    {
        var track = new Border { Height = height, Background = TrackBrush, CornerRadius = new CornerRadius(3) };
        var bar = new Border
        {
            Height = height,
            Background = fill,
            CornerRadius = new CornerRadius(3),
            HorizontalAlignment = HorizontalAlignment.Left,
            Width = Math.Max(2, width * Math.Clamp(fraction, 0, 1)),
        };
        var grid = new Grid { Width = width, HorizontalAlignment = HorizontalAlignment.Left };
        grid.Children.Add(track);
        grid.Children.Add(bar);
        return new Border { Child = grid, Margin = new Thickness(0, 4, 0, 4) };
    }

    // --- Global army bar (SC2-style scoreboard) -----------------------------

    private void RefreshArmyBar(int tick)
    {
        _armyPanel.Children.Clear();
        if (_session == null || _metrics == null) return;
        var replay = _session.Replay;
        if (replay == null) return;
        var players = replay.Players.Where(p => p.Id != null).ToList();
        if (players.Count == 0) return;

        // Header row: column labels.
        var header = new Grid { Margin = new Thickness(0, 0, 0, 0) };
        header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(220) });
        foreach (var width in new[] { 92, 92, 92, 92, 92, 92 })
            header.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(width) });
        AddCell(header, 0, "PLAYER", MutedBrush, 12, true);
        AddCell(header, 1, "SUPPLY", MutedBrush, 12, true);
        AddCell(header, 2, "MANPOWER", MutedBrush, 12, true);
        AddCell(header, 3, "MUNITIONS", MutedBrush, 12, true);
        AddCell(header, 4, "FUEL", MutedBrush, 12, true);
        AddCell(header, 5, "ARMY", MutedBrush, 12, true);
        AddCell(header, 6, "UNITS", MutedBrush, 12, true);
        _armyPanel.Children.Add(new Border
        {
            Background = new SolidColorBrush(Color.FromArgb(255, 16, 22, 30)),
            Padding = new Thickness(12, 5, 12, 5),
            Child = header,
        });

        for (var i = 0; i < players.Count; i++)
        {
            var player = players[i];
            if (player.Id == null) continue;
            _session.Live.TryGet((uint)player.Id.Value, out var live);
            var row = new Grid { Margin = new Thickness(0, 0, 0, 0) };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(220) });
            foreach (var width in new[] { 92, 92, 92, 92, 92, 92 })
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(width) });

            // Player name cell with a colour stripe.
            var nameCell = new StackPanel { Orientation = Orientation.Horizontal };
            nameCell.Children.Add(new Border
            {
                Width = 5,
                Height = 26,
                Background = PlayerBrush(i),
                Margin = new Thickness(0, 0, 10, 0),
            });
            nameCell.Children.Add(new TextBlock
            {
                Text = player.Name,
                Foreground = PlayerBrush(i),
                FontSize = 17,
                FontWeight = FontWeights.SemiBold,
                VerticalAlignment = VerticalAlignment.Center,
                TextTrimming = TextTrimming.CharacterEllipsis,
                MaxWidth = 190,
            });
            Grid.SetColumn(nameCell, 0);
            row.Children.Add(nameCell);

            var pop = live?.PopLabel ?? "0/0";
            AddCell(row, 1, pop, TextBrush, 17, true);
            AddCell(row, 2, $"{live?.Manpower ?? 0:0}", new SolidColorBrush(Color.FromRgb(120, 190, 255)), 17, true);
            AddCell(row, 3, $"{live?.Munitions ?? 0:0}", new SolidColorBrush(Color.FromRgb(150, 220, 140)), 17, true);
            AddCell(row, 4, $"{live?.Fuel ?? 0:0}", new SolidColorBrush(Color.FromRgb(230, 200, 120)), 17, true);
            AddCell(row, 5, $"{live?.ArmyValue ?? 0:0}", new SolidColorBrush(Color.FromRgb(255, 140, 120)), 17, true);
            AddCell(row, 6, $"{live?.SquadCount ?? 0}", TextBrush, 17, true);

            _armyPanel.Children.Add(new Border
            {
                Background = new SolidColorBrush(Color.FromArgb(255, 20, 27, 36)),
                BorderBrush = new SolidColorBrush(Color.FromArgb(60, 255, 255, 255)),
                BorderThickness = new Thickness(0, 1, 0, 0),
                Padding = new Thickness(12, 6, 12, 6),
                Child = row,
            });
        }
    }

    private static void AddCell(Grid grid, int column, string text, Brush brush, double size, bool bold)
    {
        var block = new TextBlock
        {
            Text = text,
            Foreground = brush,
            FontSize = size,
            FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
            VerticalAlignment = VerticalAlignment.Center,
            TextTrimming = TextTrimming.CharacterEllipsis,
        };
        Grid.SetColumn(block, column);
        grid.Children.Add(block);
    }

    // --- Pages --------------------------------------------------------------

    private void ProductionPage(StackPanel column, PlayerRecord player, int playerIndex, int tick)
    {
        if (_metrics == null || player.Id == null) return;
        var nowSeconds = tick / 8.0;
        var active = new List<(GameEvent Event, double Progress)>();
        var liveBuildings = _session?.LatestBuildings;
        var liveByEntity = new Dictionary<uint, ReplayEnhancerBuildingSnap>();
        if (liveBuildings != null)
            foreach (var b in liveBuildings.Buildings)
                liveByEntity[b.EntityId] = b;
        var shownBuildingEntities = new HashSet<uint>();

        foreach (var e in _metrics.Events)
        {
            if (e.PlayerId != player.Id.Value) continue;
            if (e.Kind is not ("UNIT" or "BUILDING" or "UPGRADE")) continue;
            if (e.BuildTimeSeconds <= 0) continue;

            if (e.Kind == "BUILDING" && liveBuildings != null)
            {
                // The replay only records placement orders, so live health is
                // the source of truth: a building under construction has
                // health < healthMax, a finished one has health == healthMax,
                // and a cancelled/ghost placement has no entity at all.
                var match = MatchBuildingEntity(e, liveByEntity);
                if (match == null) continue; // cancelled, destroyed or ghost placement
                if (!shownBuildingEntities.Add(match.Value.EntityId)) continue; // duplicate order for the same site
                var fraction = match.Value.HealthMax > 0f
                    ? Math.Clamp(match.Value.Health / match.Value.HealthMax, 0f, 1f)
                    : 0f;
                if (fraction >= 0.999f) continue; // finished
                active.Add((e, fraction));
                continue;
            }

            // Serialized queue timing: a queued unit only starts when the
            // one ahead of it finishes. Buildings and upgrades start on order.
            if (nowSeconds < e.StartSeconds || nowSeconds >= e.EndSeconds) continue;
            var progress = (nowSeconds - e.StartSeconds) / Math.Max(0.01, e.EndSeconds - e.StartSeconds);
            active.Add((e, progress));
        }
        if (active.Count == 0)
        {
            column.Children.Add(Line("idle", MutedBrush, 16));
            return;
        }
        foreach (var (e, progress) in active.OrderBy(a => a.Progress).Take(6))
        {
            var row = new StackPanel { Margin = new Thickness(0, 0, 0, 10) };
            row.Children.Add(IconRow(e.Label, e.Label, PlayerBrush(playerIndex), 16, true, 34));
            row.Children.Add(Bar(progress, PlayerBrush(playerIndex), 290, 12));
            column.Children.Add(row);
        }
    }

    /// <summary>
    /// Matches a building order event to a live building entity by owner and
    /// blueprint leaf (order names are English, blueprint paths are internal).
    /// </summary>
    private ReplayEnhancerBuildingSnap? MatchBuildingEntity(
        GameEvent e, Dictionary<uint, ReplayEnhancerBuildingSnap> liveByEntity)
    {
        if (_session == null) return null;
        var orderStem = Stem(e.Label);
        if (orderStem.Length < 3) return null;
        ReplayEnhancerBuildingSnap? best = null;
        var bestScore = 0;
        foreach (var b in liveByEntity.Values)
        {
            if (b.OwnerId != (uint)e.PlayerId) continue;
            if (!_session.BlueprintNames.TryGetValue(b.BlueprintId, out var path)) continue;
            var leaf = path.Replace('\\', '/').Split('/')[^1];
            var candidate = Stem(leaf);
            if (candidate.Length < 3) continue;
            var limit = Math.Min(orderStem.Length, candidate.Length);
            var common = 0;
            while (common < limit && orderStem[common] == candidate[common]) common++;
            if (common < 5) continue;
            var score = common * 100 - Math.Abs(orderStem.Length - candidate.Length);
            if (score > bestScore)
            {
                bestScore = score;
                best = b;
            }
        }
        return best;
    }

    private static string Stem(string text)
    {
        var value = text.ToLowerInvariant();
        var builder = new System.Text.StringBuilder(value.Length);
        foreach (var c in value)
            if (char.IsLetterOrDigit(c)) builder.Append(c);
        value = builder.ToString();
        if (value.EndsWith("s")) value = value[..^1];
        return value;
    }

    private void UnitsBuiltPage(StackPanel column, PlayerRecord player, int tick)
    {
        if (_metrics == null || player.Id == null) return;
        var built = _metrics.Events
            .Where(e => e.PlayerId == player.Id.Value && e.Kind == "UNIT" && e.Tick <= tick)
            .GroupBy(e => e.Label)
            .Select(g => (Name: g.Key, Count: g.Count()))
            .OrderByDescending(x => x.Count)
            .ToList();
        var total = built.Sum(x => x.Count);
        column.Children.Add(Section("units built"));
        column.Children.Add(BigValue($"{total}"));
        if (built.Count == 0)
        {
            column.Children.Add(Line("(none yet)", MutedBrush));
            return;
        }
        foreach (var (name, count) in built)
            column.Children.Add(IconRow(name, $"{count}x {name}"));
    }

    private void UnitsLostPage(StackPanel column, PlayerRecord player, int tick)
    {
        if (_session == null || player.Id == null) return;
        if (!_session.Live.TryGetCasualties((uint)player.Id.Value, out var lost))
        {
            column.Children.Add(Line("(no live data yet)", MutedBrush));
            return;
        }
        var total = lost.Sum(x => x.Count);
        column.Children.Add(Section("units lost"));
        column.Children.Add(BigValue($"{total}"));
        if (lost.Count == 0)
        {
            column.Children.Add(Line("(none yet)", MutedBrush));
            return;
        }
        foreach (var entry in lost)
            column.Children.Add(IconRow(entry.Name, $"{entry.Count}x {entry.Name}"));
    }

    /// <summary>
    /// One combined map-control graph: both players' points-held lines on the
    /// same axes, with the current share as a percentage and who has the upper hand.
    /// </summary>
    private void RenderMapGraph(int tick)
    {
        if (_metrics == null || _session?.Replay == null) return;
        var players = _session.Replay.Players.Where(p => p.Id != null).ToList();
        if (players.Count == 0) return;
        var total = Math.Max(1, _metrics.TotalPoints);
        var nowSeconds = tick / 8.0;

        // Prefer live ownership from the simulation: the replay only records
        // capture orders, so its derived ownership can overcount points whose
        // capture was interrupted. Fall back to the replay timeline when no
        // live point snapshot is available.
        var livePoints = _session.LatestPoints;
        var liveCounts = new Dictionary<uint, int>();
        var liveTotal = 0;
        if (livePoints != null && livePoints.Points.Count > 0)
        {
            foreach (var p in livePoints.Points)
            {
                liveTotal++;
                if (p.OwnerId != 0)
                    liveCounts[p.OwnerId] = liveCounts.GetValueOrDefault(p.OwnerId) + 1;
            }
        }
        var useLive = liveTotal > 0;
        if (useLive) total = liveTotal;

        var held = new List<(PlayerRecord Player, int Index, int Points, double Pct)>();
        for (var i = 0; i < players.Count; i++)
        {
            var player = players[i];
            if (player.Id == null) continue;
            int points;
            if (useLive)
            {
                points = liveCounts.GetValueOrDefault((uint)player.Id.Value);
            }
            else
            {
                var sample = _metrics.SampleAt(player.Id.Value, tick);
                points = sample?.PointsHeld ?? 0;
            }
            held.Add((player, i, points, points * 100.0 / total));
        }
        if (held.Count == 0) return;

        var leader = held.OrderByDescending(h => h.Points).First();
        var tied = held.Count(h => h.Points == leader.Points) > 1;

        var root = new StackPanel();

        // Percentage headline: "62%  vs  38%".
        var headline = new StackPanel { Orientation = Orientation.Horizontal, VerticalAlignment = VerticalAlignment.Bottom };
        for (var i = 0; i < held.Count; i++)
        {
            var h = held[i];
            if (i > 0)
            {
                headline.Children.Add(new TextBlock
                {
                    Text = "vs",
                    Foreground = MutedBrush,
                    FontSize = 20,
                    VerticalAlignment = VerticalAlignment.Bottom,
                    Margin = new Thickness(14, 0, 14, 6),
                });
            }
            var cell = new StackPanel();
            cell.Children.Add(new TextBlock
            {
                Text = h.Player.Name,
                Foreground = PlayerBrush(h.Index),
                FontSize = 16,
                FontWeight = FontWeights.SemiBold,
                TextTrimming = TextTrimming.CharacterEllipsis,
                MaxWidth = 240,
            });
            cell.Children.Add(new TextBlock
            {
                Text = $"{h.Pct:0}%",
                Foreground = PlayerBrush(h.Index),
                FontSize = 44,
                FontWeight = FontWeights.Bold,
            });
            headline.Children.Add(cell);
        }
        root.Children.Add(headline);

        root.Children.Add(new TextBlock
        {
            Text = tied
                ? "Even map control"
                : $"{leader.Player.Name} has the upper hand  ·  {leader.Points} of {total} points",
            Foreground = tied ? MutedBrush : PlayerBrush(leader.Index),
            FontSize = 17,
            FontWeight = FontWeights.SemiBold,
            Margin = new Thickness(0, 4, 0, 8),
        });

        // Combined graph: both players on the same axes.
        const double width = 660, height = 170;
        var canvas = new Canvas { Width = width, Height = height, Margin = new Thickness(0, 4, 0, 8) };
        canvas.Children.Add(new Border
        {
            Width = width,
            Height = height,
            Background = TrackBrush,
            CornerRadius = new CornerRadius(3),
        });
        // Midline (50% of all points).
        var midline = new Border
        {
            Width = width,
            Height = 1,
            Background = new SolidColorBrush(Color.FromArgb(70, 255, 255, 255)),
        };
        Canvas.SetTop(midline, height / 2);
        canvas.Children.Add(midline);

        // Only draw the past and present: never reveal future map control.
        var maxSeconds = Math.Max(1.0, _metrics.DurationSeconds);
        foreach (var h in held)
        {
            if (h.Player.Id == null) continue;
            var timeline = _metrics.TimelineFor(h.Player.Id.Value);
            if (timeline == null) continue;
            var points = new PointCollection();
            foreach (var s in timeline.Samples)
            {
                if (s.Seconds > nowSeconds) break;
                var x = Math.Clamp(s.Seconds / maxSeconds, 0, 1) * width;
                var y = height - Math.Clamp(s.PointsHeld / (double)total, 0, 1) * height;
                points.Add(new Point(x, y));
            }
            // Extend the line to the current time so it reaches the marker.
            if (points.Count > 0)
            {
                var last = points[^1];
                var nowX2 = Math.Clamp(nowSeconds / maxSeconds, 0, 1) * width;
                if (nowX2 > last.X) points.Add(new Point(nowX2, last.Y));
            }
            if (points.Count > 1)
            {
                canvas.Children.Add(new System.Windows.Shapes.Polyline
                {
                    Points = points,
                    Stroke = PlayerBrush(h.Index),
                    StrokeThickness = 2.5,
                });
            }
        }
        var nowX = Math.Clamp(nowSeconds / maxSeconds, 0, 1) * width;
        var marker = new Border { Width = 2, Height = height, Background = AccentBrush };
        Canvas.SetLeft(marker, nowX);
        canvas.Children.Add(marker);
        root.Children.Add(canvas);

        _body.Children.Add(root);
    }

    private void ArmyValuePage(StackPanel column, PlayerRecord player, int tick)
    {
        if (_session == null || player.Id == null) return;
        if (!_session.Live.TryGet((uint)player.Id.Value, out var live))
        {
            column.Children.Add(Line("(no live data yet)", MutedBrush));
            return;
        }
        column.Children.Add(Section("army value"));
        column.Children.Add(BigValue($"{live.ArmyValue:0}"));
        column.Children.Add(Line($"Manpower  {live.ArmyManpower:0}", new SolidColorBrush(Color.FromRgb(120, 190, 255)), 17, true));
        column.Children.Add(Line($"Munitions  {live.ArmyMunitions:0}", new SolidColorBrush(Color.FromRgb(150, 220, 140)), 17, true));
        column.Children.Add(Line($"Fuel  {live.ArmyFuel:0}", new SolidColorBrush(Color.FromRgb(230, 200, 120)), 17, true));
        column.Children.Add(Line($"Squads {live.SquadCount}  ·  pop {live.PopLabel}", MutedBrush, 14));
    }

    private void BuildOrderPage(StackPanel column, PlayerRecord player, int tick)
    {
        if (_metrics == null || player.Id == null) return;
        // Sequential build order: units, buildings and upgrades in the order
        // they were issued, with the time they happened.
        var orders = _metrics.Events
            .Where(e => e.PlayerId == player.Id.Value && e.Tick <= tick &&
                        e.Kind is "UNIT" or "BUILDING" or "UPGRADE")
            .OrderBy(e => e.Tick)
            .ToList();
        if (orders.Count == 0)
        {
            column.Children.Add(Line("(nothing ordered yet)", MutedBrush));
            return;
        }
        foreach (var e in orders)
        {
            var row = new StackPanel { Orientation = Orientation.Horizontal, Margin = new Thickness(0, 1, 0, 0) };
            row.Children.Add(new TextBlock
            {
                Text = e.TimeLabel,
                Foreground = MutedBrush,
                FontSize = 13,
                Width = 62,
                FontFamily = new FontFamily("Consolas"),
                VerticalAlignment = VerticalAlignment.Center,
            });
            var image = IconImage(e.Label, 26);
            if (image != null) row.Children.Add(image);
            row.Children.Add(new TextBlock
            {
                Text = e.Label,
                Foreground = e.Kind switch
                {
                    "BUILDING" => new SolidColorBrush(Color.FromRgb(230, 200, 120)),
                    "UPGRADE" => new SolidColorBrush(Color.FromRgb(150, 220, 140)),
                    _ => TextBrush,
                },
                FontSize = 14,
                VerticalAlignment = VerticalAlignment.Center,
                TextTrimming = TextTrimming.CharacterEllipsis,
            });
            column.Children.Add(row);
        }
    }

    private void EconomyPage(StackPanel column, PlayerRecord player, int tick)
    {
        if (_metrics == null || player.Id == null) return;
        var sample = _metrics.SampleAt(player.Id.Value, tick);
        if (sample == null) return;
        column.Children.Add(Section("spent"));
        column.Children.Add(BigValue($"{sample.SpentManpower} mp"));
        column.Children.Add(Line($"{sample.SpentMunitions} munitions  ·  {sample.SpentFuel} fuel", MutedBrush, 14));
        column.Children.Add(Section("production"));
        column.Children.Add(Line($"Units {sample.UnitsBuilt}  ·  Buildings {sample.BuildingsBuilt}  ·  Upgrades {sample.UpgradesBuilt}"));
        column.Children.Add(Line($"CPM {sample.Cpm}  ·  APM {sample.Apm}"));
        if (_session != null && _session.Live.TryGet((uint)player.Id.Value, out var live))
        {
            column.Children.Add(Section("live"));
            column.Children.Add(Line($"Floating  {live.Manpower:0}mp  {live.Munitions:0}mu  {live.Fuel:0}f"));
            column.Children.Add(Line($"Income  +{live.IncomeManpower:0}mp  +{live.IncomeMunitions:0}mu  +{live.IncomeFuel:0}f /min"));
            column.Children.Add(Line($"Army value {live.ArmyValue:0}  ·  pop {live.PopLabel}"));
        }
    }

    [DllImport("user32.dll")]
    private static extern int GetWindowLong(IntPtr hWnd, int index);

    [DllImport("user32.dll")]
    private static extern int SetWindowLong(IntPtr hWnd, int index, int value);

    [DllImport("user32.dll")]
    private static extern short GetAsyncKeyState(int vKey);
}
