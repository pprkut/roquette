# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The main window: the layout, navigation between the modules (through
the module host), the live playlist's pane and the transport bar."""

import asyncio
import dataclasses
import sqlite3
import sys
import time
from collections.abc import Callable, Coroutine, Sequence
from concurrent.futures import Executor
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import slint

from roquette import __version__
from roquette.library import LibraryError
from roquette.library.service import Collection, LibraryService
from roquette.measure import Stopwatch
from roquette.modules.host import Context, ModuleHost
from roquette.playback.gain import AppliedGain
from roquette.playback.source import PlaybackError, State
from roquette.queue.actions import PlaylistActions
from roquette.queue.live import LivePlaylist, QueuedSource
from roquette.queue.m3u import PlaylistFile
from roquette.queue.playlist import Repeat, Shuffle
from roquette.queue.statistics import PlayTracker
from roquette.saving import StateThread
from roquette.settings import ScrobblingSettings
from roquette.settings.state import StateFile, UiState
from roquette.threads import Inbox
from roquette.ui import about, modules
from roquette.ui.add_to_playlist import AddToPlaylist
from roquette.ui.checked import checked
from roquette.ui.modules import ModuleUi
from roquette.ui.mpris import MprisBridge
from roquette.ui.playlist import PlaylistView
from roquette.ui.transport import TransportControls

if TYPE_CHECKING:
    # Imports GStreamer; the engine is made on a worker thread.
    from roquette.playback.engine import Engine
    from roquette.scrobble.scrobbler import Scrobbler

UI_DIR = Path(__file__).resolve().parent


def load_ui(name: str = "main_window") -> SimpleNamespace:
    return slint.load_file(UI_DIR / f"{name}.slint")


def sentence(message: str) -> str:
    """An error's message, which follows "roquette: " on stderr, on its own."""
    message = message[:1].upper() + message[1:]
    return message if message.endswith((".", "!", "?")) else f"{message}."


def error_window(
    ui: SimpleNamespace, message: str, color_scheme: str | None = None
) -> Any:
    """The window for an error before there's a main window, to be shown."""
    window = checked(ui.ErrorWindow())
    if color_scheme:
        window.color_scheme_override = color_scheme
    window.message = sentence(message)
    window.quit = slint.quit_event_loop
    return window


@dataclass(frozen=True, slots=True)
class WindowOptions:
    # The UI state of the last time (`roquette.settings.state`), and
    # where it's kept, or None not to keep it.
    state: UiState = dataclasses.field(default_factory=UiState)
    state_file: Path | None = None
    # The module shown, repeat and shuffle, as `Repeat` and `Shuffle`
    # have them, over the state's; kept as if changed in the window.
    module: str | None = None
    repeat: str | None = None
    shuffle: str | None = None
    # The live playlist on the left, navigation on the right, or the
    # other way round (roquette.ui.playlist_side).
    playlist_left: bool = True
    # Repeats the library this many times in the views.
    scale: int = 1
    color_scheme: str | None = None
    # The shared thumbnail cache, or None to decode every cover itself.
    thumbnails: Path | None = None
    cover_cache_bytes: int = 32 << 20
    # ReplayGain: "auto", "track", "album" or "off"; from "beets" or "tags".
    replaygain: str = "auto"
    replaygain_source: str = "beets"
    # Where the live playlist is kept, or None not to keep it.
    playlist_file: Path | None = None
    # Count plays and skips, if the library may be written to, and
    # scrobble; measured runs don't.
    statistics: bool = True
    scrobbling: ScrobblingSettings = dataclasses.field(
        default_factory=ScrobblingSettings
    )
    # Where the listens to be sent are kept, or None not to scrobble.
    scrobble_dir: Path | None = None


class MainWindow:
    def __init__(
        self,
        ui: SimpleNamespace,
        options: WindowOptions,
        stopwatch: Stopwatch,
        inbox: Inbox,
        executor: Executor | None = None,
    ) -> None:
        """`executor` runs small blocking jobs: the now-playing cover."""
        self.options = options
        self.inbox = inbox
        self.stopwatch = stopwatch
        self.window: Any = checked(ui.MainWindow())
        w = self.window
        if options.color_scheme:
            w.color_scheme_override = options.color_scheme
        w.playlist_left = options.playlist_left
        state = dataclasses.replace(
            options.state,
            **{
                name: value
                for name in ("module", "repeat", "shuffle")
                if (value := getattr(options, name)) is not None
            },
        )
        # Until the live playlist has them.
        self._repeat, self._shuffle = state.repeat, state.shuffle
        if state.window_width is not None and state.window_height is not None:
            w.initial_width = state.window_width
            w.initial_height = state.window_height
        w.nav_width = state.navigation_width
        w.playlist_width = state.playlist_width

        # Set once loaded: the engine (on its own a little after the
        # library), the library and the live playlist on it.
        self.engine: Engine | None = None
        self.library: LibraryService | None = None
        self.collection: Collection | None = None
        self.live: LivePlaylist | None = None
        # Counts plays and skips, if they're kept or scrobbled.
        self.tracker: PlayTracker | None = None
        self.scrobbler: Scrobbler | None = None
        self._tasks: set[asyncio.Task[Any]] = set()

        self.actions = PlaylistActions(lambda: self.library, lambda: self.live)
        self.adder = AddToPlaylist(
            w, lambda: self.live.versions if self.live is not None else {}
        )
        self.host = ModuleHost(
            modules.infos(
                ModuleUi(
                    w,
                    inbox,
                    stopwatch,
                    options.scale,
                    options.thumbnails,
                    options.cover_cache_bytes,
                )
            ),
            self.actions,
            self.adder.add_tracks,
        )
        self.host.show(state.module)
        w.modules = slint.ListModel([info.title for info in self.host.infos])
        self._show_module()

        self.transport = TransportControls(
            w,
            ui.PlayState,
            inbox,
            volume=state.volume,
            thumbnails=options.thumbnails,
            covers=executor,
            on_volume_changed=self._save_state,
        )
        self.transport.on_shown = self._shown
        # The player on the session bus, once started (`start_mpris`).
        self.mpris = MprisBridge(self)
        self.transport.on_changed = self.mpris.changed

        self.playlist = PlaylistView(w, self.actions, inbox, options.thumbnails)
        self.playlist.on_save = self._save_playlist
        self.playlist.on_add = self.adder.add_files

        # The live playlist's file and the UI state's are written on it.
        self._state_thread = StateThread()
        self.playlist_file = (
            PlaylistFile(options.playlist_file, inbox, thread=self._state_thread)
            if options.playlist_file is not None
            else None
        )
        self.state_file = (
            StateFile(
                options.state_file, inbox, options.state, thread=self._state_thread
            )
            if options.state_file is not None
            else None
        )
        # The live playlist is saved once the saved one is restored.
        self._restored = False
        self._sink_noted = False

        self.on_autoscroll_finished: Callable[[], None] | None = None
        self._autoscrolled = ""

        w.status = "Loading the library…"
        w.module_selected = self._module_selected
        w.layout_changed = self._save_state
        w.version = __version__
        w.about_opened = self._about_opened
        w.Autoscroll.finished = self._autoscroll_finished

    def show(self) -> None:
        self.window.show()

    def show_startup_error(self, message: str) -> None:
        """Why the start failed, over the window's contents."""
        self.window.quit = slint.quit_event_loop
        self.window.startup_error = sentence(message)

    def activate(self) -> None:
        """Bring the window to the front, where the desktop lets it
        (`roquette.ui.activation`)."""
        from roquette.ui import activation

        if not activation.activate():
            print(
                "roquette: couldn't bring the window to the front"
                + ("" if activation.can_activate() else " (Wayland)"),
                file=sys.stderr,
            )

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        if self.tracker is not None:
            self.tracker.close()
        self.mpris.close()
        self.actions.close()
        self.host.close()
        self.adder.close()
        self.transport.close()
        self.playlist.close()
        if self.live is not None:
            self.live.close()
        if self.playlist_file is not None:
            self.playlist_file.close()
        if self.state_file is not None:
            # After the event loop: no timer, written now.
            self.state_file.close(self.ui_state())
        # Its files are written on the state thread.
        if self.scrobbler is not None:
            self.scrobbler.close()
        self._state_thread.close()
        if self.engine is not None:
            self.engine.close()

    def set_engine(self, engine: "Engine") -> None:
        """The engine, attached to the running event loop."""
        self.engine = engine
        engine.attach(asyncio.get_running_loop())
        if self.live is not None:
            self.live.attach(engine)
        engine.on_state_changed = self._state_changed
        engine.on_error = self._playback_failed
        engine.on_seeked = self.mpris.seeked
        self.transport.attach(engine)

    def set_library(self, library: LibraryService, collection: Collection) -> None:
        """The library, opened, and its index."""
        self.library = library
        options = self.options
        live = LivePlaylist(
            library,
            replaygain=options.replaygain,
            gain_source=options.replaygain_source,
        )
        live.versions = collection.versions
        live.playlist.repeat = Repeat(self._repeat)
        live.playlist.shuffle = Shuffle(self._shuffle)
        live.on_started = self._started
        live.on_left = self._left
        live.on_changed = self._playlist_changed
        if self.engine is not None:
            live.attach(self.engine)
        self.live = live
        if options.statistics:
            self._follow_plays(library)
        library.on_rated = self._rated
        library.on_played = self._played
        self.transport.set_ratings(library)
        self.playlist.set_ratings(library)
        self.playlist.set_live(live, library)
        self.transport.release_text = library.release_text
        self.transport.set_live(live)
        self.collection = collection
        self._show_status()
        self.adder.set_library(library)
        self.host.open(library, collection)

    def _follow_plays(self, library: LibraryService) -> None:
        """Count plays and skips, if the library may be written to, and
        scrobble, if that's set up: that needs no library to write to."""
        options = self.options
        wanted = options.scrobbling
        scrobbler = None
        if options.scrobble_dir and (wanted.listenbrainz or wanted.lastfm):
            from roquette.scrobble import setup

            scrobbler = self.scrobbler = setup.scrobbler(
                wanted,
                library.listened_track,
                self.inbox,
                options.scrobble_dir,
                self._state_thread,
                self._show_status,
            )
            self._spawn(scrobbler.start())
        writable = library.writable
        if not writable and scrobbler is None:
            return

        def played(track: int, at: float) -> None:
            if writable:
                library.count_play(track, at)
            if scrobbler is not None:
                scrobbler.played(track, at)

        def skipped(track: int) -> None:
            if writable:
                library.count_skip(track)

        self.tracker = PlayTracker(
            asyncio.get_running_loop(),
            time.time,
            played,
            skipped,
            scrobbler.playing if scrobbler is not None else None,
        )

    def set_collection(self, collection: Collection) -> None:
        """The library's index again, after the library changed: the
        module shown and the live playlist read it again."""
        self.collection = collection
        self._show_status()
        self.host.set_collection(collection)
        self.transport.library_changed()
        live = self.live
        if live is not None:
            before, live.versions = live.versions, collection.versions
            self.playlist.library_changed()
            self._spawn(live.reload(before))

    def _show_status(self) -> None:
        """The library's size, and what's wrong with scrobbling."""
        collection = self.collection
        if collection is None:
            return
        scale = self.options.scale
        index = collection.index
        tracks, releases = len(index.tracks) * scale, len(index.releases) * scale
        lines = [f"{tracks:,} tracks", f"{releases:,} releases"]
        if self.scrobbler is not None:
            lines += [f"Not scrobbling: {why}" for why in self.scrobbler.problems]
        self.window.status = "\n".join(lines)

    def start_mpris(self) -> None:
        """Put the player on the session bus, for the desktop's media
        controls and media keys."""

        async def start() -> None:
            name = await self.mpris.start()
            if name is not None:
                self.stopwatch.mark(f"MPRIS on the session bus ({name})")

        self._spawn(start())

    def ui_state(self) -> UiState:
        """The state to keep for the next start."""
        w = self.window
        live = self.live
        if live is not None:
            self._repeat = live.playlist.repeat.value
            self._shuffle = live.playlist.shuffle.value
        width, height = w.window_width, w.window_height
        # Not shown (yet), or minimised.
        shown = width > 0 and height > 0
        return UiState(
            volume=self.transport.saved,
            repeat=self._repeat,
            shuffle=self._shuffle,
            module=self.host.current,
            window_width=float(width) if shown else self.options.state.window_width,
            window_height=float(height) if shown else self.options.state.window_height,
            navigation_width=float(w.nav_width),
            playlist_width=float(w.playlist_width),
        )

    def _save_state(self) -> None:
        if self.state_file is not None:
            self.state_file.changed(self.ui_state())

    def _spawn(self, coroutine: Coroutine[Any, Any, Any]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # The autoscroll measurement

    def start_autoscroll(self, module: str, speed: float) -> None:
        """Scroll the module `module`, or the playlist's pane for
        "playlist"."""
        self._autoscrolled = module
        self.window.Autoscroll.playlist = module == "playlist"
        if module != "playlist":
            self.show_module(module)
            # A module may lay out more to scroll through (the whole tree).
            prepare = getattr(self.host.shown, "prepare_autoscroll", None)
            if prepare is not None:
                prepare()
        self.window.Autoscroll.speed = speed
        self.stopwatch.note(f"autoscroll started ({module}, {speed:.0f} px/s)")
        # An empty pane has nothing to scroll, which the timer can't tell
        # from rows not laid out yet: it would wait for them forever.
        pane = self.playlist.pane
        if module == "playlist" and (pane is None or not len(pane)):
            self.stopwatch.note("autoscroll: the live playlist is empty")
            self._autoscroll_finished()
            return
        self.window.Autoscroll.running = True

    def _autoscroll_finished(self) -> None:
        if self._autoscrolled == "playlist":
            figures = self.playlist.measurements()
        else:
            shown = self.host.shown
            figures = getattr(shown, "measurements", lambda: "")()
        self.stopwatch.note(f"autoscroll over; {figures}")
        if self.on_autoscroll_finished is not None:
            self.on_autoscroll_finished()

    # Navigation

    def show_module(self, module: str) -> None:
        self.host.show(module)
        self._show_module()
        self._save_state()

    def _show_module(self) -> None:
        self.window.module = self.host.ids.index(self.host.current)
        self.window.module_id = self.host.current

    def _module_selected(self, index: int) -> None:
        self.show_module(self.host.ids[index])

    def _save_playlist(self) -> None:
        """The Playlists module asks for the name to save the live
        playlist under."""
        self.show_module("playlists")
        save = getattr(self.host.shown, "save_live", None)
        if save is not None:
            save()

    def _about_opened(self) -> None:
        self.window.about_details = about.details(gstreamer=self.engine is not None)

    # Playlist

    async def load_playlist(self) -> None:
        """Restore the live playlist saved last time."""
        live, file, library = self.live, self.playlist_file, self.library
        if live is None or library is None:
            return
        if file is None:
            self._restored = True
            return
        try:
            entries, current = await file.load(library, live.versions)
        except (OSError, LibraryError, sqlite3.Error) as error:
            # Not saved over either, until the next start.
            print(
                f"roquette: reading the live playlist {file.path}: {error}",
                file=sys.stderr,
            )
            return
        self._restored = True
        if len(live.playlist):
            # Tracks were added while it was read: they're what is saved.
            file.changed(live.playlist)
        else:
            live.restore(entries, current)
            self.playlist.reveal(live.current)

    def _playlist_changed(self) -> None:
        if self.live is not None and self.playlist_file is not None and self._restored:
            self.playlist_file.changed(self.live.playlist)
        # Repeat or shuffle may have changed.
        self._save_state()
        self.transport.playlist_changed()
        self.playlist.changed()

    # Playing

    def play(self, ids: Sequence[int], start: int = 0) -> None:
        """Replace the live playlist with the tracks `ids` and play them
        from `start` on, once they're looked up. Whole releases and media
        among them keep their versions."""
        whole = self.collection.whole(ids) if self.collection is not None else False
        self.actions.replace(ids, pinned=whole, play=start)

    def _started(self, source: QueuedSource, gain: AppliedGain) -> None:
        if self.tracker is not None and source.playable is not None:
            self.tracker.started(
                source, source.playable.id, source.length or source.playable.length
            )
        self.transport.started(source, gain)

    def _rated(self, ids: Sequence[int]) -> None:
        self.transport.rated(ids)
        self.playlist.statistics_changed(ids)
        self.host.rated(ids)

    def _played(self, ids: Sequence[int]) -> None:
        self.playlist.statistics_changed(ids)
        self.host.played(ids)

    def _left(self, source: QueuedSource, skipped: bool) -> None:
        if self.tracker is not None:
            self.tracker.left(source, skipped=skipped)

    def _playback_failed(self, error: PlaybackError) -> None:
        if self.tracker is not None and error.source is not None:
            # An error isn't a skip, nor is the wait for the next track
            # listening. The next file, opened ahead, isn't the one
            # tracked.
            self.tracker.left(error.source, skipped=False)
        self.transport.error(error)

    def _shown(self, source: QueuedSource) -> None:
        """The track that started is shown (once it's heard): in the
        transport bar, and by the modules that follow playback."""
        self.playlist.shown(source.entry)
        playable = source.playable
        if playable is not None:
            self.host.playing(
                Context(
                    track=playable.id,
                    release=playable.album_id or None,
                    artist=playable.text.albumartist or None,
                )
            )
        if self.engine is not None and not self._sink_noted:
            self._sink_noted = True
            self.stopwatch.note(f"audio sink: {self.engine.sink_name()}")
        if self.live is not None and source.entry in self.live.playlist:
            playlist = self.live.playlist
            assert source.entry is not None
            number = playlist.index(source.entry) + 1
            self.stopwatch.mark(f"playing track {number} of {len(playlist)}")

    def _state_changed(self, state: State) -> None:
        if state is State.STOPPED:
            self.host.playing(None)
        if self.tracker is not None:
            self.tracker.state_changed(state)
        self.transport.state_changed(state)
        self.playlist.state_changed(state)
