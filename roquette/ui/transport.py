# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The transport bar (`transport_bar.slint`) wired to the engine and the
live playlist: now playing with its rating, Play/Pause, Stop and "stop after the
current track", Previous and Next, repeat and shuffle, the seek bar,
the volume with the playing track's ReplayGain.

A gapless track change while playing is reported about the sink's buffer
before it's heard (`Engine.output_delay`); the now-playing display
waits for it. The position ticks once a second, only while playing.
"""

import asyncio
import sqlite3
import sys
from collections.abc import Callable, Collection
from concurrent.futures import Executor
from pathlib import Path
from typing import TYPE_CHECKING, Any

import slint

from roquette.library.index import ReleaseText
from roquette.library.ratings import Ratings
from roquette.modules.rows import format_length
from roquette.playback import volume as volumes
from roquette.playback.gain import AppliedGain
from roquette.playback.source import PlaybackError, State
from roquette.queue.live import LivePlaylist, QueuedSource
from roquette.queue.playlist import Repeat, Shuffle
from roquette.threads import Inbox

if TYPE_CHECKING:
    from roquette.covers import Pixels
    from roquette.playback.engine import Engine

# The position display ticks once a second, this long after each second
# of the track starts, so the text changes on every tick and only then.
TICK_DELAY = 0.02

# The now-playing cover, in logical pixels.
COVER_SIZE = 48


class TransportControls:
    """On the event loop. The engine and the live playlist come later
    (`attach`, `set_live`), each when it's loaded."""

    def __init__(
        self,
        window: Any,
        play_states: Any,
        inbox: Inbox,
        *,
        volume: float = 1.0,
        thumbnails: Path | None = None,
        covers: Executor | None = None,
        on_volume_changed: Callable[[], None] | None = None,
    ) -> None:
        self.window = window
        self.view: Any = window.Transport
        # The Slint enum PlayState, by the engine's states.
        self._states = {
            State.STOPPED: play_states.stopped,
            State.PLAYING: play_states.playing,
            State.PAUSED: play_states.paused,
        }
        self.inbox = inbox
        self.engine: Engine | None = None
        self.live: LivePlaylist | None = None
        self.thumbnails = thumbnails
        # Decodes the now-playing cover; without one, there's none.
        self.covers = covers
        self.on_volume_changed = on_volume_changed
        # Called with what started, once it's heard (the window's marks).
        self.on_shown: Callable[[QueuedSource], None] | None = None
        # Gets the text and cover of a release (the library's reader).
        self.release_text: Callable[[list[int]], Any] | None = None
        # What's shown changed: the track playing or its cover, the
        # state, repeat or shuffle, the volume (MPRIS).
        self.on_changed: Callable[[], None] | None = None
        # The engine's volume, a linear factor; the control shows it.
        self.volume = min(volume, volumes.factor(volumes.MAX_PERCENT))
        # The factor saved is kept until the control moves (one above
        # its end, from an edited state file).
        self.saved_volume: float | None = volume
        self.gain: AppliedGain | None = None
        self._playing: QueuedSource | None = None
        self._state = State.STOPPED
        self._ticker: asyncio.Task[None] | None = None
        # A track change waiting to be heard: what shows it, its timer
        # (None while paused), and the time left of the delay.
        self._pending: Callable[[], None] | None = None
        self._pending_timer: asyncio.TimerHandle | None = None
        self._pending_left = 0.0
        self._pending_due = 0.0
        # Reads and sets the ratings, once the library is there.
        self.ratings: Ratings | None = None
        # The rating of the track shown, in half stars.
        self.rating = 0
        # The track it's shown for.
        self._rating_for: int | None = None
        self._cover_for: int | None = None
        # The cover file of the release shown, once it's read.
        self._cover_path: Path | None = None
        self._tasks: set[asyncio.Task[Any]] = set()

        v = self.view
        v.volume = volumes.percent(self.volume)
        v.max_volume = volumes.MAX_PERCENT
        v.play_pause = self._play_pause
        v.stop = self._stop
        v.set_stop_after = self._set_stop_after
        v.previous = self._previous
        v.next = self._next
        v.seek = self._seek
        v.set_repeat = self._set_repeat
        v.set_shuffle = self._set_shuffle
        v.volume_changed = self._volume_changed
        v.rate = self._rate
        self._clear_now_playing()
        self._show_level()

    @property
    def playing(self) -> QueuedSource | None:
        """The track shown as playing (once it's heard)."""
        return self._playing

    @property
    def state(self) -> State:
        return self._state

    def position(self) -> float:
        """Seconds into the track shown, 0 without one. While a track
        change waits for the sink's buffer, the engine's position is the
        next track's: then the track shown ends as the delay does."""
        if self._playing is None or self.engine is None:
            return 0.0
        if self._pending is not None:
            left = self._pending_left
            if self._pending_timer is not None:
                left = self._pending_due - asyncio.get_running_loop().time()
            return max(0.0, float(self.view.duration) - max(0.0, left))
        return self.engine.position() or 0.0

    @property
    def cover(self) -> Path | None:
        """The cover file of the track shown, once it's known."""
        return self._cover_path if self._playing is not None else None

    def _changed(self) -> None:
        if self.on_changed is not None:
            self.on_changed()

    @property
    def saved(self) -> float:
        """The volume to keep for the next start."""
        if self.saved_volume is not None:
            return self.saved_volume
        return round(self.volume, 6)

    def attach(self, engine: "Engine") -> None:
        self.engine = engine
        engine.volume = self.volume

    def set_live(self, live: LivePlaylist) -> None:
        self.live = live
        self.playlist_changed()

    def set_ratings(self, ratings: Ratings) -> None:
        self.ratings = ratings
        self._show_rating()

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self._ticker is not None:
            self._ticker.cancel()
            self._ticker = None
        self._drop_pending()

    # From the live playlist and the engine

    def started(self, source: QueuedSource, gain: AppliedGain) -> None:
        """A track started: shown once it's heard, which is at once
        unless it follows the one playing gapless."""
        self._drop_pending()
        delay = 0.0
        if (
            self._playing is not None
            and self._state is State.PLAYING
            and self.engine is not None
            and self.engine.followed
        ):
            delay = self.engine.output_delay()
        if delay > 0:
            self._pending = lambda: self._show_started(source, gain)
            self._pending_left = delay
            self._run_pending()
        else:
            self._show_started(source, gain)

    def state_changed(self, state: State) -> None:
        self._state = state
        v = self.view
        playing = state is State.PLAYING
        v.state = self._states[state]
        if playing and self._ticker is None:
            self._ticker = asyncio.get_running_loop().create_task(self._tick())
        elif not playing and self._ticker is not None:
            self._ticker.cancel()
            self._ticker = None
        if state is State.STOPPED:
            self._drop_pending()
            self._clear_now_playing()
        elif self._pending is not None:
            # Paused, the rest of the track before stays in the sink's
            # buffer: the delay waits, too.
            if playing:
                self._run_pending()
            else:
                self._hold_pending()
        elif self.engine is not None:
            self._show_position(self.engine.position() or 0.0)
        self._changed()

    def _run_pending(self) -> None:
        if self._pending_timer is None:
            loop = asyncio.get_running_loop()
            self._pending_due = loop.time() + self._pending_left
            self._pending_timer = loop.call_later(
                self._pending_left, self._show_pending
            )

    def _hold_pending(self) -> None:
        if self._pending_timer is not None:
            self._pending_timer.cancel()
            self._pending_timer = None
            left = self._pending_due - asyncio.get_running_loop().time()
            self._pending_left = max(0.0, left)

    def _show_pending(self) -> None:
        """The track change waiting is shown now."""
        show = self._pending
        self._drop_pending()
        if show is not None:
            show()

    def _drop_pending(self) -> None:
        if self._pending_timer is not None:
            self._pending_timer.cancel()
            self._pending_timer = None
        self._pending = None

    def playlist_changed(self) -> None:
        """Repeat, shuffle or "stop after the current track" may have
        changed."""
        live = self.live
        if live is None:
            return
        v = self.view
        v.repeat = live.repeat.value
        v.shuffle = live.shuffle.value
        v.stop_after = live.stop_after
        self._changed()

    def error(self, error: PlaybackError) -> None:
        name = error.source.path if error.source is not None else "?"
        then = "skipped" if error.skipped_to is not None else "stopped"
        print(
            f"roquette: can't play {name} ({error.problem.value}: {error.message});"
            f" {then}",
            file=sys.stderr,
        )

    # Now playing

    def _show_started(self, source: QueuedSource, gain: AppliedGain) -> None:
        playable = source.playable
        if playable is None:
            return
        self._playing = source
        self.gain = gain
        track = playable.text
        v = self.view
        v.title = track.title
        v.artist = f"{track.artist} · {track.album}" if track.album else track.artist
        self._show_rating()
        v.duration = source.length or track.length
        v.duration_text = format_length(v.duration)
        self._show_position(
            (self.engine.position() or 0.0) if self.engine is not None else 0.0
        )
        self._show_level()
        self._show_cover(playable.album_id)
        if self.on_shown is not None:
            self.on_shown(source)
        self._changed()

    def _clear_now_playing(self) -> None:
        self._playing = None
        self.gain = None
        v = self.view
        v.title = ""
        v.artist = ""
        self._show_rating()
        v.duration = 0.0
        v.duration_text = format_length(0)
        v.has_cover = False
        self._cover_for = None
        self._cover_path = None
        self._show_position(0.0)
        self._show_level()
        self._changed()

    # The rating

    def rated(self, ids: Collection[int]) -> None:
        """The ratings of the tracks `ids` changed."""
        if self._track in ids:
            self._show_rating()
            self._changed()

    def library_changed(self) -> None:
        """The rating may be another one."""
        before = self.rating
        self._show_rating()
        if self.rating != before:
            self._changed()

    @property
    def _track(self) -> int | None:
        """The id of the track shown."""
        playable = self._playing.playable if self._playing is not None else None
        return playable.id if playable is not None else None

    def _show_rating(self) -> None:
        track, ratings = self._track, self.ratings
        if track is None or track != self._rating_for:
            # Not the last track's, should the read have to wait.
            self._rating_for = track
            self._set_rating(0)
        if track is None or ratings is None:
            self.view.can_rate = False
            return
        self.view.can_rate = ratings.writable
        found = ratings.ratings_now([track])
        if found is not None:
            self._set_rating(found.get(track, 0))
            return
        # Another program holds a lock: the reader waits for it. Until
        # then, the rating last read for this track stays.

        async def read() -> None:
            try:
                found = await ratings.ratings([track])
            except sqlite3.Error as error:
                print(f"roquette: reading the rating: {error}", file=sys.stderr)
                return
            if self._track == track:
                self._set_rating(found.get(track, 0))
                self._changed()

        task = asyncio.get_running_loop().create_task(read())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _set_rating(self, rating: int) -> None:
        self.rating = rating
        self.view.rating = rating

    def _rate(self, rating: int) -> None:
        track, ratings = self._track, self.ratings
        if track is not None and ratings is not None and ratings.writable:
            ratings.rate([track], rating)

    def _show_position(self, position: float) -> None:
        self.view.position = position
        self.view.position_text = format_length(position)

    async def _tick(self) -> None:
        # Only while playing; paused or stopped, nothing wakes up. Every
        # change of the display costs a few frames, so it changes once a
        # second, when the text does.
        while True:
            position = self.engine.position() if self.engine is not None else None
            if position is None or self._pending is not None:
                await asyncio.sleep(1.0)
                continue
            self._show_position(position)
            await asyncio.sleep(1.0 - position % 1.0 + TICK_DELAY)

    def _show_cover(self, album_id: int) -> None:
        """The release's cover, decoded off the event loop at the size
        it's shown at."""
        if album_id == self._cover_for:
            return
        self._cover_for = album_id
        self._cover_path = None
        self.view.has_cover = False
        if not album_id or self.covers is None or self.release_text is None:
            return
        load_text = self.release_text
        size = round(COVER_SIZE * self.window.scale_factor)
        covers = self.covers
        thumbnails = self.thumbnails

        async def load() -> None:
            from roquette.covers import load_cover

            try:
                found: dict[int, ReleaseText] = await load_text([album_id])
            except Exception as error:
                # Another program holds the lock, mostly: tried again with
                # the next track of the release.
                print(f"roquette: reading the cover's path: {error}", file=sys.stderr)
                if self._cover_for == album_id:
                    self._cover_for = None
                return
            text = found.get(album_id)
            if text is None or text.cover is None or self._cover_for != album_id:
                return
            path = text.cover
            self._cover_path = path
            self._changed()
            try:
                pixels: Pixels = await self.inbox.run(
                    covers, lambda: load_cover(path, size, thumbnails)
                )
            except Exception:
                # Missing or broken (Pillow raises its own errors as well):
                # no cover, as in the Covers module.
                return
            if self._cover_for != album_id:
                return
            shape = (pixels.height, pixels.width, 3)
            self.view.cover = slint.Image.load_from_array(
                memoryview(pixels.data).cast("B", shape)
            )
            self.view.has_cover = True

        task = asyncio.get_running_loop().create_task(load())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # The volume

    def _show_level(self) -> None:
        level = volumes.level(volumes.percent(self.volume), self.gain)
        v = self.view
        v.volume_text = level.volume_text
        v.level_text = level.level_text
        v.clip_at = level.clip_at
        v.limited = level.limited
        v.clipping = level.clipping
        v.gain_details = slint.ListModel(list(level.details))

    def set_volume(self, percent: float) -> None:
        """Set the volume control to `percent` (from MPRIS)."""
        percent = min(max(0.0, percent), volumes.MAX_PERCENT)
        self.view.volume = percent
        self._volume_changed(percent)

    def _volume_changed(self, percent: float) -> None:
        self.volume = volumes.factor(percent)
        self.saved_volume = None
        if self.engine is not None:
            self.engine.volume = self.volume
        self._show_level()
        if self.on_volume_changed is not None:
            self.on_volume_changed()
        self._changed()

    # The controls

    def _play_pause(self) -> None:
        if self.live is not None:
            self.live.play_pause()

    def _stop(self) -> None:
        if self.live is not None:
            self.live.stop()

    def _set_stop_after(self, stop: bool) -> None:
        if self.live is not None:
            self.live.stop_after = stop

    def _previous(self) -> None:
        if self.live is not None:
            self.live.previous()

    def _next(self) -> None:
        if self.live is not None:
            self.live.next()

    def seek(self, position: float) -> None:
        """Go to `position` in the track shown."""
        self._seek(position)

    def _seek(self, position: float) -> None:
        if self.engine is not None and self.engine.current is not None:
            # The seek flushes the sink: a track change waiting is heard.
            # Shown first, so that MPRIS tells of the seek (the engine's
            # `on_seeked`) in the track it names.
            self._show_pending()
            self.engine.seek(position)
            self._show_position(position)

    def _set_repeat(self, mode: str) -> None:
        if self.live is not None:
            self.live.repeat = Repeat(mode)

    def _set_shuffle(self, mode: str) -> None:
        if self.live is not None:
            self.live.shuffle = Shuffle(mode)
