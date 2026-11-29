# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The transport bar's controls, with stand-ins for the Slint window and
the engine."""

import asyncio
from collections.abc import Callable, Coroutine
from enum import Enum
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

from roquette.library.index import Playable, TrackText
from roquette.playback.gain import ReplayGain
from roquette.playback.source import Source, State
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
        view.seek(30.0)
        assert view.title == "Track 3"
        assert view.position == 30.0
        await asyncio.sleep(0.1)
        assert view.title == "Track 3"

    run(scenario, delay=0.05)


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

    run(scenario)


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
    import sqlite3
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
