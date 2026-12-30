<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0015 — The playlist pane, grouped by release (M10)

Status: proposed (2026-12-27)

## Context

M10 (`docs/PLAN.md`) turns M7's list of tracks
(`docs/decisions/0011-playlist-pane.md`) into Amarok's: grouped by
release, a header with cover, release, album artist and year, then rows
of several lines with rating, length and the track artist where it
differs; ratings that can be changed, and hints of the plays. 0011 left
it a command that shows the playing track.

It was built in a cloud session, without the dev library, music, a sound
card or a desktop: tried under Xvfb on the fake library and the tests'
own.

## Decision

### Rows

- **Every row has the same height** (42 px, for a 36 px cover or two
  lines of text). Slint's ListView only makes the rows on screen, and
  guesses where the others are by the average height of those it made: with
  rows of different heights, scrolling to a row, the drop line and the
  scroll bar would be off.
- **A header, a track in a group and a track on its own are each one row**
  of the view. Two or more entries of a release after one another are a
  group. An entry on its own (and every singleton) is one row that has
  the release's cover, and its artist and release in the second line,
  rather than a header for a single track: a shuffled playlist would be
  twice as long.
- **`roquette/queue/layout.py`** finds a row's entry and an entry's row
  from the groups' starts, kept as columns; a row is still only made
  when the view asks for it.
- **The second line** is the artist, only where it isn't the album
  artist, then the plays ("12 plays, last 4 Mar 2026"). The day rather
  than "yesterday", which would be wrong the next day in a row that's not
  made again.
- **A header's year** is the original release's, as in the tree.
- **The stars** are at the right of the second line. A track that isn't
  rated shows empty ones only below the pointer. Five stars are one
  shape rather than five icons, as a list has many.
- **No stripes** any more: the headers are tinted, and set the groups
  apart.

### Headers and the selection

- **The selection stays one of entries.** A header stands for its group:
  a click selects its entries, dragging it moves them, its menu acts on
  them, and a double-click plays the first. It isn't highlighted itself.
  Shift extends the selection from all of the group, and moves the end
  farther from where it began.
- **The keys** move from entry to entry, over the headers.
- **A click on a row's stars** rates that row's track only, and leaves the
  selection as it is. The menu had a Rating for the selection, which was
  dropped after M12, as the stars are right there. A
  double-click counts as one click: the second would clear the rating.
- **A drop on a header** goes before its group. A drop inside a group of
  another release splits it, in two groups or tracks on their own.
- **"Show Current Track"**, in the context menu, scrolls the playing
  entry (or the one Play would play) to the middle and gives it the
  focus. The playlist restored at a start is shown in the same way.

### What's read, and when

- A track's rating and plays are read together
  (`roquette/library/statistics.py`), and with the rows' text, in blocks:
  on the event loop's thread, or through the reader while `beet` holds a
  lock. A rating or a play counted reads that track's again, and changes
  only its rows.
- **The covers** are loaded as the tree's (`roquette/ui/covers.py`, from
  the thumbnail cache, on a worker). The pane keeps 1 MiB of them at
  scale 1, about 270; four times that at scale 2.
  When a release's cover becomes another file, or none, the pane and the
  tree show that.
- **After a change**, the rows that differ are found as before, by the
  entries; a neighbour that joins or leaves a group is among them.

## Measurements

The pane's view model with the whole fake library queued (11,800 entries,
12,576 rows in the library's order), in the container:

| what | M9 | M10 |
|---|---|---|
| an entry appended or removed | 0.4 ms | 1.4 ms, the groups found anew |
| ten entries moved | 0.7 ms | 1.7 ms |
| 20 rows, their block not read yet | 0.17 ms | 0.40 ms |
| 20 rows, read before | 0.02 ms | 0.06 ms |
| the pane's memory, once every row was shown | 1.3 MiB | 2.6 MiB, and the covers' 1 MiB |

`just measure` under Xvfb (FemtoVG on llvmpipe) on the fake library,
`master` (b139803) and M10 (e4e4014) in turns, twice each: startup the
median of 5 starts in ms from starting `python3`, idle for 10 s after
5 s. Each cell is the two runs. Of `master` with the software renderer,
the first run's memory and scroll are from the round before, five minutes
earlier.

| variant | what | `master` | M10 |
|---|---|---|---|
| software | window created | 293.1, 290.9 | 300.8, 286.3 |
| software | library loaded | 396.0, 398.2 | 409.4, 388.2 |
| software | the floor's RSS MiB | 90.8, 90.9 | 90.8, 91.0 |
| software | idle RSS / PSS MiB | 128.6 / 123.2, 128.7 / 123.3 | 129.8 / 124.4, 129.8 / 124.4 |
| software | idle, 11,800 entries queued | 144.9 / 139.5, 144.8 / 139.4 | 148.7 / 143.3, 149.1 / 143.7 |
| software | the playlist scrolled, fps median / min (CPU %) | 62 / 61 (29), 62 / 58 (33) | 62 / 61 (38), 62 / 62 (33) |
| femtovg | window created | 278.2, 277.8 | 289.1, 277.1 |
| femtovg | library loaded | 423.0, 401.1 | 417.2, 391.1 |
| femtovg | the floor's RSS MiB | 187.1, 187.3 | 187.3, 187.2 |
| femtovg | idle RSS / PSS MiB | 242.4 / 218.2, 242.2 / 218.0 | 243.2 / 219.1, 243.4 / 219.1 |
| femtovg | idle, 11,800 entries queued | 261.1 / 236.9, 261.9 / 237.6 | 268.0 / 243.7, 266.1 / 241.8 |
| femtovg | the playlist scrolled, fps median / min (CPU %) | 62 / 62 (90), 62 / 61 (75) | 62 / 61 (85), 62 / 62 (84) |

With the software renderer only, the tests' library playing into a
fakesink (20 s, two runs each), and the modules scrolled (one run each):

| what | `master` | M10 |
|---|---|---|
| playing, shown: CPU % | 1.0, 1.1 | 1.0, 1.1 |
| playing, shown: wake-ups/s, all / main | 46.1 / 13.3, 47.6 / 13.7 | 46.6 / 13.6, 47.1 / 13.7 |
| playing, shown: RSS MiB | 131.2, 130.6 | 134.9, 133.9 |
| tree, fps (CPU %) | 62 / 62 (45) | 62 / 62 (49) |
| tree 10×, fps (CPU %) | 62 / 62 (51) | 62 / 62 (53) |
| covers cold, fps (CPU %) | 62 / 62 (58) | 62 / 62 (57) |
| covers warm, fps (CPU %) | 62 / 62 (26) | 62 / 62 (23) |

- **Memory**: about 1 MiB more with an empty playlist, 3 to 4 MiB with
  something in it (the worker that loads the covers, and the covers), 4
  to 7 MiB with the whole library in it. On the desktop M9 was idle at 215
  of the budget's 225 MiB with an empty playlist
  (`docs/decisions/0014-ratings.md`); FemtoVG's figures here are
  llvmpipe's, and above it for `master` too.
- **Scrolling** the whole library keeps 62 fps, every row with its text
  when it's shown (0 empty); CPU is the same within the runs' spread.
- **Startup, idle CPU (0 %) and playing** are the same. The first version
  took 3 MiB more for an empty window: it imported Pillow with the pane.
  It's imported once the window is shown, as before.

## Consequences and open issues

- **Fewer rows are on screen**: 42 px a row rather than 26, and the
  headers.
- **A disc isn't shown**: the tracks of a second disc start at 1 again.
- **A cover replaced under the same name** isn't loaded again until the
  next start, as in the tree.
- **Still open from 0011**: no scrolling at the edges while dragging, no
  total length, and the pane doesn't follow the playing track by itself.
- **The screenshots** in `docs/screenshots/` show the pane from before:
  new ones need real covers.
- **Not tried on the desktop**: a GPU, Wayland, the dev library's covers
  and ratings.
