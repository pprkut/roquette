<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0011 — The playlist pane, basic (M7)

**Status:** proposed (2026-12-01).

## Context

M7 is "one line per track, reordering, removing, current track marker,
jump to track" (`docs/PLAN.md`). M3 left the pane S1's: the entries in
runs of a release under a header, with a dropdown of versions nothing
filled, rebuilt whole after every change with the text of every entry
read and kept (`docs/decisions/0005-live-playlist.md`: "M7: the pane
only rebuilds what changed, keeps the text of the rows on screen rather
than of every entry, and edits the live playlist"). M6 left two things
to M7: selecting several rows, and dropping between the playlist's rows
(`docs/decisions/0008-tree.md`).

M7 was built in a cloud session, without the dev library, music, a
sound card or a desktop; the pane was tried under Xvfb on the fake
library (`just fake-library`) with screenshots, clicks, keys and drags
(xdotool), and on the test library in the tests.

## What was built

- **`roquette/queue/pane.py`**, rewritten: the pane's view model, no
  Slint. The rows (the entries), their text, what changed after a
  change, the selection, and the edits it asks the live playlist for.
- **`roquette/ui/playlist.py`** (`PlaylistView`) and
  **`playlist_pane.slint`**, rewritten: the pane, bound through a global
  of its own (`Playlist`), as the modules and the transport bar are;
  its code moved out of `roquette/ui/window.py`.
- **`PlaylistActions.insert`**: tracks added before an entry, for drops.
- **`RowText.is_missing`**: an id that isn't in the library.
- **`--autoscroll playlist`**, a `just measure` scenario with the whole
  library queued (`playlist`), and a smoke test that scrolls the pane.

## Decisions

### A line for each entry

The marker, the title, the artist (dimmed, at most 40 % of the row)
and the length, at the rows' height (26 px), stripes as the tree's. S1's
headers and versions are gone: M10 groups the rows by release, with
multi-line rows, and M11 shows the versions; their code is in the
history. The header says how many entries there are; an empty pane
says what to do ("Drag tracks here, or double-click them in the tree").

A track that isn't in the library (any more) shows its file's name, in
italics, with "not in the library" for the artist: it's skipped when it
would play (M3). Until a row's text is read, the row is empty.

### Only the rows on screen

- **The rows are the entries**, as a list of them; nothing is made for a
  row until the view asks for it. Its text is read by item id as the
  tree's (`RowText`, `Ahead`): the block of 32 rows around the one
  asked for and the blocks on either side, on the event loop's thread,
  or through the reader while `beet` holds a lock. Text is kept for 2,048
  tracks; a playlist of the whole library holds its entries, not their
  text.
- **After a change, only what changed.** The live playlist tells of a
  change, not what it was (`on_changed`); the pane compares the entries
  with those it had, by identity, from the start and from the end, and
  the rows between the first and the last that differ are removed and
  inserted again. That's every kind of change in one rule, made by the
  pane or not (an action of a module, a restore, a replace): an append
  or a removal is exactly that, a move is the rows between where they
  were and where they went. Slint makes only the rows on screen again.
  The stripes come from the row's index in the view, so the rows after
  an insertion need no update.
- **When the library changes**, the text is read again; the rows around
  the one shown last show the text from before until it arrives.

### Selecting

- The selection is of **entries**, not rows: it stays with them when
  they move, and goes with them when they're removed. One entry has the
  focus (the keyboard's), one is the anchor of a range.
- **The mouse**: a click selects the row, Ctrl+click adds it to the
  selection or takes it out, Shift+click selects the rows from the
  anchor (Ctrl+Shift adds them). A press on a selected row keeps the
  selection, so that it can be dragged together; released without a
  drag, the row is selected alone. A right click on a row that isn't
  selected selects it before its menu opens.
- **The keys**: Up, Down, Page Up and Down, Home and End move the focus
  and select the row, with Shift the rows from the anchor; Ctrl+A
  selects all.
- The pane isn't a module: its selection isn't the modules' context.
  Nothing reads the context yet; when something does, the pane can set
  it as the tree does.

### Editing

The pane works out what to do; the live playlist does it, with its own
rules (M3), and the pane follows its change like any other.

- **Removing**: Delete or Backspace, or the menu's "Remove from
  Playlist", removes the selection; the entry after it (or the last) is
  selected, so that Delete can go on. The current entry, removed, plays
  on detached; while nothing plays, the entry after it becomes current.
  "Clear Playlist" removes all.
- **Moving**: Alt+Up and Alt+Down move the selection a row (a selection
  with gaps is moved together, closing them). Dragging rows moves them:
  a line between the rows shows where they'd go, before the row under
  the pointer's nearer half. With Ctrl they're copied there (new
  entries of the same tracks, pinned as they were). What a drag moves
  is worked out when it's dropped: the selection if the row it started
  on is in it, else that row.
- **Drops from the modules** are inserted where they're dropped, before
  an entry rather than at a position: the tracks are looked up first,
  and an entry removed meanwhile puts them at the end. Before, they were
  appended.
- **Jump to a track**: a double-click, Return, or the menu's Play plays
  the entry, paused or not. The transport's Previous and Next go on
  from there.

### The marker

- **Playing**: the entry the transport bar shows, a play sign and the
  title in bold. A track that follows gapless is reported about the
  sink's buffer before it's heard (M2), and the transport bar waits for
  it (M5); the pane waits with it, so they don't disagree for 0.4 s.
- **Paused**: a pause sign. **Stopped**: an outlined play sign on the
  current entry, the one Play plays (after Stop, after "stop after the
  current track", or the one restored at a start).
- **At a start**, the pane scrolls to the current entry of the playlist
  restored, and gives it the focus.

## Measurements

To come.

## Consequences and open issues

- **No scrolling at the edges while dragging**: Slint 1.19's
  `DropArea` has none, and the list doesn't scroll by itself; a drop
  far away takes two moves (or Alt+Up and Down). Not tried: the mouse
  wheel while dragging.
- **The pane doesn't follow the playing track**: it scrolls to it only
  when the playlist is restored. A "show the playing track" command is
  left for M10, with the grouped rows.
- **No total length**: `PlaylistItem` has no length, so the header
  counts the entries only.
- **Drops from other programs** (files from a file manager) aren't
  taken; rows dragged out of roquette carry "artist – title" as text.
- **The tree selects one row at a time** still: selecting several there
  is for when a module needs it.
- **Not tried on the desktop**: the dev library, drag and drop with a
  window manager and on Wayland, the frame rate on a GPU.
