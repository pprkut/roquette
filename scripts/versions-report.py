#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What the "best version" rule picks in a beets library (M11).

For the recordings the library has in several versions
(`roquette.library.recordings`): how many there are, what decided
between the best version and the next one, how often the best isn't on
the oldest release, and how often another version has a rating the best
one doesn't have. With --list, every recording with its versions, the
best first; --by for those a criterion decided, e.g. the bitrate:

    scripts/versions-report.py --list --by bitrate

Only reads the library of `$BEETSDIR` (default dev/beets, the copy of
`just dev-library`), opened read-only.
"""

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from roquette.library import config, database, recordings
from roquette.library.config import LibraryError
from roquette.library.recordings import Version, VersionText

REPO = Path(__file__).resolve().parent.parent

# What `recordings.rank` compares, in its order, and nothing left.
CRITERIA = ("lossless", "bit depth", "sample rate", "bitrate", "length")
NOTHING = "nothing"


def decided_by(best: Version, second: Version) -> str:
    """The first criterion in which the two versions differ."""
    ranks = zip(CRITERIA, recordings.rank(best), recordings.rank(second), strict=True)
    return next((name for name, a, b in ranks if a != b), NOTHING)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").partition("\n")[0])
    parser.add_argument("--list", action="store_true", help="list the recordings")
    parser.add_argument(
        "--by",
        choices=(*CRITERIA, NOTHING),
        help="with --list, only the recordings this decided",
    )
    args = parser.parse_args()
    # Never the live library by accident.
    os.environ.setdefault("BEETSDIR", str(REPO / "dev/beets"))
    try:
        settings = config.read_config()
        library = database.open_reader(settings)
    except LibraryError as error:
        print(f"versions-report: {error}", file=sys.stderr)
        return 1
    try:
        report(library, args.list, args.by)
    finally:
        library._close()
    return 0


def report(library: database.ReadLibrary, listed: bool, by: str | None) -> None:
    versions = {v.id: v for v in recordings.load_versions(library)}
    # Each recording's versions once, the best first.
    groups = list(dict.fromkeys(recordings.index_versions(versions.values()).values()))
    with library.transaction() as tx:
        texts = recordings.read_version_text(library._connection(), versions)
        titles = {
            row[0]: f"{row[1]} – {row[2]}"
            for row in tx.query("SELECT id, artist, title FROM items")
            if row[0] in versions
        }
        rated = {
            row[0]
            for row in tx.query(
                "SELECT entity_id FROM item_attributes"
                " WHERE key = 'fmps_rating' AND CAST(value AS REAL) > 0"
            )
        }

    decided: Counter[str] = Counter()
    lossless: Counter[str] = Counter()
    newer = unrated = 0
    for ids in groups:
        best, second = versions[ids[0]], versions[ids[1]]
        criterion = decided_by(best, second)
        decided[criterion] += 1
        lossless[criterion] += best.format in recordings.LOSSLESS
        years = [texts[i].year for i in ids if texts[i].year]
        newer += bool(years) and texts[ids[0]].year > min(years)
        unrated += ids[0] not in rated and not rated.isdisjoint(ids)
        if listed and by in (None, criterion):
            print(f"{titles[ids[0]]}  (decided by: {criterion})")
            for i in ids:
                print(f"    {line(texts[i])}{'  rated' if i in rated else ''}")
    if listed:
        print()

    print(f"recordings in several versions: {len(groups)} ({len(versions)} tracks)")
    print("the best and the next one differ first in (of these, lossless):")
    for criterion in (*CRITERIA, NOTHING):
        print(f"  {criterion:12} {decided[criterion]:5} ({lossless[criterion]})")
    print(f"the best isn't on the oldest release: {newer}")
    print(f"the best isn't rated, but another version is: {unrated}")


def line(text: VersionText) -> str:
    minutes, seconds = divmod(round(text.length), 60)
    return f"{text.release}  {text.quality}  {minutes}:{seconds:02}"


if __name__ == "__main__":
    sys.exit(main())
