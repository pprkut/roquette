# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Plays and skips, on a clock of the tests' own."""

from collections.abc import Callable

import pytest

from roquette.playback.source import State
from roquette.queue.statistics import PlayTracker, played_after

PLAYING, PAUSED, STOPPED = State.PLAYING, State.PAUSED, State.STOPPED


class FakeTimer:
    def __init__(self, at: float, callback: Callable[[], None]) -> None:
        self.at = at
        self.callback = callback
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class Tracked:
    """A tracker, and what it counted. The time of day is the clock's
    plus 1000."""

    def __init__(self, settled: Callable[[int], None] | None = None) -> None:
        self.clock = 0.0
        self.timers: list[FakeTimer] = []
        self.plays: list[tuple[int, float]] = []
        self.skips: list[int] = []
        self.tracker = PlayTracker(
            self,
            lambda: 1000 + self.clock,
            lambda track, at: self.plays.append((track, at)),
            self.skips.append,
            settled,
        )

    def time(self) -> float:
        return self.clock

    def call_later(self, delay: float, callback: Callable[[], None]) -> FakeTimer:
        timer = FakeTimer(self.clock + delay, callback)
        self.timers.append(timer)
        return timer

    @property
    def running(self) -> list[FakeTimer]:
        return [t for t in self.timers if not t.cancelled]

    def wait(self, seconds: float) -> None:
        end = self.clock + seconds
        while due := [t for t in self.running if t.at <= end]:
            timer = min(due, key=lambda t: t.at)
            self.clock = timer.at
            timer.cancelled = True
            timer.callback()
        self.clock = end


@pytest.fixture
def tracked() -> Tracked:
    """Track 1, of 100 s, starts playing as source "a"."""
    tracked = Tracked()
    tracked.tracker.started("a", 1, 100.0)
    tracked.tracker.state_changed(PLAYING)
    return tracked


def test_played_after() -> None:
    assert [played_after(s) for s in (100, 480, 3600, 0)] == [50, 240, 240, 240]


def test_a_play_is_counted_at_half_of_the_track(tracked: Tracked) -> None:
    tracked.wait(49.9)
    assert tracked.plays == []
    tracked.wait(0.2)
    # When it was started; nothing runs for the rest of the track.
    assert tracked.plays == [(1, 1000.0)]
    assert tracked.running == []
    tracked.wait(50)
    tracked.tracker.started("b", 2, 60.0)
    tracked.wait(30)
    assert tracked.plays == [(1, 1000.0), (2, 1100.1)]
    assert tracked.skips == []


def test_pauses_dont_count(tracked: Tracked) -> None:
    tracked.wait(30)
    tracked.tracker.state_changed(PAUSED)
    assert tracked.running == []
    tracked.wait(1000)
    tracked.tracker.state_changed(PLAYING)
    tracked.wait(19)
    assert tracked.plays == []
    tracked.wait(1)
    assert tracked.plays == [(1, 1000.0)]


def test_a_skip(tracked: Tracked) -> None:
    tracked.wait(10)
    tracked.tracker.left("a", skipped=True)
    assert (tracked.plays, tracked.skips) == ([], [1])
    # What was left isn't left again.
    tracked.tracker.left("a", skipped=True)
    assert tracked.skips == [1]


def test_no_skip_after_a_play_or_within_seconds(tracked: Tracked) -> None:
    tracked.wait(60)
    tracked.tracker.left("a", skipped=True)
    tracked.tracker.started("b", 2, 100.0)
    tracked.wait(4)
    tracked.tracker.left("b", skipped=True)
    assert (len(tracked.plays), tracked.skips) == (1, [])


def test_going_back_stopping_and_ending_early_arent_skips(tracked: Tracked) -> None:
    tracked.wait(10)
    tracked.tracker.left("a", skipped=False)
    tracked.tracker.started("b", 2, 100.0)
    tracked.wait(10)
    tracked.tracker.state_changed(STOPPED)
    tracked.tracker.state_changed(PLAYING)
    tracked.wait(100)
    # The user sought to the end, or its file broke: the next one follows.
    tracked.tracker.started("c", 3, 100.0)
    tracked.wait(10)
    tracked.tracker.started("d", 4, 100.0)
    tracked.tracker.close()
    tracked.wait(100)
    assert (tracked.plays, tracked.skips) == ([], [])


def test_each_start_counts(tracked: Tracked) -> None:
    """Repeated, a track has another source; played again by the user,
    it has the same one."""
    tracked.wait(100)
    tracked.tracker.started("a2", 1, 100.0)
    tracked.wait(60)
    tracked.tracker.left("a2", skipped=False)
    tracked.tracker.started("a2", 1, 100.0)
    tracked.wait(60)
    assert [track for track, _ in tracked.plays] == [1, 1, 1]


def test_a_source_never_heard_isnt_left(tracked: Tracked) -> None:
    tracked.wait(10)
    tracked.tracker.left("b", skipped=True)
    tracked.wait(40)
    assert (len(tracked.plays), tracked.skips) == (1, [])


def test_started_paused() -> None:
    tracked = Tracked()
    tracked.tracker.started("a", 1, 100.0)
    tracked.tracker.state_changed(PAUSED)
    tracked.wait(100)
    assert (tracked.plays, tracked.running) == ([], [])


def test_settled() -> None:
    """Told once a track has played for a few seconds, pauses aside."""
    settled: list[int] = []
    tracked = Tracked(settled.append)
    tracked.tracker.started("a", 1, 100.0)
    tracked.tracker.state_changed(PLAYING)
    tracked.wait(3)
    tracked.tracker.state_changed(PAUSED)
    tracked.wait(10)
    tracked.tracker.state_changed(PLAYING)
    assert settled == []
    assert len(tracked.running) == 1
    tracked.wait(2)
    assert settled == [1]
    # The play is counted when it is without it.
    tracked.wait(44.9)
    assert tracked.plays == []
    tracked.wait(0.2)
    assert (tracked.plays, settled) == ([(1, 1000.0)], [1])
    # Left before, and a track whose play comes before.
    tracked.tracker.started("b", 2, 100.0)
    tracked.wait(4)
    tracked.tracker.left("b", skipped=True)
    tracked.tracker.started("c", 3, 6.0)
    tracked.wait(10)
    assert settled == [1, 3]
    assert [track for track, _ in tracked.plays] == [1, 3]
    assert tracked.running == []
