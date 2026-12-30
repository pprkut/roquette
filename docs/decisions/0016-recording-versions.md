<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0016 — Recording versions (M11)

Status: accepted (2026-12-29). The versions stay; using them for longer
may still change the details.

## Context

M11 (`docs/PLAN.md`) tries what "Recording versions" there describes:
an entry of the playlist is a recording and plays the best version the
library has of it, another can be picked, whole releases keep their own;
then the same grouping in the tree. It was planned as an experiment that
ends with what stays, what changes and what's dropped.

It was built in a cloud session, without the dev library, music, a sound
card or a desktop: tried under Xvfb on the fake library and the tests'
own. The version's row and the rule were changed after a look
at the dev library, with `just versions-report`.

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
- **An entry pinned to a version that's deleted stays**, and is skipped:
  another one wasn't what was asked for. The versions left can be picked,
  or the entry unpinned. At the next start it's left out of the playlist,
  as any entry whose file beets doesn't know.
- **The entry that plays can't be changed.** It keeps its version when
  the library changes too, until the library is read again after it
  played.
- **Tracks without a recording ID** are on their own.
- **A recording has one rating.** Rating a track, or clearing its rating,
  does so for all its versions in the library. What's shown is the
  track's own, even if it has none and another version does. In the dev
  library the versions' ratings differ in 52 of 491 recordings, in 43 of
  them only as some have none. Those aren't changed by themselves: they
  become the same when they're rated.

### What changes

- **An entry can be unpinned**: "Use Best Version" in the context menu.
  The plan had only the way in.
- **Versions of one recording added together are added once**, at the
  first one's place, so that a search's tracks don't play a recording
  three times. Next to a pinned one of the same recording, added with
  them, they aren't added at all. A recording that's already in the
  playlist is added again: that's as asked for.
- **Versions are rows, not entries**: the keys, the selection and drops
  pass over them. A version's context menu is its track's, except that
  "Play" plays that version, and pins it if it's another than the track
  has. It's disabled for the other versions of the track that's playing.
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

`best_first` in `roquette/library/recordings.py`; the first of these that
tells versions apart decides:

1. lossless before DSD before lossy (DSD's 1 bit at some MHz can't be
   compared with PCM's bit depth and sample rate);
2. the higher bit depth, then the higher sample rate, only between
   lossless files: a lossy one's say nothing of its quality (MP3 has no
   bit depth, AAC 16 bit);
3. the higher bitrate, only between lossy files;
4. the most dynamic master, if it's ahead by 1 dB or more; skipped if one
   of them has no ReplayGain values;
5. the longest, if it's ahead by 2 s or more;
6. the oldest release (its own year, not the original one's);
7. the lowest beets id, so that it's always the same one.

**The plan's rule compared the bitrate of all files, then the length.**
In the dev library (2026-12-29) the bitrate decided 417 of 491 recordings,
all lossless. The bitrate of a FLAC is how well the music compresses: a
louder, more compressed master doesn't fit as well and gets the higher
one. Where the loudness of the two best differed by 0.5 dB or more, it
picked the louder one in 156 of 180.

**The dynamics** are the peak above the loudness, `rg_track_gain` + 20 log10
`rg_track_peak`. The loudness alone says nothing here, as ReplayGain evens
it out: in 34 recordings the gain differs by 1 dB or more and the dynamics
by less than 0.5, probably the same master at another level. They're a hint, not
proof, of a better master; pinning is for the exceptions.

**What it costs**: the peak of a very dynamic track can keep it below the
level ReplayGain gives the others.

`just versions-report` on the dev library, what decided between the best
version and the next one (`--list --by dynamics` shows them):

| criterion | recordings |
|---|---|
| lossless | 0 |
| bit depth, sample rate | 10 |
| bitrate (lossy) | 0 |
| dynamics | 86 |
| length | 52 |
| release year | 223 |
| nothing: the beets id | 120 |

Another version than with the plan's rule is the best of 276 recordings.
With the default pre-amp of +4 dB, 5 of the 491 best versions are limited by
their peak, one by more than 1 dB (2.2 dB). 15 recordings have a version
without ReplayGain values. Loading the versions takes about 28 ms and
ordering them 3 ms, when the library is loaded.

**Open:** the bit depth and the sample rate still come first, so a
compressed remaster in 24 bit is picked over a more dynamic CD. They
decide 10 recordings.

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

### On the desktop

M10 (51643fb) and M11 (48d6ea1: with the version's row, the rule and the
shared ratings as above) with `just measure software femtovg` on the dev
library, 2026-12-29: X11 with KDE, an Iris Xe, Python 3.14, Slint
1.19.1b1, GStreamer 1.28. One run each, M11 first; idle and playing for
15 s, into a fakesink. "Library loaded" is the median of the 10 starts with
the library and with ten times it.

| what | software: M10 | M11 | FemtoVG: M10 | M11 |
|---|---|---|---|---|
| window created, ms | 307.5 | 310.6 | 308.6 | 315.8 |
| library loaded, ms | 495.7 | 501.6 | 457.8 | 486.3 |
| idle RSS / PSS MiB | 164.0 / 130.1 | 164.9 / 131.3 | 221.9 / 151.2 | 223.5 / 152.8 |
| idle RSS, 11,849 entries queued | 182.3 | 183.9 | 234.5 | 235.7 |
| playing, shown / hidden: CPU % | 2.0 / 1.0 | 2.1 / 0.9 | 2.6 / 1.0 | 2.5 / 1.0 |
| playing, shown: RSS MiB | 175.0 | 176.8 | 228.0 | 229.5 |
| playlist, fps median / min (CPU %) | 62 / 60 (84) | 62 / 59 (86) | 60 / 59 (77) | 60 / 58 (81) |
| tree, fps median / min (CPU %) | 55 / 53 (131) | 54 / 49 (131) | 60 / 59 (114) | 60 / 59 (121) |
| tree 10×, fps median / min | 45 / 40 | 43 / 40 | 53 / 49 | 50 / 48 |
| tree, peak RSS MiB | 258.2 | 271.4 | 327.8 | 338.8 |
| covers cold, fps median / min | 59 / 55 | 58 / 56 | 60 / 60 | 60 / 60 |

- **Within the budgets** that are for FemtoVG: idle under 225 MiB RSS and
  165 MiB PSS at 0 % CPU, the library loaded under 500 ms, 60 fps. The
  idle RSS is 1.5 MiB below its budget.
- **The library is loaded about 30 ms later** with FemtoVG, 6 ms with the
  software renderer.
- **Ten times the tree** is below 60 fps as it was in M10, by 2 to 3 fps
  more.
- **The tree's peak** while it makes its thumbnails is 11 to 13 MiB
  higher, in one run each; after the scroll it's 2 to 4 MiB.
- Not measured: the versions expanded, in the playlist or the tree.

## Consequences and open issues

- **Plays are a version's**: only the version that played counts them.
- **A version added to the library later has no rating** until its
  recording is rated again, and neither do those rated in part before.
- **A track double-clicked in the tree may play another release's
  version.** The playlist shows which.
- **The keyboard can show the versions, but not pick one.**
- **A version picked within the last second or so before a gapless
  change** to its entry comes too late: the old one plays, while the row
  shows the one picked.
- **The live playlist restored** from before M11 has its entries that
  aren't pinned changed to the best version, at the first start.
- **The screenshots** in `docs/screenshots/` are older than the triangles.
- **Not tried**: Wayland.
- **playbin3's deadlock in a restart**
  (`docs/decisions/0004-playback-engine.md`) ended several test runs
  here, with GStreamer 1.24: `test_the_same_file_twice`
  (`tests/test_playback.py`) gets stuck in `set_state`, until the tests'
  watchdog aborts. It isn't M11's, which doesn't change the engine: the
  test's scenario in a loop, six processes at once, got stuck in each,
  after 6 to 151 runs on `master` and 39 to 472 here.
