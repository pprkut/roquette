# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""When a track counts as played, and when as skipped.

- A **play** is half of the track, or 4 minutes of it, listened to: the
  rule of ListenBrainz and Last.fm. What counts is the time it played,
  not the position reached: seeking to the end isn't a play. It's
  counted at that moment, once each time the track is started, so
  nothing is lost when Roquette ends in the middle of the track.
- A **skip** is leaving the track for another one (Next, another entry
  played) before that, once `SKIP_AFTER` seconds of it played, so that
  going through the playlist to find a track skips none. Previous, Stop,
  quitting and errors aren't skips, nor is seeking to the end.

- A track is **settled** on once `SKIP_AFTER` seconds of it played, or
  once it's a play: what scrobbling says is playing now.

One timer runs while a track plays that isn't counted yet; nothing is
polled.
"""

from collections.abc import Callable
from typing import Protocol

from roquette.playback.source import State

PLAYED_SHARE = 0.5
PLAYED_SECONDS = 240.0
SKIP_AFTER = 5.0


def played_after(length: float) -> float:
    """The seconds of a track of `length` seconds that make a play."""
    if length <= 0:
        # Unknown.
        return PLAYED_SECONDS
    return min(length * PLAYED_SHARE, PLAYED_SECONDS)


class Timer(Protocol):
    def cancel(self) -> None: ...


class Loop(Protocol):
    """The clock and timers of the asyncio event loop."""

    def time(self) -> float: ...

    def call_later(self, delay: float, callback: Callable[[], None]) -> Timer: ...


class PlayTracker:
    """Follows what the live playlist plays, on the event loop."""

    def __init__(
        self,
        loop: Loop,
        now: Callable[[], float],
        played: Callable[[int, float], None],
        skipped: Callable[[int], None],
        settled: Callable[[int], None] | None = None,
    ) -> None:
        """`now` is the time of day (`time.time`); `played` gets the
        track and when it was started, `skipped` and `settled` the
        track."""
        self._loop = loop
        self._now = now
        self._played = played
        self._skipped = skipped
        self._settled = settled
        self._state = State.STOPPED
        # The source that plays (compared by identity), and its track.
        self._source: object | None = None
        self._track = 0
        self._started_at = 0.0
        # Seconds that make a play, seconds listened to until `_since`,
        # and since when it plays (None while it doesn't).
        self._needed = 0.0
        self._listened = 0.0
        self._since: float | None = None
        self._counted = False
        # Whether `settled` is still to be told.
        self._unsettled = False
        self._timer: Timer | None = None

    def started(self, source: object, track: int, length: float) -> None:
        """`source` became audible; what played before has ended, unless
        it was left (`left`)."""
        self._end()
        self._source = source
        self._track = track
        self._started_at = self._now()
        self._needed = played_after(length)
        self._listened = 0.0
        self._counted = False
        self._unsettled = self._settled is not None
        if self._state is State.PLAYING:
            self._run()

    def state_changed(self, state: State) -> None:
        self._state = state
        if state is State.PLAYING:
            self._run()
        else:
            self._hold()
            if state is State.STOPPED:
                self._end()

    def left(self, source: object, *, skipped: bool) -> None:
        """The user went on from `source`: to another track (`skipped`),
        or back, or stopped; or it failed."""
        if source is not self._source or self._source is None:
            # It wasn't audible yet.
            return
        self._hold()
        if skipped and not self._counted and self._listened >= SKIP_AFTER:
            self._skipped(self._track)
        self._end()

    def close(self) -> None:
        self._end()

    def _run(self) -> None:
        if self._source is None or self._counted or self._since is not None:
            return
        self._since = self._loop.time()
        if self._unsettled and self._needed > SKIP_AFTER:
            mark, reached = SKIP_AFTER, self._settle
        else:
            mark, reached = self._needed, self._count
        self._timer = self._loop.call_later(max(0.0, mark - self._listened), reached)

    def _hold(self) -> None:
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        if self._since is not None:
            self._listened += self._loop.time() - self._since
            self._since = None

    def _settle(self) -> None:
        self._hold()
        self._tell_settled()
        self._run()

    def _tell_settled(self) -> None:
        if self._unsettled and self._settled is not None:
            self._unsettled = False
            self._settled(self._track)

    def _count(self) -> None:
        self._hold()
        self._tell_settled()
        self._counted = True
        self._played(self._track, self._started_at)

    def _end(self) -> None:
        self._hold()
        self._source = None
