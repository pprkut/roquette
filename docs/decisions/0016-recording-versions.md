<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0016 — Recording versions (M11)

Status: proposed (2026-12-28)

## Context

M11 (`docs/PLAN.md`) tries what "Recording versions" there describes:
an entry of the playlist is a recording and plays the best version the
library has of it, another can be picked, whole releases keep their own;
then the same grouping in the tree. It was planned as an experiment that
ends with what stays, what changes and what's dropped.

It was built in a cloud session, without the dev library, music, a sound
card or a desktop: tried under Xvfb on the fake library and the tests'
own. **Whether the rule picks the right version in practice is still to
be judged on the dev library**; `just versions-report` is for that.

## Decision

### What stays

- **The best version plays, unless the entry is pinned.** `Entry.item` is
  the version that plays; an entry that isn't pinned gets the first of
  its recording's versions (`roquette/queue/versions.py`) when it's
  added, when the library changed and when the playlist is restored.
- **Whole releases, and whole media, are pinned**, those that a query
  given to `--play` finds too, unless it's a release of a single track.
- **The versions are shown below the entry**, the best first, once its
  triangle is clicked (or with Right): the release with its cover, the
  length, and what's different about it (see "A version's row"). A click
  on one picks it, which pins the entry.
- **The entry that plays can't be changed.** It keeps its version when
  the library changes too, until the library is read again after it
  played.
- **Tracks without a recording ID** are on their own.

### What changes

- **An entry can be unpinned**: "Use Best Version" in the context menu.
  The plan had only the way in.
- **Versions of one recording added together are added once**, at the
  first one's place, so that a search's tracks don't play a recording
  three times. Next to a pinned one of the same recording, added with
  them, they aren't added at all. A recording that's already in the
  playlist is added again: that's as asked for.
- **Versions are rows, not entries**: the keys, the selection and drops
  pass over them.
- **In the tree, a track has its versions within it**, all of them, from
  whatever release and also those a search didn't find. Added from
  there, a version is pinned; the track itself isn't, so its best version
  plays, which may be another release's.
- **"Expand All" stops at the tracks.** A track's own versions are
  expanded only for itself.

### What's dropped

- **"A recording appears once" in the tree.** Its releases would have
  holes, and which release keeps the track would depend on the quality of
  the others. A track stays under every release it's on. That leaves
  M12's Browse module nothing to group: its release pages can show a
  track's versions as the tree does.

## A version's row

The first try showed the release with its year and type, the format, bit
depth, sample rate, bitrate and length. In the dev library (2026-12-29:
491 recordings in several versions, 1,064 tracks) little of that tells
versions apart: all are FLAC, the depth or the rate differs in 21
recordings, and the bitrate in 439 but says little (see "The rule"). So
the row shows:

- the **cover** and the **name of the release**, and the length. The
  cover is there to look at, not to tell versions apart. No year, type or
  album artist: they're the release's, not the track's;
- below, only **what's different**:
  - the release's **disambiguation**, if another version is on a release
    of the same name, and its **country** if that isn't enough. The name
    alone leaves versions of 74 recordings looking the same, the
    disambiguation 22, both one (two pressings of a single). They're
    here and not after the name, as the pane is too narrow for both;
  - the **title** and the **artist** where they aren't the track's it's
    shown below, other than in case, punctuation or "&" for "and";
  - the **bit depth and sample rate** if the versions differ in them, the
    **format** and the **bitrate** only if one is lossy.

## The rule

`rank` in `roquette/library/recordings.py` is the plan's: lossless, bit
depth, sample rate, bitrate, length.

**The bitrate decides most, and says little for lossless files.** Of
the fake library's 563 recordings in several versions it decides 483,
480 of them lossless. The fake library's bitrates are made up, but most
real cases should be the same: two CDs' FLACs, 16 bit / 44.1 kHz both. The
bitrate of a FLAC is how well the music compresses: a louder, more
compressed master doesn't fit as well and gets the higher bitrate. So
the rule prefers the louder remaster, and the longest version is never
asked for, as no two FLACs have the same bitrate.

**Recommended: compare the bitrate only of lossy files**, so that the
length decides between lossless ones of the same depth and rate, and
then, as the plan wonders, the oldest release. It's a small change in
`rank`; it isn't made, as the plan's rule should be judged on the dev
library first:

    just versions-report
    just versions-report --list --by bitrate

## Measurements

The view models with the whole fake library (11,800 tracks, 1,148 of them
with other versions), in the container, medians, run twice each with the
same result within 5 %:

| what | `master` | M11 |
|---|---|---|
| playlist: an entry appended or removed | 2.2 ms | 3.3 ms |
| playlist: 20 rows, their block not read yet | 1.7 ms | 1.7 ms |
| playlist: 20 rows, read before | 0.27 ms | 0.30 ms |
| playlist: the versions of an entry shown or hidden | | 2.9 ms |
| playlist: the items read again after the library changed | 81 ms | 97 ms |
| tree: all expanded, 13,974 rows | 5.6 ms | 11.9 ms |
| tree: 20 rows, read before | 0.06 ms | 0.07 ms |
| tree: the versions of a track shown or hidden | | 0.01 ms |

`just measure` under Xvfb (FemtoVG on llvmpipe) on the fake library,
`master` (51643fb) and M11 (61a71df) in turns: startup the median of 5
starts in ms from starting `python3`, idle for 8 s after 5 s. Two figures
in a cell are two runs; the runs with the playlist queued were made once.

| variant | what | `master` | M11 |
|---|---|---|---|
| software | window created | 549.4, 435.7 | 446.6, 427.9 |
| software | library loaded | 762.9, 578.3 | 598.0, 572.2 |
| software | the floor's RSS MiB | 90.9, 91.1 | 91.1, 91.0 |
| software | idle RSS MiB | 129.8, 129.9 | 131.2, 131.1 |
| software | idle RSS MiB, 11,800 entries queued | 149.9 | 151.0 |
| software | the playlist scrolled, fps median / min (CPU %) | 62 / 59 (83) | 62 / 61 (68) |
| femtovg | window created | 409.5, 394.3 | 412.1, 474.9 |
| femtovg | library loaded | 639.9, 552.9 | 584.9, 670.3 |
| femtovg | the floor's RSS MiB | 187.3, 187.2 | 187.4, 187.3 |
| femtovg | idle RSS / PSS MiB | 243.2 / 219.0, 243.8 / 219.5 | 245.1 / 220.9, 244.0 / 219.8 |
| femtovg | idle RSS / PSS MiB, 11,800 entries queued | 268.2 / 244.0 | 265.7 / 241.5 |
| femtovg | the playlist scrolled, fps median / min (CPU %) | 60 / 54 (141) | 58 / 52 (140) |

With the software renderer only, the tests' library playing into a
fakesink (15 s, two runs each), and the modules scrolled (one run each):

| what | `master` | M11 |
|---|---|---|
| playing, shown: CPU % | 1.4, 1.5 | 1.6, 1.4 |
| playing, shown: wake-ups/s, all / main | 45.0 / 10.7, 49.1 / 11.2 | 46.1 / 10.4, 48.0 / 11.3 |
| playing, shown: RSS MiB | 135.3, 134.3 | 136.7, 136.1 |
| tree, fps median / min (CPU %) | 62 / 62 (72) | 62 / 61 (87) |
| tree 10×, fps median / min (CPU %) | 59 / 42 (94) | 58 / 46 (95) |
| covers cold, fps median / min (CPU %) | 62 / 62 (97) | 62 / 62 (87) |
| covers warm, fps median / min (CPU %) | 62 / 62 (37) | 62 / 61 (35) |

- **The container was slower and less even** than for M10 (its `master`
  started in about 290 ms): compare only the two columns. The startup
  times of one version differ by up to 180 ms between runs, more than
  the versions do, so a small change in startup wouldn't show.
- **Memory**: about 1 to 1.5 MiB more.
- **Idle CPU** is 0 %, playing and scrolling are the same within the
  runs' spread, every row with its text when it's shown (0 empty). The
  tree's scroll took more CPU in its one run (87 against 72 %), at the
  same frame rate; the covers' took less.
- **Laying out the rows** takes longer, as each track's versions are
  looked up: 1 ms for a change of a playlist of the whole library, 6 ms
  for the whole tree expanded.

## Consequences and open issues

- **To decide: the rule**, as above.
- **To decide: ratings and plays are a version's**
  (`docs/decisions/0014-ratings.md`). An entry shows those of the version
  that plays, so a recording rated on another release shows no stars.
  `just versions-report` counts them. Showing the highest rating of the
  versions, and rating all of them, would be one way.
- **A track double-clicked in the tree may play another release's
  version.** The playlist shows which.
- **The keyboard can show the versions, but not pick one.**
- **A version picked within the last second or so before a gapless
  change** to its entry comes too late: the old one plays, while the row
  shows the one picked.
- **The live playlist restored** from before M11 has its entries that
  aren't pinned changed to the best version, at the first start.
- **The screenshots** in `docs/screenshots/` are older than the triangles.
- **Not tried on the desktop**: a GPU, Wayland, the dev library.
- **playbin3's deadlock in a restart**
  (`docs/decisions/0004-playback-engine.md`) ended several test runs
  here, with GStreamer 1.24: `test_the_same_file_twice`
  (`tests/test_playback.py`) gets stuck in `set_state`, until the tests'
  watchdog aborts. It isn't M11's, which doesn't change the engine: the
  test's scenario in a loop, six processes at once, got stuck in each,
  after 6 to 151 runs on `master` and 39 to 472 here.
