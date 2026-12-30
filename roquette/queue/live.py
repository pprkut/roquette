# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The live playlist: the model, played by the engine.

The live playlist is the engine's provider (`Upcoming`). The engine
asks it for the source after another one on GStreamer's streaming
threads, without the event loop, so what plays next is resolved ahead:
the sources of the entries after the current one, `LOOKAHEAD` of them,
with their files and ReplayGain read from beets beforehand. They're
published as a dictionary (`_plan`, from each source to the next one),
replaced whole, never changed, on the event loop; the streaming
threads only read it. After every change that can change what follows,
the engine is told with `next_changed()`, and follows it (see
`roquette.playback.engine`).

The engine compares sources by identity, so the plan keeps the sources
it published while they're still what follows: a change further on
doesn't make the engine drop the next one. An entry that comes twice
in the plan (repeat, a playlist of one) gets a second source.

The live playlist owns the current entry, not the engine, whose
`stop()` forgets its source: Stop keeps the current entry, and Play
plays it from its start. "Stop after the current track" ends the plan
at the current entry, so the engine finishes there; once it has, the
entry that would have played is current, and the flag is cleared.

An entry that isn't pinned plays the best version of its recording
(`versions`): the one added is chosen before (`roquette.queue.actions`),
and `reload` changes it when the library has a better one. The entry
that plays keeps its version, and can't be given another (`changeable`).
"""

import asyncio
import logging
from collections.abc import Callable, Collection, Coroutine, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from roquette.library.index import Playable, PlaylistItem
from roquette.playback.gain import AppliedGain, Mode
from roquette.playback.source import Source, State, Upcoming
from roquette.queue.playlist import Entry, Playlist, Repeat, Shuffle
from roquette.queue.versions import Versions, best, follow_best

log = logging.getLogger(__name__)

# Entries after the current one whose sources are ready. The engine asks
# for the one after the current source once its file has been read, and
# for the one after that when the next file is short.
LOOKAHEAD = 2

# "Previous" goes back to the start of the track after this many seconds.
RESTART_AFTER = 3.0


@dataclass(frozen=True, slots=True, eq=False)
class QueuedSource(Source):
    """A source for an entry of the live playlist."""

    entry: Entry | None = None
    playable: Playable | None = None


class Player(Protocol):
    """The engine, as the live playlist uses it."""

    upcoming: Upcoming | None
    on_started: Callable[[Source, AppliedGain], None] | None
    on_finished: Callable[[], None] | None

    @property
    def target(self) -> State: ...

    def play(
        self, source: Source, *, paused: bool = False, position: float = 0.0
    ) -> None: ...

    def pause(self) -> None: ...

    def resume(self) -> None: ...

    def stop(self) -> None: ...

    def seek(self, seconds: float) -> None: ...

    def position(self) -> float | None: ...

    def next_changed(self) -> None: ...


class Library(Protocol):
    """The library service, as the live playlist uses it."""

    async def playables(self, ids: Sequence[int]) -> list[Playable]: ...

    async def playlist_items(self, ids: Sequence[int]) -> list[PlaylistItem]: ...


class LivePlaylist:
    """Lives on the event loop's thread; only `next_source` is called
    from others."""

    def __init__(
        self,
        library: Library,
        playlist: Playlist | None = None,
        *,
        replaygain: str = "auto",
        gain_source: str = "beets",
    ) -> None:
        self.library = library
        self.playlist = playlist if playlist is not None else Playlist()
        # "auto" or a `Mode`'s value; "beets" or "tags".
        self.replaygain = replaygain
        self.gain_source = gain_source
        # The recordings with several versions in the library; and, once
        # the entries were read again (`reload`), the versions left of
        # those of an entry whose own is gone.
        self.versions: Versions = {}
        self.player: Player | None = None
        # A source of the playlist became audible.
        self.on_started: Callable[[QueuedSource, AppliedGain], None] | None = None
        # The user left the source playing (or paused): for another entry
        # (True), or by going back, playing it again or Stop (False).
        # Called before the engine is told.
        self.on_left: Callable[[QueuedSource, bool], None] | None = None
        # The entries, their order, the current entry or the modes changed.
        self.on_changed: Callable[[], None] | None = None

        # What follows each source; read by the streaming threads.
        self._plan: dict[Source, Source | None] = {}
        # The current entry's source, given to the engine; None while
        # nothing plays.
        self._source: QueuedSource | None = None
        # The files of the entries in the plan, and the items not in the
        # library (any more).
        self._playables: dict[int, Playable] = {}
        self._missing: set[int] = set()
        # The versions there were of the items that are gone, for the
        # entries that couldn't be given another yet, as they played.
        self._gone: Versions = {}
        # The sources made for entries, reused while they're the same.
        self._variants: dict[Entry, list[QueuedSource]] = {}
        self._loading: asyncio.Task[None] | None = None
        # Counts the calls of `play`: only the latest one's look-up plays.
        self._requests = 0
        # The entry of the play whose look-up is on its way, and whether
        # it starts paused.
        self._pending: tuple[Entry, bool] | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    def attach(self, player: Player) -> None:
        self.player = player
        player.upcoming = self
        player.on_started = self._started
        player.on_finished = self._finished

    def close(self) -> None:
        for task in [*self._tasks, self._loading]:
            if task is not None:
                task.cancel()

    async def settle(self) -> None:
        """Wait for the look-ups on their way (for the tests)."""
        while self._tasks or self._loading is not None:
            await asyncio.sleep(0.001)

    # The engine's provider, on any thread

    def next_source(self, after: Source) -> Source | None:
        return self._plan.get(after)

    # State

    @property
    def current(self) -> Entry | None:
        return self.playlist.current

    @property
    def playing(self) -> QueuedSource | None:
        """The source given to the engine for the current entry."""
        return self._source

    @property
    def stopped(self) -> bool:
        """Whether nothing plays, is paused or is on its way to play."""
        player = self.player
        return (
            self._pending is None
            and player is not None
            and player.target is State.STOPPED
        )

    @property
    def repeat(self) -> Repeat:
        return self.playlist.repeat

    @repeat.setter
    def repeat(self, mode: Repeat) -> None:
        self.playlist.repeat = mode
        self._changed()

    @property
    def shuffle(self) -> Shuffle:
        return self.playlist.shuffle

    @shuffle.setter
    def shuffle(self, mode: Shuffle) -> None:
        self.playlist.shuffle = mode
        self._changed()

    @property
    def stop_after(self) -> bool:
        return self.playlist.stop_after

    @stop_after.setter
    def stop_after(self, stop: bool) -> None:
        self.playlist.stop_after = stop
        self._changed()

    # Changes

    def append(
        self, items: Iterable[PlaylistItem], *, pinned: bool | Sequence[bool] = False
    ) -> int:
        """Add tracks at the end (`pinned` for a whole release or medium,
        or a flag for each item); returns the position of the first."""
        entries = self._entries(items, pinned)
        start = len(self.playlist)
        self.playlist.append(entries)
        self._changed()
        return start

    def insert(
        self,
        index: int,
        items: Iterable[PlaylistItem],
        *,
        pinned: bool | Sequence[bool] = False,
    ) -> None:
        self.playlist.insert(index, self._entries(items, pinned))
        self._changed()

    def play_next(
        self, items: Iterable[PlaylistItem], *, pinned: bool | Sequence[bool] = False
    ) -> int:
        position = self.playlist.play_next(self._entries(items, pinned))
        self._changed()
        return position

    def move(self, indices: Iterable[int], to: int) -> int:
        position = self.playlist.move(indices, to)
        self._changed()
        return position

    def remove(self, indices: Iterable[int]) -> None:
        self.playlist.remove(indices)
        self._changed()

    def clear(self) -> None:
        self.remove(range(len(self.playlist)))

    def replace(
        self,
        items: Iterable[PlaylistItem],
        *,
        pinned: bool | Sequence[bool] = False,
        first: int | None = None,
    ) -> None:
        """The playlist becomes `items`; shuffled, the one at `first` (to
        be played) comes first in the play order."""
        entries = self._entries(items, pinned)
        self.playlist.replace(entries)
        if first is not None and 0 <= first < len(entries):
            self.playlist.reshuffle(entries[first])
        self._changed()

    def restore(self, entries: Sequence[Entry], current: int | None) -> None:
        """The playlist as it was saved, with nothing playing."""
        self.playlist.replace(entries)
        self.playlist.current = (
            entries[current] if current is not None and current < len(entries) else None
        )
        # Shuffled, the play order wasn't saved: a new one from the current
        # entry on, so that none comes before it.
        self.playlist.reshuffle()
        self._changed()

    @staticmethod
    def _entries(
        items: Iterable[PlaylistItem], pinned: bool | Sequence[bool]
    ) -> list[Entry]:
        if isinstance(pinned, bool):
            return [Entry(item, pinned) for item in items]
        return [Entry(item, flag) for item, flag in zip(items, pinned, strict=True)]

    async def reload(self, before: Versions | None = None) -> None:
        """Read the entries' items again, after the library changed: the
        files may have moved, tracks may be gone (they're skipped) or
        back. Entries that aren't pinned play the best version there is
        now, also when theirs is gone: `before` are the versions from
        before the change. The entry that plays keeps its own until the
        library is read again after it played. A pinned one whose version
        is gone stays, and is skipped: `versions` has those that are left,
        to unpin it or to pick another."""
        entries = list(self.playlist)
        # Kept before the look-up: another change may come during it.
        ours = {e.item.id for e in entries}
        gone = {**self._gone, **{i: v for i, v in (before or {}).items() if i in ours}}
        self._gone = gone

        def wanted(entry: Entry) -> list[int]:
            """The versions the entry may play, the first one found."""
            item_id = entry.item.id
            if entry.pinned or not self.changeable(entry):
                return [item_id]
            known = (item_id, *gone.get(item_id, ()))
            return [*(best(self.versions, i) for i in known), item_id]

        ids = dict.fromkeys(i for entry in entries for i in wanted(entry))
        # Those left of what's gone, too.
        ids |= dict.fromkeys(i for of in gone.values() for i in of)
        found = await self.library.playlist_items(list(ids))
        items = {item.id: item for item in found}
        for entry in entries:
            # Again: it may have been given a version meanwhile, or play.
            item = next((items[i] for i in wanted(entry) if i in items), None)
            if item is not None:
                entry.item = item
        now = {e.item.id for e in entries}
        self._missing = {i for i in now if i in ids and i not in items}
        self._gone = {i: v for i, v in self._gone.items() if i in self._missing}
        left = {}
        for item_id, versions in self._gone.items():
            there = [i for i in versions if i in items]
            if there:
                # As they're ordered now, with new ones.
                left[item_id] = self.versions.get(there[0], tuple(there))
        if left:
            self.versions = {**self.versions, **left}
        # The plan's files again, except the playing one's.
        playing = self._source.playable if self._source is not None else None
        self._playables = {playing.id: playing} if playing is not None else {}
        self._changed()

    # Versions

    def changeable(self, entry: Entry) -> bool:
        """Whether the entry can be given another version: not while it
        plays or is paused, or is about to."""
        if self._pending is not None and self._pending[0] is entry:
            return False
        return self._source is None or self._source.entry is not entry

    def pick(self, entry: Entry, version: int, *, play: bool = False) -> None:
        """Pin the entry to the version of its recording with the id
        `version`, once it's looked up; and `play` it."""

        async def pick() -> None:
            items = await self.library.playlist_items([version])
            if items and entry in self.playlist and self.changeable(entry):
                entry.item, entry.pinned = items[0], True
                self._changed()
                if play:
                    self.play(entry)

        self._spawn(pick())

    def can_unpin(self, entry: Entry) -> bool:
        """Whether it's pinned to one of several versions, and can be
        given another."""
        several = entry.item.id in self.versions
        return entry.pinned and several and self.changeable(entry)

    def unpin(self, entries: Iterable[Entry]) -> None:
        """Have the entries that can play the best version again; the
        others stay as they are."""
        unpinned = [e for e in entries if self.can_unpin(e)]
        before = [entry.item.id for entry in unpinned]
        for entry in unpinned:
            entry.pinned = False

        async def follow() -> None:
            try:
                found = await follow_best(self.library, unpinned, self.versions)
            except Exception as error:
                log.warning("looking up the best versions failed: %s", error)
                # Pinned again, to be tried again; not one that was given
                # another version meanwhile.
                for entry, item_id in zip(unpinned, before, strict=True):
                    entry.pinned |= entry.item.id == item_id
                self._changed()
                return
            for entry, item in found.items():
                if not entry.pinned and self.changeable(entry):
                    entry.item = item
            self._changed()

        if unpinned:
            self._spawn(follow())

    # Playing

    def play(
        self,
        entry: Entry | None = None,
        *,
        paused: bool = False,
        position: float = 0.0,
        back: bool = False,
    ) -> None:
        """Play `entry` (the current one, or the first), once its file is
        looked up; a later call wins. `back` when it's gone back to."""
        if entry is None:
            entry = self.current
            if entry is not None and self.playlist.detached:
                entry = self.playlist.following(entry, manual=True)
            if entry is None:
                entry = self.playlist.first()
        if entry is None or self.player is None:
            return
        self._requests += 1
        request = self._requests
        self._pending = None
        item = self.playlist.version(entry)
        if item.id in self._playables:
            self._start(entry, paused, position, back)
            return
        self._pending = (entry, paused)

        async def look_up() -> None:
            starts_paused = paused
            try:
                found = await self._fetch([item.id])
            finally:
                if request == self._requests and self._pending is not None:
                    # Play/Pause may have changed it meanwhile.
                    starts_paused = self._pending[1]
                    self._pending = None
            # After a failure nothing plays; Play asks again.
            if found and request == self._requests:
                self._start(entry, starts_paused, position, back)

        self._spawn(look_up())

    def _start(self, entry: Entry, paused: bool, position: float, back: bool) -> None:
        if self.player is None:
            return
        if entry not in self.playlist and entry is not self.current:
            # Removed while its file was looked up.
            return
        if self.playlist.version(entry).id in self._missing:
            # Not in the library any more: the next one that is.
            following = self._following(entry)
            if following is None or following is entry:
                return
            entry = following
            if self.playlist.version(entry).id not in self._playables:
                self.play(entry, paused=paused, back=back)
                return
        if entry is not self.current:
            self.playlist.current = entry
        source = self._source_for(entry, None, set())
        assert source is not None
        self._leave(skipped=not back and self._is_another(source))
        self._source = source
        # The plan first: the engine may ask for the next source soon.
        self._update()
        self.player.play(source, paused=paused, position=position)
        self._notify()

    def _is_another(self, source: QueuedSource) -> bool:
        """Whether `source` is of another track than the one that plays:
        in a new playlist, the same track has another entry."""
        playing = self._source
        if playing is None or playing.entry is source.entry:
            return False
        # `_source_for` gives every source its track.
        assert playing.playable is not None and source.playable is not None
        return playing.playable.id != source.playable.id

    def _leave(self, *, skipped: bool) -> None:
        if self._source is not None and self.on_left is not None:
            self.on_left(self._source, skipped)

    def play_pause(self) -> None:
        player = self.player
        if player is None:
            return
        if self._pending is not None:
            # A play's look-up is on its way: it starts paused, or not.
            entry, paused = self._pending
            self._pending = (entry, not paused)
            return
        # The state asked for: a start on its way is paused or resumed too.
        if player.target is State.PLAYING:
            player.pause()
        elif player.target is State.PAUSED:
            player.resume()
        else:
            self.play()

    def resume(self) -> None:
        """Play: resume, or play the current entry while stopped; a start
        on its way isn't paused."""
        player = self.player
        if player is None:
            return
        if self._pending is not None:
            self._pending = (self._pending[0], False)
        elif player.target is State.PAUSED:
            player.resume()
        elif player.target is State.STOPPED:
            self.play()

    def pause(self) -> None:
        """Pause what plays, or the start on its way."""
        player = self.player
        if player is None:
            return
        if self._pending is not None:
            self._pending = (self._pending[0], True)
        elif player.target is State.PLAYING:
            player.pause()

    def stop(self) -> None:
        """Stop; the current entry stays, Play plays it from its start."""
        self._requests += 1
        self._pending = None
        self._leave(skipped=False)
        if self.player is not None:
            self.player.stop()
        self._source = None
        self.playlist.stop_after = False
        self._changed()

    def next(self) -> None:
        current = self._aimed()
        entry = self._following(current, manual=True)
        if entry is None or entry is current:
            return
        self._go(entry)

    def previous(self) -> None:
        """The entry before, or the start of the track after a few
        seconds of it (or at the start of the playlist)."""
        current = self._aimed()
        if current is None:
            return
        player = self.player
        # Not the playing track's start if another one is on its way.
        active = (
            self._source is not None and player is not None and self._pending is None
        )
        if active and player is not None and (player.position() or 0.0) > RESTART_AFTER:
            player.seek(0.0)
            return
        entry = self.playlist.preceding(current)
        if entry is None:
            if active and player is not None:
                player.seek(0.0)
            return
        self._go(entry, back=True)

    def _aimed(self) -> Entry | None:
        """The entry Next and Previous go from: the one Play's look-up is
        for while it's on its way (and in the playlist), else the current
        one."""
        if self._pending is not None and self._pending[0] in self.playlist:
            return self._pending[0]
        return self.current

    def _go(self, entry: Entry, *, back: bool = False) -> None:
        """Make `entry` current: playing it if something plays, or is
        about to."""
        player = self.player
        if self._pending is not None:
            self.play(entry, paused=self._pending[1], back=back)
            return
        if self._source is None or player is None or player.target is State.STOPPED:
            self.playlist.current = entry
            self._changed()
            return
        self.play(entry, paused=player.target is State.PAUSED, back=back)

    # The engine's callbacks

    def _started(self, source: Source, gain: AppliedGain) -> None:
        if not isinstance(source, QueuedSource) or source.entry is None:
            return
        entry = source.entry
        if entry in self.playlist:
            self.playlist.current = entry
        elif entry is not self.current:
            # Removed from the playlist while it was on its way; plays on,
            # followed by what follows the current entry.
            log.info("an entry that was removed started playing")
        self._source = source
        self._update()
        if self.on_started is not None:
            self.on_started(source, gain)
        self._notify()

    def _finished(self) -> None:
        """The engine stopped at the end of what it had."""
        current = self.current
        self._source = None
        following = self._following(current) if current is not None else None
        if self.playlist.stop_after:
            self.playlist.stop_after = False
        elif (
            following is not None
            and self.playlist.version(following).id not in self._playables
        ):
            # Its file wasn't known in time (the look-up failed or hadn't
            # finished): it plays once it is, after a gap.
            self.playlist.current = following
            self._changed()
            self.play(following)
            return
        # What would have played is current: after "stop after the current
        # track", or when the engine gave up (too many files failed in a
        # row), Play goes on there. At the end, Play starts from the first.
        self.playlist.current = following if following in self.playlist else None
        self._changed()

    # The plan

    def _changed(self) -> None:
        if self._source is None and self.playlist.detached:
            # Nothing plays the entry that was removed: what followed it
            # is current.
            current = self.current
            assert current is not None
            self.playlist.current = self.playlist.following(current, manual=True)
        self._update()
        self._notify()

    def _notify(self) -> None:
        if self.on_changed is not None:
            self.on_changed()

    def _following(self, entry: Entry | None, *, manual: bool = False) -> Entry | None:
        """What plays after `entry`, past tracks not in the library."""
        candidate = self.playlist.following(entry, manual=manual)
        for _ in range(len(self.playlist)):
            if candidate is None:
                return None
            if self.playlist.version(candidate).id not in self._missing:
                return candidate
            candidate = self.playlist.following(candidate, manual=manual)
        return None

    def _anchor(self, entry: Entry) -> Entry | None:
        """The entry what follows `entry` is worked out from: itself, or
        for one removed while it was on its way to the engine (it isn't in
        the playlist, nor the detached current entry), the current entry."""
        if entry in self.playlist or entry is self.current:
            return entry
        return self.current

    def _mode(self, entry: Entry) -> Mode:
        if self.replaygain != "auto":
            return Mode(self.replaygain)
        if entry not in self.playlist:
            return Mode.TRACK
        return Mode.ALBUM if self.playlist.album_gain(entry) else Mode.TRACK

    def _source_for(
        self, entry: Entry, previous: Source | None, used: Collection[Source]
    ) -> QueuedSource | None:
        """The entry's source after `previous`: the one published there if
        it's still right, else one that isn't `previous` or `used`; None
        while its file isn't known."""
        playable = self._playables.get(self.playlist.version(entry).id)
        if playable is None:
            return None
        mode = self._mode(entry)

        def fits(source: Source | None) -> bool:
            return (
                isinstance(source, QueuedSource)
                and source.entry is entry
                and source.playable is playable
                and source.mode is mode
            )

        published = self._plan.get(previous) if previous is not None else None
        if (
            isinstance(published, QueuedSource)
            and fits(published)
            and published not in used
        ):
            return published
        variants = [v for v in self._variants.get(entry, ()) if fits(v)]
        self._variants[entry] = variants
        for variant in variants:
            if variant is not previous and variant not in used:
                return variant
        for variant in variants:
            if variant is not previous:
                return variant
        replaygain = playable.replaygain if self.gain_source == "beets" else None
        source = QueuedSource(
            playable.path, replaygain, mode, playable.length, entry, playable
        )
        variants.append(source)
        return source

    def _update(self) -> None:
        """Publish what follows the playing source, and tell the engine."""
        plan: dict[Source, Source | None] = {}
        wanted: list[int] = []
        start = self._source
        kept: set[Entry] = set()
        if start is not None and start.entry is not None:
            kept.add(start.entry)
            entries: list[Entry] = []
            entry: Entry | None = self._anchor(start.entry)
            if entry is not None and not self.playlist.stop_after:
                for _ in range(LOOKAHEAD):
                    entry = self._following(entry)
                    if entry is None:
                        break
                    entries.append(entry)
            previous: Source = start
            used: set[Source] = {start}
            complete = True
            for entry in entries:
                kept.add(entry)
                item = self.playlist.version(entry).id
                if item not in self._playables:
                    wanted.append(item)
                    complete = False
                if not complete:
                    continue
                source = self._source_for(entry, previous, used)
                assert source is not None
                plan[previous] = source
                used.add(source)
                previous = source
        # Only what the plan needs stays.
        self._variants = {e: v for e, v in self._variants.items() if e in kept}
        needed = {self.playlist.version(e).id for e in kept}
        self._playables = {i: p for i, p in self._playables.items() if i in needed}
        changed = plan != self._plan
        self._plan = plan
        if wanted:
            self._spawn_fetch(wanted)
        if changed and self.player is not None:
            self.player.next_changed()

    # Looking up files

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def _spawn_fetch(self, ids: list[int]) -> None:
        if self._loading is not None:
            # Once it's done, the plan is made again and asks again.
            return

        async def fetch() -> None:
            try:
                found = await self._fetch(ids)
            finally:
                self._loading = None
            # After a failure, the next change asks again.
            if found:
                self._update()

        self._loading = asyncio.get_running_loop().create_task(fetch())

    async def _fetch(self, ids: Sequence[int]) -> bool:
        """Look up the files of `ids`; False if the library failed."""
        try:
            found = await self.library.playables(ids)
        except Exception as error:
            log.warning("looking up the playlist's files failed: %s", error)
            return False
        for playable in found:
            self._playables[playable.id] = playable
            self._missing.discard(playable.id)
        self._missing.update(set(ids) - {p.id for p in found})
        return True
