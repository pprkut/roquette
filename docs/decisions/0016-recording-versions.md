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
  triangle is clicked (or with Right): the release with its year and
  type, and the quality. A click on one picks it, which pins the entry.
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

Not finished yet: `just measure` against `master` is still running.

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
