# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The playlist pane's rows: the entries of the live playlist grouped by
release (docs/PLAN.md, M10), the selection, and the edits the pane makes.

`roquette.queue.layout` says which rows there are: a release's header
and its tracks, or an entry on its own with its release. Nothing is made
for a row until the view asks for it. What a row shows (a track's text
and statistics, a release's text) is read by id when it's shown, a block
of rows at a time (`roquette.modules.rows`), and kept for a few screens'
worth: for a playlist of the whole library the pane holds a list of its
entries, not their text. After a change, `update` compares the entries
with the ones it had and says which rows were inserted and removed, so
that the view reads only the rows that changed.

The view speaks of rows, the live playlist of its entries' places
(`index`). The selection is of entries, so it stays with them when they
move; a header stands for its group's entries. One entry has the focus
(the keyboard's), and one is the anchor of a range selected with Shift.
The entry playing, or that Play would play, is marked (`Marker`).

An entry whose recording has several versions in the library can be
expanded: a row for each version, best first, is below it, to pick the
one that plays. They aren't entries: the keys and the selection pass
over them.
"""

import os
import time
from collections.abc import Callable, Iterable, Sequence
from enum import IntEnum
from pathlib import Path
from typing import Any, NamedTuple, Protocol

from roquette.library.index import ReleaseText, TrackText
from roquette.library.recordings import VersionText, version_detail
from roquette.library.statistics import TrackStatistics
from roquette.modules.rows import BLOCK, RowText, format_length
from roquette.queue.layout import Kind, Layout, Place
from roquette.queue.playlist import Entry
from roquette.queue.versions import Versions

# The rows around the one shown last that Slint may have made: whose
# text is read again after the library changed, and which are told of
# a change of many rows' selection. More than a screen's worth either
# way.
SHOWN_AROUND = 128

# As `strftime` has them without a locale.
MONTHS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)  # fmt: skip


class Marker(IntEnum):
    NONE = 0
    PLAYING = 1
    PAUSED = 2
    # The current entry while nothing plays: Play plays it.
    STOPPED = 3


class Row(NamedTuple):
    kind: int
    # The track's, a header's release's.
    title: str
    # The second line. A header's album artist and year; a track's artist
    # where it isn't the album artist, or a single's artist and release,
    # and how often it was played, and when last.
    detail: str
    # The track's on its release, in a group.
    number: str
    length: str
    # In half stars, 0 for "not rated".
    rating: int
    marker: int
    selected: bool
    # Not in the library (any more): the title is the file's name.
    missing: bool
    # Tells the rows apart, for the view's bindings (what a drag
    # carries): changes when another entry is in the row.
    key: int
    # How many versions the track's recording has, 0 if it's the only
    # one; whether they're shown below.
    versions: int = 0
    expanded: bool = False
    # A version's row: whether it's the one that plays, what else there
    # is to say of it, and whether another one can't be picked, as the
    # entry is playing.
    chosen: bool = False
    note: str = ""
    locked: bool = False


class Change(NamedTuple):
    """Rows removed at `start`, and others inserted there."""

    start: int
    removed: int
    inserted: int


class Texts(Protocol):
    """The library's reads of what the rows show."""

    async def track_text(self, ids: Iterable[int]) -> dict[int, TrackText]: ...

    def track_text_now(self, ids: Iterable[int]) -> dict[int, TrackText] | None: ...

    async def release_text(self, ids: Iterable[int]) -> dict[int, ReleaseText]: ...

    def release_text_now(self, ids: Iterable[int]) -> dict[int, ReleaseText] | None: ...

    async def statistics(self, ids: Iterable[int]) -> dict[int, TrackStatistics]: ...

    async def version_text(self, ids: Iterable[int]) -> dict[int, VersionText]: ...

    def version_text_now(self, ids: Iterable[int]) -> dict[int, VersionText] | None: ...

    def new_ratings(self, ids: Iterable[int]) -> dict[int, int]: ...

    def statistics_now(
        self, ids: Iterable[int]
    ) -> dict[int, TrackStatistics] | None: ...


def format_plays(count: int, last: float) -> str:
    """How often a track was played, and the day it was last (`last` in
    seconds since the epoch, 0 for not known): a date rather than
    "yesterday", which would be wrong tomorrow."""
    plays = f"{count:,} play{'' if count == 1 else 's'}" if count else ""
    try:
        day = time.localtime(last) if last else None
    except (OverflowError, ValueError, OSError):
        day = None
    if day is None:
        return plays
    date = f"{day.tm_mday} {MONTHS[day.tm_mon - 1]} {day.tm_year}"
    return f"{plays}, last {date}" if plays else f"played {date}"


def _joined(*parts: str) -> str:
    return " · ".join(p for p in parts if p)


def _artist_title(artist: str, title: str) -> str:
    return " – ".join(p for p in (artist, title) if p)


def _file_name(entry: Entry) -> str:
    return Path(os.fsdecode(entry.item.path)).name


# What a row waits for: the text of a track or a release, a track's
# statistics, a release's cover, the text of a version.
_TRACK, _RELEASE, _STATISTICS, _COVER, _VERSION = range(5)

# Which row of an entry's waits: its own, or the header of its group; or
# one of its versions', from 1 on.
_OWN, _ABOVE = 0, -1


def _which(kind: Kind, version: int) -> int:
    """Which of its entry's rows a row is."""
    if kind is Kind.VERSION:
        return version + 1
    return _ABOVE if kind is Kind.HEADER else _OWN


# The rows that are an entry's own.
_ENTRIES = (Kind.TRACK, Kind.SINGLE)


def _changed(old: Layout, new: Layout) -> range:
    """The entries from the first to the last that differ in two layouts
    of the same entries."""
    differ = [
        n
        for n, (a, b, c, d) in enumerate(
            zip(old.albums, new.albums, old.versions, new.versions, strict=True)
        )
        if a != b or c != d
    ]
    differ += [n for n, _ in old.expanded.items() ^ new.expanded.items()]
    return range(min(differ), max(differ) + 1) if differ else range(0)


class PlaylistPane:
    """On the event loop; `rows_loaded` is told of rows shown without
    what they show once it has arrived."""

    def __init__(self, texts: Texts, rows_loaded: Callable[[list[int]], None]) -> None:
        self._texts = texts
        self._entries: list[Entry] = []
        self._layout = Layout()
        # The recordings with several versions, and the entries expanded.
        self._versions: Versions = {}
        self._expanded: set[Entry] = set()
        # Each entry's place, made when it's needed after a change.
        self._positions: dict[Entry, int] | None = None
        self.tracks: RowText[TrackText] = RowText(
            texts.track_text,
            lambda ids: self._loaded(_TRACK, ids),
            read_now=texts.track_text_now,
        )
        self.releases: RowText[ReleaseText] = RowText(
            texts.release_text,
            lambda ids: self._loaded(_RELEASE, ids),
            read_now=texts.release_text_now,
        )
        self.statistics: RowText[TrackStatistics] = RowText(
            texts.statistics,
            lambda ids: self._loaded(_STATISTICS, ids),
            read_now=texts.statistics_now,
        )
        self.version_text: RowText[VersionText] = RowText(
            texts.version_text,
            lambda ids: self._loaded(_VERSION, ids),
            read_now=texts.version_text_now,
        )
        # The block of rows read ahead last.
        self._block = -1
        self._rows_loaded = rows_loaded
        # Rows shown without something (or with what it was before the
        # library changed), by what it is and its id: a row's entry, and
        # which of its rows (`_OWN`, …).
        self._waiting: dict[tuple[int, int], set[tuple[Entry, int]]] = {}
        self._shown = 0
        self.selected: set[Entry] = set()
        self.focus: Entry | None = None
        # Several for a header: its group's, all in the range.
        self.anchor: list[Entry] = []
        self.marked: Entry | None = None
        self.marker = Marker.NONE
        # Versions are only shown: another one can't be picked.
        self.fixed = False
        # Pressed while they were selected: they're selected alone once
        # they're released, unless they were dragged.
        self._pressed: list[Entry] = []
        # The selection was removed: the entry that gets the focus
        # instead is selected.
        self._reselect = False
        # Rows asked for, and without their text, for the measurements.
        self.reads = 0
        self.empty = 0

    def __len__(self) -> int:
        """The number of rows."""
        return len(self._layout)

    @property
    def entries(self) -> Sequence[Entry]:
        return self._entries

    def _place(self, row: int) -> Place | None:
        return self._layout.place(row) if 0 <= row < len(self._layout) else None

    def entry(self, row: int) -> Entry | None:
        """The row's entry; a header's is the first of its group, a
        version's the one it's below."""
        place = self._place(row)
        return self._entries[place.entry] if place is not None else None

    def row_entries(self, row: int) -> list[Entry]:
        """What a row stands for: its entry, or its group's."""
        place = self._place(row)
        if place is None:
            return []
        if place.kind is not Kind.HEADER:
            return [self._entries[place.entry]]
        group = self._layout.group(place.entry)
        return self._entries[group.start : group.stop]

    def index(self, entry: Entry | None) -> int:
        """The entry's place in the playlist; -1 if it isn't in it."""
        if entry is None:
            return -1
        if self._positions is None:
            self._positions = {e: n for n, e in enumerate(self._entries)}
        return self._positions.get(entry, -1)

    def row_of(self, entry: Entry | None) -> int:
        """The entry's row; -1 if it isn't in the pane."""
        index = self.index(entry)
        return self._layout.row(index) if index >= 0 else -1

    def _waiting_row(self, entry: Entry, which: int) -> int:
        """The entry's own row, one of its versions', or the row of the
        header `entry` is the first below; -1 if it isn't (any more)."""
        row = self.row_of(entry)
        if which == _OWN or row < 0:
            return row
        index = self.index(entry)
        if which == _ABOVE:
            top = self._layout.top(index)
            return top if top != row else -1
        rows = self._layout.version_rows(index)
        return rows[which - 1] if which <= len(rows) else -1

    @property
    def focus_row(self) -> int:
        return self.row_of(self.focus)

    @property
    def focus_top(self) -> int:
        """The first row to show with the focus': its group's header, if
        it's the first of it."""
        index = self.index(self.focus)
        return self._layout.top(index) if index >= 0 else -1

    @property
    def focus_last(self) -> int:
        """The last row to show with the focus': its last version's."""
        index = self.index(self.focus)
        if index < 0:
            return -1
        return self._layout.row(index) + len(self._layout.version_rows(index))

    def selected_indices(self) -> list[int]:
        """The places of the entries selected."""
        return sorted(n for n in map(self.index, self.selected) if n >= 0)

    def close(self) -> None:
        for text in self.texts:
            text.close()

    def drop_text(self) -> None:
        """Let go of the rows' text: it's read again when they're shown."""
        for text in self.texts:
            text.clear()
        self._waiting.clear()
        self._block = -1

    @property
    def texts(self) -> tuple[RowText[Any], ...]:
        """All that's read for the rows."""
        return self.tracks, self.releases, self.statistics, self.version_text

    # The rows

    def row(self, row: int) -> Row:
        kind, index, version = self._layout.place(row)
        entry = self._entries[index]
        self.reads += 1
        self._shown = row
        self._ahead(row)
        # Entries are 16 bytes apart at least.
        key = id(entry) & 0x7FFFFFFF
        if kind is Kind.HEADER:
            return self._header(entry, key + 1)
        if kind is Kind.VERSION:
            return self._version(entry, version, key + 2 + version)
        item_id = entry.item.id
        text = self._text(_TRACK, self.tracks, item_id, entry)
        statistics = self._text(_STATISTICS, self.statistics, item_id, entry)
        rating, plays, last_played = statistics or TrackStatistics()
        missing = text is None and self.tracks.is_missing(item_id)
        title = detail = number = length = ""
        if text is not None:
            title, length = text.title, format_length(text.length)
            if kind is Kind.SINGLE:
                detail = _joined(text.artist, text.album)
            else:
                number = str(text.track) if text.track else ""
                detail = text.artist if text.artist != text.albumartist else ""
        elif missing:
            title = _file_name(entry)
            detail = "not in the library"
        else:
            self.empty += 1
        return Row(
            kind=kind,
            title=title,
            detail=_joined(detail, format_plays(plays, last_played)),
            number=number,
            length=length,
            rating=rating,
            marker=self.marker if entry is self.marked else Marker.NONE,
            selected=entry in self.selected,
            missing=missing,
            key=key,
            versions=len(self._versions.get(item_id, ())),
            expanded=index in self._layout.expanded,
        )

    def _version(self, entry: Entry, number: int, key: int) -> Row:
        ids = self._versions[entry.item.id]
        version = ids[number]
        # The others' too: the row says what's different about this one.
        texts = {
            i: found
            for i in ids
            if (found := self._text(_VERSION, self.version_text, i, entry, number + 1))
        }
        text = texts.get(version)
        chosen = version == entry.item.id
        title = detail = length = ""
        if text is not None:
            title = text.release
            detail = version_detail(text, texts.get(entry.item.id), texts.values())
            length = format_length(text.length)
        else:
            self.empty += 1
        notes = ("best" if number == 0 else "", "pinned" * (chosen and entry.pinned))
        return Row(
            Kind.VERSION,
            title,
            detail,
            "",
            length,
            0,
            Marker.NONE,
            False,
            False,
            key,
            chosen=chosen,
            note=", ".join(note for note in notes if note),
            locked=self.fixed
            or (
                entry is self.marked and self.marker in (Marker.PLAYING, Marker.PAUSED)
            ),
        )

    def _header(self, entry: Entry, key: int) -> Row:
        album_id = entry.item.album_id
        text = self._text(_RELEASE, self.releases, album_id, entry, _ABOVE)
        missing = text is None and self.releases.is_missing(album_id)
        title = detail = ""
        if text is not None:
            # As the tree has it: the year of the original release.
            year = text.original_year or text.year
            title = text.title
            detail = _joined(text.albumartist, str(year) if year else "")
        elif missing:
            title = "Not in the library"
        else:
            self.empty += 1
        return Row(
            Kind.HEADER, title, detail, "", "", 0, Marker.NONE, False, missing, key
        )

    def plain_text(self, row: int) -> str:
        """What the row is as text, once it's read: "artist – title", or
        the title without an artist. Of what isn't in the library, the
        files' names."""
        kind, index, _ = self._layout.place(row)
        entry = self._entries[index]
        if kind is Kind.HEADER:
            album_id = entry.item.album_id
            release = self.releases.get(album_id)
            if release is not None:
                return _artist_title(release.albumartist, release.title)
            missing = self.releases.is_missing(album_id)
            return "\n".join(map(_file_name, self.row_entries(row))) if missing else ""
        text = self.tracks.get(entry.item.id)
        if text is not None:
            return _artist_title(text.artist, text.title)
        return _file_name(entry) if self.tracks.is_missing(entry.item.id) else ""

    def cover(self, row: int) -> tuple[int, Path | None] | None:
        """The album id and cover file (None if it has none) of the
        release a header, a single or a version shows; None for other
        rows, a singleton, and a release whose text isn't read yet."""
        kind, index, version = self._layout.place(row)
        entry = self._entries[index]
        album_id = entry.item.album_id
        if kind is Kind.VERSION:
            # Read, or on its way, for the row.
            text_id = self._versions[entry.item.id][version]
            on = self.version_text.kept(text_id)
            album_id = on.album_id if on is not None else 0
        if kind is Kind.TRACK or not album_id:
            return None
        which = _which(kind, version)
        release = self._text(_RELEASE, self.releases, album_id, entry, which)
        return (album_id, release.cover) if release is not None else None

    def wait_for_cover(self, row: int, album_id: int) -> None:
        """The row shows the release's cover once it's loaded
        (`cover_loaded`), wherever the row is by then."""
        kind, index, version = self._layout.place(row)
        waiting = self._waiting.setdefault((_COVER, album_id), set())
        waiting.add((self._entries[index], _which(kind, version)))

    def cover_loaded(self, album_id: int) -> None:
        """`rows_loaded` is called with the rows waiting for it."""
        self._loaded(_COVER, [album_id])

    def _text[T](
        self,
        what: int,
        texts: RowText[T],
        text_id: int,
        entry: Entry,
        which: int = _OWN,
    ) -> T | None:
        """What one of the rows of `entry` (`_OWN`, …) shows; the row
        waits for what isn't there yet."""
        text = texts.get(text_id)
        if texts.is_stale(text_id) or (text is None and not texts.is_missing(text_id)):
            self._waiting.setdefault((what, text_id), set()).add((entry, which))
        return text

    def _ahead(self, row: int) -> None:
        """Read what the block of rows around `row`, and the blocks on
        either side, show."""
        block = row // BLOCK
        if block == self._block:
            return
        self._block = block
        tracks: list[int] = []
        releases: dict[int, None] = {}
        versions: list[int] = []
        start = max(0, (block - 1) * BLOCK)
        for n in range(start, min(len(self._layout), (block + 2) * BLOCK)):
            kind, index, version = self._layout.place(n)
            item = self._entries[index].item
            if kind in _ENTRIES:
                tracks.append(item.id)
            if kind in (Kind.HEADER, Kind.SINGLE) and item.album_id:
                releases[item.album_id] = None
            if kind is Kind.VERSION:
                versions.append(self._versions[item.id][version])
        self.tracks.want(tracks)
        self.statistics.want(tracks)
        self.version_text.want(versions)
        for version_id in versions:
            text = self.version_text.kept(version_id)
            if text is not None and text.album_id:
                releases[text.album_id] = None
        self.releases.want(releases)

    def _lay_out(self, entries: Sequence[Entry]) -> Layout:
        expanded, versions = self._expanded, self._versions
        if not expanded:
            return Layout(entries)
        return Layout(
            entries,
            {
                n: len(versions[e.item.id])
                for n, e in enumerate(entries)
                if e in expanded and e.item.id in versions
            },
        )

    def update(
        self, entries: Sequence[Entry], versions: Versions | None = None
    ) -> Change | None:
        """The live playlist's entries now, and the recordings with
        several versions if they changed; what changed in the rows, None
        if nothing did."""
        if versions is not None:
            self._versions = versions
        old, new = self._entries, list(entries)
        old_layout, layout = self._layout, self._lay_out(new)
        reselect, self._reselect = self._reselect, False
        common = min(len(old), len(new))
        start = 0
        while start < common and old[start] is new[start]:
            start += 1
        end = 0
        while end < common - start and old[-1 - end] is new[-1 - end]:
            end += 1
        if start == len(old) == len(new):
            # The library has the same entries on other releases, or
            # they have other versions (or more, or fewer).
            changed = _changed(old_layout, layout)
            if not changed:
                return None
            self._entries, self._layout = new, layout
            self._block = -1
            end = changed.stop
            return self._rows_changed(old, old_layout, changed.start, end, end)
        self._entries, self._layout = new, layout
        self._positions = None
        self._block = -1
        removed = old[start : len(old) - end]
        if removed:
            gone = set(removed).difference(new[start : len(new) - end])
            self.selected -= gone
            self._expanded -= gone
            if self._waiting:
                # The rows shown at most, unlike `gone` (a Clear's all).
                self._waiting = {
                    key: left
                    for key, waiting in self._waiting.items()
                    if (left := {w for w in waiting if w[0] not in gone})
                }
            if not gone.isdisjoint(self._pressed):
                self._pressed = []
            # The selection was removed: the entry after it is selected,
            # even where the focus was elsewhere (Ctrl took it out).
            if self.focus in gone or reselect:
                # The entry after the ones removed, or the last.
                at = min(len(new) - end, len(new) - 1)
                self.focus = new[at] if at >= 0 else None
                if reselect and self.focus is not None:
                    self.selected = {self.focus}
                    self.anchor = [self.focus]
            if not gone.isdisjoint(self.anchor):
                kept = [e for e in self.anchor if e not in gone]
                self.anchor = kept or ([self.focus] if self.focus is not None else [])
        return self._rows_changed(
            old, old_layout, start, len(old) - end, len(new) - end
        )

    def _rows_changed(
        self,
        old: Sequence[Entry],
        old_layout: Layout,
        start: int,
        old_end: int,
        new_end: int,
    ) -> Change:
        """The entries from `start` to `old_end` became those from
        `start` to `new_end`; the rows that differ. The entries next to
        them may be in other groups now: with a header more or less, or
        on their own."""
        new, layout = self._entries, self._layout
        if start:
            start = min(
                old_layout.group(start - 1).start, layout.group(start - 1).start
            )
        if old_end < len(old):
            # As many entries of the same release after them in both.
            after = max(
                old_layout.group(old_end).stop - old_end,
                layout.group(new_end).stop - new_end,
            )
            old_end += after
            new_end += after
        top = layout.top(start)
        old_rows, new_rows = old_layout.top(old_end), layout.top(new_end)

        def same(old_row: int, new_row: int) -> bool:
            before, after = old_layout.place(old_row), layout.place(new_row)
            return (
                before.kind is after.kind
                and old[before.entry] is new[after.entry]
                and before.version == after.version
                and old_layout.albums[before.entry] == layout.albums[after.entry]
                and (
                    before.kind is Kind.HEADER
                    or old_layout.versions[before.entry] == layout.versions[after.entry]
                )
            )

        while top < min(old_rows, new_rows) and same(top, top):
            top += 1
        while min(old_rows, new_rows) > top and same(old_rows - 1, new_rows - 1):
            old_rows -= 1
            new_rows -= 1
        return Change(top, old_rows - top, new_rows - top)

    def set_marker(self, entry: Entry | None, marker: Marker) -> list[int]:
        """Mark `entry` (none for None); returns the rows that changed."""
        if entry is None:
            marker = Marker.NONE
        if entry is self.marked and marker is self.marker:
            return []
        rows: set[int] = set()
        for index in (self.index(self.marked), self.index(entry)):
            if index >= 0:
                # Its versions can be picked, or not.
                rows.add(self._layout.row(index))
                rows.update(self._layout.version_rows(index))
        self.marked, self.marker = entry, marker
        return sorted(rows)

    # The versions

    def is_expanded(self, entry: Entry | None) -> bool:
        return self.index(entry) in self._layout.expanded

    def toggle(self, entry: Entry) -> Change | None:
        """Show the versions of the entry's recording, or hide them; the
        rows inserted or removed, None if it's the only one."""
        index = self.index(entry)
        if index < 0 or entry.item.id not in self._versions:
            return None
        before = self._layout.version_rows(index)
        self._expanded ^= {entry}
        self._layout = self._lay_out(self._entries)
        self._block = -1
        after = self._layout.version_rows(index)
        return Change(before.start, len(before), len(after))

    def version(self, row: int) -> tuple[Entry, int] | None:
        """The entry and the version (its track's id) of a version's row."""
        place = self._place(row)
        if place is None or place.kind is not Kind.VERSION:
            return None
        entry = self._entries[place.entry]
        return entry, self._versions[entry.item.id][place.version]

    def library_changed(self) -> range:
        """The library changed: all is read again. Returns the rows
        around the ones shown, which show what it was before until
        then."""
        for text in self.texts:
            text.refresh()
        self._waiting.clear()
        self._block = -1
        return self.around_shown()

    def statistics_changed(self, ids: Iterable[int]) -> list[int]:
        """The tracks `ids` were rated, or played. Returns their rows
        around the ones shown; the others read it when they're shown.

        A rating that isn't in the database yet shows with the plays from
        before, should another program hold a lock: the read waits for it.
        """
        changed = set(ids)
        rows: list[int] = []
        shown: set[int] = set()
        for row in self.around_shown():
            place = self._layout.place(row)
            item_id = self._entries[place.entry].item.id
            if place.kind in _ENTRIES and item_id in changed:
                rows.append(row)
                shown.add(item_id)
        for item_id, rating in self._texts.new_ratings(changed).items():
            kept = self.statistics.kept(item_id)
            if kept is not None or item_id in shown:
                kept = kept or TrackStatistics()
                self.statistics.keep(item_id, kept._replace(rating=rating))
        self.statistics.refresh(changed)
        return rows

    def around_shown(self) -> range:
        """The rows on screen, and some around them."""
        return range(
            max(0, self._shown - SHOWN_AROUND),
            min(len(self._layout), self._shown + SHOWN_AROUND),
        )

    def _loaded(self, what: int, ids: Iterable[int]) -> None:
        rows = {
            self._waiting_row(entry, which)
            for text_id in ids
            for entry, which in self._waiting.pop((what, text_id), ())
        }
        rows.discard(-1)
        if rows:
            self._rows_loaded(sorted(rows))

    # The selection; each returns the rows whose selection changed.

    def _select(self, entries: set[Entry]) -> list[int]:
        changed = self.selected.symmetric_difference(entries)
        self.selected = entries
        if len(changed) > 2 * SHOWN_AROUND:
            # Many (Ctrl+A on the whole library): the rows Slint may have
            # made, not a call to it for each; the others are read with
            # their selection when they're shown.
            return [
                row
                for row in self.around_shown()
                if (place := self._layout.place(row)).kind in _ENTRIES
                and self._entries[place.entry] in changed
            ]
        return sorted(r for r in map(self.row_of, changed) if r >= 0)

    def _range(self, entries: Sequence[Entry]) -> set[Entry]:
        """The entries from the anchor to `entries` (a row's)."""
        if not self.anchor:
            self.anchor = list(entries)
        places = [self.index(e) for e in (*self.anchor, entries[0], entries[-1])]
        return set(self._entries[min(places) : max(places) + 1])

    def press(self, row: int, *, ctrl: bool = False, shift: bool = False) -> list[int]:
        """The mouse button went down on `row`: Ctrl adds or takes the
        row out of the selection, Shift selects up to it from the anchor;
        a header's are its group's entries. The focus is on the end the
        range is moved by, the farther one from the anchor, so that Shift
        and a key go on from there. A selected row stays selected
        with the others, to be dragged together (with Ctrl, copied),
        until it's released."""
        entries = self.row_entries(row)
        self._pressed = []
        if not entries:
            return []
        self.focus = entries[0]
        if shift:
            if set(entries).issuperset(self.anchor):
                # A header's group around the anchor: both its ends are
                # the range's.
                self.anchor = entries
            elif min(map(self.index, self.anchor)) < self.index(entries[0]):
                self.focus = entries[-1]
            found = self._range(entries)
            return self._select(self.selected | found if ctrl else found)
        if ctrl:
            self.anchor = entries
        if self.selected.issuperset(entries):
            # Taken out of the selection (Ctrl), or selected alone, once
            # it's released.
            self._pressed = entries
            return []
        self.anchor = entries
        return self._select(self.selected.union(entries) if ctrl else set(entries))

    def release(
        self, row: int, *, ctrl: bool = False, shift: bool = False
    ) -> list[int]:
        """The button came up on `row` without a drag; the modifiers
        are the press's."""
        pressed, self._pressed = self._pressed, []
        if not pressed or shift or self.row_entries(row) != pressed:
            return []
        if ctrl:
            return self._select(self.selected.difference(pressed))
        self.anchor = pressed
        return self._select(set(pressed))

    def select_for_menu(self, row: int) -> list[int]:
        """The context menu opens on `row`: it acts on the selection if
        the row is in it, else on the row alone."""
        changed = self.press(row)
        self._pressed = []
        return changed

    def navigate(self, key: str, page: int = 1, *, shift: bool = False) -> list[int]:
        """Move the focus ("up", "down", "page-up" and "page-down" by
        `page` rows, "home", "end"), selecting the entry it moves to, or
        with Shift those from the anchor; or select all ("select-all").
        From within the anchor of a header's group, Shift goes on from the
        end of the group."""
        count = len(self._entries)
        if not count:
            return []
        if key == "select-all":
            return self._select(set(self._entries))
        current = self.index(self.focus)
        if shift and self.anchor and current >= 0:
            places = [self.index(e) for e in self.anchor]
            if min(places) <= current <= max(places):
                back = key in ("up", "page-up")
                current = min(places) if back else max(places)
        if current < 0:
            target = count - 1 if key == "end" else 0
        else:
            moves = {
                "up": current - 1,
                "down": current + 1,
                "page-up": min(self._entry_near(current, -page), current - 1),
                "page-down": max(self._entry_near(current, page), current + 1),
                "home": 0,
                "end": count - 1,
            }
            target = moves.get(key, current)
        entry = self._entries[max(0, min(count - 1, target))]
        self._pressed = []
        self.focus = entry
        if shift:
            return self._select(self._range([entry]))
        self.anchor = [entry]
        return self._select({entry})

    def _entry_near(self, index: int, rows: int) -> int:
        """The entry `rows` rows below the one at `index`."""
        row = self._layout.row(index) + rows
        return self._layout.place(max(0, min(len(self._layout) - 1, row))).entry

    # Dropping

    def drop_at(self, position: float) -> tuple[int, int]:
        """Where something dropped at `position` (in rows from the top)
        goes: before which entry (their number: the end), and the row it
        would be before. A header's is before its group, a version's after
        its entry; for an entry's row, the nearer half decides."""
        row = max(0, int(position))
        place = self._place(row)
        if place is None:
            index = len(self._entries)
        elif place.kind is Kind.HEADER or (
            place.kind is not Kind.VERSION and position - row < 0.5
        ):
            index = place.entry
        else:
            index = place.entry + 1
        return index, self._layout.top(index)

    # Edits, made by the live playlist: these say what to do.

    def removal(self) -> list[int]:
        """The entries to remove: the selection's. Once they're gone, the
        entry after them is selected."""
        rows = self.selected_indices()
        self._reselect = bool(rows)
        return rows

    def moved(self, step: int) -> tuple[list[int], int] | None:
        """The selection moved up (`step` -1) or down (1) an entry, as
        the entries to move and where to (before the entry, as
        `Playlist.move` has it); None if it can't move."""
        rows = self.selected_indices()
        count = len(self._entries)
        if not rows:
            return None
        together = rows[-1] - rows[0] + 1 == len(rows)
        if step < 0:
            if together and rows[0] == 0:
                return None
            return rows, max(0, rows[0] - 1)
        if together and rows[-1] == count - 1:
            return None
        return rows, min(count, rows[-1] + 2)

    def dragged(self, entry: Entry, header: bool = False) -> list[int]:
        """The entries a drag that started on the row of `entry` (or the
        header it's the first below) moves: the selection, if the row is
        in it, else the row's."""
        index = self.index(entry)
        if index < 0:
            return []
        rows = self._layout.group(index) if header else range(index, index + 1)
        if all(self._entries[n] in self.selected for n in rows):
            return self.selected_indices()
        return list(rows)
