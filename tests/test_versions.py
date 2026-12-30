# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Which version of a recording an entry of the live playlist plays."""

import asyncio
from collections.abc import Sequence
from typing import Any

import pytest

from roquette.library.config import read_config
from roquette.library.index import PlaylistItem
from roquette.library.service import LibraryService
from roquette.playback.source import State
from roquette.queue import m3u
from roquette.queue.actions import PlaylistActions
from roquette.queue.live import LivePlaylist
from roquette.queue.m3u import Saved
from roquette.queue.versions import Chosen, Versions, best, choose
from roquette.threads import Inbox
from tests.conftest import Library as BuiltLibrary
from tests.test_actions import settle
from tests.test_live import FakeLibrary, FakePlayer, chain, item, playing, run
from tests.test_m3u import Library

# Tracks 1, 2 and 3 are a recording, 2 the best; 7 and 8 another.
VERSIONS: Versions = {
    **dict.fromkeys((1, 2, 3), (2, 1, 3)),
    **dict.fromkeys((7, 8), (7, 8)),
}


def test_best() -> None:
    assert [best(VERSIONS, n) for n in (1, 2, 3, 5, 8)] == [2, 2, 2, 5, 7]


@pytest.mark.parametrize(
    ("ids", "pinned", "chosen"),
    [
        # The best version, whichever is added.
        ([5, 3], False, Chosen([5, 2], [False, False], [0, 1])),
        # Pinned ones stay, several versions too.
        ([1, 3], True, Chosen([1, 3], [True, True], [0, 1])),
        # Several versions found by a search are one recording.
        ([1, 5, 2, 3, 8], False, Chosen([2, 5, 7], [False] * 3, [0, 1, 0, 0, 2])),
        # Next to a pinned one, wherever it is, it isn't added again.
        ([3, 5, 1], [False, False, True], Chosen([5, 1], [False, True], [1, 0, 1])),
        # The same track twice, without other versions, is two.
        ([5, 5], False, Chosen([5, 5], [False, False], [0, 1])),
        ([], False, Chosen([], [], [])),
    ],
)
def test_choose(ids: list[int], pinned: Any, chosen: Chosen) -> None:
    assert choose(ids, pinned, VERSIONS) == chosen


def test_every_track_chosen() -> None:
    flags = [False, True, False, False]
    assert choose([1, 3, 5, 2], flags, VERSIONS, every=True) == Chosen(
        [2, 3, 5, 2], flags, [0, 1, 2, 3]
    )


def added(live: LivePlaylist) -> list[tuple[int, bool]]:
    return [(e.item.id, e.pinned) for e in live.playlist]


def test_adding_tracks() -> None:
    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        actions = PlaylistActions(lambda: library, lambda: live)
        actions.append([1])
        actions.append([1, 5], pinned=True)
        await settle(actions, live)
        assert added(live) == [(2, False), (1, True), (5, True)]
        # What plays is the recording of the track asked for.
        actions.replace([5, 1, 8, 7], play=3)
        await settle(actions, live)
        assert added(live) == [(5, False), (2, False), (7, False)]
        assert live.current is live.playlist[2]

    run(scenario)


def test_adding_a_track_whose_best_version_is_gone() -> None:
    """Deleted, and the library not read again yet."""

    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        library.gone = {2, 7, 8}
        actions = PlaylistActions(lambda: library, lambda: live)
        actions.append([3])
        await settle(actions, live)
        assert added(live) == [(1, False)]
        # A pinned one is that version or none; 7 and 8 are both gone.
        actions.replace([2, 5, 8, 5], pinned=[True, False, False, False], play=3)
        await settle(actions, live)
        assert added(live) == [(5, False), (5, False)]
        assert live.current is live.playlist[1]
        actions.replace([5, 3], play=1)
        await settle(actions, live)
        assert added(live) == [(5, False), (1, False)]
        assert live.current is live.playlist[1]
        # Nothing is left of what's added.
        actions.append([8])
        await settle(actions, live)
        assert len(live.playlist) == 2

    run(scenario)


def test_picking_a_version() -> None:
    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(5), item(2), item(7)])
        first, second, third = live.playlist
        live.play(first)
        await live.settle()
        source = playing(player)
        player.start(source)
        assert chain(live, source) == [2, 7]
        live.pick(second, 3)
        await live.settle()
        assert added(live) == [(5, False), (3, True), (7, False)]
        # The engine is told, and plays its file.
        following = live.next_source(source)
        assert following is not None and following.path.name == "3.flac"
        # Not one that's gone, nor for an entry that is.
        library.gone = {8}
        live.pick(third, 8)
        live.pick(second, 1)
        live.remove([1])
        await live.settle()
        assert added(live) == [(5, False), (7, False)]
        assert second.item.id == 3

    run(scenario)


@pytest.mark.parametrize("paused", [False, True])
def test_the_playing_entry_keeps_its_version(paused: bool) -> None:
    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.append([item(1), item(3)], pinned=True)
        live.versions = VERSIONS
        entry = live.playlist[0]
        assert live.changeable(entry)
        live.play(entry, paused=paused)
        # Its look-up is on its way.
        assert not live.changeable(entry)
        await live.settle()
        player.start(playing(player))
        assert not live.changeable(entry) and live.changeable(live.playlist[1])
        live.pick(entry, 2)
        live.unpin([entry])
        await live.settle()
        assert added(live) == [(1, True), (3, True)]
        entry.pinned = False
        await live.reload()
        assert entry.item.id == 1
        # Stopped, it's any other.
        live.stop()
        await live.reload()
        assert added(live) == [(2, False), (3, True)]

    run(scenario)


def test_unpinning() -> None:
    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(3), item(2), item(5), item(8)], pinned=True)
        live.unpin(live.playlist.entries[:3])
        await live.settle()
        # A track without other versions stays pinned.
        assert added(live) == [(2, False), (2, False), (5, True), (8, True)]
        live.unpin([live.playlist[2]])
        assert not live._tasks

    run(scenario)


def test_unpinning_while_the_library_cant_be_read() -> None:
    """It stays pinned, and can be tried again."""

    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(3), item(8)], pinned=True)
        library.fail_items = True
        live.unpin(live.playlist)
        # Meanwhile, by a reload.
        live.playlist[1].item = item(7)
        await live.settle()
        assert added(live) == [(3, True), (7, False)]
        assert live.can_unpin(live.playlist[0])
        library.fail_items = False
        live.unpin(live.playlist)
        await live.settle()
        assert added(live) == [(2, False), (7, False)]

    run(scenario)


def test_unpinned_and_picked_meanwhile() -> None:
    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(3)], pinned=True)
        live.unpin(live.playlist)
        live.playlist[0].pinned = True
        await live.settle()
        assert added(live) == [(3, True)]

    run(scenario)


def test_unpinned_and_changed_during_the_look_up() -> None:
    """One picked again keeps its version, and so does one that's about to
    play."""

    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(3), item(3), item(3)], pinned=True)
        look_up = library.playlist_items

        async def meanwhile(ids: Sequence[int]) -> list[PlaylistItem]:
            picked, played, _ = live.playlist
            picked.pinned = True
            live.play(played)
            return await look_up(ids)

        library.playlist_items = meanwhile  # type: ignore[method-assign]
        live.unpin(live.playlist)
        await live.settle()
        assert added(live) == [(3, True), (3, False), (2, False)]
        assert live.current is live.playlist[1] and len(player.played) == 1

    run(scenario)


def test_the_library_changes() -> None:
    """A better version arrives, or the one that was best goes."""

    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.append([item(1), item(1), item(5), item(8)], pinned=[False, True] * 2)
        live.versions = VERSIONS
        await live.reload({})
        assert added(live) == [(2, False), (1, True), (5, False), (8, True)]
        # Removed: the best of the others, but a pinned entry is missing.
        library.gone = {2, 8}
        live.versions = dict.fromkeys((1, 3), (1, 3))
        await live.reload(VERSIONS)
        assert added(live) == [(1, False), (1, True), (5, False), (8, True)]
        assert live._missing == {8}
        # Down to one version, which isn't in the index then.
        library.gone = {1, 2, 8}
        before, live.versions = live.versions, {}
        await live.reload(before)
        assert added(live) == [(3, False), (1, True), (5, False), (8, True)]
        assert live._missing == {1, 8}

    run(scenario)


def test_the_playing_entry_s_version_is_deleted() -> None:
    """It gets another one once the library is read again after it
    played, however often that was before."""

    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(2), item(5)])
        live.play()
        await live.settle()
        player.start(playing(player))
        library.gone = {2}
        left: Versions = dict.fromkeys((1, 3), (1, 3))
        before, live.versions = live.versions, left
        await live.reload(before)
        await live.reload(left)
        assert added(live) == [(2, False), (5, False)] and live._missing == {2}
        live.play(live.playlist[1])
        await live.settle()
        await live.reload(left)
        assert added(live) == [(1, False), (5, False)]
        assert not live._missing and not live._gone

    run(scenario)


def test_a_pinned_version_is_deleted() -> None:
    """The entry stays as it is, and is skipped, until it's unpinned or
    given another of those that are left."""

    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(2), item(2), item(7), item(5)], pinned=True)
        library.gone = {2, 7, 8}
        before, live.versions = live.versions, dict.fromkeys((1, 3), (3, 1))
        # Another change comes during the look-up.
        again = live.reload(before)
        await asyncio.gather(again, live.reload(live.versions))
        await live.reload(live.versions)
        assert added(live) == [(2, True), (2, True), (7, True), (5, True)]
        assert live._missing == {2, 7}
        first, second, third, _ = live.playlist
        # The best of those left, first; nothing is left of 7.
        assert live.versions[2] == (3, 1)
        assert live.can_unpin(first) and not live.can_unpin(third)
        live.play()
        await live.settle()
        assert live.current is live.playlist[3]
        live.unpin([first])
        live.pick(second, 1)
        await live.settle()
        assert added(live)[:2] == [(3, False), (1, True)]
        live.play(first)
        await live.settle()
        assert live.current is first

    run(scenario)


def test_the_last_version_left_of_a_pinned_one() -> None:
    """It has no others, so it isn't in the library's index."""

    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(8)], pinned=True)
        library.gone = {8}
        live.versions = {}
        await live.reload(VERSIONS)
        assert live.versions == {8: (7,)}
        live.unpin(live.playlist)
        await live.settle()
        assert added(live) == [(7, False)]

    run(scenario)


def test_picked_while_the_library_is_read_again() -> None:
    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(1)])
        reload = asyncio.ensure_future(live.reload())
        await asyncio.sleep(0)
        live.playlist[0].item, live.playlist[0].pinned = item(8), True
        await reload
        assert added(live) == [(8, True)] and not live._missing

    run(scenario)


def test_the_saved_playlist() -> None:
    """Unpinned entries saved with another version, by an older Roquette
    or before a better one was there, play the best."""
    library = Library([item(1), item(2), item(5)])
    saved = [
        Saved(b"/m/1.flac", 1, current=True),
        Saved(b"/m/1.flac", 1, pinned=True),
        Saved(b"/m/5.flac", 5),
    ]
    entries, current = asyncio.run(m3u.entries(library, saved, VERSIONS))
    assert [(e.item.id, e.pinned) for e in entries] == [
        (2, False),
        (1, True),
        (5, False),
    ]
    assert current == 0


def test_whole_releases(library: BuiltLibrary) -> None:
    """Of the tracks a search found."""

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            collection = await service.collection()
        finally:
            service.close()
            inbox.close()

        def whole(*names: str) -> list[bool]:
            return collection.whole([library.items[name] for name in names])

        assert whole("Come Together", "Something") == [False, False]
        assert whole("Hey You", "Come Together", "Is There Anybody Out There?") == [
            True,
            False,
            True,
        ]
        # A single's only track is one on its own, as a singleton is.
        assert whole("Wish You Were Here (single)", "Xtal") == [False, False]

    asyncio.run(main())


def test_stopped_entries_are_changeable() -> None:
    async def scenario(
        live: LivePlaylist, player: FakePlayer, library: FakeLibrary
    ) -> None:
        live.versions = VERSIONS
        live.append([item(2)])
        live.play()
        await live.settle()
        live.stop()
        assert player.target is State.STOPPED
        live.pick(live.playlist[0], 1)
        await live.settle()
        live.play()
        await live.settle()
        assert playing(player).path.name == "1.flac"

    run(scenario)
