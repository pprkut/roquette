# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Browse: the collection as pages of covers, an artist's or a release's
a page of its own.

- **The top pages** are all artists and all releases, as grids. The
  releases can be only those of one type (`roquette.library.releases`'
  sections). A beets query of albums (as
  `beet ls -a`) filters both: the releases it finds, and the artists
  credited with them or with a singleton the same query finds.
- **An artist's page** has its releases in sections by their types, and a cell for its
  singletons; or, beside them, the artist's recordings, also those on
  releases of others (`roquette.modules.tracklist.Recordings`).
- **A release's page** has its details and its tracks
  (`roquette.modules.tracklist`); the singletons' only their tracks.

The artists are the ones credited, by MusicBrainz id, in the tree's order
(`roquette.library.grouping.ArtistGroups`): a release of two is on the
page of each. beets has no pictures of artists: a cell shows the cover of
the artist's newest album, or of its newest release that has one.

A page opened from another is on top of it: going back shows the one
below as it was left, with its selection and where it was scrolled to.
Pages are known by the ids of what they show, so they stay when the
library changes, unless that's gone. Each top page has its own: the one
that was open on it is there again when it's switched back to.

The cells are numbers (of groups, of artists) until the view asks for a
row; their text is read by id for the ones around it, as the tree's
(`roquette.modules.rows`).
"""

from array import array
from collections.abc import Callable, Iterable
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import NamedTuple

from roquette.library.grouping import VARIOUS_ARTISTS, ArtistGroups
from roquette.library.index import ReleaseText
from roquette.library.releases import ALBUM, Catalogue, ReleaseDetails, Section, section
from roquette.library.service import Collection
from roquette.modules.grid import Grid
from roquette.modules.host import Context
from roquette.modules.rows import Ahead, Load, ReadNow, RowText, format_length
from roquette.modules.tracklist import TracksLeft


class Kind(Enum):
    """The kinds of pages."""

    ARTISTS = "artists"
    RELEASES = "releases"
    ARTIST = "artist"
    # An artist's recordings, beside the releases.
    RECORDINGS = "recordings"
    # A release's, or an artist's singletons'.
    TRACKS = "tracks"


@dataclass(frozen=True, slots=True)
class Page:
    kind: Kind
    # The MusicBrainz id of the artist, "" for the unknown one: the one
    # whose page it is, or the one the release is shown under.
    artist: str = ""
    # The release's id, 0 for the artist's singletons.
    release: int = 0


class Cell(Enum):
    """What a cell is."""

    ARTIST = "artist"
    RELEASE = "release"
    SINGLETONS = "singletons"


# What a cell is, wherever it is: an artist's MusicBrainz id, a release's
# id, or "" for the singletons.
type Key = tuple[Cell, str | int]


class Anchor(NamedTuple):
    """What a grid is scrolled to, however many columns it has: the first
    cell of a row, or the title above it, and how far into that."""

    cell: Key | None
    title: bool
    into: float


@dataclass(slots=True)
class Place:
    """A page as it was left."""

    page: Page
    current: Key | None = None
    # How far it's scrolled down, in logical pixels.
    y: float = 0.0
    # The columns the grid had then, and what was at the top of the view.
    columns: int = 0
    at: "Anchor | None" = None
    # Of a page of tracks, which has no grid.
    tracks: TracksLeft | None = None
    # The artist's releases for its recordings, and the other way round,
    # once both were shown.
    beside: "Place | None" = None


class Sort(Enum):
    """The orders, as they're shown."""

    ARTIST = "By Artist"
    NAME = "By Name"
    TITLE = "By Title"
    NEWEST = "Newest First"
    OLDEST = "Oldest First"
    ADDED = "Recently Added"


# Those a page has; the first is its order at first.
SORTS: dict[Kind, tuple[Sort, ...]] = {
    Kind.ARTISTS: (Sort.NAME, Sort.ADDED),
    Kind.RELEASES: (Sort.ARTIST, Sort.TITLE, Sort.NEWEST, Sort.OLDEST, Sort.ADDED),
    Kind.ARTIST: (Sort.NEWEST, Sort.OLDEST, Sort.TITLE, Sort.ADDED),
    Kind.RECORDINGS: (),
    Kind.TRACKS: (),
}


class Found(NamedTuple):
    """What the filter's query found, by id."""

    releases: AbstractSet[int]
    singletons: AbstractSet[int]


@dataclass(frozen=True, slots=True)
class Shelf:
    title: str
    cell: Cell
    # Of artists and singletons, the artist's place in `ArtistGroups`; of
    # releases, the group.
    refs: array[int] = field(default_factory=lambda: array("I"))


class Link(NamedTuple):
    """An artist's name in a cell's detail, which opens their page."""

    # The detail up to the name, which says where the name is.
    before: str
    name: str
    artist: str


class CellText(NamedTuple):
    title: str
    detail: str
    # The release whose cover it shows (0 for none), and its file.
    release: int
    cover: Path | None
    # The release's text is there: until then it may have a cover.
    read: bool
    links: tuple[Link, ...] = ()


class GridRow(NamedTuple):
    """A row of the grid: a shelf's title and how many cells it has, or
    the cells from `first` on."""

    y: float
    title: str
    total: int
    first: int
    cells: list[CellText]


class Tracks(NamedTuple):
    """Tracks for the live playlist (`roquette.modules.host.Actions`)."""

    ids: list[int]
    pinned: bool | tuple[bool, ...]


def _counted(count: int, what: str) -> str:
    return f"{count:,} {what}{'' if count == 1 else 's'}"


class Browse:
    """The pages, and the grid of the one shown.

    `cells_loaded` is called with the cells of the grid to show again, as
    their text or their cover arrived. `scale` repeats the library, to
    try the grids with a larger one.
    """

    def __init__(
        self,
        load: Load[ReleaseText],
        cells_loaded: Callable[[list[int]], None],
        read_now: ReadNow[ReleaseText] | None = None,
        *,
        cell_height: float = 1.0,
        title_height: float = 1.0,
        scale: int = 1,
    ) -> None:
        self._collection: Collection | None = None
        self._catalogue = Catalogue()
        # Of each group, the release's number in the index.
        self._numbers = array("I")
        # The artists' places in `ArtistGroups`, by MusicBrainz id.
        self._places: dict[str, int] = {}
        self._scale = max(1, scale)
        self._cell_height, self._title_height = cell_height, title_height
        self._columns = 1
        self._cells_loaded = cells_loaded
        self.releases: RowText[ReleaseText] = RowText(
            load, self._loaded, read_now=read_now
        )
        self._ahead = Ahead(self.releases)
        # The cells shown without their text or their cover, by release.
        self._waiting: dict[int, set[int]] = {}
        self._sorts = {kind: sorts[0] for kind, sorts in SORTS.items() if sorts}
        # The type of the releases shown, None for all.
        self.showing: Section | None = None
        self.found: Found | None = None
        # Each top page with the pages open on it, as they were left; and
        # those of the one shown.
        self._tops = {k: [Place(Page(k))] for k in (Kind.ARTISTS, Kind.RELEASES)}
        self._open = self._tops[Kind.ARTISTS]
        self.shelves: list[Shelf] = []
        self.grid = Grid()
        self.current = -1

    # The library

    @property
    def collection(self) -> Collection | None:
        return self._collection

    def set_library(self, collection: Collection, catalogue: Catalogue) -> None:
        """The collection, first or changed, and the catalogue of its
        groups' releases. Pages of what's gone are closed; the text shown
        stays until it's read again."""
        self._leave()
        self._collection, self._catalogue = collection, catalogue
        numbers = {i: n for n, i in enumerate(collection.index.releases.ids)}
        self._numbers = array(
            "I", (numbers.get(i, 0) for i in collection.groups.album_ids)
        )
        mbids = collection.index.credits.mbids
        artists = collection.artists.artists
        self._places = {mbids[number]: place for place, number in enumerate(artists)}
        self.releases.refresh()
        for places in self._tops.values():
            places[1:] = [p for p in places[1:] if self._exists(p.page)]
        self._show()

    def _exists(self, page: Page) -> bool:
        artists = page.kind in (Kind.ARTIST, Kind.RECORDINGS)
        if artists or not page.release:
            place = self._artist_place(page.artist)
            if place is None:
                return False
            singletons = self._artists.of_artist(place)[1]
            return artists or bool(singletons)
        assert self._collection is not None
        group = self._collection.groups.of_album(page.release)
        return group is not None and page.artist in self.credited(page.release)

    # The pages

    @property
    def page(self) -> Page:
        return self._open[-1].page

    @property
    def top(self) -> Page:
        """The top page the one shown was opened from."""
        return self._open[0].page

    @property
    def y(self) -> float:
        """How far down the page was scrolled when it was left."""
        return self._open[-1].y

    @y.setter
    def y(self, y: float) -> None:
        self._open[-1].y = y

    @property
    def tracks(self) -> TracksLeft | None:
        """How the page's tracks were when it was left."""
        return self._open[-1].tracks

    @tracks.setter
    def tracks(self, tracks: TracksLeft) -> None:
        self._open[-1].tracks = tracks

    @property
    def can_go_back(self) -> bool:
        return len(self._open) > 1

    def show_top(self, kind: Kind) -> None:
        """All artists or all releases, with the page that was open on
        them; if they're shown already, without it; and again, from the
        start."""
        if self.page.kind is kind:
            self.y = 0.0
            return
        self._leave()
        if self._open is self._tops[kind]:
            del self._open[1:]
        else:
            self._open = self._tops[kind]
        self._show()

    def open(self, page: Page) -> bool:
        """Open a page on top of the one shown, unless there's no such
        thing or it's the one shown."""
        if self._collection is None or page == self.page or not self._exists(page):
            return False
        self._leave()
        if self.can_go_back and self._open[-2].page == page:
            # From an artist's release to the artist: back.
            self._open.pop()
        else:
            self._open.append(Place(page))
        self._show()
        return True

    def show_recordings(self, shown: bool) -> None:
        """An artist's recordings instead of its releases, or its releases
        again: each as it was left, and both the same step back."""
        page, kind = self.page, Kind.RECORDINGS if shown else Kind.ARTIST
        if page.kind not in (Kind.ARTIST, Kind.RECORDINGS) or page.kind is kind:
            return
        self._leave()
        place = self._open[-1]
        if place.beside is None:
            place.beside = Place(Page(kind, page.artist), beside=place)
        self._open[-1] = place.beside
        self._show()

    @property
    def has_recordings(self) -> bool:
        """Various Artists have none: they're credited with releases
        only."""
        return self.page.artist != VARIOUS_ARTISTS

    def back(self) -> bool:
        if not self.can_go_back:
            return False
        self._open.pop()
        self._show()
        return True

    def _leave(self) -> None:
        """Keep what's selected on the page shown, and what's at the top
        of the view."""
        place = self._open[-1]
        place.current = self.key(self.current)
        place.columns, place.at = self._columns, None
        if place.y > 0 and self.grid.cells:
            cell, title, into = self._at(self.grid, place.y)
            place.at = Anchor(self.key(cell), title, into)

    @staticmethod
    def _at(grid: Grid, y: float) -> tuple[int, bool, float]:
        """The row of the grid at `y`: its first cell, whether it's the
        title above that, and how far into the row."""
        row = grid.rows_between(y, y).start
        # A title has the cell after it.
        return grid.firsts[row], grid.title(row) is not None, y - grid.tops[row]

    def _y_of(self, cell: int, title: bool, into: float) -> float:
        """Where that is in the grid shown."""
        return self.grid.tops[self.grid.row_of(cell) - (1 if title else 0)] + into

    # What the page shows

    @property
    def sorts(self) -> tuple[Sort, ...]:
        return SORTS[self.page.kind]

    @property
    def sort(self) -> Sort | None:
        return self._sorts.get(self.page.kind)

    def set_sort(self, sort: Sort) -> None:
        kind = self.page.kind
        if sort in SORTS[kind] and sort is not self._sorts[kind]:
            self._leave()
            self._sorts[kind] = sort
            self._show()

    def show_only(self, showing: Section | None) -> None:
        """The page of all releases has only those of this type; None for
        all of them."""
        if showing != self.showing:
            self._leave()
            self.showing = showing
            if self.page.kind is Kind.RELEASES:
                self._show()

    def types(self) -> list[Section | None]:
        """What `show_only` takes: all, and the types that there are
        releases of (or that's shown now)."""
        there: set[Section] = set()
        if self._collection is not None:
            # The singletons are groups too, without a release.
            ids = self._collection.groups.album_ids
            kinds, places = self._catalogue.kinds, self._catalogue.sections
            used = {s for i, s in zip(ids, places, strict=False) if i}
            there.update(kinds[s] for s in used)
        if self.showing is not None:
            there.add(self.showing)
        return [None, *sorted(there)]

    def filter(self, found: Found | None) -> None:
        """Only what a query found, on the top pages; None for all."""
        if found is not self.found:
            self._leave()
            self.found = found
            if self.page.kind in self._tops:
                self._show()

    def set_columns(self, columns: int) -> None:
        """The view's width changed: the cells at the top of it stay
        there."""
        columns = max(1, columns)
        if columns == self._columns:
            return
        self._columns = columns
        y, before = self.y, self.grid
        self._lay_out()
        if y <= 0 or not before.cells:
            return
        self.y = self._y_of(*self._at(before, y))

    def name(self) -> str:
        """The title of an artist's page, or of the singletons'."""
        page = self.page
        if page.kind is Kind.TRACKS:
            return "" if page.release else "Singletons"
        place = self._artist_place(page.artist)
        return self._artist_name(place) if place is not None else ""

    def summary(self) -> str:
        """What the page's grid has, under its title or the filter."""
        kind = self.page.kind
        if self._collection is None or kind in (Kind.TRACKS, Kind.RECORDINGS):
            return ""
        if kind is Kind.ARTIST:
            place = self._artist_place(self.page.artist)
            return self._artist_counts(place) if place is not None else ""
        if not self.grid.cells and self.found is not None:
            return "Nothing found"
        what = "artist" if kind is Kind.ARTISTS else "release"
        return _counted(self.grid.cells, what)

    def credited(self, album_id: int) -> dict[str, str]:
        """The artists credited with a release, by MusicBrainz id: their
        names."""
        assert self._collection is not None
        credits = self._collection.index.credits
        group = self._collection.groups.of_album(album_id)
        if group is None:
            return {}
        artists = credits.of_release(self._numbers[group])
        return {credits.mbids[a]: credits.names[a] for a in artists}

    # The grid

    def key(self, cell: int) -> Key | None:
        if not 0 <= cell < self.grid.cells:
            return None
        kind, ref = self._ref(cell)
        if kind is Cell.ARTIST:
            return kind, self._artist_id(ref)
        if kind is Cell.RELEASE:
            return kind, self._album_id(ref)
        return kind, ""

    def cell_of(self, key: Key | None) -> int:
        """The (first) cell of what `key` is, -1 if it isn't there."""
        if key is None:
            return -1
        for shelf, start in zip(self.shelves, self.grid.starts, strict=False):
            if shelf.cell is not key[0]:
                continue
            for n, ref in enumerate(shelf.refs):
                if self._key(shelf.cell, ref) == key:
                    return start + n
        return -1

    def _key(self, cell: Cell, ref: int) -> Key:
        if cell is Cell.ARTIST:
            return cell, self._artist_id(ref)
        return cell, self._album_id(ref) if cell is Cell.RELEASE else ""

    def row(self, row: int) -> GridRow:
        """A row of the grid; cells without their text yet are empty, and
        `cells_loaded` is called once it's there."""
        grid = self.grid
        y = grid.tops[row]
        shelf = grid.title(row)
        if shelf is not None:
            title = self.shelves[shelf].title
            return GridRow(y, title, len(self.shelves[shelf].refs), 0, [])
        cells = grid.row_cells(row)
        return GridRow(y, "", 0, cells.start, [self.cell(c) for c in cells])

    def cell(self, cell: int) -> CellText:
        kind, ref = self._ref(cell)
        album_id = self._shows_cover_of(cell)
        text = None
        if album_id:
            # The block around it first: with `read_now` it's read right
            # away.
            self._ahead.shown(cell, self.grid.cells, self._shows_cover_of)
            text = self.releases.get(album_id)
            if text is None or self.releases.is_stale(album_id):
                self._waiting.setdefault(album_id, set()).add(cell)
        cover = text.cover if text is not None else None
        read = text is not None or not album_id or self.releases.is_missing(album_id)
        if kind is Cell.ARTIST:
            return CellText(
                self._artist_name(ref), self._artist_counts(ref), album_id, cover, read
            )
        if kind is Cell.SINGLETONS:
            count = len(self._artists.of_artist(ref)[1])
            return CellText("Singletons", _counted(count, "track"), 0, None, True)
        if text is None:
            return CellText("", "", album_id, None, read)
        # Its own year, as in the tree.
        year = text.year or text.original_year
        parts = [str(year) if year else "", text.disambig]
        if self.page.kind is Kind.RELEASES:
            parts.insert(0, text.albumartist)
        elif text.albumartist != self.name():
            parts.append(text.albumartist)
        detail = " · ".join(part for part in parts if part)
        links = self._links(detail, text.albumartist, album_id)
        return CellText(text.title, detail, album_id, cover, read, links)

    def _links(self, detail: str, credit: str, album_id: int) -> tuple[Link, ...]:
        """The artists credited with the release, where the detail has
        their names; not the one whose page is shown."""
        # The credit is the first or the last part of the detail.
        first = self.page.kind is Kind.RELEASES
        if not credit or not (first or detail.endswith(credit)):
            return ()
        start = 0 if first else len(detail) - len(credit)
        end = start + len(credit)
        credited = self.credited(album_id)
        links = []
        at = start
        for artist, name in credited.items():
            found = detail.find(name, at, end) if name else -1
            if found >= 0:
                links.append(Link(detail[:found], name, artist))
                at = found + len(name)
        if not links and credited:
            # Credited under another name: all of it is the first one's.
            links.append(Link(detail[:start], credit, next(iter(credited))))
        if self.page.kind is not Kind.ARTIST:
            # No artist's page: "" is the unknown one's id, too.
            return tuple(links)
        return tuple(link for link in links if link.artist != self.page.artist)

    def artist_page(self, cell: int, link: int) -> Page | None:
        """The page that a link in a cell's detail opens."""
        if not 0 <= cell < self.grid.cells:
            return None
        links = self.cell(cell).links
        return Page(Kind.ARTIST, links[link].artist) if 0 <= link < len(links) else None

    def wait_for_cover(self, cells: Iterable[int], album_id: int) -> None:
        """The cells show the release's cover once it's loaded."""
        self._waiting.setdefault(album_id, set()).update(cells)

    def cover_loaded(self, album_id: int) -> None:
        self._loaded([album_id])

    def select(self, cell: int) -> None:
        if 0 <= cell < self.grid.cells:
            self.current = cell

    def navigate(self, key: str, height: float) -> None:
        self.current = self.grid.navigate(self.current, key, height)

    def page_of(self, cell: int) -> Page | None:
        """The page a cell opens."""
        if not 0 <= cell < self.grid.cells:
            return None
        kind, ref = self._ref(cell)
        if kind is Cell.ARTIST:
            return Page(Kind.ARTIST, self._artist_id(ref))
        if kind is Cell.SINGLETONS:
            return Page(Kind.TRACKS, self._artist_id(ref))
        album_id = self._album_id(ref)
        # Under the artist whose page it's on, or the first one credited.
        artist = self.page.artist
        if self.page.kind is not Kind.ARTIST:
            artist = next(iter(self.credited(album_id)))
        return Page(Kind.TRACKS, artist, album_id)

    def tracks_of(self, page: Page | None) -> Tracks:
        """The tracks of a release, of an artist, or its singletons, as
        the tree adds them: releases are pinned to their versions,
        singletons aren't."""
        collection = self._collection
        if page is None or collection is None:
            return Tracks([], False)
        if page.release:
            return Tracks(collection.album_tracks(page.release), True)
        place = self._artist_place(page.artist)
        if place is None or page.kind not in (Kind.ARTIST, Kind.TRACKS):
            return Tracks([], False)
        releases, singletons = self._artists.of_artist(place)
        ids = collection.index.tracks.ids
        singles = [ids[p] for p in singletons]
        if page.kind is Kind.TRACKS:
            return Tracks(singles, False)
        found = [
            i for g in releases for i in collection.album_tracks(self._album_id(g))
        ]
        if not singles:
            return Tracks(found, True)
        if not found:
            return Tracks(singles, False)
        flags = (*[True] * len(found), *[False] * len(singles))
        return Tracks(found + singles, flags)

    def context(self, page: Page | None) -> Context | None:
        """What a page is of, for the modules that follow the selection;
        None for a top page."""
        if page is None or page.kind in self._tops:
            return None
        # None for the unknown artist, as the tree.
        artist = None
        if page.artist:
            place = self._artist_place(page.artist)
            artist = self._artist_name(place) if place is not None else None
        return Context(release=page.release or None, artist=artist)

    def plain_text(self, cell: int) -> str:
        """A cell dragged elsewhere, as text: "artist – title"."""
        if not 0 <= cell < self.grid.cells:
            return ""
        kind, ref = self._ref(cell)
        if kind is Cell.ARTIST:
            return self._artist_name(ref)
        if kind is Cell.SINGLETONS:
            return f"{self._artist_name(ref)} – Singletons"
        text = self.releases.kept(self._album_id(ref))
        return f"{text.albumartist} – {text.title}" if text is not None else ""

    def drop_text(self) -> None:
        self.releases.clear()
        self._waiting.clear()
        self._ahead.reset()

    def close(self) -> None:
        self.releases.close()
        # Text that was read already isn't told of any more.
        self._waiting.clear()

    # Internals

    @property
    def _artists(self) -> ArtistGroups:
        assert self._collection is not None
        return self._collection.artists

    def _artist_place(self, mbid: str) -> int | None:
        return self._places.get(mbid)

    def _artist_id(self, place: int) -> str:
        assert self._collection is not None
        return self._collection.index.credits.mbids[self._artists.artists[place]]

    def _artist_name(self, place: int) -> str:
        assert self._collection is not None
        return self._collection.index.credits.names[self._artists.artists[place]]

    def _artist_counts(self, place: int) -> str:
        releases, singletons = self._artists.of_artist(place)
        counts = []
        if releases:
            counts.append(_counted(len(releases), "release"))
        if singletons:
            counts.append(_counted(len(singletons), "singleton"))
        return " · ".join(counts)

    def _album_id(self, group: int) -> int:
        assert self._collection is not None
        return self._collection.groups.album_ids[group]

    def _ref(self, cell: int) -> tuple[Cell, int]:
        shelf = self.grid.shelf_of(cell)
        found = self.shelves[shelf]
        return found.cell, found.refs[cell - self.grid.starts[shelf]]

    def _shows_cover_of(self, cell: int) -> int:
        """The release whose cover the cell shows, or 0."""
        kind, ref = self._ref(cell)
        if kind is Cell.RELEASE:
            return self._album_id(ref)
        if kind is Cell.SINGLETONS:
            return 0
        # The newest first.
        found = 0
        catalogue = self._catalogue
        for group in self._artists.of_artist(ref)[0]:
            if catalogue.covers[group]:
                if catalogue.kinds[catalogue.sections[group]] == ALBUM:
                    return self._album_id(group)
                found = found or self._album_id(group)
        return found

    def _show(self) -> None:
        """Lay out the page shown, with what was selected on it."""
        self.shelves = self._shelves()
        self._waiting.clear()
        self._lay_out()
        place = self._open[-1]
        self.current = self.cell_of(place.current)
        if place.at is not None and place.columns != self._columns:
            # The view's width changed since it was left.
            cell = self.cell_of(place.at.cell)
            if cell >= 0:
                place.y = self._y_of(cell, place.at.title, place.at.into)
        place.at = None

    def _lay_out(self) -> None:
        self.grid = Grid(
            [(shelf.title, len(shelf.refs)) for shelf in self.shelves],
            self._columns,
            self._cell_height,
            self._title_height,
        )
        self._ahead.reset()

    def _shelves(self) -> list[Shelf]:
        kind = self.page.kind
        if self._collection is None or kind in (Kind.TRACKS, Kind.RECORDINGS):
            return []
        if kind is Kind.ARTISTS:
            return [Shelf("", Cell.ARTIST, self._all_artists() * self._scale)]
        if kind is Kind.RELEASES:
            return [Shelf("", Cell.RELEASE, self._all_releases() * self._scale)]
        place = self._artist_place(self.page.artist)
        if place is None:
            return []
        releases, singletons = self._artists.of_artist(place)
        shelves = self._sections(self._sorted(releases, self._sorts[kind]))
        if singletons:
            shelves.append(Shelf("Singletons", Cell.SINGLETONS, array("I", [place])))
        return shelves

    def _sections(self, releases: array[int]) -> list[Shelf]:
        """The releases in a shelf for each section there is."""
        kinds, places = self._catalogue.kinds, self._catalogue.sections
        found = [Shelf(kind.title, Cell.RELEASE) for kind in kinds]
        for group in releases:
            found[places[group]].refs.append(group)
        return [shelf for shelf in found if shelf.refs]

    def _all_artists(self) -> array[int]:
        artists = self._artists
        places: Iterable[int] = range(len(artists))
        if self.found is not None:
            places = (place for place in places if self._is_found(place))
        if self._sorts[Kind.ARTISTS] is Sort.ADDED:
            added = self._catalogue.by_added
            # Those with singletons only last.
            places = sorted(
                places,
                key=lambda place: min(
                    (added[g] for g in artists.of_artist(place)[0]),
                    default=len(added),
                ),
            )
        return array("I", places)

    def _is_found(self, place: int) -> bool:
        assert self.found is not None and self._collection is not None
        releases, singletons = self._artists.of_artist(place)
        ids = self._collection.index.tracks.ids
        return any(self._album_id(g) in self.found.releases for g in releases) or any(
            ids[p] in self.found.singletons for p in singletons
        )

    def _all_releases(self) -> array[int]:
        # In the artists' order, each once: under its first artist there.
        groups = array("I", dict.fromkeys(self._artists.releases))
        if self.found is not None:
            found = self.found.releases
            groups = array("I", (g for g in groups if self._album_id(g) in found))
        if self.showing is not None:
            kinds, places = self._catalogue.kinds, self._catalogue.sections
            wanted = kinds.index(self.showing) if self.showing in kinds else -1
            groups = array("I", (g for g in groups if places[g] == wanted))
        return self._sorted(groups, self._sorts[Kind.RELEASES])

    def _sorted(self, groups: array[int], sort: Sort) -> array[int]:
        assert self._collection is not None
        catalogue = self._catalogue
        if sort is Sort.TITLE:
            return array("I", sorted(groups, key=catalogue.by_title.__getitem__))
        if sort is Sort.ADDED:
            return array("I", sorted(groups, key=catalogue.by_added.__getitem__))
        if sort is Sort.OLDEST:
            return array("I", sorted(groups, key=catalogue.by_age.__getitem__))
        if sort is Sort.NEWEST:
            ranks, numbers = self._collection.index.credits.ranks, self._numbers
            return array("I", sorted(groups, key=lambda g: ranks[numbers[g]]))
        return groups

    def _loaded(self, ids: Iterable[int]) -> None:
        cells: set[int] = set()
        for album_id in ids:
            cells |= self._waiting.pop(album_id, set())
        if cells:
            self._cells_loaded(sorted(cells))


# A release's page


class Header(NamedTuple):
    """What's above a page's tracks."""

    title: str
    # The artists with pages of their own: MusicBrainz ids and names.
    artists: tuple[tuple[str, str], ...]
    # The details, a line each.
    lines: tuple[str, ...]


def release_header(details: ReleaseDetails, credited: dict[str, str]) -> Header:
    """`credited` as `Browse.credited` has them."""
    # The unknown artist's page, by the name the release has for it.
    unknown = details.albumartist or "Unknown"
    artists = tuple((i, name if i else unknown) for i, name in credited.items())
    date, original = _date(details.date), _date(details.original_date)
    if not date:
        date = original
    elif original and original != date and not date.startswith(f"{original}-"):
        date = f"{date} (first released {original})"
    types = section(details.types).title if details.types else ""
    added = ""
    if details.added:
        added = f"Added {datetime.fromtimestamp(details.added):%Y-%m-%d}"
    lines = (
        (date, types, details.disambig),
        (
            _counted(details.tracks, "track"),
            format_length(details.length),
            " + ".join(details.media),
        ),
        (
            " ".join(part for part in (details.label, details.catalognum) if part),
            details.country,
            details.barcode,
        ),
        (", ".join(details.genres),),
        (added,),
    )
    joined = (" · ".join(part for part in line if part) for line in lines)
    return Header(details.title, artists, tuple(line for line in joined if line))


def singletons_header(collection: Collection, artist: str) -> Header:
    """Of the page of an artist's singletons."""
    credits, tracks = collection.index.credits, collection.index.tracks
    number = credits.mbids.index(artist)
    place = collection.artists.artists.index(number)
    singletons = collection.artists.of_artist(place)[1]
    length = format_length(sum(tracks.lengths[p] for p in singletons))
    line = f"{_counted(len(singletons), 'track')} · {length}"
    return Header("Singletons", ((artist, credits.names[number]),), (line,))


def _date(date: tuple[int, int, int]) -> str:
    """As much of it as is known: "1979-11-30", "1979-11", "1979"."""
    year, month, day = date
    if not year:
        return ""
    if not month:
        return str(year)
    return f"{year}-{month:02}-{day:02}" if day else f"{year}-{month:02}"
