#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What the "best version" rule picks in a beets library (M11).

For the recordings the library has in several versions
(`roquette.library.recordings`): how many there are, what decided
between the best version and the next one, how often the best isn't on
the oldest release, and how often another version has a rating the best
one doesn't have. With --list, every recording with its versions, the
best first; --by for those a criterion decided, e.g. the dynamics:

    scripts/versions-report.py --list --by dynamics

The dynamics (`Version.dynamics`) are shown relative to the least dynamic
version of the recording. "limited" is by how much the peak keeps a track
below the level ReplayGain gives the others, with roquette's pre-amp.

Only reads the library of `$BEETSDIR` (default dev/beets, the copy of
`just dev-library`), opened read-only.
"""

import argparse
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from beets import config as beets_config

from roquette.library import config, database, recordings
from roquette.library.config import LibraryError
from roquette.library.recordings import Version
from roquette.settings import SettingsError, read_settings

REPO = Path(__file__).resolve().parent.parent

CRITERIA = tuple(recordings.CRITERIA)
# The versions are as good as each other: the ids decide.
NOTHING = "nothing"


def decided_by(versions: list[Version], second: Version) -> str:
    """The criterion that ruled out the `second` best of a recording's
    versions."""
    for name, choose in recordings.CRITERIA.items():
        versions = choose(versions)
        if second not in versions:
            return name
    return NOTHING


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
        preamp = read_settings(beets_config["roquette"]).replaygain.preamp
        library = database.open_reader(settings)
    except (LibraryError, SettingsError) as error:
        print(f"versions-report: {error}", file=sys.stderr)
        return 1
    try:
        report(library, preamp, args.list, args.by)
    finally:
        library._close()
    return 0


def report(
    library: database.ReadLibrary, preamp: float, listed: bool, by: str | None
) -> None:
    versions = {v.id: v for v in recordings.load_versions(library)}
    # Each recording's versions once, the best first.
    groups = list(dict.fromkeys(recordings.index_versions(versions.values()).values()))
    with library.transaction() as tx:
        rows = {
            row[0]: row[1:]
            for row in tx.query(
                "SELECT id, artist, title, album_id, album, albumtype FROM items"
            )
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
    newer = unrated = unknown = limited = 0
    for ids in groups:
        group = [versions[i] for i in ids]
        best = group[0]
        criterion = decided_by(group, group[1])
        decided[criterion] += 1
        lossless[criterion] += best.format in recordings.LOSSLESS
        years = [v.year for v in group if v.year]
        newer += bool(years) and best.year > min(years)
        dynamics = [v.dynamics for v in group if v.dynamics is not None]
        unknown += len(dynamics) < len(group)
        limited += limited_by(best, preamp) >= 0.05
        unrated += ids[0] not in rated and not rated.isdisjoint(ids)
        if listed and by in (None, criterion):
            artist, title = rows[ids[0]][:2]
            print(f"{artist} – {title}  (decided by: {criterion})")
            for version in group:
                notes = [
                    line(version, *rows[version.id][2:]),
                    dynamics_of(version, dynamics, preamp),
                    "rated" if version.id in rated else "",
                ]
                print("    " + "  ".join(note for note in notes if note))
    if listed:
        print()

    print(f"recordings in several versions: {len(groups)} ({len(versions)} tracks)")
    print("what decided between the best and the next one (of these, lossless):")
    for criterion in (*CRITERIA, NOTHING):
        print(f"  {criterion:12} {decided[criterion]:5} ({lossless[criterion]})")
    print(f"without the dynamics of every version: {unknown}")
    print(f"the best is limited by its peak (pre-amp {preamp:+g} dB): {limited}")
    print(f"the best isn't on the oldest release: {newer}")
    print(f"the best isn't rated, but another version is: {unrated}")


def limited_by(version: Version, preamp: float) -> float:
    """By how much, in dB, the peak keeps the version from the level
    ReplayGain and the pre-amp would give it."""
    if version.dynamics is None:
        return 0.0
    return max(0.0, version.dynamics + preamp)


def dynamics_of(version: Version, known: list[float], preamp: float) -> str:
    if version.dynamics is None:
        return "dynamics unknown"
    text = f"dynamics +{version.dynamics - min(known):.1f} dB"
    limited = limited_by(version, preamp)
    return f"{text}, limited {limited:.1f} dB" if limited >= 0.05 else text


def line(version: Version, album_id: int, album: str, albumtype: str) -> str:
    """The version's release, its quality, and its length."""
    known = ", ".join(str(part) for part in (version.year, albumtype) if part)
    minutes, seconds = divmod(round(version.length), 60)
    return (
        f"{album if album_id else 'Singleton'} ({known})  {version.format}"
        f" · {version.bitdepth} bit / {version.samplerate / 1000:g} kHz"
        f" · {round(version.bitrate / 1000):,} kbit/s  {minutes}:{seconds:02}"
    )


if __name__ == "__main__":
    sys.exit(main())
