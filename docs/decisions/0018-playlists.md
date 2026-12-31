<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0018 — The Playlists module (M13)

Status: accepted (2026-12-30); changed after it was tried on the desktop
(2026-12-31), and accepted there with those changes (2026-12-31).

## Context

M13 (`docs/PLAN.md`) shows beets' playlists: the M3U files in the
`playlist` plugin's `playlist_dir` and the queries of the `smartplaylist`
plugin. The live playlist can be saved as one and loaded from one. Roquette
has no store of its own for them.

The first version showed a playlist's tracks as the tree's rows, added
them to the live playlist with a double click, and could only edit a
playlist by loading it, changing the live one and saving that. Tried on the
desktop, that was changed; the parts below say what it is now.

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
  replace them. Their names are cleaned up as beets does. For a name with
  fields (`$artist.m3u`) any file it could be is taken for beets', unless
  it has Roquette's `#ROQUETTE:` lines, or no entries: beets writes
  neither. Playlists of other programs that look the same aren't listed.
- **If those names can't be known**, because a setting they come from
  can't be used, and both plugins use one directory, all its files are
  listed but none can be saved or edited: beets may replace any of them.
  The Saved tab says so.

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
- **The tracks look like the live playlist's**, not like the tree: the same
  component (`entry_list.slint`), row model (`roquette/queue/pane.py`) and
  code around it (`roquette/ui/entry_view.py`), grouped by release and with
  several rows selected. Only the live one marks the track playing.
- **A double click plays the playlist from there**, in the live one's
  place. It asks first if something plays or is paused, unless the live
  playlist is what loading the playlist would make it: then it only goes
  to the track. The Tree and Browse go on adding, as the library has no
  order of its own to play.
- **A saved playlist is loaded as it was saved**: a track that's in it
  twice, and several versions of one, are all added. What a smart one finds
  is added like a search's: once for each recording.
- **An entry that isn't pinned is shown as the best version**, which is what
  plays, not as the file its line names.
- **A playlist can be used before it's read**: a double click, a menu's
  action or a button waits for the tracks.
- **Files that aren't in the library** are rows with the file's name and are
  counted in the playlist's status; they're left out of what's played or
  added. Those `beet remove --delete` deletes are among them,
  even with `auto: yes`: beets tells the plugin before the file is gone, so
  it leaves the path. It does take out files that were gone before.
- **The directory is watched** (inotify) while the module is shown; it's
  read again when the module is shown. The watch on beets' database is
  the same code now.

### "Add to Playlist" in the menus

- **In every menu of tracks and releases**, the live playlist's too. The
  submenu has the 8 playlists used last, "New Playlist…" and "Other
  Playlist…", a picker with a filter.
- **"Used last" is changed last**, by the time of the file. Nothing is kept
  for it: a list of what was used would be another thing to store. A
  playlist that was only played doesn't count.
- **The submenu only changes when a menu is opened**, to the playlists read
  last; they're read again then, and after Roquette wrote one. An open menu
  shows the titles from when it was opened, but Slint does what the entry
  in that place would do now: the tracks would go to another playlist. One
  that another program made is in the second menu opened after it.
- **The tracks are added at the end, and the rest of the file is kept** as
  it is, with the comments of other programs.

### Editing

- **Edit puts the Tree module in the place of the lists**, with its search
  and what's expanded in it: it's the same tree, not a second one, so it
  takes no more memory. For that the host can show a module beside another
  one (`Services.show_beside`). A double click there adds to the end of the
  playlist edited; without that, the live playlist would change.
- **The edits are the live playlist's**: dragging (with Ctrl it copies),
  Delete, Alt+Up and Alt+Down, a click on a version, Use Best Version.
- **"Add to Playlist" to the playlist that's edited is an edit too**, so it
  can be undone as the others, rather than being taken for another
  program's. If another program wrote the file meanwhile, it's added to
  that.
- **Each change is saved right away and can be undone** (Ctrl+Z,
  Ctrl+Shift+Z or Ctrl+Y, and buttons), 100 steps, until editing ends.
- **Lines that aren't edited stay as they are** (`roquette/playlists/editor.py`),
  with their comments, and entries that aren't in the library too. Only
  whether an entry is pinned is written before each one from the first
  change on: without it, that depends on all of the release being there.
  Once everything is undone the file is what it was, byte for byte.
- **What another program wrote is never overwritten**: a change is saved
  only if the file still is what it was before it. Otherwise the change is
  dropped, which is said below the list, and the file's entries are shown.
  Nothing from before can be undone then.
- **The live playlist stays a copy** of the one it was loaded from.

### Saving the live playlist

- **The name is typed in the module**. "Save Playlist…" in the live
  playlist's own menu goes there, with the focus in the field.
- **A playlist that's there is replaced only once that's confirmed**. That
  it exists is found when it's written, so one made meanwhile by another
  program isn't lost either. The question is below the lists, which
  don't move when it comes and goes.
- **The files are written atomically**, with the mode they had, or that of
  any new file: other programs read them.
- **On a thread of their own**, not the database's writer: while `beet` holds
  the database's lock, changes would wait for it, and be lost if Roquette
  quits meanwhile.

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
library, 11,800 tracks and 800 releases, in the container: the finished M13
(617efb8) and M12 with what followed it (master at the time, #66), one run
each, idle for 8 s after 5 s. The two were measured side by side while idle
and while scrolling with the software renderer, one after the other while
scrolling with FemtoVG. The startup is the median of 15 starts of each in
turns, with the software renderer; the fastest one is in brackets, as the
container's speed varies.

| variant | what | M12 | M13 |
|---|---|---|---|
| software | window created, ms | 243 (187) | 288 (237) |
| software | library loaded, ms | 389 (308) | 457 (365) |
| software | idle RSS / PSS MiB | 136.8 / 108.9 | 145.0 / 118.0 |
| software | idle RSS, 10× | 136.9 | 145.1 |
| femtovg | idle RSS / PSS MiB | 251.5 / 183.3 | 258.5 / 191.2 |
| femtovg | idle RSS, 10× | 250.8 | 259.0 |
| software | tree, fps median / min (CPU %) | 62 / 61 (79) | 62 / 62 (79) |
| software | tree 10×, fps median / min (CPU %) | 57 / 48 (91) | 58 / 47 (90) |
| femtovg | tree, fps median / min (CPU %) | 61 / 58 (136) | 59 / 51 (141) |
| femtovg | tree 10×, fps median / min (CPU %) | 46 / 32 (123) | 41 / 34 (123) |
| software | Browse, cold / warm: RSS after MiB | 174.1 / 172.8 | 182.0 / 181.0 |
| femtovg | Browse, cold / warm: RSS after MiB | 295.3 / 294.1 | 302.8 / 301.9 |

- **Idle is 7 to 8 MiB more**, whether the module is shown or not; the
  first version had 4 of them. It's the UI that Slint compiles at the
  start. Measured with parts left out, with the software renderer: 3.3 MiB
  are the Playlists module's view, 1.6 the dialog to choose a playlist, 0.5
  the submenus "Add to Playlist"; the rest is spread. Leaving out only the
  tree or the tracks in the module's view, its buttons or its text field
  saves nothing, so there's no single part to make smaller.
- **The library is loaded 50 to 70 ms later**, nearly all of it for
  compiling that UI. The first version, started in the same turns, was as
  late (457 ms), so the changes to it cost nothing here; measured the day
  before it was 20 ms.

How long the tracks of a playlist take to be found, the median of 7:

| playlist | tracks | first version, ms | now, ms |
|---|---|---|---|
| saved, the whole library | 11,800 | 204 | 311 to 337 |
| saved | 200 | 11 | 14 to 19 |
| smart, the whole library | 11,800 | 38 | 98 to 139 |
| smart, `fmps_rating:0.9.. year+` | 963 | 7 | 13 to 18 |
| smart, `album_query: year:1970..1979 year+` | 1,918 | 9 | 19 to 26 |

The entries' release, medium and path are read too now, for the rows. It's
done on the library's reader; the window goes on meanwhile.

A saved playlist of the whole library was scrolled at 8000 px/s with a
median of 62 fps (software) and 61 (FemtoVG), without a row shown before
its text was there. The lowest rates, 32 and 28, were in the first second
or two. RSS went up to 170 and 295 MiB. An edit of that playlist keeps the
event loop for 17 ms, which is a frame; undoing it, for 10.

### On the desktop

M13 (fb49720) with `just measure` on the dev library, 2026-12-31: the same
machine as M12's (record 0017), X11 with KDE at scale 2, an Iris Xe, with
FemtoVG. M12 is master with what followed it (v0.1.0-92), its start and idle
measured before and after M13's with the same beets config, which has the
`playlist` plugin now. Browse was scrolled three times with each, in turns.
M12's other figures are from its own run. Playing is `album:Nachtflug` for
15 s into a fakesink.

| what | M12 | M13 | budget then |
|---|---|---|---|
| window created, ms | 334 to 346 | 361 | 400 |
| library loaded, ms | 493 to 501 | 517 | 500 |
| idle RSS, MiB | 222.6 to 223.0 | 231.0 | 225 |
| idle PSS, MiB | 148.2 to 148.6 | 156.5 | 165 |
| idle RSS, 10×, MiB | 223.2 to 223.4 | 231.2 | idle + 10 |
| idle RSS, 11,849 entries queued | 241.5 | 251.6 | |
| playing, shown / hidden: CPU % | 2.6 / 1.0 | 2.4 / 0.8 | |
| playing, shown: wake-ups/s, all / main | 56.2 / 8.7 | 57.3 / 9.5 | |
| playing, shown: RSS MiB | 234.8 | 243.1 | |
| playlist, fps median / min (CPU %) | 60 / 60 (52) | 60 / 59 (65) | 60 |
| tree, fps median / min (CPU %) | 60 / 60 (76) | 60 / 48 (154) | 60 |
| tree 10×, fps median / min | 60 / 56 | 39 / 28 | |
| Browse, cold: RSS after, MiB | 266.7 to 267.3 | 274.6 to 276.1 | idle + 42 |
| Browse, warm: RSS after, MiB | 266.5 to 267.9 | 274.5 to 276.1 | idle + 42 |

- **Idle is 8 MiB more** and was 6 over its budget, as expected from the
  container's figures. All of it is anonymous memory.
- **The library is loaded about 20 ms later**, 17 ms over the budget. Single
  starts differ by 40 ms, so that's roughly.
- **Both budgets are raised** (2026-12-31): idle RSS to 235 MiB, the
  library loaded to 550 ms. What's over them is spread over the UI, without
  a part to take out.
- **Browse needs no more than before**: it ends 44 MiB above idle with both,
  which is 2 to 3 over the budget, accepted with M12. The full run
  before these had 280.5 and 280.2 MiB, which didn't come again.
- **The tree's speeds aren't M13's doing**, as far as one run can tell: M12
  had two runs, and in the second one the tree took 164 % CPU with 60 / 54
  fps, and ten times the tree 39 / 33.

## Consequences and open issues

- **Idle and the start went over their budgets**, which were raised, see
  above.
- **Every module to come adds to idle and to the start** in the same way
  (phase 5 has more). What would help is a module's UI being compiled when
  it's first shown; Slint's `ComponentContainer` for that is experimental
  (record 0017).
- **Saved playlists can't be renamed or deleted** in Roquette.
- **What can be undone is gone** once editing ends, and when another program
  (or "Add to Playlist") writes the file meanwhile.
- **Smart playlists are made in the beets config**, not in Roquette.
- **The tab and the playlist selected aren't kept** from one start to the
  next.
- **A live playlist loaded from a saved one doesn't know its name**: saving
  it again takes the name, or the menu of the saved one.
