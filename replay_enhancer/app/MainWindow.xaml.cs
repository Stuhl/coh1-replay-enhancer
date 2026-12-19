using System;
using System.Collections.Generic;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Threading;
using Microsoft.Win32;

namespace ReplayEnhancer;

public partial class MainWindow : Window
{
    private readonly SessionMonitor _session = new();
    private readonly DispatcherTimer _pollTimer;
    private readonly DispatcherTimer _uiTimer;
    private OverlayWindow? _overlay;
    private ReplayData? _replay;
    private ReplayState? _state;
    private PointControl? _points;
    private EconomyReport? _economy;
    private MetricsReport? _metrics;
    private bool _overlayOn;

    public MainWindow()
    {
        InitializeComponent();
        _session.ReplayLoaded += OnReplayLoaded;
        _session.StateChanged += state => Dispatcher.Invoke(() => UpdateSessionText(state));

        _pollTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(100) };
        _pollTimer.Tick += (_, _) => _session.Poll();
        _pollTimer.Start();

        _uiTimer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(250) };
        _uiTimer.Tick += (_, _) => RefreshLive();
        _uiTimer.Start();

        PreviewKeyDown += OnPreviewKeyDown;
        InitializeLayoutTab();

        Closed += (_, _) =>
        {
            _pollTimer.Stop();
            _uiTimer.Stop();
            _overlay?.Close();
            _session.Dispose();
        };
    }

    private void OnPreviewKeyDown(object sender, System.Windows.Input.KeyEventArgs e)
    {
        // Ctrl+1..9 jumps to a tab; Ctrl+Tab cycles.
        if (System.Windows.Input.Keyboard.Modifiers != System.Windows.Input.ModifierKeys.Control) return;
        if (e.Key == System.Windows.Input.Key.Tab)
        {
            Tabs.SelectedIndex = (Tabs.SelectedIndex + 1) % Tabs.Items.Count;
            e.Handled = true;
            return;
        }
        var digit = e.Key switch
        {
            System.Windows.Input.Key.D1 => 1,
            System.Windows.Input.Key.D2 => 2,
            System.Windows.Input.Key.D3 => 3,
            System.Windows.Input.Key.D4 => 4,
            System.Windows.Input.Key.D5 => 5,
            System.Windows.Input.Key.D6 => 6,
            System.Windows.Input.Key.D7 => 7,
            System.Windows.Input.Key.D8 => 8,
            System.Windows.Input.Key.D9 => 9,
            _ => 0,
        };
        if (digit > 0 && digit <= Tabs.Items.Count)
        {
            Tabs.SelectedIndex = digit - 1;
            e.Handled = true;
        }
    }

    private void OnOpenReplay(object sender, RoutedEventArgs e)
    {
        var dialog = new OpenFileDialog
        {
            Title = "Open a Company of Heroes replay",
            Filter = "CoH replay (*.rec)|*.rec|All files (*.*)|*.*",
        };
        if (dialog.ShowDialog() != true) return;
        LoadReplay(dialog.FileName);
    }

    private void LoadReplay(string path)
    {
        try
        {
            var replay = ReplayParser.Parse(path);
            OnReplayLoaded(replay);
            StatusText.Text = $"Loaded {replay.FileName} · {replay.MapLabel} · {replay.DurationSeconds:0.0}s";
        }
        catch (Exception ex)
        {
            MessageBox.Show(this, $"Could not parse replay:\n{ex.Message}", "CoH1 Replay Enhancer",
                MessageBoxButton.OK, MessageBoxImage.Error);
        }
    }

    private void OnReplayLoaded(ReplayData replay)
    {
        Dispatcher.Invoke(() =>
        {
            _replay = replay;
            _state = new ReplayState(replay);
            _points = new PointControl(replay);
            _economy = Economy.Estimate(replay);
            _metrics = Metrics.Compute(replay, _state, _points, _economy);
            PopulateOverview();
            PopulateBuildOrder();
            PopulatePoints();
            PopulateEconomy();
            PopulateMetrics();
            PopulateEvents();
            PopulateComposition();
            PopulateChat();
            PopulateDiagnostics();
            TimelineSlider.Maximum = Math.Max(1, replay.DurationSeconds);
            TimelineSlider.Value = 0;
            UpdateTimeline();
        });
    }

    private void PopulateOverview()
    {
        if (_replay == null) return;
        CardsPanel.Children.Clear();
        void Card(string title, string value, string detail)
        {
            var border = new Border
            {
                Background = (System.Windows.Media.Brush)FindResource("Panel"),
                Padding = new Thickness(14, 12, 14, 12),
                Margin = new Thickness(0, 0, 8, 8),
                MinWidth = 170,
            };
            var stack = new StackPanel();
            stack.Children.Add(new TextBlock
            {
                Text = title.ToUpperInvariant(),
                Foreground = (System.Windows.Media.Brush)FindResource("Muted"),
                FontSize = 10,
                FontWeight = FontWeights.SemiBold,
            });
            stack.Children.Add(new TextBlock
            {
                Text = value,
                Foreground = (System.Windows.Media.Brush)FindResource("Text"),
                FontSize = 18,
                FontWeight = FontWeights.SemiBold,
                Margin = new Thickness(0, 4, 0, 2),
            });
            stack.Children.Add(new TextBlock
            {
                Text = detail,
                Foreground = (System.Windows.Media.Brush)FindResource("Muted"),
                FontSize = 10,
                TextWrapping = TextWrapping.Wrap,
            });
            border.Child = stack;
            CardsPanel.Children.Add(border);
        }
        var topCpm = _replay.CommandStats.Values.Select(s => s.Cpm).DefaultIfEmpty(0).Max();
        Card("Map", _replay.MapLabel, _replay.MapFile);
        Card("Players", _replay.Players.Count.ToString(), "Lobby player count");
        Card("Duration", ReplayState.FormatTime(_replay.DurationSeconds), "Engine ticks ÷ 8");
        Card("Actions", _replay.Actions.Count.ToString("N0"), "Decoded command packets");
        Card("Top CPM", topCpm.ToString(), "Commands per minute");
        Card("File size", $"{_replay.SizeBytes / 1024.0:0.0} KB", _replay.FileName);

        var lines = new List<string>();
        foreach (var player in _replay.Players)
        {
            var stats = _replay.CommandStats.GetValueOrDefault(player.Name);
            var doctrines = player.DoctrineNames.Count > 0 ? string.Join(", ", player.DoctrineNames) : "—";
            lines.Add($"{player.Name}  ·  {player.Faction}  ·  {stats?.Cpm ?? 0} cpm  ·  doctrines: {doctrines}");
        }
        PlayersText.Text = string.Join("\n", lines);
    }

    private void PopulateBuildOrder()
    {
        if (_replay == null) return;
        PlayerFilter.Items.Clear();
        PlayerFilter.Items.Add("All players");
        foreach (var name in _replay.BuildOrder.Select(e => e.PlayerName).Distinct().OrderBy(x => x))
            PlayerFilter.Items.Add(name);
        PlayerFilter.SelectedIndex = 0;
        RefreshBuildOrder();
    }

    private void OnFilterChanged(object sender, EventArgs e) => RefreshBuildOrder();

    private void RefreshBuildOrder()
    {
        if (_replay == null) return;
        var entries = _replay.BuildOrder.AsEnumerable();
        if (PlayerFilter.SelectedItem is string player && player != "All players")
            entries = entries.Where(e => e.PlayerName == player);
        var query = SearchBox.Text.Trim().ToLowerInvariant();
        if (query.Length > 0)
            entries = entries.Where(e => e.Name.ToLowerInvariant().Contains(query) ||
                                         e.Category.ToLowerInvariant().Contains(query));
        var list = entries.ToList();
        BuildGrid.ItemsSource = list;
        BuildSummary.Text = $"{list.Count:N0} of {_replay.BuildOrder.Count:N0} orders";
    }

    private void PopulatePoints()
    {
        if (_points == null) return;
        PointsSummary.Text = $"{_points.TotalPoints} points · {_points.Changes.Count} ownership changes · " +
                             $"{_points.ContestedPoints} contested";
        PointsGrid.ItemsSource = _points.Changes;
    }

    private void PopulateEconomy()
    {
        if (_economy == null) return;
        EconomySummary.Text = $"Estimated spending (cost table v{_economy.TableVersion}) · " +
                              $"coverage {_economy.Coverage * 100:0.0}% · estimates, not a resource ledger";
        EconomyGrid.ItemsSource = _economy.Players;
    }

    private void PopulateMetrics()
    {
        if (_metrics == null) return;
        var notes = _metrics.Notes.Count > 0 ? " · " + string.Join(" · ", _metrics.Notes) : "";
        MetricsSummary.Text = $"{_metrics.Players.Count} players · {_metrics.TotalCommands:N0} commands · " +
                              $"{_metrics.TotalOrders:N0} orders · cost coverage {_metrics.Coverage * 100:0.0}%" + notes;
        MetricsGrid.ItemsSource = _metrics.Players;
        RefreshLiveMetrics();
    }

    private void RefreshLiveMetrics()
    {
        var live = _session.Live.All().ToList();
        if (live.Count == 0)
        {
            LiveMetricsGrid.ItemsSource = null;
            return;
        }
        // Merge the replay-derived name/faction onto the live rows.
        var names = _replay?.Players.Where(p => p.Id != null)
            .ToDictionary(p => p.Id!.Value, p => p.Name) ?? new Dictionary<int, string>();
        foreach (var row in live)
        {
            if (names.TryGetValue(row.PlayerId, out var name)) row.Name = name;
        }
        LiveMetricsGrid.ItemsSource = live;
    }

    private void PopulateEvents()
    {
        if (_metrics == null) return;
        EventKindFilter.Items.Clear();
        EventKindFilter.Items.Add("All kinds");
        foreach (var kind in _metrics.Events.Select(e => e.Kind).Distinct().OrderBy(k => k))
            EventKindFilter.Items.Add(kind);
        EventKindFilter.SelectedIndex = 0;

        EventPlayerFilter.Items.Clear();
        EventPlayerFilter.Items.Add("All players");
        foreach (var name in _metrics.Events.Select(e => e.PlayerName).Distinct().OrderBy(n => n))
            EventPlayerFilter.Items.Add(name);
        EventPlayerFilter.SelectedIndex = 0;
        RefreshEvents();
    }

    private void OnEventFilterChanged(object sender, EventArgs e) => RefreshEvents();

    private void RefreshEvents()
    {
        if (_metrics == null) return;
        var events = _metrics.Events.AsEnumerable();
        if (EventKindFilter.SelectedItem is string kind && kind != "All kinds")
            events = events.Where(e => e.Kind == kind);
        if (EventPlayerFilter.SelectedItem is string player && player != "All players")
            events = events.Where(e => e.PlayerName == player);
        var list = events.ToList();
        EventsGrid.ItemsSource = list;
        EventSummary.Text = $"{list.Count:N0} of {_metrics.Events.Count:N0} events";
    }

    private void PopulateComposition()
    {
        if (_metrics == null) return;
        var rows = _metrics.Composition.Values.SelectMany(v => v).ToList();
        CompositionGrid.ItemsSource = rows;
        CompositionSummary.Text = $"{rows.Count:N0} distinct items across {_metrics.Players.Count} players · " +
                                  "orders issued, not surviving units";
    }

    private void PopulateChat()
    {
        if (_replay == null) return;
        if (_replay.Chat.Count == 0)
        {
            ChatText.Text = "No chat messages in this replay.";
            return;
        }
        ChatText.Text = string.Join("\n", _replay.Chat.Select(m =>
            $"[{Timeline.FormatTick(m.Tick)}] {m.Sender}: {m.Content}"));
    }

    private void PopulateDiagnostics()
    {
        if (_replay == null) return;
        var lines = new List<string>
        {
            $"file: {_replay.File}",
            $"sha256: {_replay.Sha256}",
            $"recording: {_replay.RecordingTimestamp}",
            $"mod: {_replay.Mod}",
            $"map: {_replay.MapLabel} ({_replay.MapFile})",
            $"tick packets: {_replay.TickPackets}",
            $"last tick: {_replay.LastTick}",
            $"duration: {_replay.DurationSeconds:0.000}s",
            $"actions: {_replay.Actions.Count}",
            $"chat: {_replay.Chat.Count}",
            $"warnings: {_replay.Warnings.Count}",
        };
        lines.AddRange(_replay.Warnings.Select(w => "  ! " + w));
        DiagnosticsText.Text = string.Join("\n", lines);
    }

    private void OnTimelineChanged(object sender, RoutedPropertyChangedEventArgs<double> e) => UpdateTimeline();

    private void UpdateTimeline()
    {
        if (_state == null || _replay == null) return;
        var seconds = TimelineSlider.Value;
        var tick = (int)(seconds * 8);
        TimelineLabel.Text = ReplayState.FormatTime(seconds);
        var snap = _state.GetSnapshot(tick);
        var lines = new List<string>();
        foreach (var player in snap.Players)
        {
            var parts = new List<string> { $"{player.Name} ({player.Cpm} cpm)" };
            foreach (var (category, counts) in player.OrdersByCategory)
            {
                var items = counts.Select(kv => kv.Value > 1 ? $"{kv.Key}×{kv.Value}" : kv.Key);
                parts.Add($"{category}: {string.Join(", ", items)}");
            }
            lines.Add(string.Join("   ", parts));
        }
        TimelineText.Text = lines.Count > 0 ? string.Join("\n", lines) : "No orders at this time.";
    }

    private void OnToggleOverlay(object sender, RoutedEventArgs e)
    {
        _overlayOn = !_overlayOn;
        if (_overlayOn)
        {
            _overlay ??= new OverlayWindow();
            _overlay.Attach(_session);
            _overlay.Show();
            OverlayButton.Content = "Overlay: ON";
        }
        else
        {
            _overlay?.Hide();
            OverlayButton.Content = "Overlay: OFF";
        }
    }

    // --- Config tab: layout editor -----------------------------------------

    private const double PreviewWidth = 900;
    private const double PreviewHeight = 506;
    private bool _layoutInitialising;
    private bool _draggingPage;
    private bool _draggingArmy;
    private Point _dragStart;
    private double _dragStartX, _dragStartY;

    private void InitializeLayoutTab()
    {
        _layoutInitialising = true;
        var layout = OverlayLayout.Current;
        ScreenWidthBox.Text = $"{layout.ScreenWidth:0}";
        ScreenHeightBox.Text = $"{layout.ScreenHeight:0}";
        _layoutInitialising = false;
        RefreshLayoutPreview();
    }

    private void OnLayoutFieldChanged(object sender, TextChangedEventArgs e)
    {
        if (_layoutInitialising) return;
        if (!double.TryParse(ScreenWidthBox.Text, out var w) || w < 320) return;
        if (!double.TryParse(ScreenHeightBox.Text, out var h) || h < 240) return;
        var layout = OverlayLayout.Current;
        layout.ScreenWidth = w;
        layout.ScreenHeight = h;
        RefreshLayoutPreview();
    }

    private void RefreshLayoutPreview()
    {
        var layout = OverlayLayout.Current;
        var scaleX = PreviewWidth / layout.ScreenWidth;
        var scaleY = PreviewHeight / layout.ScreenHeight;
        var pageW = Math.Max(40, layout.PagePanel.Width * scaleX);
        var pageH = 150 * scaleY;
        var armyW = Math.Max(40, layout.ArmyBar.Width * scaleX);
        var armyH = 90 * scaleY;
        PagePanelRect.Width = pageW;
        PagePanelRect.Height = pageH;
        ArmyBarRect.Width = armyW;
        ArmyBarRect.Height = armyH;
        Canvas.SetLeft(PagePanelRect, layout.PagePanel.X * PreviewWidth);
        Canvas.SetTop(PagePanelRect, layout.PagePanel.Y * PreviewHeight);
        Canvas.SetLeft(ArmyBarRect, layout.ArmyBar.X * PreviewWidth);
        Canvas.SetTop(ArmyBarRect, layout.ArmyBar.Y * PreviewHeight);
        PagePanelPosText.Text = $"{layout.PagePanel.X * layout.ScreenWidth:0}, {layout.PagePanel.Y * layout.ScreenHeight:0}  ({layout.PagePanel.Width:0}px)";
        ArmyBarPosText.Text = $"{layout.ArmyBar.X * layout.ScreenWidth:0}, {layout.ArmyBar.Y * layout.ScreenHeight:0}  ({layout.ArmyBar.Width:0}px)";
    }

    private void OnPanelMouseDown(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        if (sender is not Border border) return;
        _draggingPage = ReferenceEquals(border, PagePanelRect);
        _draggingArmy = ReferenceEquals(border, ArmyBarRect);
        _dragStart = e.GetPosition(LayoutCanvas);
        _dragStartX = Canvas.GetLeft(border);
        _dragStartY = Canvas.GetTop(border);
        border.CaptureMouse();
        e.Handled = true;
    }

    private void OnPanelMouseMove(object sender, System.Windows.Input.MouseEventArgs e)
    {
        if (!_draggingPage && !_draggingArmy) return;
        if (sender is not Border border) return;
        var pos = e.GetPosition(LayoutCanvas);
        var left = Math.Clamp(_dragStartX + (pos.X - _dragStart.X), 0, PreviewWidth - border.Width);
        var top = Math.Clamp(_dragStartY + (pos.Y - _dragStart.Y), 0, PreviewHeight - border.Height);
        Canvas.SetLeft(border, left);
        Canvas.SetTop(border, top);
        var layout = OverlayLayout.Current;
        var placement = _draggingPage ? layout.PagePanel : layout.ArmyBar;
        placement.X = left / PreviewWidth;
        placement.Y = top / PreviewHeight;
        RefreshLayoutPreview();
    }

    private void OnPanelMouseUp(object sender, System.Windows.Input.MouseButtonEventArgs e)
    {
        if (sender is Border border) border.ReleaseMouseCapture();
        _draggingPage = false;
        _draggingArmy = false;
    }

    private void OnSaveLayout(object sender, RoutedEventArgs e)
    {
        var layout = OverlayLayout.Current;
        layout.Save();
        _overlay?.ApplyLayout();
        LayoutStatusText.Text = $"Saved to {OverlayLayout.FilePath}";
    }

    private void UpdateSessionText(SessionState state)
    {
        SessionText.Text = $"state: {state}";
    }

    private void RefreshLive()
    {
        if (_session.State == SessionState.NoGame)
        {
            StatusText.Text = "Waiting for RelicCOH.exe…";
            return;
        }
        var control = _session.Control;
        var snapshot = _session.LatestSnapshot;
        var parts = new List<string> { $"state: {_session.State}" };
        if (control != null)
        {
            parts.Add($"tick: {control.Value.Tick}");
            parts.Add($"frames: {control.Value.FrameCount}");
            if ((control.Value.Status & ReplayEnhancerStatus.SimState) != 0) parts.Add("sim-state: yes");
        }
        if (snapshot != null)
        {
            parts.Add($"players: {snapshot.Players.Count}");
            parts.Add($"squads: {snapshot.Squads.Count}");
        }
        if (!string.IsNullOrEmpty(_session.ReplayPath))
            parts.Add($"replay: {System.IO.Path.GetFileName(_session.ReplayPath)}");
        StatusText.Text = string.Join("  ·  ", parts);
        SessionText.Text = StatusText.Text;
        RefreshLiveMetrics();
    }
}
