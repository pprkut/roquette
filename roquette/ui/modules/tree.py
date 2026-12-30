# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Tree module: the collection by artist, release, medium and track
(`roquette.modules.tree`), searched with a beets query, in
`tree_module.slint`. Separators with the artists' letters are rows the
view shows but that can't be selected, added or dragged.
What a double-click, the context menu and dragging a row do is
`roquette.ui.tree_rows`'.
"""

import sqlite3
from array import array
from collections.abc import Callable

from roquette.library.query import QueryError
from roquette.library.search import Search
from roquette.library.service import Collection
from roquette.modules.host import Module, Services
from roquette.modules.tree import Tree, positions_of
from roquette.ui.modules import ModuleUi
from roquette.ui.tree_rows import TreeRows


def create(services: Services, ui: ModuleUi) -> "TreeModule":
    return TreeModule(services, ui)


# What a search found: the positions of its tracks in the index of the
# collection it ran on, or None for the whole collection.
type Found = tuple[Collection, array[int] | None]


class TreeModule(TreeRows, Module):
    def __init__(self, services: Services, ui: ModuleUi) -> None:
        Module.__init__(self, services)
        self.ui = ui
        TreeRows.__init__(self, services, ui, ui.window.TreeModule)
        self.collection: Collection | None = None
        self.search: Search[Found] = Search(self._run, self._found, self._failed)
        # The text of the search shown.
        self._shown_text = ""
        self.view.search = self._search

    def collection_changed(self, collection: Collection) -> None:
        """The rows show their text from before until it's read again; a
        search shown runs again."""
        self.collection = collection
        if self.tree is None:
            self.set_tree(
                Tree(
                    collection,
                    self.services.library,
                    self.model.rows_loaded,
                    self.ui.scale,
                )
            )
            # The text of the view made before, if any.
            if self.view.query:
                self._search(self.view.query)
            return
        tree = self.tree
        searching = tree.searching
        tree.collection_changed(collection)
        if searching and self.search.text:
            self.search.cancel()
            self.search.set_text(self.search.text)
        else:
            self._show_again()

    def drop_caches(self) -> None:
        self.drop_rows()

    def close(self) -> None:
        self.search.cancel()
        self.close_rows()

    def prepare_autoscroll(self) -> None:
        """The autoscroll measurement scrolls through the whole tree."""
        if self.tree is not None:
            self.tree.expand_all()
            self._show()

    def measurements(self) -> str:
        tree = self.tree
        if tree is None:
            return ""
        texts = (tree.releases, tree.media, tree.tracks, tree.versions)
        now = sum(t.reads_now for t in texts)
        reads = sum(t.reads for t in texts)
        covers = self.model.covers
        count, size = covers.cached
        return (
            f"tree rows read: {tree.reads} ({tree.empty} empty) of {len(tree)},"
            f" text reads: {now} right away, {reads} through the reader,"
            f" covers loaded: {covers.loaded}, cached: {count}"
            f" ({size / 2**20:.1f} MiB)"
        )

    # Searching

    def _search(self, text: str) -> None:
        if self.tree is not None:
            self.search.set_text(text)

    async def _run(self, text: str, stop: Callable[[], bool]) -> Found:
        collection = self.collection
        assert collection is not None
        if not text:
            return collection, None
        try:
            ids = await self.services.library.query(text, stop)
        except sqlite3.Error as error:
            # Shown as the search's error; the last results stay.
            raise QueryError(f"the library can't be searched: {error}") from error
        # The library may have changed meanwhile: the index the ids are
        # found in is the one of the collection now.
        collection = self.collection
        assert collection is not None
        return collection, positions_of(collection, ids)

    def _found(self, text: str, found: Found) -> None:
        tree = self.tree
        if tree is None:
            return
        collection, positions = found
        again = positions is not None and tree.searching and text == self._shown_text
        self._shown_text = text
        tree.show(collection, positions, again=again)
        if positions is None:
            self.view.status = ""
        elif not len(positions):
            self.view.status = "Nothing found"
        else:
            count = len(positions) * self.ui.scale
            self.view.status = f"{count:,} track{'' if count == 1 else 's'} found"
        self.view.failed = False
        if again:
            self._show_again()
        else:
            self._show()

    def _failed(self, text: str, message: str) -> None:
        """The query doesn't parse (yet): the last results stay."""
        self.view.status = message
        self.view.failed = True
