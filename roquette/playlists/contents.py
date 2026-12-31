# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The tracks of a playlist: those of an M3U file, or those the queries of
a smart playlist find. Blocking, for the library's reader."""

from collections.abc import Callable
from typing import TYPE_CHECKING, NamedTuple

import beets.library

from roquette.library.index import playlist_items_by_path
from roquette.library.query import query_ids, query_releases
from roquette.playlists import files
from roquette.playlists.config import PlaylistsConfig, SmartPlaylist

if TYPE_CHECKING:
    from pathlib import Path

    from roquette.library.service import Collection


class Contents(NamedTuple):
    """The tracks in order, one several times if it's there several times,
    and whether each is pinned to its version."""

    ids: list[int]
    pinned: list[bool]
    # How many files aren't in the library.
    missing: int = 0


def saved_contents(
    library: beets.library.Library,
    collection: "Collection",
    config: PlaylistsConfig,
    path: "Path",
) -> Contents:
    """The tracks of a playlist's file; raises `PlaylistError`."""
    rows = files.read(config, path).rows
    items = playlist_items_by_path(library, [row.path for row in rows])
    found = [(items[row.path].id, row.pinned) for row in rows if row.path in items]
    ids = [item_id for item_id, _ in found]
    whole = collection.whole(ids) if any(pin is None for _, pin in found) else ids
    pinned = [
        bool(is_whole) if pin is None else pin
        for (_, pin), is_whole in zip(found, whole, strict=True)
    ]
    return Contents(ids, pinned, len(rows) - len(ids))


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
    found = list(ids)
    return Contents(found, collection.whole(found))
