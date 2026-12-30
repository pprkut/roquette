<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0017 — The Browse module (M12)

Status: accepted (2026-12-29), to be looked at on the desktop.

## Context

M12 (`docs/PLAN.md`) is the emby-like browser: grids of artists and
releases with covers, sections by `albumtype`, sorting and filtering, a
release page with its tracks, disc titles, details and versions. What
makes it done is the "after browsing" budget: idle plus the cover cache
(32 MiB) plus at most 10 MiB, with a cold thumbnail cache too.

S1's Covers module, one grid of all releases, was there to find out about
Slint; Browse takes its place.

It was built in a cloud session, without the dev library, music, a sound
card or a desktop: tried under Xvfb on the fake library and the tests'
own.

## Decision

### Pages

- **Two top pages, Artists and Releases**, and on top of them an artist's
  page and a release's. *Back* (Alt+Left, Backspace) shows the page below
  as it was left: scrolled to the same place, with the same cell
  selected. Each top page keeps its place while the other is shown, with
  the pages open on top of it: switching to Releases and back shows the
  artist that was open. A click on the tab of the one shown closes those,
  and another goes to its start.
- **Pages are known by ids** (an artist's MusicBrainz id, a release's
  beets id), so they stay when the library changes. A page of something
  that's gone is closed.
- **The artists are the tree's** (`docs/decisions/0009-artists.md`): the
  ones credited, by MusicBrainz id, in the same order. A release of two
  artists is on the page of each, and in the grid of all releases once.
- **An artist's cell shows the cover of the newest album**, or else of
  the newest release that has one. beets has no pictures of artists;
  fetching some is for the modules with external data.
- **Singletons** are one cell at the end of the artist's page, which
  opens a page with only their tracks.

### An artist's recordings

Beside the releases, as on MusicBrainz: the *Recordings* tab of an
artist's page. It has every track credited to the artist by MusicBrainz
id (`mb_artistids`), also those on releases of others and compilations,
by title. Tracks without artist ids count as their album artists'.

- **A recording is there once**, as its best version, with all versions
  within it, as in the tree. Adding it adds the recording, not pinned.
- **Its disambiguation** (`trackdisambig`: "live, 2014-06-14: …") follows
  the title, unless the title says it already: recordings often have the
  same title.
- **Not the release it's on**: tried as a column, with the year, and the
  disc or track where needed. It told all recordings in the dev library
  apart, of which 479 look alike without it, but it was too much text for
  the list.
- **Videos aren't marked**: beets doesn't keep MusicBrainz' flag for them.
  The `roquette` plugin could (`mb_track_extract`). Which audio recording
  a video belongs to is only known where MusicBrainz links them, which it
  often doesn't.
- **The rating, but no quality**: the versions can differ in it, and they
  say so where they do.
- **The tabs aren't steps of *Back***: it goes to the page the artist was
  opened from, from either. Each is as it was left when it's shown again:
  scrolled to the same place, with the same row selected and expanded. So
  is a release's page that's open on the other top page.
- **Various Artists have no such tab**: they're credited with releases.
- **It's read when it's shown**, with one query over the tracks; the index
  has only the artists of releases, and the start doesn't get slower.

### Sections

As on MusicBrainz' pages of artists: a release is with those of exactly
the same `albumtypes` (or its `albumtype`), under all of them: *Album*,
*Album + Live*, *Album + Compilation + Soundtrack*. The sections are in
MusicBrainz' order: by the primary type (album, single, EP, broadcast,
other), and within it those with no secondary type first, then those
with one, two and so on. beets has the types in any order; they're shown
in MusicBrainz'. Two things differ from its pages: releases without a
primary type are last, not first, and official releases aren't kept apart
from the others. A type MusicBrainz doesn't have is shown after its own.

At first each release was in one section by the first type of a list that
it had, soundtracks and compilations before albums. That hid the others.

Each section starts with its title in large type and a line to the end of
the row, with space above.

All releases are in one grid, or only those of one type, chosen in a menu.
At first they were in sections too, but across all artists that only
breaks up the order they're sorted in.

### Sorting and filtering

- **Releases**: by artist (the tree's order, the newest first within
  each), title, the newest or the oldest first, recently added.
  **Artists**: by name, recently added. **An artist's page**: the newest
  or the oldest first, title, recently added. Dates are the release's
  own, as in the tree; releases without one are last.
- **The filter is a beets query of albums**, as `beet ls -a` takes it, not
  of tracks as the tree's search: it finds releases. `genres:jazz
  year:1970..1979` works in both, `title:` only in the tree. Of the
  artists it leaves those with a release found, or with a singleton that
  the same query finds as a track. Both top pages have the same filter;
  an artist's page always shows everything.

### A release's page

The cover (200 px), the artists (each opens their page), the dates, types
and disambiguation, how many tracks, their length and media, the
label, catalogue number, country and barcode, the genres, and when it was
added; then buttons to append, play next and replace the playlist.

**The tracks are the tree's rows** (`roquette/modules/tracklist.py`): the
tree's view model for an outline of one release, without the rows around
it. Media with their titles, the artists of tracks where they differ, a
track's versions within it, the keys, the context menu and dragging are
the same code (`roquette/ui/tree_rows.py`, `tree_list.slint`). The media
are expanded at first. Unlike in the tree, each track has its format, bit
depth and sample rate (a lossy one its bitrate instead of the bit depth),
as they can differ within a release, and its rating, which a click on the
stars sets as in the playlist. The Tree is for finding music and stays
narrow. Lengths are lined up at the colon, in the Tree and
the playlist too.

### Adding to the playlist

As in the tree: whole releases are pinned to their versions, singletons
aren't. A click opens a cell instead of playing it, so playing a release takes
its menu, dragging or its page's buttons. The second click of a
double-click does nothing: it would open or play what the new page has at
that place. A right click selects the cell without opening it.

A click on an artist's name below a release's cover opens the artist's
page, for each of the artists if there are several. If the release
credits them under other names than the library knows them by, the whole
credit opens the first one's.

### The grid

- **The view model places the rows** (`roquette/modules/grid.py`). Slint's
  ListView guesses where rows it hasn't made are from the average height
  of the others (`docs/decisions/0010-tree-covers.md`), so a list with
  both titles (60 px) and covers (222 px) jumps while it's scrolled.
  Halving the covers' rows as the tree does its releases' would put each
  cover into two images. Browse's view is a plain ScrollView of the
  height the view model says, and its model has only the rows on screen
  and those within a row's height of them, each with its place.
- **A cell that changes is one change** in its row's model, not the whole
  row again. The covers arrive one at a time, so that's most of the
  changes.
- **The columns change with the width**, and the cells at the top of the
  view stay there.

### What's read

The index has no titles, types, covers or dates of when releases were
added. Browse reads a **catalogue** of them when it's first shown: for
each release its section, whether it has a cover, and its place by title,
by age and by when it was added; 15 bytes a release. It costs the start
nothing while the Tree is shown. The text of the cells is read by id for those
on screen, as the tree's, and a release's details when its page is
opened.

### Covers

- **Thumbnails of the size class that fits**, as 0001 asked: 256 px for
  the grid at scale 1, 512 px at scale 2 (320 physical pixels), so covers
  aren't drawn upscaled any more. The tree's and the playlist's stay with
  256 px.
- **One cache for the grids** of 32 MiB, and the last few covers of
  releases' pages (2 MiB). Both are let go of when Browse has been hidden
  for a minute.
- **The covers waiting to be loaded** are as many as the view has cells;
  those scrolled past are dropped.

### Memory

- **The orders and the types are menus** below a button, not ComboBoxes.
  Slint compiles the whole window at the start, and what that takes stays
  in memory whether Browse is shown or not. With Browse's view it was 7
  MiB more than M11's, 3.8 of them for four ComboBoxes.
- **What a module lets go of goes back to the system**
  (`roquette.memory.trim`, by the module host): the covers of a module
  hidden for a minute stayed with glibc before, 34 MiB of them. It takes
  2 ms.

## Measurements

`just measure`'s script under Xvfb (FemtoVG on llvmpipe) on the fake
library, 11,800 tracks and 800 releases, in the container: M11 (16d6874)
and M12 (f4328d4) one after the other, one run each, idle for 8 s after
5 s. The startup is the median of 12 starts of each in turns, with the
software renderer: the script's own, 5 of one and then 5 of the other,
differed by more than 100 ms for the same empty window.

| variant | what | M11 | M12 |
|---|---|---|---|
| software | window created, ms | 240.8 | 254.7 |
| software | library loaded, ms | 402.7 | 414.9 |
| software | idle RSS / PSS MiB | 131.5 / 125.6 | 135.0 / 129.2 |
| software | idle RSS, 10× | 131.6 | 135.1 |
| femtovg | idle RSS / PSS MiB | 246.3 / 215.8 | 250.7 / 220.2 |
| femtovg | idle RSS, 10× | 245.5 | 249.6 |

Scrolled once from the start to the end, Covers in M11 and Browse's
releases in M12, both at 2000 px/s; "RSS after" is 3 s after the end:

| variant | what | M11 | M12 |
|---|---|---|---|
| software | cold: fps median / min (CPU %) | 62 / 62 (93) | 62 / 62 (73) |
| software | cold: peak RSS / RSS after MiB | 170.1 / 166.8 | 173.9 / 171.0 |
| software | warm: fps median / min (CPU %) | 62 / 61 (43) | 62 / 61 (32) |
| software | warm: peak RSS / RSS after MiB | 165.7 / 165.0 | 170.4 / 170.0 |
| femtovg | cold: fps median / min (CPU %) | 62 / 61 (170) | 62 / 57 (162) |
| femtovg | cold: peak RSS / RSS after MiB | 317.2 / 314.7 | 321.8 / 318.9 |
| femtovg | warm: fps median / min (CPU %) | 62 / 62 (115) | 62 / 60 (122) |
| femtovg | warm: peak RSS / RSS after MiB | 288.4 / 287.6 | 294.9 / 293.5 |
| software | tree, fps median / min (CPU %) | 62 / 62 (75) | 62 / 62 (74) |
| femtovg | tree, fps median / min (CPU %) | 61 / 55 (143) | 59 / 49 (148) |
| femtovg | tree 10×, fps median / min (CPU %) | 45 / 37 (124) | 40 / 27 (123) |

RSS above idle after going through everything, by a script (the artists
and the releases scrolled, the pages of releases opened, back to the
artists); the figures of FemtoVG are with llvmpipe, see below:

| what | software | FemtoVG |
|---|---|---|
| both grids scrolled | 33.8 | 36.0 |
| and 400 releases' pages opened | 38.8 | 51.0 |
| all of it a second time | 39.0 | 51.5 |
| Browse hidden for a while | 4.8 | 10.5 |
| at scale 2, both grids scrolled | 35.5 | |

- **After browsing**, the budget is 42 MiB above idle. With the software
  renderer it's kept: 36 after the scroll with a cold cache, 35 with a
  warm one, 39 with the pages. **With FemtoVG it isn't, here**: 68 MiB
  with a cold cache and 43 with a warm one, as in M11 (68 and 41). Under
  Xvfb the textures are in the process' own memory, which they aren't
  with a GPU, so whether the budget is kept with FemtoVG has to be
  measured on the desktop.
- **Nothing is left behind** by opening pages: the second round adds
  0.2 MiB (software) and 0.5 MiB (FemtoVG).
- **Idle is 3.5 to 4.4 MiB more**, whether Browse was shown or not: the
  compiled UI. M11 was at 223.5 MiB on the desktop, so **M12 is probably
  about 2 MiB over the budget of 225**. What's left of it is spread over
  Browse's view (the header 0.6 MiB, the grid 0.9), with nothing large to
  take out.
- **The start** takes 12 to 14 ms more, for compiling that UI. M11 had the
  library loaded after 486 ms on the desktop, of the budget's 500.
- **The tree's frame rate** with FemtoVG was lower in M12's run here, and
  as in M11 in one before it (61 / 56, and 49 / 40 for ten times the
  tree): its code didn't change, llvmpipe's runs differ that much.
- **Cells made**: 1,570 for the 800 releases, against about 3,800 with
  Covers, as a cover that arrives changes only its cell.

### On the desktop

M12 (9f56f62) with `just measure` on the dev library, 2026-12-30, against
M11's run of the day before (record 0016): the same machine, X11 with KDE at
scale 2, an Iris Xe. One run each, with FemtoVG. Playing is `album:Nachtflug`
for 15 s into a fakesink.

| what | M11 | M12 | budget |
|---|---|---|---|
| window created, ms | 315.8 | 330.5 | 400 |
| library loaded, ms | 483.0 | 493.7 | 500 |
| idle RSS / PSS MiB | 223.5 / 152.8 | 222.8 / 152.2 | 225 / 165 |
| idle RSS, 11,849 entries queued | 235.7 | 241.5 | |
| playing, shown / hidden: CPU % | 2.5 / 1.0 | 2.6 / 1.0 | |
| playing, shown: wake-ups/s, all / main | 58.6 / 11.3 | 56.2 / 8.7 | |
| playing, shown: RSS MiB | 229.5 | 234.8 | |
| playlist, fps median / min (CPU %) | 60 / 58 (81) | 60 / 60 (52) | 60 |
| tree, fps median / min (CPU %) | 60 / 59 (121) | 60 / 60 (76) | 60 |
| tree 10×, fps median / min | 50 / 48 | 60 / 56 | |
| Covers / Browse, cold: fps median / min (CPU %) | 60 / 60 (129) | 60 / 60 (119) | 60 |
| Covers / Browse, warm: fps median / min (CPU %) | 60 / 60 (56) | 60 / 60 (102) | 60 |
| cold: RSS after, MiB | (275.8) | 266.7 | idle + 42 |
| warm: RSS after, MiB | 261.6 | 266.0 | idle + 42 |

- **Idle is within its budget**, by 2 MiB, and the library is loaded 6 ms
  within its own.
- **After browsing is 1 to 2 MiB over its budget** of 264.8 MiB, with a
  cold thumbnail cache and with a warm one. Of the 43 to 44 MiB above idle
  32 are the cover cache's, and about 6 library code that's loaded once
  it's used. Little of the rest is memory that was freed but not given
  back.
- **These two figures are from a second run** (94b5fb6 with `measure.sh` as
  changed below), with idle at 222.9 MiB. The first run had 343.7 with a
  cold cache, for two reasons that aren't Browse's:
  - The last sample was taken 3 s after the scroll, while covers were still
    being loaded; the loader gives memory back once it has nothing left to
    do. The script waits 10 s now.
  - The cold run's empty `XDG_CACHE_HOME` hid Mesa's shader cache as well.
    Compiling the shaders again leaves about 12 MiB behind, in an idle
    window just the same (232.5 against 220.9 MiB). The script leaves the
    shader cache where it is now. M11's cold figure has the same error, so
    it doesn't compare. Users have the 12 MiB when the shader cache is empty,
    as at the very first start.
- **The speeds are the first run's.** In the second the machine was slower:
  ten times the tree at 39 / 33 fps, and as slow with the script as it was
  before. Speeds of runs at different times compare only roughly, M11's
  with M12's too.
- **Covers are 320 px now** at scale 2, from the 512 px thumbnails; M11's
  were 256 px, scaled up. They're sharper, but take longer to make: 195
  to 415 were loaded during the cold scrolls, against 671 in M11, so more of
  the cells scrolled past are still without theirs. The cache's
  32 MiB hold 113 of them instead of 175.

## Consequences and open issues

- **"After browsing" is 1 to 2 MiB over its budget** with FemtoVG, see
  above, with nothing large to take out. Accepted as it is (2026-12-30):
  a cover cache of 30 MiB instead of 32 would keep it, for 7 covers fewer.
- **Every module to come adds to idle** in the same way (M13 and phase
  5). Slint has a `ComponentContainer`, which might show a module's UI
  compiled when it's first opened. It's experimental in 1.19 and wasn't
  tried; whether it works from Python is open.
- **The order, the types shown and the page aren't kept** from one start
  to the next.
- **Artists have no pictures** of their own.
- **`--module covers` is gone**, it's `browse` now; a state file with
  `covers` in it shows Browse.
- **The screenshots** in `docs/screenshots/` show the Covers module.
- **Not tried**: the dev library (how its types and dates fall into the
  sections), Wayland.
