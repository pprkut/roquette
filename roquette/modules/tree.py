# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The collection tree: artists, their releases, a release's media and
its tracks, as beets groups them (`roquette.library.grouping`).

The artists are the ones credited, by MusicBrainz id: a release of
Christina Aguilera feat. Redman is under Christina Aguilera and under
Redman, and nothing without ids is under "Unknown", at the end. A
separator row with the letter of their sort names comes before each
letter's artists, as in Amarok 1.4's collection browser; it's passed
over by the keys and can't be selected or added. Various Artists are
first, before any separator.
Releases are beets albums, so an album and a single of the same name
stay apart; an artist's singletons are a node of their own, after the
artist's releases; a release shows its media only if it has more than
one. A track the library has other versions of (`Collection.versions`)
is under every release it's on, and has all its versions within, the
best first. The tree shows the whole collection, or the tracks a beets
query found (`Outline`): the artists, releases and media that have any
of them, and only those tracks; their versions are all there.

Only what's expanded is laid out as rows, kept as columns (`array`s)
of a few bytes a row, so that even the whole tree expanded costs
little. Rows are made when the view asks for them; their text is read
by id, as the cover grid's (`roquette.modules.rows`): the artists'
names are in the index, the text of releases, media and
tracks is read for the rows around the ones shown.

What's expanded is kept by what the rows are (an artist's id, a
release's id, …), not by their place, so it stays when the library
changes. The tree browsed and the tree of a search are expanded each
on its own: a search expands what it found if that fits on a few
screens, and clearing the search shows the tree as it was.
"""

from array import array
from bisect import bisect_left, bisect_right
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from enum import IntEnum
from itertools import accumulate, groupby
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from roquette.library.index import MediumText, ReleaseText, TrackText
from roquette.library.recordings import VersionText, version_detail
from roquette.library.service import Collection
from roquette.modules.host import Context
from roquette.modules.rows import BLOCK, RowText, format_length

# A search expands what it found down to the tracks if that's at most
# this many rows, else down to the releases if they fit.
EXPAND_FOUND = 200


class Kind(IntEnum):
    ARTIST = 0
    # A release, or an album artist's singletons.
    RELEASE = 1
    MEDIUM = 2
    TRACK = 3
    # The letter the artists after it are under; not a row to select.
    SEPARATOR = 4
    # A version of the track before it.
    VERSION = 5


# What a row is, whatever its place: ("letter", letter, copy) for a
# separator, ("artist", id, copy),
# ("release", artist id, album id, copy), ("singletons", artist id,
# copy), ("medium", artist id, album id, disc, copy), ("track", artist
# id, item id, copy), ("version", artist id, item id, id of the version,
# copy). The artist id is the MusicBrainz id of the artist
# the row is under ("" for the unknown artist): a release of two
# artists is two rows, each expanded on its own.
type Key = tuple[str | int, ...]


@dataclass(frozen=True, slots=True)
class Outline:
    """The tracks the tree shows, by artist (`ArtistGroups`).

    Each artist's releases and its singletons are its groups, numbered
    in the tree's order; `artist_starts` is the group where each shown
    artist's start (and the end). The tracks shown are numbered by
    offset in that order too: `positions` is each one's position in the
    index (a release of two artists is there twice), `starts` the
    offset where each group's start (and the end). `groups` is the
    collection's group of each (of its first track for singletons).
    `copies` repeats it all (the views' `scale`): offsets, groups and
    artists count on through the copies. The versions of a track are
    numbered from `offset * stride` on.
    """

    collection: Collection
    positions: array[int]
    groups: array[int]
    album_ids: array[int]
    starts: array[int]
    artists: array[int]
    artist_starts: array[int]
    # Each shown artist's letter (`ArtistGroups.letters`).
    letters: list[str | None]
    # The most versions a track has.
    stride: int
    searching: bool = False
    copies: int = 1

    @property
    def size(self) -> int:
        """The tracks shown, in one copy."""
        return self.starts[-1]

    def __len__(self) -> int:
        return self.size * self.copies

    @property
    def artist_count(self) -> int:
        return len(self.artists) * self.copies

    @property
    def group_count(self) -> int:
        return len(self.album_ids) * self.copies

    def position(self, offset: int) -> int:
        """The index position of the shown track `offset`."""
        return self.positions[offset % self.size]

    def item_id(self, offset: int) -> int:
        return self.collection.index.tracks.ids[self.position(offset)]

    def versions(self, offset: int) -> tuple[int, ...]:
        """The ids of a shown track's versions, itself among them, the
        best first; none if it's the only one."""
        return self.collection.versions.get(self.item_id(offset), ())

    def version_refs(self, offset: int) -> range:
        """The numbers of a shown track's versions."""
        start = offset * self.stride
        return range(start, start + len(self.versions(offset)))

    def version_id(self, ref: int) -> int:
        """The version numbered `ref`."""
        offset, number = divmod(ref, self.stride)
        return self.versions(offset)[number]

    def group_tracks(self, group: int) -> range:
        """The offsets of a shown group's tracks."""
        copy, number = divmod(group, len(self.album_ids))
        base = copy * self.size
        return range(self.starts[number] + base, self.starts[number + 1] + base)

    def artist_groups(self, artist: int) -> range:
        """An artist's shown groups."""
        copy, number = divmod(artist, len(self.artists))
        base = copy * len(self.album_ids)
        starts = self.artist_starts
        return range(starts[number] + base, starts[number + 1] + base)

    def group_of(self, offset: int) -> int:
        copy, rest = divmod(offset, self.size)
        number = bisect_right(self.starts, rest, hi=len(self.album_ids)) - 1
        return number + copy * len(self.album_ids)

    def artist_of(self, group: int) -> int:
        """The shown artist a shown group is under."""
        copy, number = divmod(group, len(self.album_ids))
        found = bisect_right(self.artist_starts, number, hi=len(self.artists)) - 1
        return found + copy * len(self.artists)

    def _credited(self, artist: int) -> int:
        return self.artists[artist % len(self.artists)]

    def artist_name(self, artist: int) -> str:
        return self.collection.index.credits.names[self._credited(artist)]

    def artist_letter(self, artist: int) -> str | None:
        """The letter the artist is under: "" for the unknown artist, None
        for Various Artists, which have no separator."""
        return self.letters[artist % len(self.artists)]

    def artist_id(self, artist: int) -> str:
        """The artist's MusicBrainz id, "" for the unknown artist."""
        return self.collection.index.credits.mbids[self._credited(artist)]

    def album_id(self, group: int) -> int:
        """The release of a shown group, 0 for singletons."""
        return self.album_ids[group % len(self.album_ids)]

    def copy_of_group(self, group: int) -> int:
        return group // len(self.album_ids)

    def has_media(self, group: int) -> bool:
        """Whether a release has more than one medium (in the library,
        not only among the tracks shown)."""
        if not self.album_id(group):
            return False
        groups = self.collection.groups
        span = groups.tracks(self.groups[group % len(self.album_ids)])
        discs = self.collection.index.tracks.discs
        return discs[span.start] != discs[span.stop - 1]

    def disc(self, offset: int) -> int:
        return self.collection.index.tracks.discs[self.position(offset)]

    def medium_tracks(self, offset: int) -> range:
        """The offsets of the tracks of the medium starting at `offset`."""
        end = self.group_tracks(self.group_of(offset)).stop
        disc = self.disc(offset)
        stop = offset + 1
        while stop < end and self.disc(stop) == disc:
            stop += 1
        return range(offset, stop)

    def media(self, group: int) -> list[int]:
        """Where the media of a shown release start, among its offsets."""
        span = self.group_tracks(group)
        starts = []
        disc = None
        for offset in span:
            this = self.disc(offset)
            if this != disc:
                starts.append(offset)
                disc = this
        return starts


def outline(
    collection: Collection, found: array[int] | None = None, copies: int = 1
) -> Outline:
    """The outline of the tracks at the positions `found` in the index
    (in its order, a search's), or of all."""
    by_artist = collection.artists
    groups = collection.groups
    positions, starts = array("I"), array("I")
    shown_groups, album_ids = array("I"), array("q")
    artists, artist_starts = array("I"), array("I")
    letters: list[str | None] = []
    wanted = set(found) if found is not None else None
    for n, artist in enumerate(by_artist.artists):
        first = len(album_ids)
        releases, singletons = by_artist.of_artist(n)
        for group in releases:
            span = groups.tracks(group)
            if found is None:
                tracks: Iterable[int] = span
            else:
                start = bisect_left(found, span.start)
                tracks = found[start : bisect_left(found, span.stop, lo=start)]
                if not tracks:
                    continue
            shown_groups.append(group)
            album_ids.append(groups.album_ids[group])
            starts.append(len(positions))
            positions.extend(tracks)
        if wanted is not None:
            singletons = array("I", (p for p in singletons if p in wanted))
        if singletons:
            shown_groups.append(groups.of_track(singletons[0]))
            album_ids.append(0)
            starts.append(len(positions))
            positions.extend(singletons)
        if len(album_ids) > first:
            artists.append(artist)
            artist_starts.append(first)
            letters.append(by_artist.letters[n])
    starts.append(len(positions))
    artist_starts.append(len(album_ids))
    return Outline(
        collection,
        positions,
        shown_groups,
        album_ids,
        starts,
        artists,
        artist_starts,
        letters,
        max(map(len, collection.versions.values()), default=1),
        found is not None,
        max(1, copies),
    )


def positions_of(collection: Collection, ids: Iterable[int]) -> array[int]:
    """The positions in the index of the tracks `ids`, in its order;
    ids not in it are left out."""
    wanted = set(ids)
    return array(
        "I",
        (p for p, i in enumerate(collection.index.tracks.ids) if i in wanted),
    )


class TreeRowText(NamedTuple):
    kind: int
    depth: int
    expandable: bool
    expanded: bool
    # A release's year, a track's number, "best" for the best version.
    number: str
    # A version's is the release it's on.
    title: str
    # A release's types and disambiguation, a medium's media, a track's
    # artist where it isn't the album artist's, what's different about a
    # version.
    detail: str
    length: str
    # A track's on a release's page (`roquette.modules.tracklist`): its
    # format and sampling, and its rating in half stars.
    quality: str = ""
    rating: int = 0


class Texts(Protocol):
    """Where the text of the rows comes from (the library service)."""

    def track_text(self, ids: Iterable[int]) -> Awaitable[dict[int, TrackText]]: ...

    def release_text(self, ids: Iterable[int]) -> Awaitable[dict[int, ReleaseText]]: ...

    def medium_text(self, ids: Iterable[int]) -> Awaitable[dict[int, MediumText]]: ...

    def version_text(self, ids: Iterable[int]) -> Awaitable[dict[int, VersionText]]: ...

    def track_text_now(self, ids: Iterable[int]) -> dict[int, TrackText] | None: ...

    def release_text_now(self, ids: Iterable[int]) -> dict[int, ReleaseText] | None: ...

    def medium_text_now(self, ids: Iterable[int]) -> dict[int, MediumText] | None: ...

    def version_text_now(self, ids: Iterable[int]) -> dict[int, VersionText] | None: ...


def release_detail(release: ReleaseText) -> str:
    """A release's types other than "album", and its disambiguation."""
    types = ", ".join(t for t in release.albumtypes if t.lower() != "album")
    return " · ".join(part for part in (types, release.disambig) if part)


# The kind of row of each key.
_KINDS = {
    "artist": Kind.ARTIST,
    "release": Kind.RELEASE,
    "singletons": Kind.RELEASE,
    "medium": Kind.MEDIUM,
    "track": Kind.TRACK,
    "letter": Kind.SEPARATOR,
    "version": Kind.VERSION,
}

# The kinds of rows the view shows as two of its own (`ViewRows`).
_TALL = frozenset({Kind.RELEASE, Kind.VERSION})

# Which text a row's text is: the releases', the media's, the tracks',
# the versions'. And the covers of releases, by album id.
_RELEASE, _MEDIUM, _TRACK, _COVER, _VERSION = 0, 1, 2, 3, 4


class Tree:
    """The rows of the tree: of the whole collection, or of the outline
    `shown`.

    `rows_loaded` is called with rows shown without their text once it
    has arrived; `copies` repeats the library, as Browse's `scale`.
    """

    # The depth of a release's row; its media and tracks are within it.
    _release_depth = 1

    def __init__(
        self,
        collection: Collection,
        texts: Texts,
        rows_loaded: Callable[[list[int]], None],
        copies: int = 1,
        shown: Outline | None = None,
    ) -> None:
        self.copies = copies
        # The height of a release's or a version's row, in rows (the view
        # shows it as two, `ViewRows`), for the page keys.
        self.tall_height = 1.0
        self.outline = shown or outline(collection, copies=copies)
        self._rows_loaded = rows_loaded
        self.releases: RowText[ReleaseText] = RowText(
            texts.release_text,
            lambda ids: self._loaded(_RELEASE, ids),
            read_now=texts.release_text_now,
        )
        self.media: RowText[MediumText] = RowText(
            texts.medium_text,
            lambda ids: self._loaded(_MEDIUM, ids),
            read_now=texts.medium_text_now,
        )
        self.tracks: RowText[TrackText] = RowText(
            texts.track_text,
            lambda ids: self._loaded(_TRACK, ids),
            read_now=texts.track_text_now,
        )
        self.versions: RowText[VersionText] = RowText(
            texts.version_text,
            lambda ids: self._loaded(_VERSION, ids),
            read_now=texts.version_text_now,
        )
        # The rows: what each is, and its depth. A row's `ref` is an
        # artist's number for artists, a group's for releases, the
        # offset of its (first) track for media and tracks, a version's
        # number for versions.
        self._kinds = array("B")
        self._refs = array("I")
        self._depths = array("B")
        # What's expanded while browsing, and in the search shown.
        self._browsed: set[Key] = set()
        self._found: set[Key] = set()
        self.current = -1
        # Rows shown without their text, by the text's kind and id.
        self._waiting: dict[tuple[int, int], set[int]] = {}
        # The block of rows whose text was asked for last.
        self._block = -1
        # Rows asked for, and those shown without their text, for the
        # measurements.
        self.reads = 0
        self.empty = 0
        self._lay_out()

    def __len__(self) -> int:
        return len(self._kinds)

    @property
    def searching(self) -> bool:
        return self.outline.searching

    @property
    def _expanded(self) -> set[Key]:
        return self._found if self.searching else self._browsed

    def kind(self, row: int) -> Kind:
        return Kind(self._kinds[row])

    def depth(self, row: int) -> int:
        return self._depths[row]

    @property
    def kinds(self) -> bytes:
        """The kind of each row, for `ViewRows`."""
        return self._kinds.tobytes()

    def cover(self, row: int) -> tuple[int, Path | None] | None:
        """The album id and cover file (None if it has none) of a
        release's row, or of the release a version is on; None for other
        rows, singletons, and a release whose text isn't read yet."""
        kind, ref, out = self._kinds[row], self._refs[row], self.outline
        album_id: int | None = None
        if kind == Kind.RELEASE:
            album_id = out.album_id(ref)
        elif kind == Kind.VERSION:
            album_id = out.collection.release_of(out.version_id(ref))
        if not album_id:
            return None
        if kind == Kind.VERSION:
            release = self._text(self.releases, _RELEASE, album_id, row)
        else:
            # The row waits for it already, as it shows its text.
            release = self.releases.get(album_id)
        if release is None:
            return None
        return album_id, release.cover

    def wait_for_cover(self, row: int, album_id: int) -> None:
        """The row shows the release's cover once it's loaded
        (`covers_loaded`), wherever the row is by then."""
        self._waiting.setdefault((_COVER, album_id), set()).add(row)

    def covers_loaded(self, album_ids: Iterable[int]) -> None:
        """`rows_loaded` is called with the rows waiting for them."""
        self._loaded(_COVER, album_ids)

    def is_expandable(self, row: int) -> bool:
        """Whether the row has rows within: a track only if it has other
        versions."""
        kind = self._kinds[row]
        if kind == Kind.TRACK:
            return bool(self.outline.versions(self._refs[row]))
        return kind not in (Kind.SEPARATOR, Kind.VERSION)

    def is_expanded(self, row: int) -> bool:
        return row + 1 < len(self) and self._depths[row + 1] > self._depths[row]

    # Changes of what's shown

    def show(
        self,
        collection: Collection,
        positions: array[int] | None,
        *,
        again: bool = False,
    ) -> None:
        """Show the tracks at `positions` in the index (a search's), or
        all. A new search expands what it found, if it fits; the same
        search run `again` (the library changed) keeps what's expanded."""
        selected = self._selected()
        self.outline = outline(collection, positions, self.copies)
        if positions is not None and not again:
            self._found = set()
            self._expand_found()
        self._relayout(selected)

    def collection_changed(self, collection: Collection) -> None:
        """The library changed: the text shown stays until it's read
        again. A search shown stays as it is (its outline is of the
        collection it ran on) until it's run again (`show`)."""
        for text in self._texts:
            text.refresh()
        if not self.searching:
            selected = self._selected()
            self.outline = outline(collection, copies=self.copies)
            self._relayout(selected)

    def expand(self, row: int) -> int:
        """Expand a row; returns how many rows were inserted after it."""
        if self.is_expanded(row) or not self.is_expandable(row):
            return 0
        self._expanded.add(self.key(row))
        kinds, refs, depths = array("B"), array("I"), array("B")
        self._children(row, kinds, refs, depths)
        start = row + 1
        self._kinds[start:start] = kinds
        self._refs[start:start] = refs
        self._depths[start:start] = depths
        self._inserted(start, len(kinds))
        return len(kinds)

    def collapse(self, row: int) -> int:
        """Collapse a row; returns how many rows were removed after it.
        What's expanded within it stays so for when it's expanded again."""
        if not self.is_expanded(row):
            return 0
        self._expanded.discard(self.key(row))
        start = row + 1
        stop = self._subtree_end(row)
        del self._kinds[start:stop]
        del self._refs[start:stop]
        del self._depths[start:stop]
        self._removed(start, stop - start)
        return stop - start

    def toggle(self, row: int) -> tuple[int, int]:
        """Expand or collapse a row: the first row after it and how many
        were inserted, or removed if negative."""
        if self.is_expanded(row):
            return row + 1, -self.collapse(row)
        return row + 1, self.expand(row)

    def expand_all(self) -> None:
        """Expand the whole tree, down to the tracks."""
        out = self.outline
        for artist in range(out.artist_count):
            self._expanded.add(self._key(Kind.ARTIST, artist))
            for group in out.artist_groups(artist):
                self._expand_group(group)
        self._relayout()

    def expand_within(self, row: int) -> list[tuple[int, int]]:
        """Expand a row and everything within it, down to the tracks (a
        track's own versions, not those of the tracks within). Only the
        rows after it change: returns the changes, in order, each as
        `toggle` does."""
        if not self.is_expandable(row):
            return []
        kind = self.kind(row)
        selected = self._selected()
        removed = self.collapse(row)
        ref = self._refs[row]
        if kind is Kind.ARTIST:
            for group in self.outline.artist_groups(ref):
                self._expand_group(group)
        elif kind is Kind.RELEASE:
            self._expand_group(ref)
        inserted = self.expand(row)
        if selected is not None:
            self.current = self.row_of(selected)
        return [(row + 1, -removed), (row + 1, inserted)]

    def collapse_all(self) -> None:
        """Collapse every row; a row selected within an album artist
        gives its selection to the artist."""
        top = self.current
        if 0 <= top < len(self):
            while self._depths[top]:
                top = self.parent(top)
        selected = self.key(top) if 0 <= top < len(self) else None
        self._expanded.clear()
        self._relayout(selected)

    # Rows

    def row(self, row: int) -> TreeRowText:
        """The row's text; empty until it's read (or as it was before the
        library changed), then `rows_loaded` is called with the rows to
        show again."""
        self.reads += 1
        self._ahead(row)
        kind = self._kinds[row]
        ref = self._refs[row]
        depth = self._depths[row]
        expanded = self.is_expanded(row)
        out = self.outline
        if kind == Kind.SEPARATOR:
            letter = out.artist_letter(ref) or ""
            return TreeRowText(kind, depth, False, False, "", letter, "", "")
        if kind == Kind.ARTIST:
            name = out.artist_name(ref)
            return TreeRowText(kind, depth, True, expanded, "", name, "", "")
        if kind == Kind.RELEASE:
            album_id = out.album_id(ref)
            if not album_id:
                count = len(out.group_tracks(ref))
                tracks = f"{count} track{'' if count == 1 else 's'}"
                return TreeRowText(
                    kind, depth, True, expanded, "", "Singletons", tracks, ""
                )
            release = self._text(self.releases, _RELEASE, album_id, row)
            if release is None:
                return TreeRowText(kind, depth, True, expanded, "", "", "", "")
            # Its own year, a reissue's too.
            year = release.year or release.original_year
            return TreeRowText(
                kind,
                depth,
                True,
                expanded,
                str(year) if year else "",
                release.title,
                release_detail(release),
                "",
            )
        if kind == Kind.MEDIUM:
            disc = out.disc(ref)
            medium = self._text(self.media, _MEDIUM, out.item_id(ref), row)
            title = f"Disc {disc}"
            if medium is not None and medium.disctitle:
                title = f"{title}: {medium.disctitle}"
            media = medium.media if medium is not None else ""
            return TreeRowText(kind, depth, True, expanded, "", title, media, "")
        if kind == Kind.VERSION:
            offset = ref // out.stride
            # The others' too: the row says what's different about this one.
            texts = {
                i: found
                for i in out.versions(offset)
                if (found := self._text(self.versions, _VERSION, i, row))
            }
            version = texts.get(out.version_id(ref))
            if version is None:
                return TreeRowText(kind, depth, False, False, "", "", "", "")
            return TreeRowText(
                kind,
                depth,
                False,
                False,
                "" if ref % out.stride else "best",
                version.release,
                version_detail(version, texts.get(out.item_id(offset)), texts.values()),
                format_length(version.length),
            )
        track = self._text(self.tracks, _TRACK, out.item_id(ref), row)
        expandable = self.is_expandable(row)
        if track is None:
            return TreeRowText(kind, depth, expandable, expanded, "", "", "", "")
        group = out.group_of(ref)
        on_release = bool(out.album_id(group))
        artist = track.artist if track.artist != self._shown_artist(group) else ""
        return TreeRowText(
            kind,
            depth,
            expandable,
            expanded,
            str(track.track) if on_release and track.track else "",
            track.title,
            artist,
            format_length(track.length),
        )

    def key(self, row: int) -> Key:
        return self._key(Kind(self._kinds[row]), self._refs[row])

    def row_of(self, key: Key) -> int:
        """The row of what `key` is, or -1 if it isn't shown."""
        kind = _KINDS[str(key[0])]
        kinds = self._kinds
        for row in range(len(self)):
            # Only the rows of its kind make a key.
            if kinds[row] == kind and self._key(kind, self._refs[row]) == key:
                return row
        return -1

    def parent(self, row: int) -> int:
        """The row the row is in, or -1 for an artist."""
        depth = self._depths[row]
        while row > 0:
            row -= 1
            if self._depths[row] < depth:
                return row
        return -1

    def tracks_of(self, row: int) -> tuple[list[int], bool | tuple[bool, ...]]:
        """The ids of the tracks of a row (those shown), and whether they're
        pinned to these versions: a release's, a medium's, an artist's
        releases', a version, but not a track on its own or the
        singletons. An artist with both has a flag for each track."""
        out = self.outline
        kind, ref = self.kind(row), self._refs[row]
        if kind is Kind.SEPARATOR:
            return [], False
        if kind is Kind.VERSION:
            return [out.version_id(ref)], True
        if kind is Kind.ARTIST:
            ids: list[int] = []
            flags: list[bool] = []
            for group in out.artist_groups(ref):
                tracks = out.group_tracks(group)
                ids.extend(out.item_id(offset) for offset in tracks)
                flags.extend([bool(out.album_id(group))] * len(tracks))
            if len(set(flags)) > 1:
                return ids, tuple(flags)
            return ids, all(flags)
        if kind is Kind.RELEASE:
            span: Iterable[int] = out.group_tracks(ref)
            pinned = bool(out.album_id(ref))
        elif kind is Kind.MEDIUM:
            span = out.medium_tracks(ref)
            pinned = True
        else:
            span = range(ref, ref + 1)
            pinned = False
        return [out.item_id(offset) for offset in span], pinned

    def context(self, row: int) -> Context:
        """What the row is, for the modules that follow the selection."""
        out = self.outline
        kind, ref = self.kind(row), self._refs[row]
        if kind is Kind.SEPARATOR:
            return Context()
        if kind is Kind.ARTIST:
            return Context(artist=self._artist(ref))
        if kind is Kind.VERSION:
            # On its own release, not the one it's shown under.
            offset = ref // out.stride
            artist = self._artist(out.artist_of(out.group_of(offset)))
            version = out.version_id(ref)
            release = out.collection.release_of(version)
            return Context(track=version, release=release, artist=artist)
        group = ref if kind is Kind.RELEASE else out.group_of(ref)
        artist = self._artist(out.artist_of(group))
        release = out.album_id(group) or None
        if kind is Kind.TRACK:
            return Context(track=out.item_id(ref), release=release, artist=artist)
        return Context(release=release, artist=artist)

    def navigate(self, key: str, page: int) -> tuple[int, tuple[int, int] | None]:
        """Move the selection, or expand (right) and collapse (left) the
        row selected. Returns the row selected and, if rows were inserted
        or removed, what `toggle` returns."""
        if not len(self):
            return -1, None
        last = len(self) - 1
        current = self.current
        if current < 0:
            self.current = self._selectable(0, 1)
            return self.current, None
        if key == "right":
            if self.is_expandable(current):
                if not self.is_expanded(current):
                    return current, self.toggle(current)
                self.current = current + 1
            return self.current, None
        if key == "left":
            if self.is_expanded(current):
                return current, self.toggle(current)
            parent = self.parent(current)
            if parent >= 0:
                self.current = parent
            return self.current, None
        moves = {
            "up": current - 1,
            "down": current + 1,
            "page-up": self._paged(current, page, -1),
            "page-down": self._paged(current, page, 1),
            "home": 0,
            "end": last,
        }
        target = max(0, min(last, moves.get(key, current)))
        # Past a separator, in the direction of the move.
        step = -1 if key in ("up", "page-up", "end") else 1
        self.current = self._selectable(target, step)
        return self.current, None

    def _paged(self, row: int, page: int, step: int) -> int:
        """The row a page (of `page` rows' height) away, in the direction
        of `step`: fewer rows where some are taller."""
        kinds = self._kinds
        start, height = row, 0.0
        while 0 <= row + step < len(kinds):
            kind = kinds[row + step]
            height += self.tall_height if kind in _TALL else 1.0
            # At least a row.
            if height > page and row != start:
                break
            row += step
        return row

    def _selectable(self, row: int, step: int) -> int:
        """The row, or the nearest one that isn't a separator: in the
        direction of `step` first, then the other way."""
        kinds = self._kinds
        for direction in (step, -step):
            found = row
            while 0 <= found < len(kinds) and kinds[found] == Kind.SEPARATOR:
                found += direction
            if 0 <= found < len(kinds):
                return found
        return -1

    def drop_text(self) -> None:
        for text in self._texts:
            text.clear()
        self._waiting.clear()
        self._block = -1

    def close(self) -> None:
        for text in self._texts:
            text.close()

    # Internals

    @property
    def _texts(
        self,
    ) -> tuple[RowText[Any], ...]:
        return (self.releases, self.media, self.tracks, self.versions)

    def _shown_artist(self, group: int) -> str:
        """The artist whose tracks in a shown group don't show theirs."""
        out = self.outline
        return out.artist_name(out.artist_of(group))

    def _artist(self, artist: int) -> str | None:
        """An artist's name for the context; None for the unknown one."""
        out = self.outline
        return out.artist_name(artist) if out.artist_id(artist) else None

    def _key(self, kind: Kind, ref: int) -> Key:
        out = self.outline
        if kind is Kind.SEPARATOR:
            return ("letter", out.artist_letter(ref) or "", ref // len(out.artists))
        if kind is Kind.ARTIST:
            return ("artist", out.artist_id(ref), ref // len(out.artists))
        offset = ref // out.stride if kind is Kind.VERSION else ref
        group = ref if kind is Kind.RELEASE else out.group_of(offset)
        artist = out.artist_id(out.artist_of(group))
        if kind is Kind.RELEASE:
            copy = out.copy_of_group(ref)
            album_id = out.album_id(ref)
            if album_id:
                return ("release", artist, album_id, copy)
            return ("singletons", artist, copy)
        copy = offset // out.size
        if kind is Kind.VERSION:
            return ("version", artist, out.item_id(offset), out.version_id(ref), copy)
        if kind is Kind.MEDIUM:
            return ("medium", artist, out.album_id(group), out.disc(ref), copy)
        return ("track", artist, out.item_id(ref), copy)

    def _expand_group(self, group: int) -> None:
        out = self.outline
        self._expanded.add(self._key(Kind.RELEASE, group))
        if out.has_media(group):
            for medium in out.media(group):
                self._expanded.add(self._key(Kind.MEDIUM, medium))

    def _expand_found(self) -> None:
        """Expand a search's tree as far as it fits in `EXPAND_FOUND` rows."""
        out = self.outline
        to_releases = self._separators() + out.artist_count + out.group_count
        if to_releases > EXPAND_FOUND:
            return
        media = sum(
            len(out.media(group))
            for group in range(out.group_count)
            if out.has_media(group)
        )
        everything = to_releases + media + len(out) <= EXPAND_FOUND
        for artist in range(out.artist_count):
            self._found.add(self._key(Kind.ARTIST, artist))
            if everything:
                for group in out.artist_groups(artist):
                    self._expand_group(group)

    def _separators(self) -> int:
        """How many separators the artists shown have."""
        out = self.outline
        letters = (out.artist_letter(a) for a in range(out.artist_count))
        return sum(1 for letter, _ in groupby(letters) if letter is not None)

    def _selected(self) -> Key | None:
        return self.key(self.current) if 0 <= self.current < len(self) else None

    def _relayout(self, selected: Key | None = None) -> None:
        """Lay out the rows again, keeping the row selected (or the one
        of `selected`, of the outline before) if it's there."""
        if selected is None:
            selected = self._selected()
        self._lay_out()
        self.current = self.row_of(selected) if selected is not None else -1

    def _lay_out(self) -> None:
        kinds, refs, depths = array("B"), array("I"), array("B")
        self._all_rows(kinds, refs, depths)
        self._kinds, self._refs, self._depths = kinds, refs, depths
        self._waiting.clear()
        self._block = -1

    def _all_rows(
        self, kinds: array[int], refs: array[int], depths: array[int]
    ) -> None:
        expanded = self._expanded
        out = self.outline
        if out.size:
            before: str | None = None
            for artist in range(out.artist_count):
                # A separator where the letter changes; none for Various
                # Artists.
                letter = out.artist_letter(artist)
                if letter is not None and letter != before:
                    kinds.append(Kind.SEPARATOR)
                    refs.append(artist)
                    depths.append(0)
                before = letter
                kinds.append(Kind.ARTIST)
                refs.append(artist)
                depths.append(0)
                if self._key(Kind.ARTIST, artist) in expanded:
                    self._artist_children(artist, kinds, refs, depths)

    def _children(
        self, row: int, kinds: array[int], refs: array[int], depths: array[int]
    ) -> None:
        kind, ref = self.kind(row), self._refs[row]
        if kind is Kind.ARTIST:
            self._artist_children(ref, kinds, refs, depths)
        elif kind is Kind.RELEASE:
            self._release_children(ref, kinds, refs, depths)
        elif kind is Kind.MEDIUM:
            self._medium_children(ref, kinds, refs, depths)
        elif kind is Kind.TRACK:
            self._version_rows(ref, self._depths[row] + 1, kinds, refs, depths)

    def _artist_children(
        self, artist: int, kinds: array[int], refs: array[int], depths: array[int]
    ) -> None:
        expanded = self._expanded
        for group in self.outline.artist_groups(artist):
            kinds.append(Kind.RELEASE)
            refs.append(group)
            depths.append(self._release_depth)
            if self._key(Kind.RELEASE, group) in expanded:
                self._release_children(group, kinds, refs, depths)

    def _release_children(
        self, group: int, kinds: array[int], refs: array[int], depths: array[int]
    ) -> None:
        out = self.outline
        if not out.has_media(group):
            depth = self._release_depth + 1
            self._track_rows(out.group_tracks(group), depth, kinds, refs, depths)
            return
        expanded = self._expanded
        for medium in out.media(group):
            kinds.append(Kind.MEDIUM)
            refs.append(medium)
            depths.append(self._release_depth + 1)
            if self._key(Kind.MEDIUM, medium) in expanded:
                self._medium_children(medium, kinds, refs, depths)

    def _medium_children(
        self, offset: int, kinds: array[int], refs: array[int], depths: array[int]
    ) -> None:
        span = self.outline.medium_tracks(offset)
        self._track_rows(span, self._release_depth + 2, kinds, refs, depths)

    def _track_rows(
        self,
        span: range,
        depth: int,
        kinds: array[int],
        refs: array[int],
        depths: array[int],
    ) -> None:
        """The rows of the tracks at the offsets `span`, with the versions
        of those expanded."""
        out, expanded = self.outline, self._expanded
        for offset in span:
            kinds.append(Kind.TRACK)
            refs.append(offset)
            depths.append(depth)
            if out.versions(offset) and self._key(Kind.TRACK, offset) in expanded:
                self._version_rows(offset, depth + 1, kinds, refs, depths)

    def _version_rows(
        self,
        offset: int,
        depth: int,
        kinds: array[int],
        refs: array[int],
        depths: array[int],
    ) -> None:
        versions = self.outline.version_refs(offset)
        kinds.extend([Kind.VERSION] * len(versions))
        refs.extend(versions)
        depths.extend([depth] * len(versions))

    def _subtree_end(self, row: int) -> int:
        depth = self._depths[row]
        depths = self._depths
        end = row + 1
        while end < len(depths) and depths[end] > depth:
            end += 1
        return end

    def _inserted(self, start: int, count: int) -> None:
        if not count:
            return
        if self.current >= start:
            self.current += count
        self._shift(lambda row: row + count if row >= start else row)

    def _removed(self, start: int, count: int) -> None:
        if not count:
            return
        stop = start + count
        if start <= self.current < stop:
            self.current = start - 1
        elif self.current >= stop:
            self.current -= count

        def moved(row: int) -> int | None:
            if row < start:
                return row
            return None if row < stop else row - count

        self._shift(moved)

    def _shift(self, moved: Callable[[int], int | None]) -> None:
        """The rows moved: so do the rows waiting for their text."""
        self._block = -1
        waiting = {}
        for key, rows in self._waiting.items():
            now = {r for r in (moved(row) for row in rows) if r is not None}
            if now:
                waiting[key] = now
        self._waiting = waiting

    def _text[T](
        self, texts: RowText[T], kind: int, text_id: int, row: int
    ) -> T | None:
        text = texts.get(text_id)
        if text is None or texts.is_stale(text_id):
            self._waiting.setdefault((kind, text_id), set()).add(row)
        if text is None:
            self.empty += 1
        return text

    def _ahead(self, row: int) -> None:
        """Read the text of the block of rows around `row`, and of the
        blocks on either side, a block at a time."""
        block = row // BLOCK
        if block == self._block:
            return
        self._block = block
        start = max(0, (block - 1) * BLOCK)
        stop = min(len(self), (block + 2) * BLOCK)
        out = self.outline
        releases: list[int] = []
        media: list[int] = []
        tracks: list[int] = []
        versions: list[int] = []
        for r in range(start, stop):
            kind, ref = self._kinds[r], self._refs[r]
            if kind == Kind.TRACK:
                tracks.append(out.item_id(ref))
            elif kind == Kind.RELEASE:
                album_id = out.album_id(ref)
                if album_id:
                    releases.append(album_id)
            elif kind == Kind.MEDIUM:
                media.append(out.item_id(ref))
            elif kind == Kind.VERSION:
                version_id = out.version_id(ref)
                versions.append(version_id)
                on = out.collection.release_of(version_id)
                if on:
                    releases.append(on)
        self.releases.want(releases)
        self.media.want(media)
        self.tracks.want(tracks)
        self.versions.want(versions)

    def _loaded(self, kind: int, ids: Iterable[int]) -> None:
        rows: list[int] = []
        for text_id in ids:
            rows.extend(self._waiting.pop((kind, text_id), ()))
        if rows:
            self._rows_loaded(sorted(rows))


# A release's row is two of the view's, a version's too.
_VIEW_HEIGHTS = bytes(2 if kind in _TALL else 1 for kind in range(256))


class ViewRows:
    """The view's rows of the tree's: a release's row is two, its top and
    bottom halves, and a version's, so that all the view's rows are of one height.

    Slint's ListView places the rows it hasn't made by the average height
    of those it has: with rows of two heights, expanding an artist far
    down the list (and its taller releases' rows coming into view) moved
    what it showed rows away.
    """

    def __init__(self, kinds: bytes = b"") -> None:
        self.starts = array("I", accumulate(kinds.translate(_VIEW_HEIGHTS), initial=0))

    def __len__(self) -> int:
        return self.starts[-1]

    def view_row(self, row: int) -> int:
        """The view's (first) row of the tree's `row`; -1 for -1."""
        return self.starts[row] if row >= 0 else -1

    def view_rows(self, row: int) -> range:
        """The view's rows of the tree's `row`."""
        return range(self.starts[row], self.starts[row + 1])

    def tree_row(self, view_row: int) -> tuple[int, int]:
        """The tree's row of the view's, and which half of it the view's
        is: 0 the top (or the whole row), 1 the bottom; (-1, 0) for a row
        that isn't there."""
        if not 0 <= view_row < len(self):
            return -1, 0
        row = bisect_right(self.starts, view_row) - 1
        return row, view_row - self.starts[row]
