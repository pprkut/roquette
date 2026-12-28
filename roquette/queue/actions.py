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
from roquette.queue.versions import choose


class Library(Protocol):
    async def playlist_items(self, ids: Sequence[int]) -> list[PlaylistItem]: ...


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
        # Counts the replaces: only the latest one's look-up plays.
        self._replaces = 0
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
    ) -> None:
        self._add(ids, "append", pinned, play, if_stopped)

    def play_next(
        self, ids: Sequence[int], *, pinned: bool | Sequence[bool] = False
    ) -> None:
        self._add(ids, "next", pinned, None)

    def insert(
        self,
        ids: Sequence[int],
        before: Entry | None,
        *,
        pinned: bool | Sequence[bool] = False,
    ) -> None:
        """Add the tracks before the entry `before`; at the end for None,
        or if it's gone by the time they're looked up."""
        self._add(ids, "insert", pinned, None, before=before)

    def replace(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = 0,
    ) -> None:
        self._add(ids, "replace", pinned, play)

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
    ) -> None:
        library = self._library()
        if not ids or library is None:
            return
        wanted = list(ids)
        self._replaces += how == "replace"
        request = self._replaces

        async def add() -> None:
            live = self._live()
            chosen = choose(wanted, pinned, live.versions if live is not None else {})
            items = await library.playlist_items(chosen.ids)
            live = self._live()
            if live is None or not items or request != self._replaces:
                return
            # The items found, by id: some may be gone.
            by_id = dict(zip(chosen.ids, chosen.pinned, strict=True))
            flags = [by_id[item.id] for item in items]
            offset = None
            # Whether something plays once the tracks are there.
            play_now = None if if_stopped and not live.stopped else play
            if play_now is not None and 0 <= play_now < len(wanted):
                first = chosen.ids[chosen.places[play_now]]
                offset = next((n for n, i in enumerate(items) if i.id == first), 0)
            if how == "replace":
                # Shuffled, what plays comes first in the play order.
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
