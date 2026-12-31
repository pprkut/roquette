# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The .slint files compile; showing them needs a display (from M5 on).

Creating the window without one isn't safe either (Slint then renders to
the screen through KMS), so the window's logic is tested with a stand-in
for the Slint component.
"""

import asyncio
import logging
import subprocess
import sys
from collections.abc import Iterable, Sequence
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from roquette.library.index import Playable, PlaylistItem, ReleaseText, TrackText
from roquette.library.recordings import VersionText
from roquette.library.statistics import TrackStatistics
from roquette.measure import Stopwatch
from roquette.playback.gain import ReplayGain
from roquette.playback.source import PlaybackError, Problem, State
from roquette.queue import m3u
from roquette.queue.live import LivePlaylist
from roquette.queue.m3u import Saved
from roquette.queue.pane import Marker
from roquette.settings import state
from roquette.settings.state import UiState
from roquette.threads import Inbox
from roquette.ui import window as ui
from roquette.ui.window import WindowOptions, load_ui
from tests.test_live import FakePlayer


@pytest.mark.parametrize("name", ["main_window", "empty_window", "error_window"])
def test_compiles(name: str, caplog: pytest.LogCaptureFixture) -> None:
    """Without warnings either, which Slint logs."""
    caplog.set_level(logging.WARNING)
    load_ui(name)
    assert [r.getMessage() for r in caplog.records] == []


def test_the_window_is_made_without_pillow() -> None:
    """What loads covers is imported once the window is shown."""
    code = "import sys, roquette.ui.window; sys.exit('PIL' in sys.modules)"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=60)


class FakeLibrary:
    """The library service, as the window's live playlist uses it; the
    look-up of track 1 is slow."""

    def __init__(self) -> None:
        self.slow = asyncio.Event()
        # The release's cover file.
        self.cover: Path | None = None

    async def playlist_items(self, ids: Sequence[int]) -> list[PlaylistItem]:
        if list(ids) == [1]:
            await self.slow.wait()
        return [PlaylistItem(i, 3, 1, i, f"/m/{i}.flac".encode()) for i in ids]

    async def playlist_items_by_path(
        self, paths: Sequence[bytes]
    ) -> dict[bytes, PlaylistItem]:
        found = {}
        for path in paths:
            if path.startswith(b"/m/"):
                n = int(path[3:].split(b".")[0])
                found[path] = PlaylistItem(n, 3, 1, n, path)
        return found

    async def playables(self, ids: Sequence[int]) -> list[Playable]:
        return [
            Playable(i, 3, Path(f"/m/{i}.flac"), 60.0, ReplayGain(), text(i))
            for i in ids
        ]

    async def track_text(self, ids: Iterable[int]) -> dict[int, TrackText]:
        return {i: text(i) for i in ids}

    def track_text_now(self, ids: Iterable[int]) -> dict[int, TrackText] | None:
        return {i: text(i) for i in ids}

    async def release_text(self, ids: Iterable[int]) -> dict[int, ReleaseText]:
        return {i: ReleaseText("Album", "Artist", 1973, self.cover) for i in ids}

    def release_text_now(self, ids: Iterable[int]) -> dict[int, ReleaseText] | None:
        return {i: ReleaseText("Album", "Artist", 1973, self.cover) for i in ids}

    async def version_text(self, ids: Iterable[int]) -> dict[int, VersionText]:
        return self.version_text_now(ids)

    def version_text_now(self, ids: Iterable[int]) -> dict[int, VersionText]:
        return {
            i: VersionText(
                3, "Album", "", "", f"T{i}", "A", "FLAC", 16, 44100, 900_000, 60.0
            )
            for i in ids
        }

    def new_ratings(self, ids: Iterable[int]) -> dict[int, int]:
        return {}

    async def statistics(self, ids: Iterable[int]) -> dict[int, TrackStatistics]:
        return dict.fromkeys(ids, TrackStatistics())

    def statistics_now(self, ids: Iterable[int]) -> dict[int, TrackStatistics] | None:
        return dict.fromkeys(ids, TrackStatistics())


def text(n: int) -> TrackText:
    return TrackText(f"Track {n}", "Artist", "Album", "Artist", 1, n, 60.0)


@pytest.mark.parametrize("scheme", [None, "light", "dark"])
def test_error_window(scheme: str | None) -> None:
    """The error as a sentence, in the colour scheme asked for."""
    compiled = SimpleNamespace(
        ErrorWindow=lambda: SimpleNamespace(color_scheme_override="")
    )
    window = ui.error_window(compiled, "there's no beets library", scheme)
    assert window.message == "There's no beets library."
    assert window.color_scheme_override == (scheme or "")


def stub_window() -> SimpleNamespace:
    """A stand-in for the Slint window, with its globals."""
    return SimpleNamespace(
        window_width=0,
        window_height=0,
        scale_factor=1.0,
        Theme=SimpleNamespace(
            cover_size=160,
            cover_cell_height=222.0,
            shelf_title_height=42.0,
            page_cover_size=200,
            tree_cover_size=40,
            playlist_cover_size=36,
        ),
        TreeModule=SimpleNamespace(query="", reveal=0),
        BrowseModule=SimpleNamespace(
            query="", columns=1, visible_height=0.0, content_y=0.0
        ),
        ReleaseTracks=SimpleNamespace(reveal=0),
        PlaylistsModule=SimpleNamespace(
            naming=False, save_name="", notice="", can_edit=False, editing=False
        ),
        PlaylistTracks=SimpleNamespace(reveal=0, content_y=0.0, current=-1),
        Transport=SimpleNamespace(),
        Playlist=SimpleNamespace(reveal=0, centre=0),
        Autoscroll=SimpleNamespace(),
        AddToPlaylist=SimpleNamespace(
            possible=False, target=0, new=-1, other=-2, dialog="", current=-1, notice=""
        ),
    )


COMPILED = SimpleNamespace(
    MainWindow=stub_window,
    PlayState=Enum("PlayState", "stopped playing paused"),
)


def window_with_playlist(
    options: WindowOptions | None = None,
) -> tuple[ui.MainWindow, FakeLibrary, FakePlayer, Inbox]:
    """A window with a live playlist on the fake library, played by a
    stand-in for the engine; on the running event loop."""
    inbox = Inbox(asyncio.get_running_loop())
    window = ui.MainWindow(
        COMPILED, options or WindowOptions(), Stopwatch(False), inbox
    )
    library = FakeLibrary()
    player = FakePlayer()
    window.library = cast(Any, library)
    window.live = LivePlaylist(library)
    window.live.on_started = window._started
    window.live.on_changed = window._playlist_changed
    window.live.attach(player)
    window.transport.set_live(window.live)
    window.playlist.set_live(window.live, library)
    return window, library, player, inbox


async def settle(window: ui.MainWindow) -> None:
    """Wait until the window and its live playlist have done their work."""
    live = window.live
    assert live is not None
    async with asyncio.timeout(10):
        while (
            window._tasks
            or window.actions.busy
            or live._tasks
            or live._loading is not None
        ):
            await asyncio.sleep(0.001)


def test_the_latest_play_wins() -> None:
    """A look-up that finishes after a later one's doesn't replace it."""

    async def main() -> None:
        window, library, player, inbox = window_with_playlist()
        window.play([1])
        window.play([2])
        async with asyncio.timeout(10):
            while not player.played:
                await asyncio.sleep(0.01)
        library.slow.set()
        await settle(window)
        assert window.live is not None
        assert [e.item.id for e in window.live.playlist] == [2]
        assert [s.path for s, _, _ in player.played] == [Path("/m/2.flac")]
        inbox.close()

    asyncio.run(main())


def test_the_modules_that_follow_playback_get_what_is_heard() -> None:
    """A gapless track change is the playing context once it's shown, as
    in the transport bar; a change stopped before isn't."""
    from tests.test_live import GAIN
    from tests.test_transport import FakeEngine, source

    async def main() -> None:
        window, _, _, inbox = window_with_playlist()
        window.transport.attach(cast(Any, FakeEngine(delay=0.05)))
        host = window.host

        def playing() -> int | None:
            return host._playing.track if host._playing is not None else None

        window._started(source(1), GAIN)
        window._state_changed(State.PLAYING)
        assert playing() == 1
        window._started(source(2), GAIN)
        assert playing() == 1
        await asyncio.sleep(0.1)
        assert playing() == 2
        window._started(source(3), GAIN)
        window._state_changed(State.STOPPED)
        await asyncio.sleep(0.1)
        assert host._playing is None
        window.transport.close()
        inbox.close()

    asyncio.run(main())


def test_the_pane_shows_the_live_playlist() -> None:
    async def main() -> None:
        window, library, player, inbox = window_with_playlist()
        library.slow.set()
        window.actions.append([2, 3])
        window.actions.play_next([4])
        await settle(window)
        pane = window.playlist.pane
        assert pane is not None
        assert [pane.row(i).title for i in range(len(pane))] == [
            "Album",
            "Track 4",
            "Track 2",
            "Track 3",
        ]
        assert window.playlist.model.row_count() == 4
        assert window.window.Playlist.count == "3 tracks"
        # Playing: the marker moves once the now-playing display does.
        window.actions.append([5], play=0)
        await settle(window)
        assert pane.row(4).marker == Marker.STOPPED
        player.start(player.played[-1][0])
        window._state_changed(State.PLAYING)
        await settle(window)
        assert window.window.Transport.title == "Track 5"
        assert pane.row(4).marker == Marker.PLAYING
        window.transport._next()
        inbox.close()

    asyncio.run(main())


def test_an_empty_playlist_isnt_autoscrolled() -> None:
    """The measurement is over at once: the timer would wait for rows to
    scroll through forever."""

    async def main() -> None:
        window, _, _, inbox = window_with_playlist()
        finished: list[bool] = []
        window.on_autoscroll_finished = lambda: finished.append(True)
        window.start_autoscroll("playlist", 2000.0)
        assert finished == [True]
        assert not getattr(window.window.Autoscroll, "running", False)
        inbox.close()

    asyncio.run(main())


def test_the_live_playlist_is_kept(tmp_path: Path) -> None:
    path = tmp_path / "state" / "playlist.m3u8"
    m3u.write(path, [Saved(b"/m/7.flac", 7, current=True), Saved(b"/m/8.flac", 8)])

    async def main() -> None:
        options = WindowOptions(playlist_file=path)
        window, library, _, inbox = window_with_playlist(options)
        library.slow.set()
        await window.load_playlist()
        live = window.live
        assert live is not None
        assert [e.item.id for e in live.playlist] == [7, 8]
        assert live.current is live.playlist[0]
        assert window.playlist_file is not None
        window.playlist_file.delay = 0.0
        window.actions.append([9], pinned=True)
        await settle(window)
        window.close()
        inbox.close()

    asyncio.run(main())
    assert m3u.read(path) == [
        Saved(b"/m/7.flac", 7, current=True),
        Saved(b"/m/8.flac", 8),
        Saved(b"/m/9.flac", 9, pinned=True),
    ]


def test_tracks_added_while_the_playlist_is_read_are_kept(tmp_path: Path) -> None:
    """They're saved, not the playlist saved last time."""
    path = tmp_path / "playlist.m3u8"
    m3u.write(path, [Saved(b"/m/7.flac", 7)])

    async def main() -> None:
        window, library, _, inbox = window_with_playlist(
            WindowOptions(playlist_file=path)
        )
        library.slow.set()
        assert window.playlist_file is not None
        window.playlist_file.delay = 60.0
        window.actions.append([9])
        await settle(window)
        await window.load_playlist()
        live = window.live
        assert live is not None
        assert [e.item.id for e in live.playlist] == [9]
        window.close()
        inbox.close()

    asyncio.run(main())
    assert m3u.read(path) == [Saved(b"/m/9.flac", 9)]


def test_a_playlist_that_cant_be_read_isnt_saved_over(tmp_path: Path) -> None:
    path = tmp_path / "playlist.m3u8"
    path.mkdir()

    async def main() -> None:
        window, library, _, inbox = window_with_playlist(
            WindowOptions(playlist_file=path)
        )
        library.slow.set()
        await window.load_playlist()
        window.actions.append([9])
        await settle(window)
        window.close()
        inbox.close()

    asyncio.run(main())
    assert path.is_dir()


def test_the_ui_state_is_kept(tmp_path: Path) -> None:
    """The window starts as it was left, with the command line's module,
    repeat and shuffle, which are kept too."""
    path = tmp_path / "state.json"
    saved = UiState(0.125, "track", "tracks", "tree", 1000.0, 700.0, 150.0, 250.0)
    state.write(path, saved)

    async def main() -> None:
        options = WindowOptions(
            state=state.read(path),
            state_file=path,
            module="browse",
            shuffle="off",
            playlist_left=False,
        )
        window, _, _, inbox = window_with_playlist(options)
        w = window.window
        assert w.Transport.volume == pytest.approx(50)
        assert (w.initial_width, w.initial_height) == (1000.0, 700.0)
        assert (w.nav_width, w.playlist_width) == (150.0, 250.0)
        assert (w.module, w.module_id) == (1, "browse")
        assert not w.playlist_left
        # Shown: the window's size is its own.
        w.window_width, w.window_height = 1200, 900
        window.transport._volume_changed(100)
        assert window.engine is None
        window.close()
        inbox.close()

    asyncio.run(main())
    # The live playlist of `window_with_playlist` has its own repeat.
    assert state.read(path) == UiState(
        1.0, "off", "off", "browse", 1200.0, 900.0, 150.0, 250.0
    )


def test_an_unchanged_ui_state_isnt_written(tmp_path: Path) -> None:
    path = tmp_path / "state.json"

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        window = ui.MainWindow(
            COMPILED, WindowOptions(state_file=path), Stopwatch(False), inbox
        )
        # Not shown: the size stays unknown.
        assert window.ui_state() == UiState()
        window.close()
        inbox.close()

    asyncio.run(main())
    assert not path.exists()


def test_a_volume_above_the_controls_end_is_kept() -> None:
    """The control stops at 150 %; the factor saved is kept until it moves."""

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        options = WindowOptions(state=UiState(volume=5.0))
        window = ui.MainWindow(COMPILED, options, Stopwatch(False), inbox)
        assert window.window.Transport.volume == pytest.approx(150)
        assert window.ui_state().volume == 5.0
        window.transport.engine = cast(Any, SimpleNamespace(volume=1.0))
        window.transport._volume_changed(50)
        assert window.ui_state().volume == 0.125
        assert window.transport.engine.volume == 0.125
        window.transport.engine = None
        window.close()
        inbox.close()

    asyncio.run(main())


def test_a_playback_error_isnt_counted(capsys: pytest.CaptureFixture[str]) -> None:
    """The failed track is over, though it stays the current one until
    the next is audible; the next file failing leaves it alone."""
    from tests import test_live
    from tests.test_statistics import Tracked
    from tests.test_transport import FakeEngine

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        window = ui.MainWindow(COMPILED, WindowOptions(), Stopwatch(False), inbox)
        engine: Any = FakeEngine()
        engine.attach = lambda loop: None
        engine.close = lambda: None
        engine.sink_name = lambda: "none"
        live = LivePlaylist(test_live.FakeLibrary())
        live.on_started = window._started
        live.on_left = window._left
        window.live = live
        window.set_engine(engine)
        live.append([test_live.item(n) for n in (1, 2, 3)])

        async def play_for(seconds: float) -> tuple[Tracked, Any, Any]:
            """The first track (60 s), and the one opened after it."""
            tracked = Tracked()
            window.tracker = tracked.tracker
            live.play(live.playlist[0])
            await live.settle()
            source = test_live.playing(engine)
            engine.start(source)
            tracked.tracker.state_changed(State.PLAYING)
            tracked.wait(seconds)
            return tracked, source, live.next_source(source)

        def fail(source: Any, then: Any) -> None:
            engine.on_error(PlaybackError(source, Problem.DECODE, "broken", then))

        try:
            # Next, before what follows is audible.
            tracked, source, following = await play_for(10)
            fail(source, following)
            live.next()
            await live.settle()
            assert (tracked.plays, tracked.skips) == ([], [])
            # Just before it would count as played.
            tracked, source, following = await play_for(29)
            fail(source, following)
            tracked.wait(10)
            assert (tracked.plays, tracked.skips) == ([], [])
            # The next file fails, or the engine can't tell which.
            tracked, source, following = await play_for(29)
            fail(following, None)
            fail(None, None)
            tracked.wait(10)
            assert ([t for t, _ in tracked.plays], tracked.skips) == ([1], [])
            tracked, source, following = await play_for(10)
            fail(following, None)
            live.next()
            await live.settle()
            assert (tracked.plays, tracked.skips) == ([], [1])
        finally:
            window.close()
            inbox.close()

    asyncio.run(main())
    # Reported as before.
    assert capsys.readouterr().err.count("can't play") == 5


@pytest.mark.parametrize("statistics", [True, False])
def test_plays_and_skips_are_stored(
    library: Any, beets_dir: Path, monkeypatch: pytest.MonkeyPatch, statistics: bool
) -> None:
    """From the engine to the beets library, unless it's measured."""
    from roquette.library.config import read_config
    from roquette.library.service import LibraryService
    from roquette.queue import statistics as rules
    from tests import test_live
    from tests.test_library_ratings import fields
    from tests.test_library_service import writable
    from tests.test_transport import FakeEngine

    writable(beets_dir)
    names = ["Hey You", "The Thin Ice"]

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        options = WindowOptions(statistics=statistics)
        window = ui.MainWindow(COMPILED, options, Stopwatch(False), inbox)
        engine: Any = FakeEngine()
        engine.attach = lambda loop: None
        engine.close = lambda: None
        engine.sink_name = lambda: "none"
        try:
            await service.open()
            window.set_engine(engine)
            window.set_library(service, await service.collection())
            live = window.live
            assert live is not None
            window.play([library.items[name] for name in names])
            await settle(window)
            await live.settle()
            # Any time played makes a skip, then a play.
            monkeypatch.setattr(rules, "SKIP_AFTER", 0.0)
            engine.start(test_live.playing(engine))
            engine.on_state_changed(State.PLAYING)
            live.next()
            await live.settle()
            monkeypatch.setattr(rules, "PLAYED_SECONDS", 0.0)
            engine.start(test_live.playing(engine))
            await asyncio.sleep(0.05)
        finally:
            window.close()
            service.close()
            inbox.close()

    asyncio.run(main())
    counts = [
        {k: v for k, v in fields(library, name).items() if k.endswith("_count")}
        for name in names
    ]
    assert counts == (
        [{"skip_count": "1"}, {"play_count": "1"}] if statistics else [{}, {}]
    )


@pytest.mark.parametrize(
    ("statistics", "may_write"), [(True, False), (True, True), (False, True)]
)
def test_plays_are_scrobbled(
    library: Any,
    beets_dir: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    statistics: bool,
    may_write: bool,
) -> None:
    """From the engine to the service, though the library may be read-only
    (then only that), unless it's measured; a token refused shows in the
    window."""
    from roquette.library.config import read_config
    from roquette.library.service import LibraryService
    from roquette.queue import statistics as rules
    from roquette.scrobble import setup
    from roquette.scrobble.service import Refused
    from roquette.settings import ScrobblingSettings
    from tests import test_live
    from tests.test_library_ratings import fields
    from tests.test_library_service import writable
    from tests.test_scrobbler import FakeService
    from tests.test_transport import FakeEngine

    if may_write:
        writable(beets_dir)
    fake = FakeService()
    monkeypatch.setattr(setup, "services", lambda settings: [(fake, "listens-fake")])

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        options = WindowOptions(
            statistics=statistics,
            scrobbling=ScrobblingSettings(listenbrainz=True),
            scrobble_dir=tmp_path / "state",
        )
        window = ui.MainWindow(COMPILED, options, Stopwatch(False), inbox)
        engine: Any = FakeEngine()
        engine.attach = lambda loop: None
        engine.close = lambda: None
        engine.sink_name = lambda: "none"
        try:
            await service.open()
            window.set_engine(engine)
            window.set_library(service, await service.collection())
            assert (window.scrobbler is not None) is statistics
            live = window.live
            assert live is not None
            window.play([library.items[name] for name in ("Hey You", "Xtal")])
            await settle(window)
            await live.settle()
            monkeypatch.setattr(rules, "SKIP_AFTER", 0.0)
            monkeypatch.setattr(rules, "PLAYED_SECONDS", 0.05)
            engine.start(test_live.playing(engine))
            engine.on_state_changed(State.PLAYING)
            await asyncio.sleep(0.5)
            expected = ["Hey You"] if statistics else []
            assert (fake.playing, fake.taken) == (expected, expected)
            assert window.window.status.endswith("releases")
            # Played again, and skipped: that's no listen.
            monkeypatch.setattr(rules, "PLAYED_SECONDS", 100.0)
            engine.start(test_live.playing(engine))
            live.next()
            await live.settle()
            assert fake.taken == expected
            if window.scrobbler is not None:
                fake.errors = [Refused("doesn't accept the token")]
                window.scrobbler.played(library.items["Xtal"], 1.0)
                await asyncio.sleep(0.5)
                assert window.window.status.endswith(
                    "\nNot scrobbling: Fake doesn't accept the token"
                )
        finally:
            window.close()
            service.close()
            inbox.close()

    asyncio.run(main())
    stored = {k for k in fields(library, "Hey You") if k.endswith("_count")}
    counted = statistics and may_write
    assert stored == ({"play_count", "skip_count"} if counted else set())
    # What wasn't taken is there for the next start.
    left = tmp_path / "state" / "listens-fake.jsonl"
    assert left.exists() is statistics


def test_a_rating_shows_everywhere(library: Any, beets_dir: Path) -> None:
    """Given in the transport bar or the playlist, it's in both at once."""
    from roquette.library.config import read_config
    from roquette.library.service import LibraryService
    from tests import test_live
    from tests.test_library_service import writable
    from tests.test_transport import FakeEngine

    writable(beets_dir)

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        window = ui.MainWindow(COMPILED, WindowOptions(), Stopwatch(False), inbox)
        engine: Any = FakeEngine()
        engine.attach = lambda loop: None
        engine.close = lambda: None
        engine.sink_name = lambda: "none"
        try:
            await service.open()
            window.set_engine(engine)
            window.set_library(service, await service.collection())
            window.play([library.items["Hey You"]])
            await settle(window)
            engine.start(test_live.playing(engine))
            engine.on_state_changed(State.PLAYING)
            transport, playlist = window.window.Transport, window.window.Playlist
            pane = window.playlist.pane
            assert pane is not None
            assert (transport.rating, pane.row(0).rating) == (0, 0)
            transport.rate(8)
            assert (transport.rating, pane.row(0).rating) == (8, 8)
            playlist.rate_row(0, 3)
            assert (transport.rating, pane.row(0).rating) == (3, 3)
        finally:
            window.close()
            service.close()
            inbox.close()

    asyncio.run(main())


def test_the_window_with_the_library_and_the_engine(
    library: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    """As roquette starts: the library and the engine are attached once
    they're there; the library changes, a module is chosen, tracks are
    dropped on the playlist, the autoscroll runs."""
    import slint

    from roquette.library.config import read_config
    from roquette.library.service import LibraryService
    from roquette.ui.modules import DraggedLater, DraggedTracks
    from tests.test_transport import FakeEngine

    class Engine(FakeEngine):
        def attach(self, loop: asyncio.AbstractEventLoop) -> None:
            self.loop = loop

        def close(self) -> None:
            self.calls.append("close")

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        window = ui.MainWindow(COMPILED, WindowOptions(), Stopwatch(True), inbox)
        try:
            await service.open()
            engine = Engine()
            window.set_engine(cast(Any, engine))
            assert engine.loop is asyncio.get_running_loop()
            assert cast(Any, window.transport.engine) is engine
            window.set_library(service, await service.collection())
            live = window.live
            assert live is not None
            assert live.player is engine
            tracks = len(library.items)
            releases = len(library.albums)
            assert window.window.status == f"{tracks} tracks\n{releases} releases"
            assert window.host.current == "tree"
            window.set_collection(await service.collection())
            await settle(window)
            window._module_selected(1)
            assert (window.window.module, window.window.module_id) == (1, "browse")
            data = slint.DataTransfer()
            xtal = library.items["Xtal"]
            data.user_data = DraggedTracks((xtal,))
            window.playlist._dropped(data, 0, True)
            # Looked up when it's dropped; nothing if it's gone.
            data.user_data = DraggedLater(lambda: DraggedTracks((xtal,)))
            window.playlist._dropped(data, 0, True)
            data.user_data = DraggedLater(lambda: None)
            window.playlist._dropped(data, 0, True)
            # Anything else dropped is no track.
            window.playlist._dropped(slint.DataTransfer(), 0, True)
            await settle(window)
            assert [e.item.id for e in live.playlist] == [xtal, xtal]
            # What a query found: a whole release keeps its versions, a
            # track on its own is the best one's.
            items = library.items
            best = items["Wish You Were Here (single)"]
            album = [items["Have a Cigar"], items["Wish You Were Here (album)"]]
            window.play(album)
            await settle(window)
            assert [(e.item.id, e.pinned) for e in live.playlist] == [
                (n, True) for n in album
            ]
            window.play([xtal, items["Wish You Were Here (hits)"]])
            await settle(window)
            assert [(e.item.id, e.pinned) for e in live.playlist] == [
                (xtal, False),
                (best, False),
            ]
            # Saved from the pane's menu, in the Playlists module, which
            # says that there's no directory for them.
            window.playlist.view.act("save")
            assert window.host.current == "playlists"
            assert window.window.module_id == "playlists"
            assert "playlist_dir" in window.window.PlaylistsModule.message
            finished: list[bool] = []
            window.on_autoscroll_finished = lambda: finished.append(True)
            window.start_autoscroll("browse", 4000.0)
            autoscroll = window.window.Autoscroll
            assert (autoscroll.speed, autoscroll.running) == (4000.0, True)
            assert window.host.current == "browse"
            window._autoscroll_finished()
            assert finished == [True]
            # The playlist's pane, with the module as it is.
            window.start_autoscroll("playlist", 2000.0)
            assert autoscroll.playlist
            assert window.host.current == "browse"
            window._autoscroll_finished()
            assert window.playlist.measurements().startswith(
                "playlist rows read: 0 (0 empty) of 2,"
            )
            # The tree is expanded to scroll through all of it.
            window.start_autoscroll("tree", 4000.0)
            tree = getattr(window.host.shown, "tree", None)
            assert tree is not None
            # The release of two artists twice.
            # Four letters, five artists; the release of two artists twice.
            assert len(tree) == 9 + 10 + 2 + tracks + 1
            window.close()
            assert engine.calls[-1] == "close"
        finally:
            service.close()
            inbox.close()

    asyncio.run(main())
    notes = capsys.readouterr().err
    assert "roquette: autoscroll started (browse, 4000 px/s)" in notes
    assert "roquette: autoscroll over; browse cells read: 0" in notes


def test_the_modules_are_known_everywhere() -> None:
    """The registry's modules are the ones the UI state keeps and the
    command line takes."""
    from roquette.__main__ import parse_args
    from roquette.ui.modules import MODULES

    ids = tuple(entry.id for entry in MODULES)
    assert ids == state.MODULES
    for module in ids:
        args = parse_args(["--module", module, "--autoscroll", module])
        assert args.module == args.autoscroll == module
