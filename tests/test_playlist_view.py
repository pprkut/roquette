# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The playlist's pane wired to the live playlist, with a stand-in for
its Slint global."""

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from types import SimpleNamespace
from typing import Any, cast

import slint

from roquette.library.index import TrackText
from roquette.playback.source import State
from roquette.queue.actions import PlaylistActions
from roquette.queue.live import LivePlaylist, QueuedSource
from roquette.queue.pane import Marker, PlaylistPane
from roquette.ui.modules import DraggedLater, DraggedTracks
from roquette.ui.playlist import MIXED, DraggedEntries, PlaylistView
from tests.test_live import FakePlayer
from tests.test_transport import FakeRatings
from tests.test_ui import FakeLibrary

type Test = Callable[[PlaylistView, LivePlaylist, FakePlayer], Awaitable[None]]


def run(test: Test) -> None:
    async def main() -> None:
        library = FakeLibrary()
        library.slow.set()
        live = LivePlaylist(library)
        player = FakePlayer()
        live.attach(player)
        actions = PlaylistActions(lambda: library, lambda: live)
        window = SimpleNamespace(Playlist=SimpleNamespace(reveal=0))
        view = PlaylistView(window, actions)
        live.on_changed = view.changed
        view.set_live(live, library)
        try:
            await test(view, live, player)
        finally:
            view.close()
            actions.close()
            live.close()

    asyncio.run(main())


async def added(view: PlaylistView, *ids: int) -> None:
    view.actions.append(ids)
    await settled(view)


async def settled(view: PlaylistView) -> None:
    live = view.live
    assert live is not None
    async with asyncio.timeout(5):
        while view.actions.busy or live._tasks or live._loading is not None:
            await asyncio.sleep(0.001)


def pane_of(view: PlaylistView) -> PlaylistPane:
    assert view.pane is not None
    return view.pane


def ids(live: LivePlaylist) -> list[int]:
    return [e.item.id for e in live.playlist]


def test_the_rows_follow_the_live_playlist() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        assert view.model.row_count() == 0
        await added(view, 1, 2, 3)
        assert view.model.row_count() == 3
        assert view.view.count == "3 tracks"
        assert view.model.row_data(1) == {
            "title": "Track 2",
            "artist": "Artist",
            "length": "1:00",
            "marker": Marker.NONE,
            "selected": False,
            "missing": False,
            "key": id(live.playlist[1]) & 0x7FFFFFFF,
        }
        assert view.model.row_data(3) is None
        live.remove([0, 1])
        assert view.model.row_count() == 1
        assert view.view.count == "1 track"

    run(test)


def test_selecting_removing_and_moving() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        await added(view, 1, 2, 3, 4, 5)
        v = view.view
        v.press(1, False, False)
        v.release(1, False, False)
        v.press(2, False, True)
        assert pane_of(view).selected_rows() == [1, 2]
        assert v.current == 2
        v.edit("move-down")
        assert ids(live) == [1, 4, 2, 3, 5]
        reveal = v.reveal
        v.edit("move-up")
        v.edit("move-up")
        assert ids(live) == [2, 3, 1, 4, 5]
        assert v.reveal == reveal + 2
        # At the top, it doesn't move.
        v.edit("move-up")
        assert v.reveal == reveal + 2
        v.edit("remove")
        assert ids(live) == [1, 4, 5]
        # The entry after the ones removed is selected.
        assert pane_of(view).selected_rows() == [0] and v.current == 0
        reveal = v.reveal
        v.navigate("down", 10, True)
        assert v.reveal == reveal + 1
        # Rows inserted before the focus don't scroll to it.
        await added(view, 6)
        live.move([3], 0)
        assert v.current == 2 and v.reveal == reveal + 1
        live.move([0], 4)
        v.menu_opened(2)
        assert pane_of(view).selected_rows() == [2]
        v.navigate("select-all", 10, False)
        assert pane_of(view).selected_rows() == [0, 1, 2, 3]
        v.edit("clear")
        assert ids(live) == [] and v.current == -1
        v.edit("remove")
        v.edit("move-down")

    run(test)


def test_jumping_to_a_track() -> None:
    """A double-click (or Return) plays the entry."""

    async def test(view: PlaylistView, live: LivePlaylist, player: FakePlayer) -> None:
        await added(view, 1, 2, 3)
        view.view.activate(2)
        await settled(view)
        assert live.current is live.playlist[2]
        source = cast(QueuedSource, player.played[-1][0])
        assert source.entry is live.playlist[2]
        view.view.activate(5)
        view.view.activate(-1)
        assert len(player.played) == 1

    run(test)


def test_the_marker() -> None:
    """While playing, the entry the transport bar shows (a track that
    follows gapless once it's heard); while nothing plays, the current
    one."""

    async def test(view: PlaylistView, live: LivePlaylist, player: FakePlayer) -> None:
        await added(view, 1, 2)
        pane = pane_of(view)

        def markers() -> list[int]:
            return [pane.row(r).marker for r in range(len(pane))]

        assert markers() == [Marker.NONE, Marker.NONE]
        live.play(live.playlist[0])
        await settled(view)
        assert markers() == [Marker.STOPPED, Marker.NONE]
        view.state_changed(State.PLAYING)
        view.shown(live.playlist[0])
        assert markers() == [Marker.PLAYING, Marker.NONE]
        # The next track started, but isn't heard yet.
        player.start(player.played[0][0])
        live.next()
        await settled(view)
        assert live.current is live.playlist[1]
        assert markers() == [Marker.PLAYING, Marker.NONE]
        view.shown(live.playlist[1])
        assert markers() == [Marker.NONE, Marker.PLAYING]
        view.state_changed(State.PAUSED)
        assert markers() == [Marker.NONE, Marker.PAUSED]
        view.state_changed(State.STOPPED)
        assert markers() == [Marker.NONE, Marker.STOPPED]

    run(test)


def test_dragging_rows_moves_them() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        await added(view, 1, 2, 3, 4)
        v = view.view
        v.press(0, False, False)
        v.press(1, True, False)
        data = v.drag_data(1, 0, "Track 2", "Artist")
        assert data.plain_text == "Artist – Track 2"
        assert isinstance(data.user_data, DraggedEntries)
        v.dropped(data, 4, False)
        assert ids(live) == [3, 4, 1, 2]
        assert pane_of(view).selected_rows() == [2, 3]
        # With Ctrl, copied: new entries.
        v.dropped(v.drag_data(0, 0, "Track 3", ""), 1, True)
        assert ids(live) == [3, 3, 4, 1, 2]
        assert live.playlist[0] is not live.playlist[1]
        # A row that's gone moves nothing.
        data = v.drag_data(0, 0, "", "")
        live.remove([0])
        v.dropped(data, 2, False)
        assert ids(live) == [3, 4, 1, 2]
        assert v.drag_data(9, 0, "", "").user_data is None

    run(test)


def test_tracks_dropped_from_a_module_go_where_they_are_dropped() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        await added(view, 1, 2)
        data = slint.DataTransfer()
        data.user_data = DraggedTracks((7, 8), True)
        view.view.dropped(data, 1, True)
        await settled(view)
        assert ids(live) == [1, 7, 8, 2]
        assert [e.pinned for e in live.playlist] == [False, True, True, False]
        data.user_data = DraggedLater(lambda: DraggedTracks((9,)))
        view.view.dropped(data, 4, True)
        data.user_data = DraggedLater(lambda: None)
        view.view.dropped(data, 0, True)
        view.view.dropped(slint.DataTransfer(), 0, True)
        await settled(view)
        assert ids(live) == [1, 7, 8, 2, 9]

    run(test)


def test_the_library_changed() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        await added(view, 1, 2)
        changed: list[int] = []
        cast(Any, view.model).notify_row_changed = changed.append
        view.library_changed()
        assert changed == [0, 1]
        assert view.measurements().startswith("playlist rows read: ")

    run(test)


def test_before_the_live_playlist_is_there() -> None:
    """The window makes the pane before the library is loaded: keys (and
    the other callbacks) do nothing until then."""

    async def test() -> None:
        library = FakeLibrary()
        actions = PlaylistActions(lambda: library, lambda: None)
        view = PlaylistView(
            SimpleNamespace(Playlist=SimpleNamespace(reveal=0)), actions
        )
        v = view.view
        v.press(0, False, False)
        v.release(0, False, False)
        v.menu_opened(0)
        v.navigate("down", 10, False)
        v.navigate("select-all", 10, False)
        v.activate(0)
        v.edit("remove")
        v.dropped(slint.DataTransfer(), 0, True)
        assert v.drag_data(0, 0, "", "").user_data is None
        view.changed()
        view.library_changed()
        view.shown(None)
        view.state_changed(State.PLAYING)
        view.reveal(None)
        assert view.measurements() == ""
        assert view.model.row_count() == 0 and view.model.row_data(0) is None
        view.close()

    asyncio.run(test())


def test_text_read_through_the_reader() -> None:
    """While `beet` holds a lock the text arrives later, and the rows
    shown without it are updated."""

    class Locked(FakeLibrary):
        def track_text_now(self, ids: Iterable[int]) -> dict[int, TrackText] | None:
            return None

    async def main() -> None:
        library = Locked()
        library.slow.set()
        live = LivePlaylist(library)
        actions = PlaylistActions(lambda: library, lambda: live)
        view = PlaylistView(
            SimpleNamespace(Playlist=SimpleNamespace(reveal=0)), actions
        )
        live.on_changed = view.changed
        view.set_live(live, library)
        await added(view, 1, 2)
        assert view.model.row_data(1) is not None
        assert cast(dict[str, Any], view.model.row_data(1))["title"] == ""
        changed: list[int] = []
        cast(Any, view.model).notify_row_changed = changed.append
        await asyncio.sleep(0.01)
        assert changed == [1]
        assert cast(dict[str, Any], view.model.row_data(1))["title"] == "Track 2"
        # A row the model doesn't have (yet) isn't told of.
        view.model.rows_loaded([5])
        assert changed == [1]
        view.close()
        actions.close()
        live.close()

    asyncio.run(main())


def test_rating_before_the_live_playlist() -> None:
    """The library is still being opened: nothing to rate."""
    window = SimpleNamespace(Playlist=SimpleNamespace(reveal=0))
    view = PlaylistView(window, PlaylistActions(lambda: None, lambda: None))
    ratings = FakeRatings(t1=6)
    view.ratings = ratings
    view.view.rate(8)
    assert ratings.stored == {1: 6}
    view.close()


def test_rating_the_selection() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        v = view.view
        # Track 1 is in it twice.
        await added(view, 1, 2, 1, 3)
        v.menu_opened(0)
        assert (v.menu_rating, v.can_rate) == (MIXED, False)
        ratings = FakeRatings(t1=6)
        view.ratings = ratings
        v.menu_opened(0)
        assert (v.menu_rating, v.can_rate) == (6, True)
        v.menu_opened(3)
        assert v.menu_rating == 0
        v.press(0, False, False)
        v.press(2, False, True)
        v.menu_opened(1)
        assert v.menu_rating == MIXED
        v.rate(8)
        assert ratings.stored == {1: 8, 2: 8}
        v.menu_opened(1)
        assert v.menu_rating == 8
        ratings.locked = True
        v.menu_opened(1)
        assert v.menu_rating == MIXED
        ratings.writable = False
        v.rate(1)
        assert ratings.stored == {1: 8, 2: 8}

    run(test)
