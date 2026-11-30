# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The main window: the layout, navigation between the modules (through
the module host), the live playlist's pane and the transport bar."""

import asyncio
import dataclasses
import sqlite3
import sys
from collections.abc import Callable, Coroutine, Sequence
from concurrent.futures import Executor
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import slint

from roquette.library import LibraryError
from roquette.library.index import TrackText
from roquette.library.service import Collection, LibraryService
from roquette.measure import Stopwatch
from roquette.modules.host import Context, ModuleHost
from roquette.playback.gain import AppliedGain
from roquette.playback.source import State
from roquette.queue.actions import PlaylistActions
from roquette.queue.live import LivePlaylist, QueuedSource
from roquette.queue.m3u import PlaylistFile
from roquette.queue.pane import PlaylistPane, groups_for
from roquette.queue.playlist import Repeat, Shuffle
from roquette.saving import StateThread
from roquette.settings.state import StateFile, UiState
from roquette.threads import Inbox
from roquette.ui import modules
from roquette.ui.checked import checked
from roquette.ui.models import PlaylistModel
from roquette.ui.modules import DraggedLater, DraggedTracks, ModuleUi
from roquette.ui.transport import TransportControls

if TYPE_CHECKING:
    # Imports GStreamer; the engine is made on a worker thread.
    from roquette.playback.engine import Engine

UI_DIR = Path(__file__).resolve().parent


def load_ui(name: str = "main_window") -> SimpleNamespace:
    return slint.load_file(UI_DIR / f"{name}.slint")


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
        self._tasks: set[asyncio.Task[Any]] = set()

        self.actions = PlaylistActions(lambda: self.library, lambda: self.live)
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

        self.pane = PlaylistPane([])
        self.playlist_model = PlaylistModel(self.pane, ui.PlaylistRowKind)
        w.playlist_rows = self.playlist_model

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
        # The text of the live playlist's tracks, for the pane.
        self._texts: dict[int, TrackText] = {}
        self._pane_task: asyncio.Task[None] | None = None
        self._pane_again = False
        self._sink_noted = False

        self.on_autoscroll_finished: Callable[[], None] | None = None

        w.status = "Loading the library…"
        w.module_selected = self._module_selected
        w.playlist_select = self._playlist_select
        w.playlist_toggle = self._playlist_toggle
        w.playlist_choose = self._playlist_choose
        w.playlist_navigate = self._playlist_navigate
        w.playlist_dropped = self._playlist_dropped
        w.layout_changed = self._save_state
        w.Autoscroll.finished = self._autoscroll_finished

    def show(self) -> None:
        self.window.show()

    def close(self) -> None:
        for task in self._tasks:
            task.cancel()
        self.actions.close()
        self.host.close()
        self.transport.close()
        if self.live is not None:
            self.live.close()
        if self.playlist_file is not None:
            self.playlist_file.close()
        if self.state_file is not None:
            # After the event loop: no timer, written now.
            self.state_file.close(self.ui_state())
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
        engine.on_error = self.transport.error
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
        live.playlist.repeat = Repeat(self._repeat)
        live.playlist.shuffle = Shuffle(self._shuffle)
        live.on_started = self._started
        live.on_changed = self._playlist_changed
        if self.engine is not None:
            live.attach(self.engine)
        self.live = live
        self.transport.release_text = library.release_text
        self.transport.set_live(live)
        self.collection = collection
        self._show_counts(collection)
        self.host.open(library, collection)

    def set_collection(self, collection: Collection) -> None:
        """The library's index again, after the library changed: the
        module shown and the live playlist read it again."""
        self.collection = collection
        self._show_counts(collection)
        self.host.set_collection(collection)
        if self.live is not None:
            self._texts.clear()
            self._spawn(self.live.reload())

    def _show_counts(self, collection: Collection) -> None:
        scale = self.options.scale
        index = collection.index
        tracks, releases = len(index.tracks) * scale, len(index.releases) * scale
        self.window.status = f"{tracks:,} tracks\n{releases:,} releases"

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
        self.show_module(module)
        # A module may lay out more to scroll through (the whole tree).
        prepare = getattr(self.host.shown, "prepare_autoscroll", None)
        if prepare is not None:
            prepare()
        self.window.Autoscroll.speed = speed
        self.window.Autoscroll.running = True
        self.stopwatch.note(f"autoscroll started ({module}, {speed:.0f} px/s)")

    def _autoscroll_finished(self) -> None:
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
            entries, current = await file.load(library)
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

    def _playlist_changed(self) -> None:
        if self.live is not None and self.playlist_file is not None and self._restored:
            self.playlist_file.changed(self.live.playlist)
        # Repeat or shuffle may have changed.
        self._save_state()
        self.transport.playlist_changed()
        self._refresh_pane()

    def _refresh_pane(self) -> None:
        """Show the live playlist in the pane, once its text is read."""
        if self._pane_task is not None:
            self._pane_again = True
            return

        async def refresh() -> None:
            try:
                while True:
                    self._pane_again = False
                    await self._show_playlist()
                    if not self._pane_again:
                        return
            finally:
                self._pane_task = None

        self._pane_task = asyncio.get_running_loop().create_task(refresh())
        self._tasks.add(self._pane_task)
        self._pane_task.add_done_callback(self._tasks.discard)

    async def _show_playlist(self) -> None:
        live, library = self.live, self.library
        if live is None or library is None:
            return
        ids = {e.item.id for e in live.playlist}
        missing = ids - self._texts.keys()
        if missing:
            try:
                self._texts.update(await library.track_text(missing))
            except sqlite3.Error as error:
                print(f"roquette: the playlist's tracks: {error}", file=sys.stderr)
        self._texts = {i: t for i, t in self._texts.items() if i in ids}
        groups, playing = groups_for(list(live.playlist), self._texts, live.current)
        self.pane.set_groups(groups, playing)
        self.playlist_model.reset(len(self.pane))
        self.window.playlist_current = self.pane.current

    def _playlist_select(self, row: int) -> None:
        self.pane.current = row
        self.window.playlist_current = row

    def _playlist_toggle(self, row: int) -> None:
        start, count = self.pane.toggle(row)
        self.playlist_model.notify_row_changed(row)
        self.playlist_model.rows_changed(start, count)
        self.window.playlist_current = self.pane.current

    def _playlist_choose(self, row: int) -> None:
        for changed in self.pane.choose(row):
            self.playlist_model.notify_row_changed(changed)

    def _playlist_navigate(self, key: str) -> None:
        current, toggled = self.pane.navigate(key)
        if toggled is not None:
            self.playlist_model.notify_row_changed(current)
            self.playlist_model.rows_changed(*toggled)
        self.window.playlist_current = current

    def _playlist_dropped(self, data: slint.DataTransfer) -> None:
        dragged = data.user_data
        if isinstance(dragged, DraggedLater):
            dragged = dragged.tracks()
        if isinstance(dragged, DraggedTracks):
            self.actions.append(dragged.ids, pinned=dragged.pinned)

    # Playing

    def play(self, ids: Sequence[int], start: int = 0) -> None:
        """Replace the live playlist with the tracks `ids` and play them
        from `start` on, once they're looked up."""
        self.actions.replace(ids, play=start)

    def _started(self, source: QueuedSource, gain: AppliedGain) -> None:
        self.transport.started(source, gain)

    def _shown(self, source: QueuedSource) -> None:
        """The track that started is shown (once it's heard): in the
        transport bar, and by the modules that follow playback."""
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
        self.transport.state_changed(state)
