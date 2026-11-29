# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What the modules do to the live playlist."""

import asyncio
from collections.abc import Sequence

from roquette.library.index import PlaylistItem
from roquette.queue.actions import PlaylistActions
from roquette.queue.live import LivePlaylist
from tests.test_live import FakeLibrary, FakePlayer


class SlowLibrary(FakeLibrary):
    """The look-up of track 1 waits for `slow`."""

    def __init__(self) -> None:
        super().__init__()
        self.slow = asyncio.Event()

    async def playlist_items(self, ids: Sequence[int]) -> list[PlaylistItem]:
        if list(ids) == [1]:
            await self.slow.wait()
        return await super().playlist_items(ids)


async def settle(actions: PlaylistActions, live: LivePlaylist) -> None:
    async with asyncio.timeout(10):
        while actions.busy or live._tasks or live._loading is not None:
            await asyncio.sleep(0.001)


def test_actions() -> None:
    async def main() -> None:
        library = SlowLibrary()
        library.slow.set()
        live = LivePlaylist(library)
        player = FakePlayer()
        live.attach(player)
        actions = PlaylistActions(lambda: library, lambda: live)
        actions.append([2, 3])
        await settle(actions, live)
        actions.play_next([4])
        await settle(actions, live)
        # Nothing is current: first.
        assert [e.item.id for e in live.playlist] == [4, 2, 3]
        actions.append([5, 6], pinned=True, play=1)
        await settle(actions, live)
        assert [(e.item.id, e.pinned) for e in live.playlist][3:] == [
            (5, True),
            (6, True),
        ]
        assert live.current is live.playlist[4]
        actions.play_next([7])
        await settle(actions, live)
        assert [e.item.id for e in live.playlist] == [4, 2, 3, 5, 6, 7]
        actions.replace([8, 9], play=1)
        await settle(actions, live)
        assert [e.item.id for e in live.playlist] == [8, 9]
        assert live.current is live.playlist[1]
        live.close()

    asyncio.run(main())


def test_the_latest_replace_wins() -> None:
    """A look-up that finishes after a later one's doesn't replace it."""

    async def main() -> None:
        library = SlowLibrary()
        live = LivePlaylist(library)
        live.attach(FakePlayer())
        actions = PlaylistActions(lambda: library, lambda: live)
        actions.replace([1])
        actions.replace([2])
        await asyncio.sleep(0.01)
        library.slow.set()
        await settle(actions, live)
        assert [e.item.id for e in live.playlist] == [2]
        live.close()

    asyncio.run(main())


def test_closed_while_looking_up() -> None:
    """A look-up still running is cancelled: nothing is added."""

    async def main() -> None:
        library = SlowLibrary()
        live = LivePlaylist(library)
        actions = PlaylistActions(lambda: library, lambda: live)
        actions.append([1])
        await asyncio.sleep(0.01)
        assert actions.busy
        actions.close()
        await asyncio.sleep(0.01)
        assert not actions.busy
        assert len(live.playlist) == 0
        live.close()

    asyncio.run(main())


def test_nothing_without_a_library() -> None:
    async def main() -> None:
        actions = PlaylistActions(lambda: None, lambda: None)
        actions.append([1])
        assert not actions.busy

    asyncio.run(main())
