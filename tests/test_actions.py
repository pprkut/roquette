# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What the modules do to the live playlist."""

import asyncio
from collections.abc import Sequence

from roquette.library.index import PlaylistItem
from roquette.playback.source import State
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
        # A flag for each track, by id.
        actions.append([10, 11, 12], pinned=[True, False, True])
        await settle(actions, live)
        assert [(e.item.id, e.pinned) for e in live.playlist][6:] == [
            (10, True),
            (11, False),
            (12, True),
        ]
        live.remove(range(6, 9))
        actions.replace([8, 9], play=1)
        await settle(actions, live)
        assert [e.item.id for e in live.playlist] == [8, 9]
        assert live.current is live.playlist[1]
        live.close()

    asyncio.run(main())


def test_append_plays_only_if_stopped() -> None:
    """What's added plays if nothing plays or is paused, not otherwise."""

    async def main() -> None:
        library = FakeLibrary()
        live = LivePlaylist(library)
        player = FakePlayer()
        actions = PlaylistActions(lambda: library, lambda: live)
        # Without a player, nothing can play.
        actions.append([1], play=0, if_stopped=True)
        await settle(actions, live)
        assert live.current is None
        live.attach(player)
        actions.append([2, 3], play=0, if_stopped=True)
        # The second look-up finds the first's play on its way.
        actions.append([4], play=0, if_stopped=True)
        await settle(actions, live)
        assert live.current is live.playlist[1]
        assert player.target is State.PLAYING
        player.pause()
        actions.append([5], play=0, if_stopped=True)
        await settle(actions, live)
        assert live.current is live.playlist[1]
        live.stop()
        actions.append([6], play=0, if_stopped=True)
        await settle(actions, live)
        assert live.current is live.playlist[5]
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


def test_insert_before_an_entry() -> None:
    """Where the entry is once the tracks are looked up; at the end if
    it's gone by then."""

    async def main() -> None:
        library = SlowLibrary()
        live = LivePlaylist(library)
        live.attach(FakePlayer())
        actions = PlaylistActions(lambda: library, lambda: live)
        library.slow.set()
        actions.append([2, 3, 4])
        await settle(actions, live)
        before = live.playlist[2]
        actions.insert([5, 6], before, pinned=[True, False])
        live.remove([0])
        await settle(actions, live)
        assert [(e.item.id, e.pinned) for e in live.playlist] == [
            (3, False),
            (5, True),
            (6, False),
            (4, False),
        ]
        actions.insert([7], None)
        await settle(actions, live)
        actions.insert([8], before)
        live.remove([3])
        await settle(actions, live)
        assert [e.item.id for e in live.playlist] == [3, 5, 6, 7, 8]
        live.close()

    asyncio.run(main())
