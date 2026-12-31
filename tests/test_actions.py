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


def test_jumping_to_a_track_of_what_is_there() -> None:
    """A playlist the live one is a copy of isn't loaded again."""

    async def main() -> None:
        library = FakeLibrary()
        live = LivePlaylist(library)
        player = FakePlayer()
        live.attach(player)
        # 3 is the best version of 2's recording, 8 of 7's.
        live.versions = {2: (3, 2), 3: (3, 2), 7: (8, 7), 8: (8, 7)}
        actions = PlaylistActions(lambda: library, lambda: live)
        assert actions.stopped
        assert not actions.jump([], 0)
        saved, pins = [1, 2, 3, 1, 7], [False, False, True, True, True]
        assert not actions.jump(saved, 0, pinned=pins, every=True)
        actions.replace(saved, pinned=pins, every=True)
        await settle(actions, live)
        assert not actions.stopped
        entries = list(live.playlist)
        for play in (3, 1, 4):
            assert actions.jump(saved, play, pinned=pins, every=True)
            await settle(actions, live)
            assert live.current is entries[play]
        assert list(live.playlist) == entries
        assert not actions.jump(saved, 5, pinned=pins, every=True)
        # Other tracks, another order, other pins.
        assert not actions.jump(saved[:-1], 0, pinned=pins[:-1], every=True)
        assert not actions.jump(saved[::-1], 0, pinned=pins[::-1], every=True)
        assert not actions.jump(saved, 0, every=True)
        # What a search finds: one version of each recording.
        actions.replace([1, 2, 3, 4])
        await settle(actions, live)
        assert [e.item.id for e in live.playlist] == [1, 3, 4]
        assert actions.jump([1, 2, 3, 4], 2)
        await settle(actions, live)
        assert live.current is live.playlist[1]
        # A better version there is meanwhile isn't a change: what plays
        # keeps its own.
        live.versions = {3: (9, 3), 9: (9, 3)}
        assert actions.jump([1, 3, 4], 2)
        # Nor is a playlist without its last entry the same.
        live.remove([2])
        assert not actions.jump([1, 3, 4], 0)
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


def test_jumping_keeps_what_is_being_added() -> None:
    """Only a replacement on its way is taken back by it, with what that
    would have taken away."""

    async def main() -> None:
        library = SlowLibrary()
        live = LivePlaylist(library)
        live.attach(FakePlayer())
        actions = PlaylistActions(lambda: library, lambda: live)
        for replaces in (False, True):
            library.slow.set()
            actions.replace([2, 3])
            await settle(actions, live)
            library.slow.clear()
            actions.append([1])
            if replaces:
                actions.replace([1], play=None)
            assert actions.jump([2, 3], 1)
            await asyncio.sleep(0.01)
            library.slow.set()
            await settle(actions, live)
            assert [e.item.id for e in live.playlist] == [2, 3, 1]
            assert live.current is live.playlist[1]
        # A replacement later still takes away what was added before it.
        library.slow.clear()
        actions.append([1])
        actions.replace([4])
        await asyncio.sleep(0.01)
        library.slow.set()
        await settle(actions, live)
        assert [e.item.id for e in live.playlist] == [4]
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


def test_every_track_is_added_as_often_as_it_is_there() -> None:
    """A saved playlist's: what the live playlist had, as it was."""

    async def main() -> None:
        library = FakeLibrary()
        live = LivePlaylist(library)
        # 3 is a better version of 2's recording.
        live.versions = dict.fromkeys((2, 3), (3, 2))
        actions = PlaylistActions(lambda: library, lambda: live)
        assert actions.files() == []

        def entries() -> list[tuple[int, bool]]:
            return [(e.item.id, e.pinned) for e in live.playlist]

        ids, flags = [2, 3, 2], [True, False, False]
        actions.replace(ids, pinned=flags, play=None, every=True)
        await settle(actions, live)
        saved = [(2, True), (3, False), (3, False)]
        assert entries() == saved
        assert actions.files() == [(e.item.path, e.pinned) for e in live.playlist]
        actions.append(ids, pinned=flags, every=True)
        actions.play_next(ids, pinned=flags, every=True)
        actions.insert(ids, None, pinned=flags, every=True)
        await settle(actions, live)
        assert entries() == saved * 4
        # Not otherwise: next to a pinned version, the others are left out.
        actions.replace(ids, pinned=flags, play=None)
        await settle(actions, live)
        assert entries() == [(2, True)]
        live.close()
        assert PlaylistActions(lambda: None, lambda: None).files() == []

    asyncio.run(main())
