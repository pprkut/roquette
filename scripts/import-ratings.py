#!/usr/bin/env python3
# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Import the ratings of the music files' FMPS_RATING tags into beets.

Amarok keeps its ratings in the files; Roquette keeps them in beets, as
`fmps_rating`. This copies them over, once:

- A track without a rating in beets gets its file's. One that has a
  rating keeps it, so running this again doesn't undo what was rated in
  Roquette since. (A rating cleared in Roquette does come back if the
  file has one.)
- 0.0 is "not rated", in the tags (Amarok writes it for every track it
  knows) and in beets, where the field is removed.

The music files are only read. The library is the one of the beets
config (`$BEETSDIR`, or `beet`'s default); it's named, and nothing is
written before you've said yes (or with --yes).

    scripts/import-ratings.py --pretend
"""

import argparse
import os
import sys
from collections import Counter
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import mediafile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from beetsplug.roquette import FMPS_RATING
from roquette.library import LibraryError, config, database
from roquette.library.index import chunks, rows
from roquette.library.ratings import FIELD, HIGHEST, field_value, half_stars
from roquette.library.writes import WriteLibrary, store_fields, write_retrying


class RatedFile(mediafile.MediaFile):  # type: ignore[misc]
    """A music file with its rating, without adding the field to every
    file beets reads."""

    fmps_rating = FMPS_RATING


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "-p", "--pretend", action="store_true", help="only say what would change"
    )
    parser.add_argument("-y", "--yes", action="store_true", help="don't ask")
    args = parser.parse_args()
    try:
        return run(args.pretend, args.yes)
    except LibraryError as error:
        print(f"import-ratings: {error}", file=sys.stderr)
        return 1


def run(pretend: bool, yes: bool) -> int:
    settings = config.read_config()
    config.load_plugins()
    print(f"beets library: {settings.database}")
    reader = database.open_reader(settings)
    paths, stored = read_library(reader)
    reader._close()

    ratings: dict[int, int] = {}
    counts: Counter[str] = Counter()
    for item_id, path in paths.items():
        try:
            tag = half_stars(RatedFile(path).fmps_rating)
        except (mediafile.UnreadableFileError, OSError) as error:
            print(f"can't be read: {error}", file=sys.stderr)
            counts["unreadable"] += 1
            continue
        before = stored.get(item_id)
        if before:
            counts["kept"] += 1
            if tag != before:
                counts["kept, the file's is another"] += 1
        elif tag:
            ratings[item_id] = tag
    # In beets, but no rating: 0.0.
    cleared = [i for i, rating in stored.items() if not rating and i not in ratings]

    print(f"tracks: {len(paths)}")
    print(f"ratings to import: {len(ratings)}")
    for rating, count in sorted(Counter(ratings.values()).items()):
        print(f"  {rating / HIGHEST}: {count}")
    print(f"0.0 in beets to remove: {len(cleared)}")
    for name, count in sorted(counts.items()):
        print(f"{name}: {count}")
    changes = ratings | dict.fromkeys(cleared, 0)
    if pretend or not changes:
        return 0
    if not yes and input(f"Write to {settings.database}? [y/N] ").lower() != "y":
        print("Nothing written.")
        return 1
    written = write(
        WriteLibrary(os.fspath(settings.database), str(settings.directory)), changes
    )
    print(f"tracks changed: {written}")
    return 0


def read_library(
    library: database.ReadLibrary,
) -> tuple[dict[int, bytes], dict[int, int]]:
    """The files of the tracks, and the ratings in beets (0 for a 0.0)."""
    path_field = type(library)._models[0]._fields["path"]
    with library.music_dir_context(), library.transaction():
        paths = {
            item_id: path_field.from_sql(path)
            for item_id, path in rows(library, "SELECT id, path FROM items")
        }
        stored = {
            item_id: half_stars(value)
            for item_id, value in rows(
                library,
                "SELECT entity_id, value FROM item_attributes WHERE key = ?",
                [FIELD],
            )
        }
    return paths, stored


def write(library: WriteLibrary, changes: Mapping[int, int]) -> int:
    """Write the ratings, waiting while `beet` or Roquette write; how
    many tracks were changed."""
    written = 0
    for ids in chunks(list(changes), 200):
        changed: list[int] = []

        def update(item: Any, changed: list[int] = changed) -> dict[str, Any]:
            if half_stars(item.get(FIELD)):
                # Rated since it was read.
                return {}
            changed.append(item.id)
            return {FIELD: field_value(changes[item.id])}

        def store(ids: list[int] = ids, changed: list[int] = changed) -> None:
            changed.clear()
            store_fields(library, ids, update)

        write_retrying(store)
        written += len(changed)
    library._close()
    return written


if __name__ == "__main__":
    sys.exit(main())
