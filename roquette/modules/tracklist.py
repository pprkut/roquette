# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The tracks of one release, or an artist's singletons, on their page in
Browse: the rows the tree has within a release (`roquette.modules.tree`),
without the rows around them. Its media, if it has more than one, are
expanded at first; a track with other versions has them within it.
"""

from array import array
from collections.abc import Callable

from roquette.library.service import Collection
from roquette.modules.tree import Outline, Texts, Tree


def release_outline(
    collection: Collection, artist: str, album_id: int
) -> Outline | None:
    """The outline of the release `album_id` under the artist with the
    MusicBrainz id `artist` ("" for the unknown one), or of the artist's
    singletons for 0; None if there's no such thing (any more)."""
    credits, by_artist = collection.index.credits, collection.artists
    try:
        place = by_artist.artists.index(credits.mbids.index(artist))
    except ValueError:
        return None
    releases, singletons = by_artist.of_artist(place)
    if album_id:
        group = collection.groups.of_album(album_id)
        if group is None or group not in releases:
            return None
        positions = array("I", collection.groups.tracks(group))
    else:
        if not singletons:
            return None
        group = collection.groups.of_track(singletons[0])
        positions = singletons
    return Outline(
        collection,
        positions,
        array("I", [group]),
        array("q", [album_id]),
        array("I", [0, len(positions)]),
        array("I", [by_artist.artists[place]]),
        array("I", [0, 1]),
        [None],
        max(map(len, collection.versions.values()), default=1),
    )


class Tracklist(Tree):
    # Its media and tracks aren't within a row.
    _release_depth = -1

    def __init__(
        self,
        shown: Outline,
        texts: Texts,
        rows_loaded: Callable[[list[int]], None],
        albumartist: str,
    ) -> None:
        """`albumartist` is the release's, as beets has it: the tracks
        by it don't show their artist."""
        self._albumartist = albumartist
        super().__init__(shown.collection, texts, rows_loaded, shown=shown)
        self.expand_all()

    def show_again(self, shown: Outline, albumartist: str) -> None:
        """The library changed: the rows show their text from before until
        it's read again; what's expanded and selected stays."""
        self._albumartist = albumartist
        selected = self._selected()
        for text in self._texts:
            text.refresh()
        self.outline = shown
        self._relayout(selected)

    def _all_rows(
        self, kinds: array[int], refs: array[int], depths: array[int]
    ) -> None:
        self._release_children(0, kinds, refs, depths)

    def _shown_artist(self, group: int) -> str:
        return self._albumartist
