# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The transport bar's controls, with stand-ins for the Slint window and
the engine."""

import asyncio
import sqlite3
from collections.abc import Callable, Coroutine, Iterable
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from roquette.library.index import Playable, TrackText
from roquette.playback.gain import ReplayGain
from roquette.playback.source import PlaybackError, Problem, Source, State
from roquette.queue.live import LivePlaylist, QueuedSource
from roquette.queue.playlist import Repeat, Shuffle
from roquette.threads import Inbox
from roquette.ui.transport import TransportControls
from tests.test_live import GAIN, FakeLibrary, FakePlayer

PlayState = Enum("PlayState", "stopped playing paused")


class FakeEngine(FakePlayer):
    """The engine as the transport bar uses it, too."""

    def __init__(self, delay: float = 0.0) -> None:
        super().__init__()
        self.delay = delay
        self.volume = 1.0
        self.current: Source | None = None
        # Track changes follow gapless unless a test says otherwise.
        self.followed = True

    def output_delay(self) -> float:
        return self.delay


def source(n: int) -> QueuedSource:
    text = TrackText(f"Track {n}", "Artist", "Album", "Artist", 1, n, 60.0)
    playable = Playable(n, 0, Path(f"/m/{n}.flac"), 60.0, ReplayGain(), text)
    return QueuedSource(playable.path, length=60.0, playable=playable)


type Scenario = Callable[
    [TransportControls, FakeEngine, LivePlaylist], Coroutine[Any, Any, None]
]


def run(scenario: Scenario, delay: float = 0.0, volume: float = 1.0) -> None:
    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        window = SimpleNamespace(Transport=SimpleNamespace(), scale_factor=1.0)
        controls = TransportControls(window, PlayState, inbox, volume=volume)
        engine = FakeEngine(delay)
        live = LivePlaylist(FakeLibrary())
        live.attach(engine)
        # As the window does.
        live.on_changed = controls.playlist_changed
        controls.attach(cast(Any, engine))
        controls.set_live(live)
        try:
            await asyncio.wait_for(scenario(controls, engine, live), 10)
        finally:
            controls.close()
            live.close()
            inbox.close()

    asyncio.run(main())


def test_now_playing() -> None:
    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        assert (view.title, view.duration_text, view.level_text) == ("", "0:00", "")
        assert view.volume_text == "100 %"
        controls.started(source(1), GAIN)
        assert (view.title, view.artist) == ("Track 1", "Artist · Album")
        assert (view.duration, view.duration_text) == (60.0, "1:00")
        assert view.level_text.startswith("track ")
        controls.state_changed(State.PLAYING)
        assert view.state is PlayState.playing
        engine.at = 12.5
        controls.state_changed(State.PAUSED)
        # (A list: mypy takes the check above for the type of view.state.)
        assert [view.state] == [PlayState.paused]
        assert view.position_text == "0:12"
        controls.state_changed(State.STOPPED)
        assert (view.title, view.position, view.level_text) == ("", 0.0, "")

    run(scenario)


def test_a_track_change_is_shown_once_its_heard() -> None:
    """While playing, after the sink's buffer; at once when nothing plays."""

    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        shown: list[str] = []
        controls.on_shown = lambda s: shown.append(s.path.name)
        controls.started(source(1), GAIN)
        assert view.title == "Track 1"
        controls.state_changed(State.PLAYING)
        controls.started(source(2), GAIN)
        assert view.title == "Track 1"
        await asyncio.sleep(0.1)
        assert view.title == "Track 2"
        assert shown == ["1.flac", "2.flac"]
        # Stopped meanwhile, the change isn't shown.
        controls.started(source(3), GAIN)
        controls.state_changed(State.STOPPED)
        await asyncio.sleep(0.1)
        assert view.title == ""
        assert shown == ["1.flac", "2.flac"]

    run(scenario, delay=0.05)


def test_a_track_change_waiting_waits_while_paused_and_not_for_a_seek() -> None:
    """Paused, the rest of the track before stays in the sink's buffer; a
    seek flushes it."""

    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        controls.started(source(1), GAIN)
        controls.state_changed(State.PLAYING)
        controls.started(source(2), GAIN)
        controls.state_changed(State.PAUSED)
        await asyncio.sleep(0.1)
        assert view.title == "Track 1"
        controls.state_changed(State.PLAYING)
        assert view.title == "Track 1"
        await asyncio.sleep(0.1)
        assert view.title == "Track 2"
        controls.started(source(3), GAIN)
        engine.current = source(3)
        # Shown before the seek, which MPRIS tells of in the track shown.
        seeking: list[str] = []
        seek = engine.seek

        def seek_seen(seconds: float) -> None:
            seeking.append(view.title)
            seek(seconds)

        engine.seek = seek_seen  # type: ignore[method-assign]
        view.seek(30.0)
        assert seeking == ["Track 3"]
        assert view.title == "Track 3"
        assert view.position == 30.0
        await asyncio.sleep(0.1)
        assert view.title == "Track 3"

    run(scenario, delay=0.05)


def test_the_position_while_a_track_change_waits() -> None:
    """The engine's is the next track's: the track shown ends as the
    delay does."""

    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        assert controls.position() == 0.0
        controls.started(source(1), GAIN)
        controls.state_changed(State.PLAYING)
        engine.at = 59.0
        assert controls.position() == 59.0
        controls.started(source(2), GAIN)
        engine.at = 0.5
        assert 59.0 <= controls.position() <= 59.01
        await asyncio.sleep(0.5)
        controls.state_changed(State.PAUSED)
        assert 59.5 <= controls.position() <= 59.6
        await asyncio.sleep(0.2)
        assert 59.5 <= controls.position() <= 59.6
        controls.state_changed(State.PLAYING)
        await asyncio.sleep(0.6)
        assert controls.view.title == "Track 2"
        assert controls.position() == 0.5

    run(scenario, delay=1.0)


def test_a_track_change_that_flushes_is_shown_at_once() -> None:
    """Next, Previous or a click start the track anew: heard at once."""

    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        controls.started(source(1), GAIN)
        controls.state_changed(State.PLAYING)
        engine.followed = False
        controls.started(source(2), GAIN)
        assert view.title == "Track 2"

    run(scenario, delay=10.0)


def test_the_controls() -> None:
    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        view.set_repeat("track")
        assert live.repeat is Repeat.TRACK
        assert view.repeat == "track"
        view.set_shuffle("releases")
        assert live.shuffle is Shuffle.RELEASES
        assert view.shuffle == "releases"
        view.set_stop_after(True)
        assert live.stop_after and view.stop_after
        view.stop()
        assert not live.stop_after and not view.stop_after
        assert engine.calls[-1] == "stop"
        # Nothing plays: a seek does nothing.
        view.seek(10.0)
        assert engine.calls[-1] == "stop"
        engine.current = source(1)
        view.seek(10.0)
        assert engine.calls[-1] == "seek 10.0"
        assert view.position_text == "0:10"
        # With nothing in the playlist, these do nothing.
        for control in (view.play_pause, view.previous, view.next):
            control()
        assert engine.calls[-1] == "seek 10.0"

    run(scenario)


def test_the_controls_before_the_live_playlist() -> None:
    """Made with the window, before the library is loaded."""

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        window = SimpleNamespace(Transport=SimpleNamespace(), scale_factor=1.0)
        controls = TransportControls(window, PlayState, inbox)
        view = controls.view
        controls.playlist_changed()
        for control in (
            view.play_pause,
            view.stop,
            view.previous,
            view.next,
            lambda: view.seek(1.0),
            lambda: view.set_stop_after(True),
            lambda: view.set_repeat("track"),
            lambda: view.set_shuffle("tracks"),
        ):
            control()
        assert not hasattr(view, "repeat")
        # Something without a track to show isn't shown.
        controls.started(QueuedSource(Path("/m/x.flac")), GAIN)
        assert view.title == ""
        controls.close()
        inbox.close()

    asyncio.run(main())


def test_a_playback_error_is_reported(capsys: pytest.CaptureFixture[str]) -> None:
    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        missing = source(1)
        controls.error(PlaybackError(missing, Problem.MISSING, "not found", source(2)))
        controls.error(PlaybackError(None, Problem.UNSUPPORTED, "no decoder"))

    run(scenario)
    assert capsys.readouterr().err.splitlines() == [
        "roquette: can't play /m/1.flac (missing: not found); skipped",
        "roquette: can't play ? (unsupported: no decoder); stopped",
    ]


def test_the_position_ticks_while_playing() -> None:
    """Shortly after each second; not while a track change waits."""

    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        controls.started(source(1), GAIN)
        engine.at = 0.5
        controls.state_changed(State.PLAYING)
        await asyncio.sleep(0.01)
        assert view.position == 0.5
        engine.at = 1.25
        await asyncio.sleep(0.6)
        assert view.position == 1.25
        controls.started(source(2), GAIN)
        engine.at = 61.0
        await asyncio.sleep(1.1)
        # The change waits: neither track's position is shown meanwhile.
        assert view.position == 1.25
        controls.state_changed(State.PAUSED)

    run(scenario, delay=10.0)


def test_the_cover_of_the_track_playing(tmp_path: Path) -> None:
    """Decoded off the event loop at the size it's shown at; a cover that
    arrives after the next release's was asked for isn't shown."""
    from concurrent.futures import ThreadPoolExecutor

    from PIL import Image

    from roquette.library.index import ReleaseText

    cover = tmp_path / "cover.png"
    Image.new("RGB", (300, 200), "blue").save(cover)
    covers_of = {7: cover, 8: None}

    async def release_text(ids: list[int]) -> dict[int, ReleaseText]:
        return {i: ReleaseText("Album", "Artist", 2026, covers_of[i]) for i in ids}

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        window = SimpleNamespace(Transport=SimpleNamespace(), scale_factor=2.0)
        with ThreadPoolExecutor(1) as covers:
            controls = TransportControls(window, PlayState, inbox, covers=covers)
            view = controls.view
            # Without a reader, none.
            controls._show_cover(7)
            assert not view.has_cover and not controls._tasks
            controls._cover_for = None
            controls.release_text = release_text
            controls._show_cover(7)
            [task] = controls._tasks
            await task
            assert view.has_cover
            assert (view.cover.width, view.cover.height) == (96, 64)
            # Its file, for MPRIS, while a track is shown.
            assert controls.cover is None
            controls._playing = source(1)
            assert controls.cover == cover
            controls._playing = None
            # The same release again: nothing to do.
            controls._show_cover(7)
            assert not controls._tasks
            # A release without a cover.
            controls._show_cover(8)
            await asyncio.gather(*controls._tasks)
            assert not view.has_cover
            # Overtaken by the next release.
            controls._show_cover(7)
            [task] = controls._tasks
            controls._show_cover(0)
            await task
            assert not view.has_cover
            # Closed while it loads.
            controls._show_cover(7)
            [task] = controls._tasks
            controls.close()
            with pytest.raises(asyncio.CancelledError):
                await task
        inbox.close()

    asyncio.run(main())


def test_the_volume() -> None:
    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        changed: list[float] = []
        controls.on_volume_changed = lambda: changed.append(controls.volume)
        assert view.volume == pytest.approx(50)
        assert controls.saved == 0.125
        view.volume_changed(150)
        assert engine.volume == 3.375
        assert changed == [3.375]
        assert view.volume_text == "150 %"
        assert controls.saved == 3.375

    run(scenario, volume=0.125)


def test_a_cover_that_cant_be_had_isnt_shown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A broken image is no cover; a release whose text can't be read
    (a locked database, mostly) is tried again."""
    from concurrent.futures import ThreadPoolExecutor

    from roquette import covers as cover_files
    from roquette.library.index import ReleaseText

    def broken_image(path: Path, size: int, thumbnails: Path | None) -> None:
        # Not an OSError, as Pillow's DecompressionBombError isn't.
        raise ValueError("broken")

    monkeypatch.setattr(cover_files, "load_cover", broken_image)
    broken = tmp_path / "cover.jpg"
    # What the reads of the release's text raise, in turn; then it's read.
    failures: list[Exception] = [
        sqlite3.OperationalError("database is locked"),
        RuntimeError("the worker's library isn't open"),
    ]
    reads: list[int] = []

    async def release_text(ids: list[int]) -> dict[int, ReleaseText]:
        reads.extend(ids)
        if failures:
            raise failures.pop(0)
        return {i: ReleaseText("Album", "Artist", 2026, broken) for i in ids}

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        window = SimpleNamespace(Transport=SimpleNamespace(), scale_factor=1.0)
        with ThreadPoolExecutor(1) as covers:
            controls = TransportControls(window, PlayState, inbox, covers=covers)
            controls.release_text = release_text
            for _ in range(3):
                controls._show_cover(7)
                [task] = controls._tasks
                async with asyncio.timeout(10):
                    await task
                assert not controls.view.has_cover
            assert reads == [7, 7, 7]
            # Read, so not again: the broken image is no cover.
            controls._show_cover(7)
            assert not controls._tasks
            controls.close()
        inbox.close()

    asyncio.run(main())


def test_set_volume() -> None:
    """From MPRIS: the control moves, within its range."""

    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        changed: list[None] = []
        controls.on_changed = lambda: changed.append(None)
        controls.set_volume(50)
        assert view.volume == 50 and engine.volume == 0.125
        assert view.volume_text == "50 %" and controls.saved == 0.125
        controls.set_volume(500)
        assert view.volume == 150
        controls.set_volume(-1)
        assert view.volume == 0 and engine.volume == 0
        assert len(changed) == 3

    run(scenario)


def test_what_mpris_is_told() -> None:
    """The bridge's state follows what the transport bar shows, and its
    controls act as the transport bar's."""
    from roquette.library.index import PlaylistItem
    from roquette.mpris.model import PlayerState
    from roquette.ui.mpris import MprisBridge

    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        raised: list[None] = []
        window = SimpleNamespace(
            transport=controls,
            live=live,
            engine=engine,
            activate=lambda: raised.append(None),
        )
        bridge = MprisBridge(cast(Any, window))
        states: list[PlayerState] = []
        controls.on_changed = lambda: states.append(bridge.state())
        assert bridge.state() == PlayerState()
        assert bridge.position() == 0.0

        live.on_changed = controls.playlist_changed
        live.append([PlaylistItem(n, 0, 0, 0, f"/m/{n}.flac".encode()) for n in (1, 2)])
        assert states[-1].entries
        engine.current = source(1)
        engine.target = State.PLAYING
        controls.started(source(1), GAIN)
        controls.state_changed(State.PLAYING)
        state = states[-1]
        assert state.status == "Playing" and state.volume == 1.0
        assert state.track is not None
        assert (state.track.id, state.track.title, state.track.length) == (
            1,
            "Track 1",
            60.0,
        )
        engine.at = 7.5
        assert bridge.position() == 7.5

        bridge.set_repeat("playlist")
        bridge.set_shuffle("releases")
        assert (states[-1].repeat, states[-1].shuffle) == ("playlist", "releases")
        assert live.repeat is Repeat.PLAYLIST and live.shuffle is Shuffle.RELEASES
        bridge.set_volume(1.2)
        assert states[-1].volume == 1.2
        bridge.raise_window()
        assert raised == [None]

        bridge.seek_to(20.0)
        assert engine.calls[-1] == "seek 20.0"
        bridge.pause()
        bridge.play()
        bridge.play_pause()
        bridge.stop()
        assert engine.calls[-4:] == ["pause", "resume", "pause", "stop"]
        controls.state_changed(State.STOPPED)
        assert states[-1].status == "Stopped" and states[-1].track is None

    run(scenario)


class FakeRatings:
    """The library's ratings, as the views use them."""

    def __init__(self, **ratings: int) -> None:
        self.stored = {int(k[1:]): v for k, v in ratings.items()}
        self.writable = True
        # Another program holds a lock.
        self.locked = False
        self.fail = False
        self.on_rated: Callable[[list[int]], None] | None = None

    async def ratings(self, ids: Iterable[int]) -> dict[int, int]:
        await asyncio.sleep(0)
        if self.fail:
            raise sqlite3.OperationalError("database is locked")
        return {i: self.stored.get(i, 0) for i in ids}

    def ratings_now(self, ids: Iterable[int]) -> dict[int, int] | None:
        return None if self.locked else {i: self.stored.get(i, 0) for i in ids}

    def rate(self, ids: Iterable[int], rating: int) -> None:
        rated = list(ids)
        self.stored |= dict.fromkeys(rated, rating)
        if self.on_rated is not None:
            self.on_rated(rated)


def test_rating() -> None:
    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        view = controls.view
        ratings = FakeRatings(t1=7)
        ratings.on_rated = controls.rated
        controls.set_ratings(ratings)
        changed: list[int] = []
        controls.on_changed = lambda: changed.append(controls.rating)
        # Nothing plays: nothing to rate.
        assert (view.rating, view.can_rate) == (0, False)
        view.rate(5)
        assert ratings.stored == {1: 7}
        controls.started(source(1), GAIN)
        assert (view.rating, view.can_rate) == (7, True)
        changed.clear()
        view.rate(0)
        assert (ratings.stored, view.rating, changed) == ({1: 0}, 0, [0])
        # Another track's.
        ratings.rate([2], 9)
        assert (view.rating, changed) == (0, [0])
        controls.started(source(2), GAIN)
        assert view.rating == 9
        # Changed by another program.
        ratings.stored[2] = 4
        controls.library_changed()
        assert view.rating == 4
        ratings.writable = False
        controls.started(source(1), GAIN)
        assert view.can_rate is False
        view.rate(5)
        assert ratings.stored[1] == 0
        controls.state_changed(State.STOPPED)
        assert (view.rating, view.can_rate) == (0, False)

    run(scenario)


def test_rating_while_the_library_is_locked() -> None:
    async def scenario(
        controls: TransportControls, engine: FakeEngine, live: LivePlaylist
    ) -> None:
        ratings = FakeRatings(t1=7, t2=3)
        ratings.locked = True
        controls.set_ratings(ratings)
        controls.started(source(1), GAIN)
        # The first one's arrives too late.
        controls.started(source(2), GAIN)
        assert controls.view.rating == 0
        await asyncio.sleep(0.01)
        assert controls.view.rating == 3
        # Read again for the same track, its rating stays until then.
        ratings.stored[2] = 8
        controls.library_changed()
        assert (controls.rating, controls.view.rating) == (3, 3)
        await asyncio.sleep(0.01)
        assert (controls.rating, controls.view.rating) == (8, 8)
        # And if it can't be read.
        ratings.fail = True
        controls.library_changed()
        await asyncio.sleep(0.01)
        assert (controls.rating, controls.view.rating) == (8, 8)
        # Another track doesn't get it.
        controls.started(source(1), GAIN)
        await asyncio.sleep(0.01)
        assert (controls.rating, controls.view.rating) == (0, 0)

    run(scenario)
