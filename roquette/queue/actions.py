# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What the modules do to the live playlist (`roquette.modules.host.Actions`),
and the playlist's pane with what's dropped on it.

Tracks are added by id: the versions to add are chosen
(`roquette.queue.versions`), their items looked up on the library's
reader, then added. An "append" with `if_stopped` plays what it
adds only if nothing plays (or is paused) by then. A later "replace"
wins over one whose look-up was slower, wherever it was held up.
"""

import asyncio
from collections.abc import Callable, Coroutine, Sequence
from typing import Any, Protocol

from roquette.library.index import PlaylistItem
from roquette.queue.live import LivePlaylist
from roquette.queue.playlist import Entry
from roquette.queue.versions import Chosen, Versions, best, choose


class Library(Protocol):
    async def playlist_items(self, ids: Sequence[int]) -> list[PlaylistItem]: ...


async def look_up(
    library: Library, chosen: Chosen, versions: Versions
) -> dict[int, PlaylistItem]:
    """The items of the tracks chosen, by their places; without those that
    are gone. For the best version of a recording, the best one that isn't:
    `versions` may be from before it was deleted."""
    items = {item.id: item for item in await library.playlist_items(chosen.ids)}
    others = {
        place: versions[item_id]
        for place, item_id in enumerate(chosen.ids)
        if item_id not in items and not chosen.pinned[place] and item_id in versions
    }
    if others:
        ids = list(dict.fromkeys(i for each in others.values() for i in each))
        items |= {item.id: item for item in await library.playlist_items(ids)}
    found: dict[int, PlaylistItem] = {}
    for place, item_id in enumerate(chosen.ids):
        item = next(
            (items[i] for i in others.get(place, (item_id,)) if i in items), None
        )
        if item is not None:
            found[place] = item
    return found


class PlaylistActions:
    """On the event loop; `library` and `live` give the library and the
    live playlist on it, once they're there."""

    def __init__(
        self,
        library: Callable[[], Library | None],
        live: Callable[[], LivePlaylist | None],
    ) -> None:
        self._library = library
        self._live = live
        # Counts what's asked for. What was before the latest replace no
        # longer counts; that's the one done last again once `jump` took
        # back the one on its way.
        self._requests = self._replace = self._replaced = 0
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def busy(self) -> bool:
        """Whether look-ups are on their way (for the tests)."""
        return bool(self._tasks)

    def append(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = None,
        if_stopped: bool = False,
        every: bool = False,
    ) -> None:
        self._add(ids, "append", pinned, play, if_stopped, every=every)

    def play_next(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> None:
        self._add(ids, "next", pinned, None, every=every)

    def insert(
        self,
        ids: Sequence[int],
        before: Entry | None,
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> None:
        """Add the tracks before the entry `before`; at the end for None,
        or if it's gone by the time they're looked up."""
        self._add(ids, "insert", pinned, None, before=before, every=every)

    def replace(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = 0,
        every: bool = False,
    ) -> None:
        self._add(ids, "replace", pinned, play, every=every)

    @property
    def stopped(self) -> bool:
        live = self._live()
        return live is None or live.stopped

    def jump(
        self,
        ids: Sequence[int],
        play: int,
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> bool:
        live = self._live()
        if live is None or not 0 <= play < len(ids):
            return False
        versions = live.versions
        chosen = choose(ids, pinned, versions, every=every)
        # An entry that plays keeps its version when there's a better one.
        there = [
            (e.item.id if e.pinned else best(versions, e.item.id), e.pinned)
            for e in live.playlist
        ]
        if there != list(zip(chosen.ids, chosen.pinned, strict=True)):
            return False
        # A replacement on its way doesn't take its place any more; what's
        # being added to it still is.
        self._replace = self._replaced
        live.play(live.playlist[chosen.places[play]])
        return True

    def files(self) -> list[tuple[bytes, bool]]:
        live = self._live()
        if live is None:
            return []
        return [(entry.item.path, entry.pinned) for entry in live.playlist]

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()

    def _add(
        self,
        ids: Sequence[int],
        how: str,
        pinned: bool | Sequence[bool],
        play: int | None,
        if_stopped: bool = False,
        before: Entry | None = None,
        *,
        every: bool = False,
    ) -> None:
        library = self._library()
        if not ids or library is None:
            return
        wanted = list(ids)
        self._requests += 1
        request = self._requests
        if how == "replace":
            self._replace = request

        def outdated() -> bool:
            if how == "replace":
                return request != self._replace
            return request < self._replace

        async def add() -> None:
            live = self._live()
            versions = live.versions if live is not None else {}
            chosen = choose(wanted, pinned, versions, every=every)
            found = await look_up(library, chosen, versions)
            live = self._live()
            if live is None or not found or outdated():
                return
            items = list(found.values())
            flags = [chosen.pinned[place] for place in found]
            offset = None
            # Whether something plays once the tracks are there.
            play_now = None if if_stopped and not live.stopped else play
            if play_now is not None and 0 <= play_now < len(wanted):
                # The first one, if it's gone.
                places = list(found)
                place = chosen.places[play_now]
                offset = places.index(place) if place in found else 0
            if how == "replace":
                # Shuffled, what plays comes first in the play order.
                self._replaced = request
                live.replace(items, pinned=flags, first=offset)
                start = 0
            elif how == "next":
                start = live.play_next(items, pinned=flags)
            elif how == "insert":
                playlist = live.playlist
                start = (
                    playlist.index(before)
                    if before is not None and before in playlist
                    else len(playlist)
                )
                live.insert(start, items, pinned=flags)
            else:
                start = live.append(items, pinned=flags)
            if offset is not None:
                live.play(live.playlist[start + offset])

        self._spawn(add())

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
