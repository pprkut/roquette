# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Playlists module: beets' playlists beside the tracks of the one
selected (`roquette.modules.playlists`), in `playlists_module.slint`.

A playlist is read when it's selected: a saved one's file, a smart
one's queries; and again when the library changes, or the file does
while the module is shown. A double click (or Return) on a playlist, or
on a track of it, plays it from there in the live playlist's place, which
is asked about first while something plays; unless it's what the live
playlist has already. The context menu and the buttons above its tracks
add it to the live playlist, and it can be dragged there, as the rows of
its tracks (`roquette.ui.saved_playlist`).

A saved playlist can be edited (`roquette.ui.playlist_editing`): the
library's tree, the Tree module's, takes the place of the lists then.
Tracks are dragged from it, or added at the end with a double-click.

The live playlist is saved under a name, or over one of the saved ones,
which is asked about first.
"""

import asyncio
import contextlib
from collections.abc import Callable, Coroutine, Sequence
from typing import Any, cast

import slint

from roquette.library import LibraryError
from roquette.library.query import QueryError, Stopped
from roquette.library.service import READ_ONLY, Collection
from roquette.modules.host import Module, Services
from roquette.modules.playlists import (
    Playlist,
    Playlists,
    Tab,
    context_of,
    same,
    summary,
)
from roquette.playlists.contents import Contents
from roquette.playlists.files import (
    PlaylistExists,
    SavedPlaylist,
    Written,
    title_of,
)
from roquette.playlists.watch import PlaylistsWatch
from roquette.queue.playlist import Entry
from roquette.queue.versions import Versions
from roquette.ui.modules import DraggedLater, DraggedTracks, ModuleUi
from roquette.ui.playlist_editing import PlaylistEditing
from roquette.ui.reading import read_until
from roquette.ui.saved_playlist import SavedPlaylistView
from roquette.ui.tree_rows import TreeRows


def create(services: Services, ui: ModuleUi) -> "PlaylistsModule":
    return PlaylistsModule(services, ui)


def _tracks(entries: Sequence[Entry]) -> tuple[list[int], list[bool]]:
    """The entries' tracks, and whether each is pinned to its version."""
    return [e.item.id for e in entries], [e.pinned for e in entries]


class PlaylistsModule(Module):
    def __init__(self, services: Services, ui: ModuleUi) -> None:
        super().__init__(services)
        self.ui = ui
        self.view: Any = ui.window.PlaylistsModule
        self.playlists = Playlists(services.library.settings.playlists)
        self.tracks = SavedPlaylistView(
            ui.window, services.library, ui.inbox, ui.thumbnails
        )
        self.tracks.on_play = self._play_from
        self.tracks.on_add = self._add_entries
        self.tracks.on_selected = self._entry_selected
        self.collection: Collection | None = None
        # The playlist whose tracks are shown, once they're read.
        self._shown: Playlist | None = None
        # Counts the reads of a tab's selected playlist, and of the list of
        # the saved ones: only the latest one's result counts.
        self._reads = self._lists = 0
        # Why the saved playlists can't be listed.
        self._error = ""
        self._watch: PlaylistsWatch | None = None
        self._hidden = False
        # The playlist edited is the one shown; the one to be edited once
        # it's read. And all that were edited since roquette was started:
        # what's done last may still be on its way.
        self._editing: PlaylistEditing | None = None
        self._to_edit: Playlist | None = None
        self._edited: list[PlaylistEditing] = []
        self._tree: TreeRows | None = None
        # What the question asked is about, done once it's confirmed.
        self._confirmed: Callable[[], None] | None = None
        self._titles: list[str] | None = None
        self._tasks: set[asyncio.Task[None]] = set()

        v = self.view
        v.can_save = (
            services.library.writable and self.playlists.config.directory is not None
        )
        v.show_tab = lambda tab: self._show_tab(Tab(tab))
        v.select = self._select
        v.navigate = self._navigate
        v.activate = self._activate
        v.menu = self._menu
        v.drag_data = self._drag_data
        v.add = lambda action: self._add(self.playlists.selected, action)
        v.save = self._save
        v.answer = self._answer
        v.edit = self._edit
        v.undo = lambda: self._editing and self._editing.undo()
        v.redo = lambda: self._editing and self._editing.redo()
        v.done = self._stop_editing
        services.library.on_playlist_written.append(self._written)
        self._show_list()

    # The host's

    def collection_changed(self, collection: Collection) -> None:
        """The tracks show their text from before until they're read again."""
        self.collection = collection
        self.tracks.library_changed()
        self._reload()

    def shown(self) -> None:
        if self._hidden:
            # The files may have changed meanwhile.
            self._hidden = False
            self._reload()
            self._tree_adds(self._editing is not None)

    def hidden(self) -> None:
        self._hidden = True
        # Nor does it begin meanwhile: the tree would add to a playlist
        # that isn't shown.
        self._to_edit = None
        # On its own, it's the live playlist's again.
        self._tree_adds(False)
        self._stop_watching()

    def drop_caches(self) -> None:
        self.tracks.drop_rows()

    def rated(self, ids: Sequence[int]) -> None:
        self.tracks.statistics_changed(ids)

    def played(self, ids: Sequence[int]) -> None:
        self.tracks.statistics_changed(ids)

    def close(self) -> None:
        self._stop_watching()
        self.services.library.on_playlist_written.remove(self._written)
        for task in self._tasks:
            task.cancel()
        for editing in self._edited:
            editing.close()
        self.tracks.close()

    def prepare_autoscroll(self) -> None:
        """The autoscroll measurement scrolls through the first playlist."""

        async def select_first() -> None:
            self._lists += 1
            await self._list(self._lists)
            self._select(0)

        self._spawn(select_first())

    def measurements(self) -> str:
        return self.tracks.measurements()

    def save_live(self) -> None:
        """Ask for the name to save the live playlist under."""
        self._to_edit = None
        self._stop_editing()
        self._show_tab(Tab.SAVED)
        if self.view.can_save:
            self.view.naming = True
        elif not self.services.library.writable:
            self._notice(READ_ONLY, failed=True)
        # Else the list says that there's no directory for playlists.

    # The lists

    def _reload(self) -> None:
        """List the saved playlists again, and read the one selected."""
        self._lists += 1
        self._spawn(self._list(self._lists))
        self._read_selected(again=True)

    async def _list(self, number: int) -> None:
        def wanted() -> bool:
            return number == self._lists

        self._start_watching()
        error = ""
        found: list[SavedPlaylist] | None = []
        try:
            found = await read_until(self.services.library.playlists, wanted)
        except LibraryError as problem:
            error = str(problem)
        if found is None or not wanted():
            return
        self._error = error
        before = self.playlists.selected
        self.playlists.set_saved(found)
        self._show_list()
        if before is not None and self.playlists.selected is None:
            # It's gone.
            self._read_selected()

    def _start_watching(self) -> None:
        directory = self.playlists.config.directory
        if self._watch is None and directory is not None and not self._hidden:
            # There may be no directory yet.
            with contextlib.suppress(OSError):
                self._watch = PlaylistsWatch(directory, self._reload)

    def _written(self) -> None:
        """Roquette wrote a playlist: the watch tells of it, unless there
        was no directory to watch before."""
        if self._watch is None and not self._hidden:
            self._reload()

    def _stop_watching(self) -> None:
        if self._watch is not None:
            self._watch.close()
            self._watch = None

    def _show_list(self) -> None:
        playlists, v = self.playlists, self.view
        titles = [playlist.title for playlist in playlists.shown]
        # A new model scrolls the list to the top.
        if titles != self._titles:
            self._titles = titles
            v.playlists = slint.ListModel(titles)
        v.tab = playlists.tab.value
        v.current = playlists.current
        saved = playlists.tab is Tab.SAVED
        v.message = (saved and self._error) or playlists.message()

    def _show_tab(self, tab: Tab) -> None:
        if tab is self.playlists.tab:
            return
        self.playlists.tab = tab
        self._answer(False)
        self._show_list()
        self._read_selected()

    def _select(self, place: int) -> None:
        before = self.playlists.selected
        self.playlists.select(place)
        self._selection_changed(before)

    def _navigate(self, key: str, page: int) -> None:
        before = self.playlists.selected
        self.playlists.navigate(key, page)
        self._selection_changed(before)

    def _selection_changed(self, before: Playlist | None) -> None:
        self.view.current = self.playlists.current
        self._to_edit = None
        if not self.playlists.is_selected(before):
            self._answer(False)
            self._notice("")
            self._read_selected()

    # The playlist selected

    def _read_selected(self, *, again: bool = False) -> None:
        """Show the tracks of the playlist selected, once they're read; the
        ones there stay until then if it's the same playlist `again`."""
        self._reads += 1
        playlist = self.playlists.selected
        if not same(self._to_edit, playlist):
            self._to_edit = None
        if not again or not self.playlists.is_selected(self._shown):
            self._show_nothing(playlist)
        if playlist is not None and self.collection is not None:
            self._spawn(self._show(playlist, self._reads))

    def _show_nothing(self, playlist: Playlist | None, error: str = "") -> None:
        self._stop_editing()
        self._shown = None
        self.view.can_edit = False
        self.tracks.show(Contents([]), {})
        self.view.title = playlist.title if playlist is not None else ""
        self.view.status = error
        self.view.failed = bool(error)

    async def _show(self, playlist: Playlist, number: int) -> None:
        def wanted() -> bool:
            return number == self._reads

        editing = self._editing
        writes = editing.writes if editing is not None else 0
        try:
            contents = await self._read(playlist, wanted)
        except (LibraryError, QueryError) as error:
            if wanted():
                self._to_edit = None
                self._show_nothing(playlist, str(error))
            return
        collection = self.collection
        if contents is None or collection is None or not wanted():
            return
        self.view.title = playlist.title
        self.view.failed = False
        if self._editing is not None:
            if self._editing is not editing:
                # From before it was edited.
                self._read_selected(again=True)
            elif self._editing.read_again(contents, writes):
                self._show_edited()
            return
        self.view.status = summary(collection, contents)
        if self._shown is not None:
            # The same playlist, or it would have been cleared.
            self.tracks.show_again(contents, collection.versions)
        else:
            self.tracks.show(contents, collection.versions)
        self._shown = playlist
        self.view.can_edit = (
            contents.file is not None and self.services.library.writable
        )
        if self._to_edit is not None and same(self._to_edit, playlist):
            self._edit()

    async def _read(
        self, playlist: Playlist, wanted: Callable[[], bool]
    ) -> Contents | None:
        """The tracks of a playlist; None once it isn't `wanted` any more.
        Raises `LibraryError` and `QueryError`."""
        library = self.services.library

        async def read() -> Contents:
            collection = self.collection
            assert collection is not None
            if isinstance(playlist, SavedPlaylist):
                return await library.saved_playlist(playlist.path, collection)
            return await library.smart_playlist(
                playlist, collection, lambda: not wanted()
            )

        try:
            return await read_until(read, wanted)
        except Stopped:
            return None

    # Editing

    def _edit(self) -> None:
        """Edit the saved playlist shown."""
        playlist, contents = self._shown, self.tracks.contents
        self._to_edit = None
        if self._editing is not None or not self.view.can_edit:
            return
        assert isinstance(playlist, SavedPlaylist)
        self._answer(False)
        self._notice("")

        async def read() -> Contents:
            again = await self._read(playlist, lambda: True)
            assert again is not None
            return again

        editing = PlaylistEditing(
            self.services.library, playlist, contents, self._versions, read
        )
        editing.changed = self._show_edited
        editing.failed = lambda message: self._notice(message, failed=True)
        editing.outdated = lambda: self._read_selected(again=True)
        self._edited = [e for e in self._edited if e.busy] + [editing]
        self._editing = self.services.library.playlist_edited = editing
        self.tracks.edit(editing)
        self._show_steps()
        self._tree = cast(TreeRows, self.services.show_beside("tree"))
        self._tree_adds(True)
        self.view.editing = True

    def _versions(self) -> Versions:
        return self.collection.versions if self.collection is not None else {}

    def _show_edited(self) -> None:
        editing, collection = self._editing, self.collection
        assert editing is not None and collection is not None
        contents = editing.editor.contents
        self.tracks.changed(contents, collection.versions)
        self.view.status = summary(collection, contents)
        self._show_steps()

    def _show_steps(self) -> None:
        assert self._editing is not None
        self.view.can_undo = self._editing.editor.can_undo
        self.view.can_redo = self._editing.editor.can_redo

    def _stop_editing(self) -> None:
        editing, self._editing = self._editing, None
        if editing is None:
            return
        self.services.library.playlist_edited = None
        editing.leave()
        self.tracks.edit(None)
        self.view.editing = False
        self._tree_adds(False)
        self.services.show_beside(None)

    def _tree_adds(self, adds: bool) -> None:
        """Whether a double-click in the tree adds to the playlist
        edited."""
        if self._tree is not None:
            self._tree.on_activate = self._add_from_tree if adds else None

    def _add_from_tree(self, tracks: DraggedTracks) -> None:
        if self._editing is not None:
            self._notice("")
            self._editing.insert(tracks, None)

    # To the live playlist

    def _activate(self, place: int) -> None:
        """Play the playlist from its first track."""
        self._select(place)
        self._add(self.playlists.selected, "play")

    def _play_from(self, entry: Entry) -> None:
        """Play the playlist from an entry of it."""
        if self._shown is not None:
            self._play(self._shown, self.tracks.contents.there, entry)

    def _play(self, playlist: Playlist, entries: Sequence[Entry], first: Entry) -> None:
        """The playlist takes the place of the live one, which plays from
        its entry `first`. If that's what's in it already, it only goes to
        the track; else it asks first while something plays (or is
        paused)."""
        self._answer(False)
        self._notice("")
        actions = self.services.actions
        ids, pinned = _tracks(entries)
        start = entries.index(first)
        # A saved one as it was.
        every = isinstance(playlist, SavedPlaylist)
        if actions.jump(ids, start, pinned=pinned, every=every):
            return

        def play() -> None:
            actions.replace(ids, pinned=pinned, play=start, every=every)

        if actions.stopped:
            play()
        else:
            question = f"Replace the active playlist with “{playlist.title}”?"
            self._ask(question, "Play", play)

    def _entry_selected(self, entry: Entry) -> None:
        # What's read while another module is shown isn't the user's
        # selection.
        if self.collection is not None and not self._hidden:
            self.services.select(context_of(self.collection, entry.item.id))

    def _add_entries(self, entries: Sequence[Entry], action: str) -> None:
        if self._shown is not None:
            self._add_to(self._shown, entries, action)

    def _menu(self, place: int, action: str) -> None:
        before = self.playlists.selected
        self._select(place)
        selected = self.playlists.selected
        if action == "edit":
            # Once it's read, if it isn't yet.
            self._to_edit = selected
            if same(selected, self._shown):
                self._edit()
            elif self.playlists.is_selected(before):
                # It may have failed to be read. If it does again, it's not
                # to be edited once it can be.
                self._read_selected(again=True)
        elif action != "save":
            self._add(selected, action)
        elif isinstance(selected, SavedPlaylist):
            self._ask_to_save(selected)

    def _add(self, playlist: Playlist | None, action: str) -> None:
        if playlist is None or self.collection is None:
            return
        if same(playlist, self._shown):
            self._add_to(playlist, self.tracks.contents.there, action)
        else:
            self._spawn(self._add_read(playlist, action))

    async def _add_read(self, playlist: Playlist, action: str) -> None:
        """Another playlist may be selected before it's read."""
        try:
            contents = await self._read(playlist, lambda: True)
        except (LibraryError, QueryError):
            # Shown instead of its tracks.
            return
        if contents is not None:
            self._add_to(playlist, contents.there, action)

    def _add_to(
        self, playlist: Playlist, entries: Sequence[Entry], action: str
    ) -> None:
        """What a menu or a button does with entries of a playlist."""
        if not entries:
            return
        ids, pinned = _tracks(entries)
        actions = self.services.actions
        # A saved one as it was.
        every = isinstance(playlist, SavedPlaylist)
        if action == "play":
            self._play(playlist, entries, entries[0])
        elif action == "play-next":
            actions.play_next(ids, pinned=pinned, every=every)
        elif action == "add-to-playlist":
            self.services.add_to_playlist(ids, pinned=pinned, every=every)
        else:
            actions.append(ids, pinned=pinned, every=every)

    def _drag_data(self, place: int, title: str) -> slint.DataTransfer:
        """What dragging the playlist carries, made for every one shown;
        pressing it selected it, so it has been read when it's dropped."""
        data = slint.DataTransfer()
        shown = self.playlists.shown
        if 0 <= place < len(shown):
            playlist = shown[place]
            data.user_data = DraggedLater(lambda: self._dragged(playlist))
            data.plain_text = title
        return data

    def _dragged(self, playlist: Playlist) -> DraggedTracks | None:
        entries = self.tracks.contents.there
        if not same(playlist, self._shown) or not entries:
            return None
        ids, pinned = _tracks(entries)
        every = isinstance(playlist, SavedPlaylist)
        return DraggedTracks(tuple(ids), tuple(pinned), every)

    # Saving the live playlist

    def _save(self, name: str) -> None:
        # One asked before is about another name.
        self._answer(False)
        library = self.services.library
        self._write(lambda files: library.save_playlist(name, files))

    def _ask_to_save(self, playlist: SavedPlaylist) -> None:
        """Whether to save over the playlist there is: that one, whichever
        others its name could be."""
        library = self.services.library

        def replace() -> None:
            self._write(lambda files: library.replace_playlist(playlist.path, files))

        question = f"Save the active playlist over “{playlist.title}”?"
        self._ask(question, "Replace", replace)

    def _ask(self, question: str, confirm: str, confirmed: Callable[[], None]) -> None:
        """Ask below the lists before `confirmed` is done; `confirm` is
        the button's."""
        self._notice("")
        self._confirmed = confirmed
        self.view.confirm = confirm
        self.view.question = question

    def _answer(self, confirmed: bool) -> None:
        """The question's; False too when it's no longer about what's
        shown."""
        action, self._confirmed = self._confirmed, None
        self.view.question = ""
        if confirmed and action is not None:
            action()

    def _write(
        self,
        save: Callable[[Sequence[tuple[bytes, bool]]], asyncio.Future[Written]],
    ) -> None:
        files = self.services.actions.files()
        if not files:
            self._notice("The active playlist is empty", failed=True)
            return
        try:
            # On its way from here on: closing waits for it.
            written = save(files)
        except LibraryError as error:
            self._notice(str(error), failed=True)
            return
        self._spawn(self._saved(len(files), written))

    async def _saved(self, count: int, written: asyncio.Future[Written]) -> None:
        try:
            path, left_out = await written
        except PlaylistExists as error:
            self._ask_to_save(SavedPlaylist(title_of(error.path), error.path))
            return
        except LibraryError as error:
            self._notice(str(error), failed=True)
            return
        title = title_of(path)
        notice = f"Saved “{title}”"
        if left_out:
            # Their names have line breaks.
            notice += f", without {left_out} of its {count} files: an M3U file"
            notice += " can't have their names"
        self._notice(notice, failed=bool(left_out))
        self.view.save_name = ""
        self.playlists.show_saved(SavedPlaylist(title, path))
        self._reload()

    def _notice(self, text: str, *, failed: bool = False) -> None:
        self.view.notice = text
        self.view.notice_failed = failed

    def _spawn(self, coroutine: Coroutine[Any, Any, None]) -> None:
        task = asyncio.get_running_loop().create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
