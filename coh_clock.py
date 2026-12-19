"""Replay clock: work out which replay second the in-game viewer is showing.

The native replay player exposes no external time source, so this module builds
one from pluggable detectors tried in order of accuracy:

1. :class:`LiveTickSource` — reads the tick file that ``mods/replay_clock.lua``
   writes. The mod calls ``coh.game.get_scar_value("Game_CurrentSystemTime()")``
   every ~100 ms, which this project's CoHFramework build adds. The value is
   monotonic and exact; the caller subtracts a baseline to turn it into a
   position. A value that stops moving while the file is still fresh means the
   replay is paused.
2. :class:`OcrClockSource` — reads the on-screen replay timer from a captured
   window frame. Independent of the game process, but needs a capture backend
   and is unreliable on anti-aliased text.
3. :class:`ManualClockSource` — wall-clock integration from a start signal, with
   speed changes and pause/resync driven by the user.
4. :class:`SimulatedClock` — drives the clock from a script, used by tests and
   by the in-app "preview" mode.

:class:`ReplayClock` wraps whichever source is available, smooths the value and
reports a confidence level. It never blocks and never raises: a HUD must keep
rendering even when the clock drops out.

All detectors share one interface:

    source.poll() -> ClockReading | None
    source.name   -> str
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

#: Engine ticks per second. Replay timestamps are engine ticks, not wall time.
TICKS_PER_SECOND = 8

#: A reading older than this is treated as stale by the HUD.
STALE_AFTER_SECONDS = 3.0

#: How long a source may keep reporting its last position after the file stops
#: updating. The mod stops writing whenever the game stops rendering (alt-tab,
#: menu, shutdown), which is not the same as the clock being gone. Holding the
#: last position keeps the HUD steady; the cap stops it lingering after exit.
HOLD_AFTER_SECONDS = 30.0

#: A longer replay than this is implausible, so a larger number must be ticks.
#: Longest observed CoH1 matches run about four hours.
MAX_PLAUSIBLE_REPLAY_SECONDS = 4 * 60 * 60


@dataclass(frozen=True)
class ClockReading:
    """One observation of the replay position."""

    seconds: float
    #: ``live`` is an exact engine reading; ``ocr`` is guessed from pixels;
    #: ``manual`` is integrated wall time; ``simulated`` is test input.
    source: str
    #: Bumped whenever the reading is known to be authoritative.
    exact: bool = False
    #: True when the replay is paused. The position is still correct; it simply
    #: is not advancing. Detected from the game's own clock, which freezes.
    paused: bool = False
    #: The value the source reported before any baseline subtraction. Kept so a
    #: caller can re-anchor without re-reading the file.
    raw: float | None = None

    @property
    def tick(self) -> int:
        return int(round(self.seconds * TICKS_PER_SECOND))


class ClockSource(Protocol):
    name: str

    def poll(self) -> ClockReading | None:
        """Return the latest position, or ``None`` when nothing is available."""


# --------------------------------------------------------------------------- 1


class LiveTickSource:
    """Read the replay position from a file written by an in-game mod.

    The file contains ``<seconds>`` as a bare number and is rewritten every
    ~100 ms. Only the file's content is read; the game process is never touched
    from Python.

    Two distinct states are reported, and neither is an error:

    * **paused** — the file is fresh but the value has not moved. The replay is
      paused, so the position is correct and simply not advancing.
    * **held** — the file has stopped updating. The game is not rendering
      (alt-tab, menu, shutdown), so the last position is repeated.

    Reporting these instead of ``None`` is what stops the HUD declaring the
    clock stale whenever the game is not in the foreground.

    The writer side is a CoHFramework Lua mod; see ``mods/`` in this repository.
    """

    name = "live"

    def __init__(self, path: str | Path, max_age_seconds: float = STALE_AFTER_SECONDS,
                 hold_seconds: float = HOLD_AFTER_SECONDS, anchor: bool = True):
        self.path = Path(path)
        self.max_age_seconds = max_age_seconds
        self.hold_seconds = hold_seconds
        #: When true, report a position measured from the first reading seen.
        #: The mod publishes a monotonic counter, not a replay position, so
        #: every consumer wants the difference rather than the raw value. Doing
        #: it here means the desktop HUD and the in-game HUD cannot disagree.
        self.anchor = anchor
        self._baseline: float | None = None
        self._last: ClockReading | None = None
        self._last_mtime: float | None = None
        self._last_raw: float | None = None

    def sync_to(self, seconds: float) -> None:
        """Re-anchor so the next reading reports ``seconds``.

        Called when the user moves a scrubber, which is the only moment the
        caller knows the true position.
        """
        if self._last_raw is None:
            return
        self._baseline = self._last_raw - float(seconds)

    def poll(self) -> ClockReading | None:
        try:
            stat = self.path.stat()
        except OSError:
            return self._hold()
        age = time.time() - stat.st_mtime
        if age > self.max_age_seconds:
            return self._hold(age)
        try:
            raw = self.path.read_text(encoding="utf-8").strip()
        except OSError:
            return self._hold(age)
        if not raw:
            return self._hold(age)
        try:
            value = float(raw.split()[0])
        except (ValueError, IndexError):
            return self._hold(age)
        raw_seconds = (value / TICKS_PER_SECOND
                       if value > MAX_PLAUSIBLE_REPLAY_SECONDS else value)
        raw_seconds = max(0.0, raw_seconds)

        if self.anchor:
            if self._baseline is None:
                self._baseline = raw_seconds
            position = raw_seconds - self._baseline
            if position < 0:
                # The game restarted, so the counter went backwards. Rebase
                # rather than reporting a negative position.
                self._baseline = raw_seconds
                position = 0.0
        else:
            position = raw_seconds

        # Pause is only meaningful when a NEW sample arrived. The app polls
        # faster than the mod writes (~100 ms each), so comparing consecutive
        # polls read the same value about half the time and reported a pause
        # that was not there. Comparing only across a changed mtime means the
        # value really did fail to advance between two writes.
        new_sample = self._last_mtime is None or stat.st_mtime != self._last_mtime
        paused = (new_sample and self._last_raw is not None
                  and raw_seconds == self._last_raw)
        self._last_raw = raw_seconds
        self._last_mtime = stat.st_mtime
        reading = ClockReading(seconds=position, source=self.name, exact=True,
                               paused=paused, raw=raw_seconds)
        self._last = reading
        return reading

    def _hold(self, age: float | None = None) -> ClockReading | None:
        """Repeat the last position while the file is not being written.

        The mod only writes while the game renders, so a gap means the game is
        alt-tabbed, in a menu, or gone. Repeating the last position is correct
        for all three; the cap stops it lingering forever after an exit.
        """
        if self._last is None or self._last_mtime is None:
            return None
        if age is None:
            age = time.time() - self._last_mtime
        if age > self.hold_seconds:
            return None
        return ClockReading(seconds=self._last.seconds, source=self.name,
                            exact=False, paused=True, raw=self._last.raw)


# --------------------------------------------------------------------------- 2


class OcrClockSource:
    """Read the replay timer from a captured game window frame.

    The pixel reader is injected so this class stays testable and so the capture
    backend can be swapped. When no reader is supplied the source reports
    nothing available rather than guessing.
    """

    name = "ocr"

    def __init__(self, reader=None):
        #: ``reader() -> float | None`` returns the replay second shown on screen.
        self.reader = reader

    def poll(self) -> ClockReading | None:
        if self.reader is None:
            return None
        try:
            seconds = self.reader()
        except Exception:  # noqa: BLE001 - a capture failure must not kill the HUD
            return None
        if seconds is None:
            return None
        return ClockReading(seconds=max(0.0, float(seconds)), source=self.name, exact=False)


# --------------------------------------------------------------------------- 3


class ManualClockSource:
    """Integrate wall-clock time from a start signal supplied by the user.

    The viewer supports 1x to 8x playback with pause, so the rate is explicit.
    ``resync`` snaps the position when the user notices drift.
    """

    name = "manual"

    def __init__(self, start_seconds: float = 0.0, rate: float = 1.0):
        self._base_seconds = start_seconds
        self._base_time = time.monotonic()
        self._rate = rate
        self._running = False

    def start(self, at_seconds: float = 0.0, rate: float | None = None) -> None:
        self._base_seconds = at_seconds
        self._base_time = time.monotonic()
        if rate is not None:
            self._rate = rate
        self._running = True

    def pause(self) -> None:
        self._base_seconds = self.position
        self._base_time = time.monotonic()
        self._running = False

    def resume(self) -> None:
        self._base_time = time.monotonic()
        self._running = True

    def set_rate(self, rate: float) -> None:
        """Change playback speed without jumping the position."""
        self._base_seconds = self.position
        self._base_time = time.monotonic()
        self._rate = max(0.0, float(rate))

    def resync(self, seconds: float) -> None:
        self._base_seconds = max(0.0, float(seconds))
        self._base_time = time.monotonic()

    @property
    def rate(self) -> float:
        return self._rate

    @property
    def running(self) -> bool:
        return self._running

    @property
    def position(self) -> float:
        if not self._running:
            return self._base_seconds
        return self._base_seconds + (time.monotonic() - self._base_time) * self._rate

    def poll(self) -> ClockReading | None:
        if not self._running:
            return None
        return ClockReading(seconds=max(0.0, self.position), source=self.name, exact=False)


# --------------------------------------------------------------------------- 4


class SimulatedClock:
    """A clock driven programmatically. Used by tests and the in-app preview."""

    name = "simulated"

    def __init__(self, seconds: float = 0.0):
        self.seconds = float(seconds)

    def set(self, seconds: float) -> None:
        self.seconds = max(0.0, float(seconds))

    def advance(self, delta_seconds: float) -> None:
        self.seconds = max(0.0, self.seconds + float(delta_seconds))

    def poll(self) -> ClockReading | None:
        return ClockReading(seconds=self.seconds, source=self.name, exact=True)


# --------------------------------------------------------------------------- 5


class AnchoredClockSource:
    """Integrate between occasional exact-ish readings.

    The on-screen timer only changes once per second, and reading it costs a
    screen capture. Polling it every frame would be wasteful and would make the
    HUD stutter in one-second steps.

    This source solves both problems: it reads the anchor at a fixed interval,
    and between reads it advances the position by wall-clock time scaled by the
    playback rate. The result is a smooth position that is re-anchored before it
    can drift noticeably.

    It also detects pause: if the anchor does not advance between two reads, the
    position is held rather than integrated, so a paused replay does not drift
    forward.

    ``anchor`` is any callable returning ``float | None`` — the OCR reader, a
    tick file, or a test stub.
    """

    name = "anchored"

    def __init__(self, anchor, interval_seconds: float = 1.0,
                 rate: float = 1.0, tolerance_seconds: float = 1.5):
        self.anchor = anchor
        self.interval_seconds = max(0.1, float(interval_seconds))
        self.rate = max(0.0, float(rate))
        self.tolerance_seconds = max(0.0, float(tolerance_seconds))

        self._anchor_seconds: float | None = None
        self._anchor_time = 0.0
        self._last_read_time = 0.0
        self._paused = False
        self._last_error: str | None = None

    # -- anchor management -------------------------------------------------

    def _read_anchor(self) -> float | None:
        try:
            value = self.anchor()
        except Exception as exc:  # noqa: BLE001 - capture failure must not stop the HUD
            self._last_error = str(exc)
            return None
        if value is None:
            return None
        return max(0.0, float(value))

    def _refresh(self, now: float) -> None:
        """Take a new anchor reading if the interval has elapsed."""
        if now - self._last_read_time < self.interval_seconds:
            return
        self._last_read_time = now
        value = self._read_anchor()
        if value is None:
            return

        if self._anchor_seconds is not None:
            # The on-screen timer has one-second resolution, so a genuine pause
            # shows as *no* change at all. Requiring a full second of stillness
            # avoids mistaking a slow tick for a pause.
            self._paused = abs(value - self._anchor_seconds) < 0.01
        self._anchor_seconds = value
        self._anchor_time = now
        self._last_error = None

    # -- clock source interface -------------------------------------------

    def poll(self) -> ClockReading | None:
        now = time.monotonic()
        self._refresh(now)
        if self._anchor_seconds is None:
            return None

        if self._paused:
            seconds = self._anchor_seconds
        else:
            elapsed = now - self._anchor_time
            seconds = self._anchor_seconds + elapsed * self.rate

        return ClockReading(seconds=max(0.0, seconds), source=self.name,
                            exact=False)

    # -- introspection -----------------------------------------------------

    @property
    def paused(self) -> bool:
        return self._paused

    @property
    def anchored(self) -> bool:
        return self._anchor_seconds is not None

    @property
    def last_error(self) -> str | None:
        return self._last_error

    def set_rate(self, rate: float) -> None:
        """Change playback speed without jumping the position."""
        now = time.monotonic()
        if self._anchor_seconds is not None and not self._paused:
            self._anchor_seconds += (now - self._anchor_time) * self.rate
            self._anchor_time = now
        self.rate = max(0.0, float(rate))

    def resync(self, seconds: float) -> None:
        """Force the position, e.g. when the user drags the scrubber."""
        self._anchor_seconds = max(0.0, float(seconds))
        self._anchor_time = time.monotonic()
        self._paused = False


# ---------------------------------------------------------------------------


@dataclass
class ReplayClock:
    """Combine sources and expose one smoothed position for a HUD.

    Sources are tried in the order given; the first that returns a reading wins.
    Exact readings are used as-is, approximate ones are smoothed toward to avoid
    the HUD jittering.
    """

    sources: list[ClockSource] = field(default_factory=list)
    smoothing: float = 0.25
    duration_seconds: float = 0.0
    _seconds: float = 0.0
    _last_source: str = "none"
    _last_exact: bool = False
    _last_paused: bool = False
    _last_update: float = 0.0

    def add(self, source: ClockSource) -> "ReplayClock":
        self.sources.append(source)
        return self

    def poll(self) -> ClockReading | None:
        """Sample the best available source and update the smoothed position."""
        for source in self.sources:
            try:
                reading = source.poll()
            except Exception:  # noqa: BLE001 - one bad source must not break the HUD
                continue
            if reading is None:
                continue
            target = max(0.0, reading.seconds)
            if reading.exact:
                self._seconds = target
            else:
                self._seconds += (target - self._seconds) * self.smoothing
            self._last_source = reading.source
            self._last_exact = reading.exact
            self._last_paused = reading.paused
            self._last_update = time.monotonic()
            return ClockReading(seconds=self._seconds, source=reading.source,
                                exact=reading.exact, paused=reading.paused)
        return None

    @property
    def seconds(self) -> float:
        return self._seconds

    @property
    def tick(self) -> int:
        return int(round(self._seconds * TICKS_PER_SECOND))

    @property
    def source(self) -> str:
        return self._last_source

    @property
    def exact(self) -> bool:
        return self._last_exact

    @property
    def paused(self) -> bool:
        """True when the replay is paused or the game is not rendering."""
        return self._last_paused

    @property
    def stale(self) -> bool:
        return (time.monotonic() - self._last_update) > STALE_AFTER_SECONDS

    @property
    def progress(self) -> float:
        if self.duration_seconds <= 0:
            return 0.0
        return min(1.0, max(0.0, self._seconds / self.duration_seconds))