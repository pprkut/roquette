# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The tracks of one release, or an artist's singletons, on their page in
Browse: the rows the tree has within a release (`roquette.modules.tree`),
without the rows around them. Its media, if it has more than one, are
expanded at first; a track with other versions has them within it.
Unlike the tree's, the tracks have their quality and their rating.
"""

from array import array
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Protocol

from roquette.library.recordings import track_quality
from roquette.library.service import Collection
from roquette.library.statistics import TrackStatistics
from roquette.modules.rows import BLOCK, RowText
from roquette.modules.tree import (
    _VERSION,
    Kind,
    Outline,
    Texts,
    Tree,
    TreeRowText,
)

# The kind of the statistics' text, after the tree's.
_STATISTICS = 5


class TracklistTexts(Texts, Protocol):
    """The library service, as the tracks of a page use it."""

    def statistics(
        self, ids: Iterable[int]
    ) -> Awaitable[dict[int, TrackStatistics]]: ...

    def statistics_now(
        self, ids: Iterable[int]
    ) -> dict[int, TrackStatistics] | None: ...

    def new_ratings(self, ids: Iterable[int]) -> dict[int, int]: ...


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
        texts: TracklistTexts,
        rows_loaded: Callable[[list[int]], None],
        albumartist: str,
    ) -> None:
        """`albumartist` is the release's, as beets has it: the tracks
        by it don't show their artist."""
        self._albumartist = albumartist
        self._new_ratings = texts.new_ratings
        self.statistics: RowText[TrackStatistics] = RowText(
            texts.statistics,
            lambda ids: self._loaded(_STATISTICS, ids),
            read_now=texts.statistics_now,
        )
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

    def row(self, row: int) -> TreeRowText:
        text = super().row(row)
        if text.kind != Kind.TRACK:
            return text
        item_id = self.outline.item_id(self._refs[row])
        # A version's text has what the quality is made of.
        version = self._text(self.versions, _VERSION, item_id, row)
        statistics = self._text(self.statistics, _STATISTICS, item_id, row)
        return text._replace(
            quality=track_quality(version) if version is not None else "",
            rating=statistics.rating if statistics is not None else 0,
        )

    def track_id(self, row: int) -> int | None:
        """The track a row is, None for another one."""
        if not 0 <= row < len(self) or self.kind(row) is not Kind.TRACK:
            return None
        return self.outline.item_id(self._refs[row])

    def rated(self, ids: Iterable[int]) -> list[int]:
        """The tracks `ids` were rated: returns their rows. A rating that
        isn't in the database yet shows until it can be read there."""
        changed = set(ids)
        rows = [row for row in range(len(self)) if self.track_id(row) in changed]
        shown = {self.track_id(row) for row in rows}
        for item_id, rating in self._new_ratings(changed).items():
            kept = self.statistics.kept(item_id)
            if kept is not None or item_id in shown:
                kept = kept or TrackStatistics()
                self.statistics.keep(item_id, kept._replace(rating=rating))
        self.statistics.refresh(changed)
        return rows

    def _ahead(self, row: int) -> None:
        block = self._block
        super()._ahead(row)
        if self._block != block:
            near = range(max(0, row - BLOCK), min(len(self), row + 2 * BLOCK))
            tracks = [i for r in near if (i := self.track_id(r)) is not None]
            self.versions.want(tracks)
            self.statistics.want(tracks)

    @property
    def _texts(self) -> tuple[RowText[Any], ...]:
        return (*super()._texts, self.statistics)

    def _all_rows(
        self, kinds: array[int], refs: array[int], depths: array[int]
    ) -> None:
        self._release_children(0, kinds, refs, depths)

    def _shown_artist(self, group: int) -> str:
        return self._albumartist
