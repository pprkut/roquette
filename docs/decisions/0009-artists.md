<!--
SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
SPDX-License-Identifier: MIT
-->

# 0009 — Artists by MusicBrainz id

**Status:** proposed (2026-11-30).

## Context

M6's tree grouped by the album artist tag: "Christina Aguilera feat.
Redman" was an artist of its own, rather than the release showing up
under Christina Aguilera and under Redman. 58 of the dev library's 807
releases have more than one album artist; about 90 of their artists
have no release of their own.

beets has the artists one by one: `albumartists`, `albumartists_sort`
and `mb_albumartistids` on the items (`artists`, `artists_sort`,
`mb_artistids` for the track artists), lists joined by beets'
`MULTI_VALUE_DELIMITER`. On the dev library the albums' own
`mb_albumartistids` is empty, while every item has it, agreeing within
a release and with the names and sort names position by position.

## Decisions

- **Artists are their MusicBrainz ids**, never their names: two artists
  of one name are two, and a name spelt two ways is one artist
  (`roquette.library.index.Credits`). A release's artists are read from
  its first item. The name and sort name shown are the first release's
  (or singleton's) with the id.
- **A release of several artists is under each of them**, as is a
  singleton. The rows under each artist are expanded and selected on
  their own: the tree's keys carry the artist's id.
- **Without ids, "Unknown"**: releases and singletons without
  MusicBrainz ids go under one artist, "Unknown", after all the others,
  rather than being matched to an artist by name. A singleton without
  album artist ids takes its artist ids when its album artist tag is
  empty or its artist tag (as `beet import -s` leaves them).
- **An artist's releases by their own full date, the newest first**,
  then title; its own and the shared ones mixed, an unknown month or
  day after the known ones of its year, without a year last. A reissue
  is dated and shown by its own date ("The Sickness (10th anniversary
  edition)", 2010), not its release group's first (`original_*`, 2000,
  which put it next to the original); the original date counts only for
  a release without one of its own. Its singletons last, by title, in
  one row (an artist's
  singletons in two groups of the index were two rows,
  `docs/decisions/0008-tree.md`).
- **Artists by the letter of their sort name**, then sort name and
  name without accents or case, then id. The letter is the sort name's
  first, without its accent ("Édith Piaf" under E), or "#" for a digit
  or a sign, which comes first; so each letter's artists are together.
- **Various Artists first**, as in Amarok 1.4: above "#", without a
  separator of its own; known by MusicBrainz' id for it
  (`89ad4ac3-39f7-470e-963a-56509c546377`), not its name.
- **Letter separators** in the tree, as in Amarok 1.4: a row with the
  letter and a rule before each letter's artists, and one without a
  letter before "Unknown". They can't be selected, added or dragged;
  the keys pass over them, and a search's tree has them too (they
  count towards what fits expanded).
- The index keeps its order by the album artist tag, and its groups;
  the tree's order is the `ArtistGroups` of `roquette.library.grouping`,
  and the `Outline` lists each track once for each artist it's under.
- The context of a row is the artist it's under; "Unknown" is none.

## Measurements

On the dev library, `load_collection` best of five: 98 ms against 76
on `master` (the credits' two more queries), and about 0.1 MiB more
kept (56 KiB the artists' ids, names and sort names). The tree's
outline of the whole library takes 1 ms and 50 KiB (12,549 tracks
listed for 11,849). On the fake library: 84 ms against 72.

`just fake-library` makes 7% of the releases shared ("A feat. B",
`--shared`), from a random generator of its own: the rest of the fake
library is as before.

## Consequences and open issues

- **Artists without ids** in a library that has many would all be in
  "Unknown".
- The **track artist** isn't split: a track by "A feat. B" on A's
  release is under A only (as the release is).
- `Context.artist` is a name; modules that follow an artist will want
  its id once they look it up (Related, Browse).
