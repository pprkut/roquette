<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0014 — Ratings and play statistics (M9)

Status: accepted (2026-12-27)

## Context

M9 (`docs/PLAN.md`) imports Amarok's ratings from the files' tags into
beets, lets the user rate tracks, and counts plays and skips, all in
beets' flexible attributes and only with `roquette.library.writable`.

What the library had before (11,849 tracks): 10,815 files with an
`FMPS_RATING` tag, 3,093 of them in beets already, with the same value.
2,469 of the tags are 0.0, and all of those files also have Amarok's
score tag.

## Decision

- **0.0 is "not rated"** (the user's decision). Not rated is no
  `fmps_rating` at all: clearing a rating removes the field, and a 0.0
  from elsewhere shows as not rated. Otherwise `fmps_rating:..0.3` would
  find every track never rated. This doesn't change what
  `docs/decisions/0003-library.md` says of `roquette.rating_tag`: with
  it, beets sets 0.0 for files without the tag; now that's harmless to
  look at, but still replaces a rating.
- **The import is a script** (`scripts/import-ratings.py`), not a `beet`
  command: it's needed once, as Roquette writes to beets directly. A
  track that has a rating in beets keeps it, so running it again doesn't
  undo ratings made since; a rating *cleared* in Roquette comes back if
  its file has one. It removes the 0.0s. It names the library and asks
  before it writes.
- **`amarok_rating` isn't kept in step** any more: nothing syncs with
  Amarok. The values in beets stay as they are.
- **Ratings are a track's**, not a recording's: of the 491 recordings in
  several versions, 9 have different ratings and 43 are rated only in
  part. Whether versions share a rating is M11's question.
- **A play** is half of the track, or 4 minutes, *listened to* (the time
  it played, not the position reached), counted at that moment, once for
  each time the track is started. `last_played` is when it was started.
  M14's listens can come from the same place.
- **A skip** is going on to another track (Next, another entry played)
  before that, after 5 s of listening. Previous, playing the same track
  again (also from a new playlist), Stop, quitting, errors and seeking
  to the end aren't.
- **One timer** runs while a track plays that isn't counted yet, set to
  when it will be; nothing is polled. Measured runs count nothing.
- **Roquette's own ratings are told to the views** by the library
  service: the watch only tells of other programs' changes. A rating
  shows before it's in the database, which `beet` may have locked, and
  is taken back, with a message, if it can't be saved.
- **Quitting waits for the writes on their way**, up to 2 s; they were
  dropped before. If the database stays locked for longer, the last
  ratings or counts may be lost, and Roquette says so.
- **The playlist's rows don't show ratings yet**: M10 lays them out
  anew. Its menu shows the rating the selection has.

## The import on the development copy

2026-12-27, all formats, in one process: 8 s. 6,436 ratings imported,
1,910 kept, 1,183 zeros removed; 8,346 tracks are rated, and every one
has its file's rating (checked against the tags with a script of its
own). A second run has nothing to do.

## `just measure`

On the desktop (Plasma on X11, Iris Xe) with FemtoVG, the dev
library, `master` (6d5853c) and M9 (cce1372)
in turns: `master`, M9, M9, `master`; playing into a fakesink. Each cell
is the two runs; startup is the median of 5 starts, in ms from starting
`python3`.

| what | `master` | M9 |
|---|---|---|
| window created | 304.4, 301.9 | 299.1, 304.3 |
| library loaded | 454.8, 456.7 | 451.5, 457.2 |
| the floor's RSS MiB | 175.6, 175.4 | 175.2, 175.4 |
| idle RSS / PSS MiB | 214.6 / 142.2, 214.3 / 142.0 | 215.3 / 142.9, 215.2 / 143.1 |
| idle CPU % | 0.0, 0.0 | 0.0, 0.0 |
| playing, shown: CPU % | 2.6, 2.4 | 2.5, 2.3 |
| playing, shown: wake-ups/s, all / main | 58.8 / 11.5, 56.5 / 9.9 | 58.1 / 11.0, 57.0 / 9.6 |
| playing, shown: RSS / PSS MiB | 224.1 / 150.0, 223.9 / 149.9 | 225.1 / 151.2, 225.0 / 151.0 |
| playing, hidden: CPU % | 1.0, 0.9 | 0.9, 0.9 |

M9 costs about 1 MiB; the rest is the same within the runs' spread, and
the budgets are kept (idle 225 / 165 MiB, filled under 500 ms). Measured
runs don't count plays, so the tracker's one timer a track isn't in
these figures.

The scrolls (M9 doesn't change the lists) vary more between runs than
between the two: 10× the tree ran at 48, 40 and 60 fps on `master` and
43.5, 41 and 60 on M9, each side's 60 in the last two runs, one after
the other, where all the scrolls agree. Two of M9's three runs took
127 and 148 % CPU for the covers with a warm cache, the others 42 to
55 %: there, the scroll before had loaded fewer covers, so that the
cache wasn't warm yet. Why it had isn't known; it wasn't so in the last
run.

## Consequences and open issues

- **The live library** still has the state from before: the user runs the
  script there, with beets' own config (it doesn't need
  `roquette.library.writable`).
- **A search by rating or play count isn't run again** when Roquette
  changes one: the tree shows what it found until the search changes.
- **The deadlock of playbin3** when it's restarted
  (`docs/decisions/0004-playback-engine.md`) ended the playback tests
  now and then while several test runs shared the machine, on `master`
  as well as here.
- **Not tried on the desktop**: the stars and the menu were tried under
  Xvfb only, and not on Wayland.
