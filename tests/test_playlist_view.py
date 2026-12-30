# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The playlist's pane wired to the live playlist, with a stand-in for
its Slint global."""

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from pathlib import Path
from typing import Any, cast

import slint
from PIL import Image

from roquette.library.index import PlaylistItem, TrackText
from roquette.playback.source import State
from roquette.queue.actions import PlaylistActions
from roquette.queue.layout import Kind
from roquette.queue.live import LivePlaylist, QueuedSource
from roquette.queue.pane import Marker, PlaylistPane
from roquette.threads import Inbox
from roquette.ui.modules import DraggedLater, DraggedTracks
from roquette.ui.playlist import (
    COVER_CACHE_BYTES,
    MIXED,
    DraggedEntries,
    PlaylistView,
)
from tests.test_live import FakePlayer, playing
from tests.test_transport import FakeRatings
from tests.test_ui import FakeLibrary, stub_window

type Test = Callable[[PlaylistView, LivePlaylist, FakePlayer], Awaitable[None]]


def run(test: Test) -> None:
    async def main() -> None:
        library = FakeLibrary()
        library.slow.set()
        live = LivePlaylist(library)
        player = FakePlayer()
        live.attach(player)
        actions = PlaylistActions(lambda: library, lambda: live)
        view = PlaylistView(stub_window(), actions, Inbox(asyncio.get_running_loop()))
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
        # The release's header, and its tracks.
        assert view.model.row_count() == 4
        assert view.view.count == "3 tracks"
        data = view.model.row_data(2)
        assert data is not None
        # An image compares by identity.
        assert data.pop("cover").width == 0
        assert data == {
            "kind": Kind.TRACK,
            "title": "Track 2",
            "detail": "",
            "number": "2",
            "length": "1:",
            "seconds": "00",
            "rating": 0,
            "marker": Marker.NONE,
            "selected": False,
            "missing": False,
            "key": id(live.playlist[1]) & 0x7FFFFFFF,
            "has-cover": False,
            "versions": 0,
            "expanded": False,
            "chosen": False,
            "note": "",
            "locked": False,
        }
        header = view.model.row_data(0)
        assert header is not None
        assert (header["kind"], header["title"]) == (Kind.HEADER, "Album")
        assert header["detail"] == "Artist · 1973" and not header["has-cover"]
        assert view.model.row_data(4) is None
        live.remove([0, 1])
        assert view.model.row_count() == 1
        assert view.view.count == "1 track"

    run(test)


def test_selecting_removing_and_moving() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        await added(view, 1, 2, 3, 4, 5)
        v = view.view
        # Row 0 is the release's header.
        v.press(2, False, False)
        v.release(2, False, False)
        v.press(3, False, True)
        assert pane_of(view).selected_indices() == [1, 2]
        assert (v.current, v.current_top) == (3, 3)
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
        assert pane_of(view).selected_indices() == [0]
        # Its header is shown with it.
        assert (v.current, v.current_top) == (1, 0)
        reveal = v.reveal
        v.navigate("down", 10, True)
        assert v.reveal == reveal + 1
        # Rows inserted before the focus don't scroll to it.
        await added(view, 6)
        live.move([3], 0)
        assert v.current == 3 and v.reveal == reveal + 1
        live.move([0], 4)
        v.menu_opened(3)
        assert pane_of(view).selected_indices() == [2]
        v.navigate("select-all", 10, False)
        assert pane_of(view).selected_indices() == [0, 1, 2, 3]
        v.edit("clear")
        assert ids(live) == [] and v.current == -1
        v.edit("remove")
        v.edit("move-down")

    run(test)


def test_jumping_to_a_track() -> None:
    """A double-click (or Return) plays the entry."""

    async def test(view: PlaylistView, live: LivePlaylist, player: FakePlayer) -> None:
        await added(view, 1, 2, 3)
        view.view.activate(3)
        await settled(view)
        assert live.current is live.playlist[2]
        source = cast(QueuedSource, player.played[-1][0])
        assert source.entry is live.playlist[2]
        view.view.activate(5)
        view.view.activate(-1)
        assert len(player.played) == 1
        # The header plays the group's first.
        view.view.activate(0)
        await settled(view)
        assert live.current is live.playlist[0]

    run(test)


def test_the_marker() -> None:
    """While playing, the entry the transport bar shows (a track that
    follows gapless once it's heard); while nothing plays, the current
    one."""

    async def test(view: PlaylistView, live: LivePlaylist, player: FakePlayer) -> None:
        await added(view, 1, 2)
        pane = pane_of(view)

        def markers() -> list[int]:
            return [pane.row(r).marker for r in range(1, len(pane))]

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
        v.press(1, False, False)
        v.press(2, True, False)
        data = v.drag_data(2, 0, "Track 2")
        assert data.plain_text == "Artist – Track 2"
        assert isinstance(data.user_data, DraggedEntries)
        assert v.drop_row(4.8) == 5
        v.dropped(data, 4.8, False)
        assert ids(live) == [3, 4, 1, 2]
        assert pane_of(view).selected_indices() == [2, 3]
        # With Ctrl, copied: new entries.
        v.dropped(v.drag_data(1, 0, "Track 3"), 2.1, True)
        assert ids(live) == [3, 3, 4, 1, 2]
        assert live.playlist[0] is not live.playlist[1]
        # A row that's gone moves nothing.
        data = v.drag_data(1, 0, "")
        live.remove([0])
        v.dropped(data, 2, False)
        assert ids(live) == [3, 4, 1, 2]
        assert v.drag_data(9, 0, "").user_data is None
        # A header moves its group.
        live.append([PlaylistItem(9, 4, 1, 1, b"/m/9.flac")])
        data = v.drag_data(0, 0, "Album")
        assert data.plain_text == "Artist – Album"
        v.dropped(data, 9, False)
        assert ids(live) == [9, 3, 4, 1, 2]

    run(test)


def test_tracks_dropped_from_a_module_go_where_they_are_dropped() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        await added(view, 1, 2)
        data = slint.DataTransfer()
        data.user_data = DraggedTracks((7, 8), True)
        view.view.dropped(data, 2, True)
        await settled(view)
        assert ids(live) == [1, 7, 8, 2]
        assert [e.pinned for e in live.playlist] == [False, True, True, False]
        data.user_data = DraggedLater(lambda: DraggedTracks((9,)))
        view.view.dropped(data, 5, True)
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
        assert changed == [0, 1, 2]
        assert view.measurements().startswith("playlist rows read: ")

    run(test)


def test_before_the_live_playlist_is_there() -> None:
    """The window makes the pane before the library is loaded: keys (and
    the other callbacks) do nothing until then."""

    async def test() -> None:
        library = FakeLibrary()
        actions = PlaylistActions(lambda: library, lambda: None)
        view = PlaylistView(stub_window(), actions, Inbox(asyncio.get_running_loop()))
        v = view.view
        v.press(0, False, False)
        v.release(0, False, False)
        v.menu_opened(0)
        v.navigate("down", 10, False)
        v.navigate("select-all", 10, False)
        v.activate(0)
        v.edit("remove")
        v.dropped(slint.DataTransfer(), 0, True)
        assert v.drag_data(0, 0, "").user_data is None
        assert v.drop_row(3.0) == 0
        v.show_playing()
        v.rate_row(0, 5)
        v.toggle(0)
        v.pick(0)
        v.menu_play()
        v.unpin()
        view.statistics_changed([1])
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
        view = PlaylistView(stub_window(), actions, Inbox(asyncio.get_running_loop()))
        live.on_changed = view.changed
        view.set_live(live, library)
        await added(view, 1, 2)
        assert cast(dict[str, Any], view.model.row_data(2))["title"] == ""
        changed: list[int] = []
        cast(Any, view.model).notify_row_changed = changed.append
        await asyncio.sleep(0.01)
        assert set(changed) == {2}
        assert cast(dict[str, Any], view.model.row_data(2))["title"] == "Track 2"
        # A row the model doesn't have (yet) isn't told of.
        view.model.rows_loaded([5])
        assert set(changed) == {2}
        view.close()
        actions.close()
        live.close()

    asyncio.run(main())


def test_rating_before_the_live_playlist() -> None:
    """The library is still being opened: nothing to rate."""

    async def test() -> None:
        actions = PlaylistActions(lambda: None, lambda: None)
        inbox = Inbox(asyncio.get_running_loop())
        view = PlaylistView(stub_window(), actions, inbox)
        ratings = FakeRatings(t1=6)
        view.set_ratings(ratings)
        view.view.rate(8)
        assert ratings.stored == {1: 6}
        view.close()

    asyncio.run(test())


def test_rating_the_selection() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        v = view.view
        # Track 1 is in it twice.
        await added(view, 1, 2, 1, 3)
        v.menu_opened(1)
        assert v.menu_rating == MIXED
        ratings = FakeRatings(t1=6)
        view.set_ratings(ratings)
        v.menu_opened(1)
        assert (v.menu_rating, v.can_rate) == (6, True)
        v.menu_opened(4)
        assert v.menu_rating == 0
        v.press(1, False, False)
        v.press(3, False, True)
        v.menu_opened(2)
        assert v.menu_rating == MIXED
        v.rate(8)
        assert ratings.stored == {1: 8, 2: 8}
        v.menu_opened(2)
        assert v.menu_rating == 8
        ratings.locked = True
        v.menu_opened(2)
        assert v.menu_rating == MIXED
        ratings.writable = False
        v.rate(1)
        assert ratings.stored == {1: 8, 2: 8}

    run(test)


def test_rating_a_row() -> None:
    """Its track alone, whatever is selected; its rows are told of the
    new rating."""

    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        v = view.view
        await added(view, 1, 2, 1)
        ratings = FakeRatings()
        ratings.on_rated = view.statistics_changed
        view.set_ratings(ratings)
        assert v.can_rate
        v.navigate("select-all", 10, False)
        changed: list[int] = []
        cast(Any, view.model).notify_row_changed = changed.append
        v.rate_row(1, 7)
        assert ratings.stored == {1: 7} and changed == [1, 3]
        v.rate_row(9, 7)
        ratings.writable = False
        v.rate_row(2, 7)
        assert ratings.stored == {1: 7}

    run(test)


def test_showing_the_current_track() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        v = view.view
        await added(view, 1, 2, 3)
        assert not v.can_show
        live.play(live.playlist[1])
        await settled(view)
        assert v.can_show
        v.press(1, False, False)
        centre = v.centre
        v.show_playing()
        assert (v.current, v.centre) == (2, centre + 1)
        # Removed, it plays on, but isn't there to show.
        live.remove([1])
        assert not v.can_show
        v.show_playing()
        assert v.centre == centre + 1

    run(test)


def test_the_header_s_cover(tmp_path: Path) -> None:
    """Loaded when it's shown, then the row is told of; one that can't
    be read is tried again when the library changed."""

    async def main() -> None:
        library = FakeLibrary()
        library.slow.set()
        library.cover = tmp_path / "cover.png"
        live = LivePlaylist(library)
        actions = PlaylistActions(lambda: library, lambda: live)
        inbox = Inbox(asyncio.get_running_loop())
        window = stub_window()
        window.scale_factor = 2.0
        view = PlaylistView(window, actions, inbox)
        live.on_changed = view.changed
        view.set_live(live, library)
        await added(view, 1, 2)
        model = view.model
        assert model.covers is not None
        assert model.covers.max_bytes == 4 * COVER_CACHE_BYTES
        changed: list[int] = []
        cast(Any, model).notify_row_changed = changed.append

        async def told() -> dict[str, Any]:
            async with asyncio.timeout(5):
                while not changed:
                    await asyncio.sleep(0.001)
            changed.clear()
            return cast(dict[str, Any], model.row_data(0))

        # A frame, until it turns out there's no such file.
        assert cast(dict[str, Any], model.row_data(0))["has-cover"]
        assert not (await told())["has-cover"]
        Image.new("RGB", (100, 100), "red").save(library.cover)
        view.library_changed()
        assert 0 in changed
        changed.clear()
        assert cast(dict[str, Any], model.row_data(0))["cover"].width == 0
        cover = (await told())["cover"]
        # The size it's shown at, in physical pixels.
        assert (cover.width, cover.height) == (72, 72)
        assert "covers loaded: 1, cached: 1" in view.measurements()
        # beet makes it another file: that's loaded.
        library.cover = tmp_path / "other.png"
        Image.new("RGB", (100, 50), "blue").save(library.cover)
        view.library_changed()
        changed.clear()
        assert cast(dict[str, Any], model.row_data(0))["cover"].width == 0
        cover = (await told())["cover"]
        assert (cover.width, cover.height) == (72, 36)
        # And removes it.
        library.cover = None
        view.library_changed()
        assert not cast(dict[str, Any], model.row_data(0))["has-cover"]
        assert model.covers.cached == (0, 0)
        view.close()
        actions.close()
        live.close()

    asyncio.run(main())


def test_the_menu_of_a_version() -> None:
    """Its track's, but Play plays that version."""

    async def test(view: PlaylistView, live: LivePlaylist, player: FakePlayer) -> None:
        live.versions = {4: (4, 5), 5: (4, 5)}
        await added(view, 4, 6)
        v = view.view
        v.toggle(1)
        first, second = live.playlist
        # Rows: 0 the header, 1 track 4, 2 and 3 its versions, 4 track 6.
        v.press(4, False, False)
        v.menu_opened(3)
        assert pane_of(view).selected == {first}
        assert v.menu_on_row and v.can_play
        v.menu_play()
        await settled(view)
        assert ids(live) == [5, 6] and first.pinned
        source = playing(player)
        assert source.playable is not None
        assert (source.entry, source.playable.id) == (first, 5)
        # It plays: only as the version it is.
        player.start(source)
        v.menu_opened(2)
        assert not v.can_play
        v.menu_opened(3)
        assert v.can_play
        v.menu_play()
        await settled(view)
        assert (len(player.played), ids(live)) == (2, [5, 6])
        # Playing the version it has anyway doesn't pin it.
        live.stop()
        v.unpin()
        await settled(view)
        v.menu_opened(2)
        v.menu_play()
        await settled(view)
        assert ids(live) == [4, 6] and not first.pinned
        # The rows may have changed by the time Play is chosen.
        v.menu_opened(4)
        live.move([1], 0)
        v.menu_play()
        await settled(view)
        assert playing(player).entry is second
        v.menu_opened(0)
        live.clear()
        played = len(player.played)
        v.menu_play()
        await settled(view)
        assert len(player.played) == played

    run(test)


def test_the_menu_below_the_rows() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, player: FakePlayer) -> None:
        await added(view, 1, 2)
        v = view.view
        v.menu_opened(2)
        assert v.menu_on_row
        v.menu_opened(-1)
        assert not v.menu_on_row
        # The selection stays, and there's nothing to play.
        assert pane_of(view).selected == {live.playlist[1]}
        v.menu_play()
        await settled(view)
        assert player.played == []

    run(test)


def test_the_versions_of_a_recording() -> None:
    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        live.versions = {4: (4, 5), 5: (4, 5)}
        await added(view, 5, 6)
        # Rows: 0 the header, 1 track 4, the best version, 2 track 6.
        assert ids(live) == [4, 6]
        v = view.view
        v.toggle(1)
        assert view.model.row_count() == 5
        assert (v.current, v.current_last, v.reveal) == (1, 3, 1)
        assert pane_of(view).selected == {live.playlist[0]}
        v.menu_opened(1)
        assert not v.can_unpin
        v.pick(3)
        await settled(view)
        assert ids(live) == [5, 6] and live.playlist[0].pinned
        assert cast(dict[str, Any], view.model.row_data(3))["chosen"]
        v.menu_opened(1)
        assert v.can_unpin
        v.unpin()
        await settled(view)
        assert ids(live) == [4, 6] and not live.playlist[0].pinned
        # The keys; again does nothing.
        for key, rows in [("right", 5), ("left", 3), ("left", 3), ("right", 5)]:
            v.navigate(key, 10, False)
            assert view.model.row_count() == rows
        # No version, and a track that has no others.
        v.pick(1)
        v.toggle(4)
        v.toggle(99)
        assert view.model.row_count() == 5 and not live._tasks
        # The library has only one left.
        live.versions = {}
        view.library_changed()
        assert view.model.row_count() == 3

    run(test)


def test_a_row_gets_its_triangle_with_the_versions() -> None:
    """Those left of a deleted one are known once the entries are read
    again."""

    async def test(view: PlaylistView, live: LivePlaylist, _: FakePlayer) -> None:
        await added(view, 4, 6)
        notified: list[int] = []
        view.model.notify_row_changed = notified.append  # type: ignore[assignment]
        view.changed()
        assert not notified
        live.versions = {4: (5,)}
        view.changed()
        assert 1 in notified
        assert cast(dict[str, Any], view.model.row_data(1))["versions"] == 1

    run(test)
