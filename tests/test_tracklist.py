# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The tracks of a release's page in Browse, on the test library."""

from pathlib import Path

import beets.library
import pytest

from roquette.library.recordings import VersionText, track_quality
from roquette.library.service import Collection
from roquette.modules.tracklist import (
    Recordings,
    Tracklist,
    recordings_outline,
    release_outline,
)
from roquette.modules.tree import Kind
from tests.conftest import ARTIST_IDS, Library
from tests.test_library_service import writable
from tests.test_tree import Setup, run, titles, until

FLOYD = ARTIST_IDS["Pink Floyd"]


def tracklist(
    setup: Setup, artist: str, album_id: int, albumartist: str = "Pink Floyd"
) -> Tracklist:
    shown = release_outline(setup.collection, artist, album_id)
    assert shown is not None
    return Tracklist(shown, setup.service, setup.loaded.append, albumartist)


def test_the_media_of_a_release_are_expanded(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tracks = tracklist(setup, FLOYD, library.albums["The Wall", "album"])
        assert titles(tracks) == [
            "Disc 1",
            "  In the Flesh?",
            "  The Thin Ice",
            "Disc 2",
            "  Hey You",
            "  Is There Anybody Out There?",
        ]
        ids, pinned = tracks.tracks_of(3)
        assert ids == [
            library.items["Hey You"],
            library.items["Is There Anybody Out There?"],
        ]
        assert pinned is True
        assert tracks.toggle(0) == (1, -2)
        assert tracks.context(0).release == library.albums["The Wall", "album"]
        tracks.close()

    run(main)


def test_a_single_medium_isnt_a_row(library: Library) -> None:
    async def main(setup: Setup) -> None:
        album = library.albums["Wish You Were Here", "album"]
        tracks = tracklist(setup, FLOYD, album)
        assert titles(tracks) == ["Have a Cigar", "Wish You Were Here (album)"]
        # The versions of a track are within it, collapsed.
        versions = setup.collection.versions[library.items[titles(tracks)[1]]]
        assert not tracks.row(0).expandable
        assert tracks.row(1).expandable
        assert tracks.toggle(1) == (2, len(versions))
        assert tracks.kind(2) is Kind.VERSION
        assert tracks.depth(2) == 1
        tracks.close()

    run(main)


def test_artists_that_arent_the_albums(library: Library) -> None:
    async def main(setup: Setup) -> None:
        hits = library.albums["Hits", "compilation"]
        various = ARTIST_IDS["Various Artists"]
        tracks = tracklist(setup, various, hits, "Various Artists")
        assert [tracks.row(r).detail for r in range(2)] == ["Pink Floyd", "Aphex Twin"]
        tracks.close()
        wall = library.albums["The Wall", "album"]
        tracks = tracklist(setup, FLOYD, wall)
        assert tracks.row(1).detail == ""
        tracks.close()

    run(main)


def test_an_artists_singletons(library: Library) -> None:
    async def main(setup: Setup) -> None:
        tracks = tracklist(setup, FLOYD, 0)
        assert titles(tracks) == ["Echoes (live)"]
        assert tracks.tracks_of(0) == ([library.items["Echoes (live)"]], False)
        assert tracks.context(0).release is None
        tracks.close()

    run(main)


def test_what_isnt_there(library: Library) -> None:
    async def main(setup: Setup) -> None:
        collection: Collection = setup.collection
        abbey = library.albums["Abbey Road", "album"]
        beatles = ARTIST_IDS["The Beatles"]
        assert release_outline(collection, beatles, abbey) is not None
        assert release_outline(collection, "nobody", abbey) is None
        assert release_outline(collection, FLOYD, abbey) is None
        assert release_outline(collection, FLOYD, 9999) is None
        assert release_outline(collection, beatles, 0) is None

    run(main)


def test_the_library_changes(library: Library) -> None:
    async def main(setup: Setup) -> None:
        wall = library.albums["The Wall", "album"]
        tracks = tracklist(setup, FLOYD, wall)
        titles(tracks)
        tracks.toggle(0)
        tracks.current = 2
        shown = release_outline(await setup.service.collection(), FLOYD, wall)
        assert shown is not None
        tracks.show_again(shown, "Pink Floyd")
        # What's collapsed and what's selected stays.
        assert titles(tracks) == [
            "Disc 1",
            "Disc 2",
            "  Hey You",
            "  Is There Anybody Out There?",
        ]
        assert tracks.current == 2
        tracks.close()

    run(main)


@pytest.mark.parametrize(
    ("sampled", "expected"),
    [
        (("FLAC", 24, 96000, 2_800_000), "FLAC 24 bit / 96 kHz"),
        # The bit depth says nothing about a lossy one.
        (("AAC", 16, 44100, 256_000), "AAC 256 kbit/s / 44.1 kHz"),
        (("MP3", 0, 0, 0), "MP3"),
        (("", 0, 0, 0), ""),
    ],
)
def test_the_quality_of_a_track(
    sampled: tuple[str, int, int, int], expected: str
) -> None:
    version = VersionText(1, "Album", "", "", "Title", "Artist", *sampled, 60.0)
    assert track_quality(version) == expected


def test_qualities_and_ratings(library: Library, beets_dir: Path) -> None:
    writable(beets_dir)
    hits = library.albums["Hits", "compilation"]
    various = ARTIST_IDS["Various Artists"]

    async def main(setup: Setup) -> None:
        service = setup.service
        tracks = tracklist(setup, various, hits, "Various Artists")
        assert [tracks.row(r).quality for r in range(2)] == [
            "MP3 320 kbit/s / 44.1 kHz",
            "FLAC 16 bit / 44.1 kHz",
        ]
        assert [tracks.row(r).rating for r in range(2)] == [0, 0]
        first = tracks.track_id(0)
        assert first is not None
        assert tracks.track_id(-1) is tracks.track_id(99) is None
        changed: list[list[int]] = []
        service.on_rated = lambda ids: changed.append(tracks.rated(ids))
        service.rate([first], 7)
        # Right away, and once it's in the database.
        assert changed == [[0]]
        assert [tracks.row(r).rating for r in range(2)] == [7, 0]
        await until(lambda: not service._rating)
        tracks.statistics.refresh()
        assert tracks.row(0).rating == 7
        # Not one on this page.
        service.rate([library.items["Hey You"]], 3)
        assert changed[1:] == [[]]
        await until(lambda: not service._rating)
        tracks.close()
        # A medium is no track.
        wall = library.albums["The Wall", "album"]
        tracks = tracklist(setup, FLOYD, wall)
        assert tracks.track_id(0) is None
        assert (tracks.row(0).quality, tracks.row(0).rating) == ("", 0)
        tracks.close()

    run(main)


def test_an_artists_recordings(library: Library) -> None:
    items = library.items

    async def main(setup: Setup) -> None:
        found = await setup.service.artist_tracks(FLOYD)
        # Of all its releases, and a singleton.
        assert len(found) == 9
        shown = recordings_outline(setup.collection, FLOYD, found)
        assert shown is not None
        tracks = Recordings(shown, setup.service, setup.loaded.append, "Pink Floyd")
        tracks.titles = found
        # By title; one in versions once, as the best of them.
        assert titles(tracks) == [
            "Echoes (live)",
            "Have a Cigar",
            "Hey You",
            "In the Flesh?",
            "Interstellar Drift",
            "Is There Anybody Out There?",
            "The Thin Ice",
            "Wish You Were Here (single)",
        ]
        wish = items["Wish You Were Here (single)"]
        assert tracks.tracks_of(7) == ([wish], False)
        assert tracks.toggle(7) == (8, 3)
        assert tracks.kind(8) is Kind.VERSION
        # On its own release.
        assert (
            tracks.context(7).release == library.albums["Wish You Were Here", "single"]
        )
        assert tracks.context(0).release is None
        # Not the versions': only the tracks have ids.
        assert tracks.track_id(8) is None
        tracks.close()
        assert recordings_outline(setup.collection, "nobody", found) is None
        assert recordings_outline(setup.collection, FLOYD, {}) is None
        # Without any artist's id.
        assert list(await setup.service.artist_tracks("")) == [items["Xtal"]]

    run(main)


def test_recordings_of_the_same_title(library: Library) -> None:
    lib = beets.library.Library(str(library.path), str(library.music))
    for name, title, disambig in [
        ("Hey You", "Hey You", "live, 1980"),
        ("The Thin Ice", "Hey You", ""),
        ("In the Flesh?", "In the Flesh? (Live, 1980)", "live, 1980"),
    ]:
        item = lib.get_item(library.items[name])
        assert item is not None
        # On another's release, with its artist's id.
        item.update(
            {
                "title": title,
                "trackdisambig": disambig,
                "mb_artistids": [ARTIST_IDS["Aphex Twin"]],
            }
        )
        item.store()
    lib._close()

    async def main(setup: Setup) -> None:
        aphex = ARTIST_IDS["Aphex Twin"]
        found = await setup.service.artist_tracks(aphex)
        assert found[library.items["Hey You"]] == "Hey You (live, 1980)"
        assert found[library.items["The Thin Ice"]] == "Hey You"
        # The title says it already.
        assert found[library.items["In the Flesh?"]] == "In the Flesh? (Live, 1980)"
        shown = recordings_outline(setup.collection, aphex, found)
        assert shown is not None
        tracks = Recordings(shown, setup.service, setup.loaded.append, "Aphex Twin")
        tracks.titles = found
        assert titles(tracks)[1:3] == ["Hey You", "Hey You (live, 1980)"]
        tracks.close()

    run(main)
