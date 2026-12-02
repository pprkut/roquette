# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Wiring: S1's window, M2's engine and M3's live playlist on M1's
library layer, with M4's settings."""

import argparse
import asyncio
import dataclasses
import os
import shlex
import signal
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import TYPE_CHECKING

from roquette.library import LibraryError
from roquette.measure import Stopwatch
from roquette.settings import Settings, SettingsError
from roquette.threads import Inbox

if TYPE_CHECKING:
    from roquette.library.config import LibraryConfig
    from roquette.playback.engine import Engine
    from roquette.settings.state import UiState


def thumbnail_dir() -> Path:
    cache = os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache"
    return Path(cache) / "thumbnails"


def state_dir() -> Path:
    """roquette's in `$XDG_STATE_HOME` (docs/PLAN.md, "What lives where")."""
    state = os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state"
    return Path(state) / "roquette"


def read_ui_state(args: argparse.Namespace) -> tuple["UiState", Path | None]:
    """The UI state to start with, and its file, or None not to keep it:
    measured runs start from the defaults and leave the user's as it was."""
    from roquette.settings import state

    if args.measure or args.autoscroll is not None:
        return state.UiState(), None
    path = state_dir() / state.FILE_NAME
    return state.read(path), path


def with_arguments(settings: Settings, args: argparse.Namespace) -> Settings:
    """The settings, with the command line's over them for this run."""

    def given[T](value: T | None, setting: T) -> T:
        return setting if value is None else value

    audio = settings.audio
    output = audio.output if args.audio_sink is None else args.audio_sink.strip()
    audio = dataclasses.replace(
        audio,
        output=output or None,
        buffer=given(args.audio_buffer, audio.buffer),
        latency=given(args.audio_latency, audio.latency),
    )
    if audio.latency > audio.buffer:
        if args.audio_buffer is None and args.audio_latency is None:
            raise SettingsError(
                f"in the beets config, roquette.audio.latency ({audio.latency:g} ms)"
                f" can't be larger than roquette.audio.buffer ({audio.buffer:g} ms)"
            )
        raise SettingsError(
            f"the audio latency ({audio.latency:g} ms) can't be larger than"
            f" its buffer ({audio.buffer:g} ms)"
        )
    replaygain = settings.replaygain
    replaygain = dataclasses.replace(
        replaygain,
        mode=given(args.replaygain, replaygain.mode),
        source=given(args.replaygain_source, replaygain.source),
        preamp=given(args.preamp, replaygain.preamp),
    )
    return dataclasses.replace(settings, audio=audio, replaygain=replaygain)


def read_settings(args: argparse.Namespace) -> tuple["LibraryConfig", Settings]:
    """The beets config and roquette's settings in it (with the command
    line's); raises `LibraryError` or `SettingsError`. Imports beets."""
    from beets import config as beets_config

    from roquette.library import config
    from roquette.settings import read_settings, unknown_settings

    library = config.read_config(args.beets_config)
    section = beets_config["roquette"]
    # First: a typo may be why a setting is missing.
    for name in unknown_settings(section):
        print(f"roquette: unknown setting {name} ignored", file=sys.stderr)
    try:
        settings = read_settings(section)
    except SettingsError as error:
        raise SettingsError(f"in the beets config, {error}") from error
    return library, with_arguments(settings, args)


def make_engine(settings: Settings) -> "Engine":
    """Load GStreamer and create the engine; blocking, for a worker thread."""
    from roquette.playback.engine import Engine

    audio = settings.audio
    return Engine(
        audio.output,
        preamp=settings.replaygain.preamp,
        buffer_time=audio.buffer / 1000,
        latency_time=audio.latency / 1000,
    )


def list_outputs() -> int:
    """Print the outputs, each as the setting and the option that pick it."""
    from roquette.playback.outputs import list_outputs

    outputs = list_outputs()
    if not outputs:
        print("No audio outputs found.")
        return 0
    for output in outputs:
        default = " (default)" if output.default else ""
        # A YAML string in single quotes, inside which they're doubled.
        setting = "'" + output.sink.replace("'", "''") + "'"
        print(
            f"{output.name}{default}\n"
            f"    output: {setting}\n"
            f"    --audio-sink {shlex.quote(output.sink)}"
        )
    print(
        "\nAn output: line goes in the audio: part of the beets config's"
        " roquette: section."
    )
    return 0


def run(args: argparse.Namespace) -> int:
    if args.list_outputs:
        return list_outputs()
    stopwatch = Stopwatch(args.measure)
    # Before Slint is imported, as the renderer is a setting.
    try:
        library_config, settings = read_settings(args)
    except (LibraryError, SettingsError) as error:
        print(f"roquette: {error}", file=sys.stderr)
        return 1
    stopwatch.mark("config read")
    # SLINT_BACKEND overrides the setting (scripts/measure.sh).
    os.environ.setdefault("SLINT_BACKEND", f"winit-{settings.ui.renderer}")
    stopwatch.note(f"Slint backend: {os.environ['SLINT_BACKEND']}")
    import slint

    from roquette import APP_ID
    from roquette.library.query import QueryError
    from roquette.library.service import LibraryService
    from roquette.ui import window as ui

    stopwatch.mark("imports done")
    # The desktop finds the .desktop file, and its icon, by it.
    slint.set_xdg_app_id(APP_ID)

    if args.floor:
        # Python, beets, Slint and GStreamer loaded, an empty window.
        from roquette.library import database

        try:
            reader = database.open_reader(library_config)
        except LibraryError as error:
            print(f"roquette: {error}", file=sys.stderr)
            return 1
        engine = make_engine(settings)
        stopwatch.mark("library and gstreamer loaded")
        empty = ui.load_ui("empty_window").EmptyWindow()
        empty.show()
        stopwatch.mark("window created")

        async def floor() -> None:
            stopwatch.mark("event loop running")

        slint.run_event_loop(floor())
        engine.close()
        del reader
        return 0

    compiled = ui.load_ui()
    stopwatch.mark("ui compiled")
    ui_state, state_file = read_ui_state(args)
    options = ui.WindowOptions(
        state=ui_state,
        state_file=state_file,
        playlist_left=settings.ui.playlist_side == "left",
        module=args.module,
        repeat=args.repeat,
        shuffle=args.shuffle,
        scale=args.scale,
        color_scheme=args.color_scheme,
        thumbnails=None if args.no_thumbnails else thumbnail_dir(),
        cover_cache_bytes=args.cover_cache << 20,
        replaygain=settings.replaygain.mode,
        replaygain_source=settings.replaygain.source,
        playlist_file=state_dir() / "playlist.m3u8",
    )
    window: ui.MainWindow | None = None
    library: LibraryService | None = None
    # GStreamer is loaded here, once the library is shown; then it
    # decodes the now-playing cover.
    pool = ThreadPoolExecutor(1, "roquette worker")
    status = 0

    async def main() -> None:
        nonlocal window, library, status
        stopwatch.mark("event loop running")
        loop = asyncio.get_running_loop()
        # As at the end of a desktop session: quit as the window's closed,
        # with the live playlist and the UI state kept.
        loop.add_signal_handler(signal.SIGTERM, slint.quit_event_loop)
        inbox = Inbox(loop)
        window = ui.MainWindow(compiled, options, stopwatch, inbox, pool)
        window.show()
        stopwatch.mark("window created")
        library = LibraryService(inbox, library_config)
        try:
            opened = await library.open()
        except LibraryError as error:
            print(f"roquette: {error}", file=sys.stderr)
            status = 1
            slint.quit_event_loop()
            return
        mode = "writable" if opened.writable else "read-only"
        stopwatch.note(
            f"beets library {opened.database} ({mode}),"
            f" plugins: {' '.join(library.plugins) or 'none'}"
        )
        stopwatch.mark("library opened")
        collection = await library.collection()
        window.set_library(library, collection)
        playlist = asyncio.ensure_future(window.load_playlist())
        # GStreamer is loaded once the window is filled: loading it on
        # its thread meanwhile slowed the library's down (GIL).
        gstreamer = asyncio.ensure_future(
            inbox.run(pool, lambda: make_engine(settings))
        )
        index = collection.index
        stopwatch.mark(
            f"library loaded ({len(index.tracks)} tracks, "
            f"{len(index.releases)} releases)"
        )
        try:
            library.watch(lambda: reload.start())
        except OSError as error:
            # Without inotify (used up, or a filesystem without it), the
            # rest works; changes by other programs show after a restart.
            print(
                f"roquette: not watching the beets library for changes: {error}",
                file=sys.stderr,
            )
        await playlist
        window.set_engine(await gstreamer)
        stopwatch.mark("gstreamer loaded")
        if args.play:
            try:
                ids = await library.query(args.play)
            except QueryError as error:
                print(f"roquette: --play: {error}", file=sys.stderr)
                status = 1
                slint.quit_event_loop()
                return
            window.play(ids)
        if args.autoscroll:

            def finished() -> None:
                loop.call_later(args.autoscroll_settle, slint.quit_event_loop)

            window.on_autoscroll_finished = finished
            window.start_autoscroll(args.autoscroll, args.autoscroll_speed)

    class Reload:
        """Reloads the index after outside changes, one load at a time."""

        def __init__(self) -> None:
            self.task: asyncio.Task[None] | None = None
            self.again = False

        def start(self) -> None:
            if self.task is not None:
                self.again = True
                return
            self.task = asyncio.get_running_loop().create_task(self.run())

        async def run(self) -> None:
            try:
                while True:
                    self.again = False
                    assert library is not None and window is not None
                    collection = await library.collection()
                    window.set_collection(collection)
                    stopwatch.note(
                        f"library changed ({len(collection.index.tracks)} tracks)"
                    )
                    if not self.again:
                        return
            finally:
                self.task = None

    reload = Reload()

    try:
        slint.run_event_loop(main())
    finally:
        if window is not None:
            window.close()
        if library is not None:
            library.close()
        pool.shutdown(wait=False, cancel_futures=True)
    return status
