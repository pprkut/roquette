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
- **Cached by release, 4 MiB**: at 40 px a cover is 4.8 KB, so the
  covers of the fake library's 762 releases take 3.5 MiB, and all stay
  (at 80 px, on a 2× display, about 200 do). `drop_caches` empties it.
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

## Consequences and open issues

- **FemtoVG's memory after showing many covers** (40 MiB after all 762)
  wants a look on the desktop's GPU, where the textures aren't in the
  process's memory, before the budget counts it.
- The cover grid and the tree each decode and cache their own covers, at
  their own sizes.
