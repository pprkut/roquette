# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The playlist pane's rows: a line for each entry of the live playlist
(docs/PLAN.md, M7), the selection, and the edits the pane makes.

The rows are the live playlist's entries, in its order; nothing is made
for an entry until the view asks for its row. The text of a row (title,
artist, length) is read by id when it's shown, a block of rows at a
time (`roquette.modules.rows`), and kept for a few screens' worth: for
a playlist of the whole library the pane holds a list of its entries,
not their text. After a change, `update` compares the entries with the
ones it had and says what was inserted and removed, so that the view
reads only the rows that changed.

The selection is of entries, not rows, so it stays with them when they
move. One entry has the focus (the keyboard's), and one is the anchor
of a range selected with Shift. The entry playing, or that Play would
play, is marked (`Marker`).

M10 groups the rows by release; M11 shows the versions of a recording.
"""

import os
from collections.abc import Callable, Iterable, Sequence
from enum import IntEnum
from pathlib import Path
from typing import NamedTuple, Protocol

from roquette.library.index import TrackText
from roquette.modules.rows import Ahead, RowText, format_length
from roquette.queue.playlist import Entry

# The rows around the one shown last that Slint may have made: whose
# text is read again after the library changed, and which are told of
# a change of many rows' selection. More than a screen's worth either
# way.
SHOWN_AROUND = 128


class Marker(IntEnum):
    NONE = 0
    PLAYING = 1
    PAUSED = 2
    # The current entry while nothing plays: Play plays it.
    STOPPED = 3


class Row(NamedTuple):
    title: str
    artist: str
    length: str
    marker: int
    selected: bool
    # Not in the library (any more): the title is the file's name.
    missing: bool
    # Tells the entries apart, for the view's bindings (what a drag
    # carries): changes when another entry is in the row.
    key: int


class Change(NamedTuple):
    """Rows removed at `start`, and others inserted there."""

    start: int
    removed: int
    inserted: int


class Texts(Protocol):
    """The library's reads of the rows' text."""

    async def track_text(self, ids: Iterable[int]) -> dict[int, TrackText]: ...

    def track_text_now(self, ids: Iterable[int]) -> dict[int, TrackText] | None: ...


class PlaylistPane:
    """On the event loop; `rows_loaded` is told of rows shown without
    their text once it has arrived."""

    def __init__(self, texts: Texts, rows_loaded: Callable[[list[int]], None]) -> None:
        self._entries: list[Entry] = []
        # Each entry's row, made when it's needed after a change.
        self._positions: dict[Entry, int] | None = None
        self.text: RowText[TrackText] = RowText(
            texts.track_text, self._loaded, read_now=texts.track_text_now
        )
        self._ahead = Ahead(self.text)
        self._rows_loaded = rows_loaded
        # Entries shown without their text (or with the text from before
        # the library changed), by item id.
        self._waiting: dict[int, set[Entry]] = {}
        self._shown = 0
        self.selected: set[Entry] = set()
        self.focus: Entry | None = None
        self.anchor: Entry | None = None
        self.marked: Entry | None = None
        self.marker = Marker.NONE
        # Pressed while it was selected: it's selected alone once it's
        # released, unless it was dragged.
        self._pressed: Entry | None = None
        # The selection was removed: the entry that gets the focus
        # instead is selected.
        self._reselect = False
        # Rows asked for, and without their text, for the measurements.
        self.reads = 0
        self.empty = 0

    def __len__(self) -> int:
        return len(self._entries)

    @property
    def entries(self) -> Sequence[Entry]:
        return self._entries

    def entry(self, row: int) -> Entry | None:
        return self._entries[row] if 0 <= row < len(self._entries) else None

    def index(self, entry: Entry | None) -> int:
        """The entry's row; -1 if it isn't in the pane."""
        if entry is None:
            return -1
        if self._positions is None:
            self._positions = {e: n for n, e in enumerate(self._entries)}
        return self._positions.get(entry, -1)

    @property
    def focus_row(self) -> int:
        return self.index(self.focus)

    def selected_rows(self) -> list[int]:
        return sorted(r for r in map(self.index, self.selected) if r >= 0)

    def close(self) -> None:
        self.text.close()

    # The rows

    def row(self, row: int) -> Row:
        entries = self._entries
        entry = entries[row]
        item_id = entry.item.id
        self.reads += 1
        self._shown = row
        self._ahead.shown(row, len(entries), lambda r: entries[r].item.id)
        texts = self.text
        text = texts.get(item_id)
        missing = text is None and texts.is_missing(item_id)
        if (text is None and not missing) or texts.is_stale(item_id):
            self._waiting.setdefault(item_id, set()).add(entry)
        marker = self.marker if entry is self.marked else Marker.NONE
        selected = entry in self.selected
        key = id(entry) & 0x7FFFFFFF
        if text is not None:
            return Row(
                text.title,
                text.artist,
                format_length(text.length),
                marker,
                selected,
                False,
                key,
            )
        if missing:
            name = Path(os.fsdecode(entry.item.path)).name
            return Row(name, "", "", marker, selected, True, key)
        self.empty += 1
        return Row("", "", "", marker, selected, False, key)

    def update(self, entries: Sequence[Entry]) -> Change | None:
        """The live playlist's entries now; what changed in the rows,
        None if nothing did."""
        old, new = self._entries, list(entries)
        reselect, self._reselect = self._reselect, False
        common = min(len(old), len(new))
        start = 0
        while start < common and old[start] is new[start]:
            start += 1
        end = 0
        while end < common - start and old[-1 - end] is new[-1 - end]:
            end += 1
        removed = len(old) - start - end
        inserted = len(new) - start - end
        if not removed and not inserted:
            return None
        self._entries = new
        self._positions = None
        self._ahead.reset()
        if removed:
            gone = set(old[start : len(old) - end]).difference(
                new[start : len(new) - end]
            )
            self.selected -= gone
            if self._waiting:
                # The rows shown at most, unlike `gone` (a Clear's all).
                self._waiting = {
                    i: left
                    for i, waiting in self._waiting.items()
                    if (left := waiting - gone)
                }
            if self._pressed in gone:
                self._pressed = None
            # The selection was removed: the entry after it is selected,
            # even where the focus was elsewhere (Ctrl took it out).
            if self.focus in gone or reselect:
                # The entry after the ones removed, or the last.
                at = min(start + inserted, len(new) - 1)
                self.focus = new[at] if at >= 0 else None
                if reselect and self.focus is not None:
                    self.selected = {self.focus}
                    self.anchor = self.focus
            if self.anchor in gone:
                self.anchor = self.focus
        return Change(start, removed, inserted)

    def set_marker(self, entry: Entry | None, marker: Marker) -> list[int]:
        """Mark `entry` (none for None); returns the rows that changed."""
        if entry is None:
            marker = Marker.NONE
        if entry is self.marked and marker is self.marker:
            return []
        rows = {self.index(self.marked), self.index(entry)}
        self.marked, self.marker = entry, marker
        return sorted(r for r in rows if r >= 0)

    def library_changed(self) -> range:
        """The library changed: the text is read again. Returns the rows
        around the ones shown, which show the text from before until the
        new text arrives."""
        self.text.refresh()
        self._waiting.clear()
        self._ahead.reset()
        return self._around_shown()

    def _around_shown(self) -> range:
        return range(
            max(0, self._shown - SHOWN_AROUND),
            min(len(self._entries), self._shown + SHOWN_AROUND),
        )

    def _loaded(self, ids: list[int]) -> None:
        rows: list[int] = []
        for item_id in ids:
            for entry in self._waiting.pop(item_id, ()):
                row = self.index(entry)
                if row >= 0:
                    rows.append(row)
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
            rows = self._around_shown()
            return [r for r in rows if self._entries[r] in changed]
        return sorted(r for r in map(self.index, changed) if r >= 0)

    def _range(self, row: int) -> set[Entry]:
        """The entries from the anchor's row to `row`."""
        anchor = self.index(self.anchor)
        if anchor < 0:
            anchor = row
            self.anchor = self._entries[row]
        low, high = sorted((anchor, row))
        return set(self._entries[low : high + 1])

    def press(self, row: int, *, ctrl: bool = False, shift: bool = False) -> list[int]:
        """The mouse button went down on `row`: Ctrl adds or takes the
        row out of the selection, Shift selects up to it from the anchor.
        A selected row stays selected with the others, to be dragged
        together (with Ctrl, copied), until it's released."""
        entry = self.entry(row)
        self._pressed = None
        if entry is None:
            return []
        if shift:
            found = self._range(row)
            self.focus = entry
            return self._select(self.selected | found if ctrl else found)
        self.focus = entry
        if ctrl:
            self.anchor = entry
            if entry in self.selected:
                # Taken out of the selection once it's released.
                self._pressed = entry
                return []
            return self._select(self.selected | {entry})
        if entry in self.selected:
            self._pressed = entry
            return []
        self.anchor = entry
        return self._select({entry})

    def release(
        self, row: int, *, ctrl: bool = False, shift: bool = False
    ) -> list[int]:
        """The button came up on `row` without a drag; the modifiers
        are the press's."""
        pressed, self._pressed = self._pressed, None
        if pressed is None or shift or self.entry(row) is not pressed:
            return []
        if ctrl:
            return self._select(self.selected - {pressed})
        self.anchor = pressed
        return self._select({pressed})

    def select_for_menu(self, row: int) -> list[int]:
        """The context menu opens on `row`: it acts on the selection if
        the row is in it, else on the row alone."""
        changed = self.press(row)
        self._pressed = None
        return changed

    def navigate(self, key: str, page: int = 1, *, shift: bool = False) -> list[int]:
        """Move the focus ("up", "down", "page-up", "page-down", "home",
        "end"), selecting the row it moves to, or with Shift the rows
        from the anchor; or select all ("select-all")."""
        count = len(self._entries)
        if not count:
            return []
        if key == "select-all":
            return self._select(set(self._entries))
        current = self.focus_row
        if current < 0:
            target = count - 1 if key == "end" else 0
        else:
            moves = {
                "up": current - 1,
                "down": current + 1,
                "page-up": current - max(1, page),
                "page-down": current + max(1, page),
                "home": 0,
                "end": count - 1,
            }
            target = moves.get(key, current)
        target = max(0, min(count - 1, target))
        entry = self._entries[target]
        self._pressed = None
        if shift:
            found = self._range(target)
            self.focus = entry
            return self._select(found)
        self.focus = self.anchor = entry
        return self._select({entry})

    # Edits, made by the live playlist: these say what to do.

    def removal(self) -> list[int]:
        """The rows to remove: the selection's. Once they're gone, the
        entry after them is selected."""
        rows = self.selected_rows()
        self._reselect = bool(rows)
        return rows

    def moved(self, step: int) -> tuple[list[int], int] | None:
        """The selection moved up (`step` -1) or down (1) a row, as the
        rows to move and where to (before the row, as
        `Playlist.move` has it); None if it can't move."""
        rows = self.selected_rows()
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

    def dragged(self, entry: Entry) -> list[int]:
        """The rows a drag that started on `entry` moves: the selection,
        if the entry is in it, else the entry's."""
        if entry in self.selected:
            return self.selected_rows()
        row = self.index(entry)
        return [row] if row >= 0 else []
