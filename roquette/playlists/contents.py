# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The tracks of a playlist: those of an M3U file, or those the queries of
a smart playlist find. Blocking, for the library's reader."""

from collections import Counter
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING, NamedTuple

import beets.library

from roquette.library.index import (
    PlaylistItem,
    load_playlist_items,
    playlist_items_by_path,
)
from roquette.library.query import query_ids, query_releases
from roquette.playlists import files
from roquette.playlists.config import PlaylistsConfig, SmartPlaylist
from roquette.queue.playlist import Entry
from roquette.queue.versions import best

if TYPE_CHECKING:
    from pathlib import Path

    from roquette.library.service import Collection


class Contents(NamedTuple):
    """The entries of a playlist, in order: a track several times if it's
    there several times."""

    entries: list[Entry]
    # A saved one's file: a row for each entry.
    file: files.Document | None = None

    @property
    def there(self) -> list[Entry]:
        """The entries in the library."""
        return [entry for entry in self.entries if is_there(entry)]


def is_there(entry: Entry) -> bool:
    """Whether the entry of a saved playlist is in the library."""
    return entry.item.id > 0


def saved_contents(
    library: beets.library.Library,
    collection: "Collection",
    config: PlaylistsConfig,
    path: "Path",
) -> Contents:
    """The entries of a playlist's file; one that isn't pinned to its
    version is the best one, as it would play. Raises `PlaylistError`."""
    file = files.read(config, path)
    rows = file.rows
    items = playlist_items_by_path(library, [row.path for row in rows])
    ids = [items[row.path].id for row in rows if row.path in items]
    whole = set()
    if any(row.pinned is None for row in rows):
        flags = collection.whole(ids)
        whole = {i for i, is_whole in zip(ids, flags, strict=True) if is_whole}
    entries = []
    for number, (row_path, pinned, _) in enumerate(rows, 1):
        # Those that aren't there are told apart.
        item = items.get(row_path) or PlaylistItem(-number, 0, 0, 0, row_path)
        entries.append(Entry(item, item.id in whole if pinned is None else pinned))
    versions = collection.versions
    better = {
        best(versions, entry.item.id)
        for entry in entries
        if not entry.pinned and entry.item.id in versions
    }
    found = {item.id: item for item in load_playlist_items(library, list(better))}
    for entry in entries:
        if not entry.pinned:
            entry.item = found.get(best(versions, entry.item.id), entry.item)
    return Contents(entries, file)


def smart_contents(
    library: beets.library.Library,
    collection: "Collection",
    playlist: SmartPlaylist,
    stop: Callable[[], bool] = lambda: False,
) -> Contents:
    """What the queries of a smart playlist find now, as `smartplaylist`
    puts it into the file: what each query of tracks finds, in its order,
    then the tracks of the releases the album queries find; each track
    once. Where a query has no sort, the order is the collection's (beets
    has the order the tracks were imported in). Raises `QueryError` and
    `Stopped`."""
    ids: dict[int, None] = {}
    for query in playlist.queries:
        ids |= dict.fromkeys(query_ids(library, query, stop))
    order = collection.groups.album_ids
    for query in playlist.album_queries:
        for album_id in query_releases(library, query, stop, order):
            ids |= dict.fromkeys(collection.album_tracks(album_id))
    items = load_playlist_items(library, list(ids))
    whole = collection.whole([item.id for item in items])
    return Contents([Entry(i, pin) for i, pin in zip(items, whole, strict=True)])


def keep_entries(before: Sequence[Entry], now: Sequence[Entry]) -> list[Entry]:
    """The entries `now`, those that were there `before` as they were then
    (they're told apart by identity), with what's different: a playlist
    read again keeps its selection."""

    def keyed(entries: Sequence[Entry]) -> dict[tuple[bytes | int, int], Entry]:
        seen: Counter[bytes | int] = Counter()
        found: dict[tuple[bytes | int, int], Entry] = {}
        for entry in entries:
            key = entry.item.id if is_there(entry) else entry.item.path
            found[key, seen[key]] = entry
            seen[key] += 1
        return found

    known = keyed(before)
    kept = []
    for key, entry in keyed(now).items():
        old = known.get(key)
        if old is not None:
            old.item, old.pinned = entry.item, entry.pinned
        kept.append(old or entry)
    return kept
