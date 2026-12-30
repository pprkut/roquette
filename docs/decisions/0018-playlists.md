<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0018 — The Playlists module (M13)

Status: accepted (2026-12-30), to be looked at on the desktop.

## Context

M13 (`docs/PLAN.md`) shows beets' playlists: the M3U files in the
`playlist` plugin's `playlist_dir` and the queries of the `smartplaylist`
plugin. The live playlist can be saved as one and loaded from one. Roquette
has no store of its own for them.

It was built in a cloud session, without the dev library, music, a sound
card or a desktop: tried under Xvfb on the fake library and the tests'
own.

## Decision

### Where they are

- **The plugins' own settings** (`roquette/playlists/config.py`):
  `playlist.playlist_dir`, `playlist.relative_to` and
  `smartplaylist.playlists`. They count whether the plugins are enabled or
  not. Without a `playlist_dir` the plugin uses the directory `beet` runs
  in; Roquette shows no saved playlists then, and says which setting is
  missing.
- **A setting that can't be used is told in its tab** and doesn't keep
  Roquette from starting: they aren't its settings.
- **The files `beet splupdate` makes aren't listed** as saved playlists, if
  both plugins use one directory, and can't be saved over: beets would
  replace them.

### The files

    #EXTM3U
    #ROQUETTE:pinned
    Pink Floyd/Wish You Were Here/04 Wish You Were Here.flac

- **Paths as the plugin expects them**: relative to the music directory
  (or what `relative_to` says), absolute for files that aren't below it.
  `beet ls playlist:name` finds the tracks (from beets 2.15 on, see below),
  and with `auto: yes` beets changes the paths when it moves files. Both are
  tested with beets itself.
- **Whether an entry is pinned to its version** is a comment line before
  it, which other players and beets ignore. Every entry has one: when
  beets takes out a deleted file it leaves the comment, which would else
  count for the next entry. In files without them an entry is pinned if
  all of its release is in the playlist.
- **New playlists are `.m3u`**, the only suffix `playlist:name` finds;
  `.m3u8` files are shown and can be saved over.
- **Only with `roquette.library.writable`**, as everything Roquette writes
  for beets.

### Smart playlists

- **The queries run in Roquette**, when the playlist is selected, when the
  module is shown again, and when the library changes: nothing is read
  from the files beets makes. As in the plugin, the tracks of each `query`
  come first, then those of each `album_query`'s releases, each track once.
- **A track that's rated out of a smart playlist stays** until the
  playlist is read again; rows that vanish under the pointer are worse.
- **A name with fields** (`$artist.m3u`), of which beets makes a file for
  each artist, is one playlist here.
- **Without a sort** in the query the tracks are in the collection's order,
  as in the Tree, not in the order they were imported.

### The module

- **Two tabs, Saved and Smart**, each with the list of its playlists and
  the tracks of the one selected. Each keeps its selection.
- **The tracks are the tree's rows**, as on a release's page: their
  versions, ratings, keys, menu and dragging are the same code
  (`roquette/ui/tracklist_rows.py`, taken out of Browse for it).
- **A saved playlist is loaded as it was saved**: a track that's in it
  twice, and several versions of one, are all added. What a smart one finds
  is added like a search's: once for each recording.
- **A playlist can be used before it's read**: a double click, a menu's
  action or a button waits for the tracks.
- **Files that aren't in the library** are counted in the playlist's
  status and left out. Those `beet remove --delete` deletes are among them,
  even with `auto: yes`: beets tells the plugin before the file is gone, so
  it leaves the path. It does take out files that were gone before.
- **The directory is watched** (inotify) while the module is shown; it's
  read again when the module is shown. The watch on beets' database is
  the same code now.

### Saving

- **The name is typed in the module**. "Save Playlist…" in the live
  playlist's own menu goes there, with the focus in the field.
- **A playlist that's there is replaced only once that's confirmed**. That
  it exists is found when it's written, so one made meanwhile by another
  program isn't lost either. The question is below the lists, which
  don't move when it comes and goes.
- **The files are written atomically**, with the mode they had, or that of
  any new file: other programs read them.

### Found on the way

`playlist:name` found nothing in Roquette's search, in the Tree and in
Browse. The plugin makes its paths relative to the music directory while it
builds the SQL, and beets only knows that directory in a context Roquette
hadn't set at that point. Fixed, with a test.

With beets 2.14, the oldest Roquette runs with, it still finds nothing, in
`beet ls` neither: that version compares absolute paths with the relative
ones in the database. 2.15 is right. The module itself doesn't use the
query and works with both.

## Measurements

`just measure`'s script under Xvfb (FemtoVG on llvmpipe) on the fake
library, 11,800 tracks and 800 releases, in the container: M13 (1ae4c73)
and M12 with what followed it (master at the time, #66), one run each, idle
for 8 s after 5 s. The two were measured side by side while idle and while
scrolling with the software renderer, one after the other while scrolling
with FemtoVG. The startup is the median of 12 starts of each in turns, with
the software renderer.

| variant | what | M12 | M13 |
|---|---|---|---|
| software | window created, ms | 186.0 | 201.9 |
| software | library loaded, ms | 302.8 | 322.9 |
| software | idle RSS / PSS MiB | 137.5 / 110.4 | 140.8 / 113.7 |
| software | idle RSS, 10× | 136.9 | 141.0 |
| femtovg | idle RSS / PSS MiB | 257.0 / 188.5 | 260.0 / 191.5 |
| femtovg | idle RSS, 10× | 255.9 | 257.7 |
| software | tree, fps median / min (CPU %) | 62 / 62 (63) | 62 / 61 (63) |
| software | tree 10×, fps median / min (CPU %) | 62 / 59 (78) | 62 / 59 (78) |
| femtovg | tree, fps median / min (CPU %) | 62 / 60 (124) | 62 / 61 (116) |
| femtovg | tree 10×, fps median / min (CPU %) | 57 / 42 (122) | 51 / 38 (123) |
| software | Browse, cold / warm: RSS after MiB | 174.2 / 173.0 | 178.0 / 176.9 |
| femtovg | Browse, cold / warm: RSS after MiB | 298.5 / 294.3 | 298.1 / 297.3 |

- **Idle is 2 to 4 MiB more**, whether the module is shown or not. With
  the software renderer it was measured three times for parts left out:
  it's all Slint compiling `playlists_module.slint`, 3.7 MiB, 2.6 of them
  for the view. Leaving out the tracks, the menus or the lines for saving
  saves 0.4 MiB at most each, so there's nothing large to take out.
- **M13 is probably over the budget for idle**: M12 had 222.8 MiB on the
  desktop, of 225, so it should be at 225 to 227.
- **And over the one for the start**: the library is loaded 20 ms later, 16
  of them for compiling that UI. M12 had 494 ms on the desktop, of 500, so
  it should be at 510 to 515. The window took 330 of its 400 ms there with M12.
- **Both need `just measure` on the desktop**, which a cloud session can't
  run; so do playing and the live playlist, whose code hardly changed.

The module with a saved playlist of the whole library, 11,800 tracks,
scrolled at 8000 px/s:

| variant | fps median / min | RSS after MiB |
|---|---|---|
| software | 62 / 42 | 158.0 |
| femtovg | 62 / 38 | 304.9 |

The memory is there once the playlist is shown and doesn't grow while it's
scrolled. The lowest rate was in the first second of the 38, as it started.

How long the tracks of a playlist take to be found, the median of 7:

| playlist | tracks | ms |
|---|---|---|
| saved, the whole library | 11,800 | 204 |
| saved | 200 | 11 |
| smart, the whole library | 11,800 | 38 |
| smart, `fmps_rating:0.9.. year+` | 963 | 7 |
| smart, `album_query: year:1970..1979 year+` | 1,918 | 9 |

It's done on the library's reader; the window goes on meanwhile.

## Consequences and open issues

- **Idle and the start are probably just over their budgets**, see above:
  to be measured on the desktop, and then to be decided whether the budgets
  are raised.
- **Every module to come adds to idle and to the start** in the same way
  (phase 5 has more). What would help is a module's UI being compiled when
  it's first shown; Slint's `ComponentContainer` for that is experimental
  (record 0017).
- **Saved playlists can't be edited, renamed or deleted** in Roquette.
  Editing is loading one, changing the live playlist, and saving it over
  the old one.
- **Smart playlists are made in the beets config**, not in Roquette.
- **The tab and the playlist selected aren't kept** from one start to the
  next.
- **A live playlist loaded from a saved one doesn't know its name**: saving
  it again takes the name, or the menu of the saved one.
