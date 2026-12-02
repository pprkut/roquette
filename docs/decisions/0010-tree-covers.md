<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0010 — Covers in the tree

**Status:** proposed (2026-11-30).

## Context

Amarok's collection browser shows a release's cover in its row. The
tree showed releases as one line of text, the year before the title.

## Decisions

- **A release's row is taller**: 52 px against 26, with its cover at
  40 px, the title, and under it the year and the types. The
  singletons' row is as tall, with the cover's placeholder ("♪"), as is
  a release without a cover or whose cover can't be read.
- **Covers are loaded as the cover grid's** (`roquette.covers`): through
  the shared freedesktop thumbnail cache, on a worker at low priority,
  newest request first, at the size shown (40 px × the scale factor).
  The worker is made once the first cover is asked for, so the tree
  collapsed has no thread more. A row asks for its cover once its
  release's text is read.
- **Cached by release, 4 MiB times the scale squared**: at 40 px a cover
  is 4.8 KB, so the covers of the fake library's 762 releases take
  3.5 MiB, and all stay; at 80 px, on a 2× display, the cache is 16 MiB
  so that as many do (with 4 MiB, about 225 did, and scrolling back
  loaded them again). `drop_caches` empties it.
- **One malloc arena for all threads** (`roquette.memory`): glibc gives
  each thread an arena and keeps what it freed there, and `malloc_trim`
  gives back little of a thread's arena. Decoding the dev library's
  covers on the cover worker left 56 MiB behind after `malloc_trim`;
  on the main thread, or with one arena (`mallopt(M_ARENA_MAX, 1)`
  before the first thread starts), 6 MiB.
- **A row waiting for its cover** is kept with the rows waiting for their
  text (`Tree._waiting`), and is shown again where it is once the cover
  is loaded, even if rows were inserted or removed before it meanwhile.
- **The view's rows are all of one height: a release's row is two**
  (`ViewRows`), each showing its half of the release's content,
  clipped; they're selected and hovered together. Slint's ListView
  places the rows it hasn't made by the average height of those it has:
  with rows of 26 and 48 px, expanding an artist far down the list
  (Rihanna) moved what it showed back to L and M, as the taller rows
  coming into view raised the average. The tree keeps a release as one
  row; the module maps the view's rows to the tree's and back. The
  page keys count a release's row as two.

## Measurements

`SCENARIOS="startup idle scroll" just measure femtovg software` under
Xvfb (llvmpipe, 1920×1080) on the fake library (`build/fake-library`,
800 releases, 762 with covers), before (4810522) and after (2efaebf),
one run each. The tree's scrolls now have a thumbnail cache of their
own: empty for the tree (the covers are decoded from the files and
written to it), filled for ten times the tree.

| variant | what | before | after |
|---|---|---|---|
| femtovg | window created, ms | 254.3 | 247.4 |
| femtovg | idle RSS / PSS, MiB | 229.6 / 154.0 | 232.7 / 156.4 |
| femtovg | tree: CPU %, fps, peak RSS MiB | 114.4, 62 / 62, 245.0 | 132.5, 62 / 62, 284.6 |
| femtovg | tree 10×: CPU %, fps, peak RSS MiB | 111.2, 62 / 61, 250.4 | 114.8, 62 / 61, 263.2 |
| software | window created, ms | 247.7 | 247.6 |
| software | idle RSS / PSS, MiB | 130.6 / 90.5 | 133.9 / 93.1 |
| software | tree: CPU %, fps, peak RSS MiB | 42.9, 62 / 62, 136.5 | 76.9, 62 / 62, 146.4 |
| software | tree 10×: CPU %, fps, peak RSS MiB | 49.6, 62 / 62, 140.1 | 54.1, 62 / 62, 146.7 |

- **The frame rate is the same**, 62 fps.
- **Decoding the covers costs CPU** the first time: scrolling the tree
  with an empty thumbnail cache takes 34 points more with the software
  renderer, 18 with FemtoVG; with the thumbnails there (10×), 4.
- **Memory**: idle, 3 MiB more (both renderers, before any cover is
  loaded: the window's code for the new rows). After scrolling, 10 MiB
  more with the software renderer (the 3.5 MiB of covers, and the
  decoding's), 40 MiB more with FemtoVG from an empty thumbnail cache
  and 13 MiB from a full one: FemtoVG keeps a texture of each image it
  drew, in llvmpipe's memory under Xvfb.
- The tree reads about 760 rows more: each release's row again once its
  cover is loaded.

One run each: differences of a few percent are within the noise. These
were measured with releases' rows of 48 px in one row of the view,
before they became two.

### On the desktop

`just measure` on the dev library (2× display, Iris Xe), with the tree
without covers (4810522 with the fixed `measure.sh`) and with them
(d2eb47d, the cache still 4 MiB, more than one arena):

| variant | what | without | with |
|---|---|---|---|
| femtovg | tree: CPU %, fps, peak / after MiB | 63.0, 60 / 57, 213 / 213 | 141.2, 57 / 47, 311 / 239 |
| femtovg | tree 10×: CPU %, fps | 94.5, 49 / 36 | 113.6, 37 / 29 |
| skia | tree: CPU %, fps, peak / after MiB | 69.3, 60 / 57, 216 / 216 | 180.9, 52 / 40, 330 / 279 |
| skia | tree 10×: CPU %, fps | 95.8, 36 / 28 | 128.4, 29 / 24 |
| software | tree: CPU %, fps, peak / after MiB | 74.9, 49 / 34, 159 / 159 | 118.6, 42 / 31, 246 / 221 |
| software | tree 10×: CPU %, fps | 85.2, 33 / 30 | 108.5, 30 / 22 |

Decoding the covers the first time (the tree, with an empty thumbnail
cache) costs most: twice the CPU, 3 to 8 fps, about 100 MiB at the peak,
and 26 to 64 MiB kept after; the cache held 225 covers at 80 px, so ten
times the tree loaded 4,224 of them.

### One malloc arena

Under Xvfb on the dev library, before (b6bddb8) and after the one arena
(0a97e36; the cache at 1×, so the same): the memory kept after scrolling
from an empty thumbnail cache. The CPU and frame figures of this run
aren't comparable: the machine was busy with other work during the
second half.

| variant | what | before | after |
|---|---|---|---|
| femtovg | idle RSS, MiB | 232.7 | 232.7 |
| femtovg | tree: RSS after, MiB | 367.0 | 299.4 |
| femtovg | cover grid cold / warm: RSS after, MiB | 354.7 / 340.3 | 321.2 / 285.0 |
| software | idle RSS, MiB | 137.7 | 135.9 |
| software | tree: RSS after, MiB | 209.0 | 158.6 |
| software | cover grid cold / warm: RSS after, MiB | 221.0 / 227.1 | 171.8 / 174.7 |

Idle and playing memory are the same within the noise. With the
software renderer the tree now keeps 23 MiB over idle after decoding
every cover (3.2 MiB of them cached), against 71 before; the budget
("after browsing": idle, the cache, and 10 MiB) is 150 MiB there, so
it's about 9 MiB over still. FemtoVG's figures under Xvfb include
llvmpipe's textures.

### One arena and the cache by scale, on the desktop

`SCENARIOS="scroll playing" just measure femtovg software` on the dev
library (2× display, Iris Xe, `album:Stripped` through pulsesink),
before (b6bddb8: more than one arena, the cache 4 MiB) and after
(d1d0400: one arena, the cache 16 MiB) in turns, before, after, after,
before; each cell the mean of the two runs. The tree is scrolled with
an empty thumbnail cache, ten times the tree with it full.

| variant | what | before | after |
|---|---|---|---|
| femtovg | tree: CPU %, fps, RSS after MiB | 179, 52.5 / 40, 302 | 180, 52.5 / 41.5, 284 |
| femtovg | tree 10×: CPU %, fps, RSS after MiB | 132, 30.5 / 24, 252 | 111, 31 / 25.5, 240 |
| femtovg | cover grid cold / warm: RSS after MiB | 299 / 241 | 252 / 239 |
| femtovg | playing shown: CPU %, RSS MiB | 2.65, 210 | 2.65, 209 |
| software | tree: CPU %, fps, RSS after MiB | 153, 36 / 26.5, 227 | 152, 33.5 / 25, 180 |
| software | tree 10×: CPU %, fps, RSS after MiB | 113, 28 / 21, 177 | 96, 28.5 / 23, 185 |
| software | cover grid cold / warm: RSS after MiB | 210 / 241 | 186 / 187 |
| software | playing shown: CPU %, RSS MiB | 2.2, 158 | 2.25, 157 |

- **One arena**: what decoding leaves behind is 47 MiB less with the
  software renderer (tree and cover grid), 17 to 47 with FemtoVG;
  playing costs the same (CPU, wake-ups) and takes 1.5 MiB less.
- **The 16 MiB cache**: ten times the tree loads 718 covers instead of
  4,224, for 17 to 21 points of CPU less; the frame rate is the same.
  The cache holds 12.8 MiB then.
- The frame rate of the tree is what it was: decoding the covers the
  first time, not the memory, is what costs it.
- With FemtoVG the tree still keeps about 85 MiB over idle after
  showing every cover once: on this integrated GPU the textures it keeps
  for the images it drew are in the process's memory.

### Where the CPU goes

Profiled in the process (cProfile, and the cover worker's thread CPU
time; `perf record -g` needs `--user-callchains` at
`perf_event_paranoid` 2 on kernel 7.3) under Xvfb, software renderer,
dev library, at 1×:

| | CPU s, Pillow's PNG level 6 | level 1 (cc078f5) |
|---|---|---|
| the process, scrolling the tree (≈ 50 s) from an empty thumbnail cache | 58.6 | 49.8 |
| the cover worker | 33.8 | 24.3 |
| decoding the covers' files | 15.5 | 15.5 |
| writing the thumbnails (PNG) | 13.7 | 4.1 |
| scaling | 2.3 | 2.3 |

- **The first time**, the covers are most of the CPU: decoding the
  files (JPEG covers at a fraction of their size already, PNG covers
  whole) and writing the thumbnails. The thumbnails are now written with zlib's
  fastest level: 3.8 ms each instead of 12.4, files 6 % larger, read
  back as fast. That's 15 % of the process's CPU during that scroll.
- **With the thumbnails there**, loading every cover takes 2.6 s of CPU
  for ten times the tree; the rest of the extra is Slint drawing the
  images, and the releases' rows read twice (one for each half, about
  7 % more rows; 6 of 47 s in Python for all the rows).

## Consequences and open issues

- **FemtoVG keeps a texture of each cover it drew** (about 85 MiB over
  idle after all the dev library's on the desktop): the "after
  browsing" budget isn't met with FemtoVG. With the software renderer
  the tree ends at 180 MiB, against a budget of about 175 (idle 149, the
  cache 16, and 10).
- **The covers cost CPU**: the first time each is shown, decoding its
  file and writing its thumbnail (half the process's CPU while the tree
  scrolls through covers it hasn't shown yet, 4 to 8 fps on the
  desktop; once per cover, as the thumbnails are kept, and shared with
  file managers). With the thumbnails there, 16 points more with
  FemtoVG and 11 with the software renderer than the tree without
  covers, for ten times the tree on the desktop: drawing the images,
  and more rows. Decoding PNG covers at a fraction of their size, and
  reading a release's row once for both halves, are what's left to try.
- The cover grid and the tree each decode and cache their own covers, at
  their own sizes.
