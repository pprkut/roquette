# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The columnar index, the grouping, the recording index, text by id."""

import itertools
import math
import sqlite3
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import pytest

from roquette.library import grouping, recordings
from roquette.library.config import read_config
from roquette.library.database import ReadLibrary, open_reader
from roquette.library.grouping import Groups
from roquette.library.index import (
    UNKNOWN,
    Credits,
    LibraryIndex,
    MediumText,
    Releases,
    Tracks,
    TrackText,
    load_index,
    load_playables,
    load_playlist_items,
    medium_text,
    playlist_items_by_path,
    release_text,
    track_text,
)
from roquette.modules.rows import format_length
from roquette.playback.gain import ReplayGain
from tests.conftest import ARTIST_IDS, WYWH, Library

COLLECTION = [
    # Singletons after an artist's releases (here none), by title.
    ("Aphex Twin", ["Avril 14th", "Xtal"]),
    # By the album artist's sort name.
    ("The Beatles", ["Come Together", "Something", "Octopus's Garden"]),
    # The index keeps a release of two artists by its album artist tag.
    ("Pink Floyd & Aphex Twin", ["Interstellar Drift"]),
    # Releases by year, then title; the album and the single apart.
    ("Pink Floyd", ["Have a Cigar", "Wish You Were Here (album)"]),
    ("Pink Floyd", ["Wish You Were Here (single)"]),
    (
        "Pink Floyd",
        ["In the Flesh?", "The Thin Ice", "Hey You", "Is There Anybody Out There?"],
    ),
    ("Pink Floyd", ["Echoes (live)"]),
    ("Various Artists", ["Wish You Were Here (hits)", "Windowlicker"]),
]


@pytest.fixture
def reader(library: Library) -> ReadLibrary:
    return open_reader(read_config())


@pytest.fixture
def index(reader: ReadLibrary) -> LibraryIndex:
    return load_index(reader)


def titles(library: Library, ids: object) -> list[str]:
    names = {item_id: name for name, item_id in library.items.items()}
    return [names[i] for i in ids]  # type: ignore[attr-defined]


def test_index_in_the_collections_order(library: Library, index: LibraryIndex) -> None:
    tracks = index.tracks
    assert titles(library, tracks.ids) == [t for _, ts in COLLECTION for t in ts]
    expected_artists = [a for a, ts in COLLECTION for _ in ts]
    assert [index.artists[a] for a in tracks.artists] == expected_artists
    wall = library.albums[("The Wall", "album")]
    positions = [n for n, a in enumerate(tracks.album_ids) if a == wall]
    assert [tracks.discs[n] for n in positions] == [1, 1, 2, 2]
    assert [tracks.numbers[n] for n in positions] == [1, 2, 1, 2]
    # Singletons have no album.
    assert tracks.album_ids[0] == 0
    assert all(length > 100 for length in tracks.lengths)


def test_a_singleton_sorts_with_its_artist_s_releases(library: Library) -> None:
    """By the sort name the album artist's releases have (or don't),
    whatever the singleton's own; without releases, by the artist's sort
    name when the album artist is the artist."""
    import beets.library

    writable = beets.library.Library(str(library.path), str(library.music))
    singletons = (
        # The Beatles' releases sort as "Beatles, The".
        ("Get Back", "The Beatles", "Beatles, The"),
        ("Let It Be", "The Beatles", ""),
        # Pink Floyd's have no sort name.
        ("Arnold Layne", "Pink Floyd", "Floyd, Pink"),
        # No releases: by the artist's sort name.
        ("Cars", "Gary Numan", "Numan, Gary"),
    )
    names = {i: n for n, i in library.items.items()}
    for title, artist, artist_sort in singletons:
        item_id = writable.add(
            beets.library.Item(
                path=f"/{title}.flac".encode(),
                title=title,
                artist=artist,
                artist_sort=artist_sort,
                albumartist=artist,
                albumartist_sort="",
            )
        )
        assert item_id is not None
        names[item_id] = title
    writable._close()
    reader = open_reader(read_config())
    try:
        tracks = load_index(reader).tracks
        order = [names[i] for i in tracks.ids]
    finally:
        reader._close()
    beatles = order.index("Come Together")
    assert order[beatles + 3 : beatles + 5] == ["Get Back", "Let It Be"]
    floyd = order.index("Echoes (live)")
    assert order[floyd - 1 : floyd + 1] == ["Arnold Layne", "Echoes (live)"]
    assert order.index("Cars") < order.index("Have a Cigar")


def test_releases(library: Library, index: LibraryIndex) -> None:
    releases = index.releases
    by_id = {v: k for k, v in library.albums.items()}
    assert [by_id[i] for i in releases.ids] == [
        ("Abbey Road", "album"),
        ("Ambient Floyd", "album"),
        ("Wish You Were Here", "album"),
        ("Wish You Were Here", "single"),
        ("The Wall", "album"),
        ("Hits", "compilation"),
    ]
    assert [index.artists[a] for a in releases.artists][:3] == [
        "The Beatles",
        "Pink Floyd & Aphex Twin",
        "Pink Floyd",
    ]
    assert list(releases.years) == [1969, 1994, 1975, 1975, 1979, 2001]


def test_grouping(library: Library, index: LibraryIndex) -> None:
    groups = grouping.group(index.tracks)
    assert len(groups) == len(COLLECTION)
    for number, (artist, names) in enumerate(COLLECTION):
        span = groups.tracks(number)
        assert titles(library, index.tracks.ids[span.start : span.stop]) == names
        assert index.artists[groups.artists[number]] == artist
    wall = library.albums[("The Wall", "album")]
    group = groups.of_album(wall)
    assert group == 5
    start = groups.starts[group]
    assert grouping.media(index.tracks, groups, group) == [
        grouping.Medium(1, start, start + 2),
        grouping.Medium(2, start + 2, start + 4),
    ]
    assert grouping.media(index.tracks, groups, 0) == []
    assert groups.of_track(start + 3) == group
    assert groups.of_track(0) == 0
    assert groups.of_track(len(index.tracks) - 1) == len(groups) - 1
    assert groups.of_album(0) is None
    assert groups.of_album(9999) is None


def test_credits(library: Library, index: LibraryIndex) -> None:
    """Releases and singletons are credited to their artists by
    MusicBrainz id; without ids, to the unknown artist."""
    credits = index.credits
    assert credits.mbids[UNKNOWN] == ""
    assert credits.names[UNKNOWN] == "Unknown"

    def names(numbers: Iterable[int]) -> list[str]:
        return [credits.names[n] for n in numbers]

    by_release = {
        release_id: names(credits.of_release(n))
        for n, release_id in enumerate(index.releases.ids)
    }
    assert by_release[library.albums[("Ambient Floyd", "album")]] == [
        "Pink Floyd",
        "Aphex Twin",
    ]
    assert by_release[library.albums[("The Wall", "album")]] == ["Pink Floyd"]
    floyd = credits.mbids.index(ARTIST_IDS["Pink Floyd"])
    # The name and sort name of the first release with them.
    assert (credits.names[floyd], credits.sorts[floyd]) == ("Pink Floyd", "Pink Floyd")
    beatles = credits.mbids.index(ARTIST_IDS["The Beatles"])
    assert credits.sorts[beatles] == "Beatles, The"
    # By year, the newest first, then title.
    ranks = dict(zip(index.releases.ids, credits.ranks, strict=True))
    by_rank = sorted(ranks, key=ranks.__getitem__)
    assert by_rank == [
        library.albums[key]
        for key in (
            ("Hits", "compilation"),
            ("Ambient Floyd", "album"),
            ("The Wall", "album"),
            ("Wish You Were Here", "album"),
            ("Wish You Were Here", "single"),
            ("Abbey Road", "album"),
        )
    ]
    # Singletons by title; a singleton's artist if it has no album artist.
    assert titles(library, credits.singletons) == [
        "Avril 14th",
        "Echoes (live)",
        "Xtal",
    ]
    assert [names(credits.of_singleton(n)) for n in range(len(credits.singletons))] == [
        ["Aphex Twin"],
        ["Pink Floyd"],
        ["Unknown"],
    ]


def test_releases_are_ranked_by_their_own_dates(library: Library) -> None:
    """By the release's own full date, the newest first, a reissue's too;
    the original date only without one; an unknown month after the
    known ones of its year."""
    import beets.library

    writable = beets.library.Library(str(library.path), str(library.music))
    added: dict[str, int] = {}
    for album, original, released in (
        ("The Sickness", (2000, 3, 7), (2000, 0, 0)),
        # A reissue, with its release group's original date.
        ("The Sickness (10th anniversary edition)", (2000, 3, 7), (2010, 3, 23)),
        ("Believe", (2002, 9, 16), (2002, 9, 16)),
        ("Undated", (2000, 5, 1), (0, 0, 0)),
        ("Ten Thousand Fists", (2005, 8, 20), (2005, 9, 20)),
        ("Stricken", (2005, 9, 12), (2005, 0, 0)),
    ):
        item = beets.library.Item(
            path=f"/{album}.flac".encode(),
            title=album,
            album=album,
            albumartist="Disturbed",
            original_year=original[0],
            original_month=original[1],
            original_day=original[2],
            year=released[0],
            month=released[1],
            day=released[2],
        )
        stored = writable.add_album([item])
        assert stored.id is not None
        added[album] = stored.id
    writable._close()
    reader = open_reader(read_config())
    try:
        index = load_index(reader)
    finally:
        reader._close()
    ranks = dict(zip(index.releases.ids, index.credits.ranks, strict=True))
    assert sorted(added, key=lambda album: ranks[added[album]]) == [
        "The Sickness (10th anniversary edition)",
        "Ten Thousand Fists",
        "Stricken",
        "Believe",
        # By its original date, 2000-05-01.
        "Undated",
        "The Sickness",
    ]


def test_groups_by_artist(library: Library, index: LibraryIndex) -> None:
    groups = grouping.group(index.tracks)
    by_artist = grouping.by_artist(index.tracks, index.releases, index.credits, groups)
    names = [index.credits.names[a] for a in by_artist.artists]
    # By sort name; Various Artists (by MusicBrainz' id for them) first,
    # without a letter, the unknown artist last.
    assert names == [
        "Various Artists",
        "Aphex Twin",
        "The Beatles",
        "Pink Floyd",
        "Unknown",
    ]
    assert by_artist.letters == [None, "A", "B", "P", ""]

    def contents(n: int) -> tuple[list[int], list[str]]:
        releases, singletons = by_artist.of_artist(n)
        return (
            [groups.album_ids[g] for g in releases],
            titles(library, (index.tracks.ids[p] for p in singletons)),
        )

    albums = library.albums
    ambient = albums[("Ambient Floyd", "album")]
    assert contents(1) == ([ambient], ["Avril 14th"])
    # Their own and the shared releases by year, the newest first.
    assert contents(3) == (
        [
            ambient,
            albums[("The Wall", "album")],
            albums[("Wish You Were Here", "album")],
            albums[("Wish You Were Here", "single")],
        ],
        ["Echoes (live)"],
    )
    assert contents(4) == ([], ["Xtal"])
    assert len(grouping.by_artist(Tracks(), Releases(), Credits(), Groups())) == 0


def test_letters() -> None:
    assert [
        grouping.letter(sort)
        for sort in (
            "Beatles, The",
            "édith",
            "Ångström",
            "2WEI",
            "\u2018Til",
            "Бит",
            "",
        )
    ] == ["B", "E", "A", "#", "#", "Б", "#"]


def test_artists_by_letter() -> None:
    """ "#" first, then by letter, without accents or case; the unknown
    artist last."""
    credits = Credits()
    for name in ("Zola", "édith", "Abba", "2WEI", "Elbow", "ABC"):
        credits.mbids.append(f"id-{name}")
        credits.names.append(name)
        credits.sorts.append(name)
    # A singleton of each, the unknown artist's too.
    tracks = Tracks()
    for number in range(len(credits.mbids)):
        tracks.ids.append(100 + number)
        tracks.album_ids.append(0)
        tracks.artists.append(0)
        credits.singletons.append(100 + number)
        credits.singleton_artists.append(number)
        credits.singleton_starts.append(len(credits.singleton_artists))
    for array_ in (tracks.discs, tracks.numbers):
        array_.extend([0] * len(tracks.ids))
    tracks.lengths.extend([0.0] * len(tracks.ids))
    groups = grouping.group(tracks)
    by_artist = grouping.by_artist(tracks, Releases(), credits, groups)
    names = [credits.names[a] for a in by_artist.artists]
    assert names == ["2WEI", "Abba", "ABC", "édith", "Elbow", "Zola", "Unknown"]
    assert by_artist.letters == ["#", "A", "A", "E", "E", "Z", ""]


def test_grouping_of_nothing() -> None:
    groups = grouping.group(Tracks())
    assert len(groups) == 0


def test_recording_versions(library: Library, reader: ReadLibrary) -> None:
    versions = recordings.load_versions(reader)
    assert {v.recording for v in versions} == {WYWH}
    index = recordings.index_versions(versions)
    best_first = titles(library, index[library.items["Wish You Were Here (hits)"]])
    # Lossless first, then bit depth: the hi-res single, the CD, the MP3.
    assert best_first == [
        "Wish You Were Here (single)",
        "Wish You Were Here (album)",
        "Wish You Were Here (hits)",
    ]
    # One tuple shared by the versions; other tracks aren't indexed.
    assert len(index) == 3
    assert len({id(v) for v in index.values()}) == 1


CD = recordings.VersionText(
    1, "Asylum", "", "US", "I'm Real", "A & B", "FLAC", 16, 44100, 900_000, 200.0
)


@pytest.mark.parametrize(
    ("other", "edition"),
    [
        # On a release of another name, or twice on the same one.
        ({"album_id": 2, "album": "Hits", "country": "JP"}, ""),
        ({"country": "JP"}, ""),
        # A singleton, whatever its file's album tag says.
        ({"album_id": 0, "country": "JP"}, ""),
        # The other's disambiguation is enough, or there's nothing to say.
        ({"album_id": 2, "disambig": "deluxe", "country": "JP"}, ""),
        ({"album_id": 2}, ""),
        # The country, if it takes that.
        ({"album_id": 2, "album": "ASYLUM", "country": "JP"}, "US"),
        ({"album_id": 2, "country": ""}, "US"),
    ],
)
def test_the_edition_of_a_version_s_release(
    other: dict[str, Any], edition: str
) -> None:
    assert recordings.version_detail(CD, CD, [CD, CD._replace(**other)]) == edition


def test_the_disambiguation_of_a_version_s_release() -> None:
    limited = CD._replace(album_id=2, disambig="limited edition", country="DE")
    japan = limited._replace(album_id=3, country="JP")
    detail = recordings.version_detail
    assert detail(limited, CD, [limited]) == ""
    assert detail(limited, CD, [CD, limited]) == "limited edition"
    assert detail(limited, CD, [CD, limited, japan]) == "limited edition, DE"
    assert detail(CD, CD, [CD, limited, japan]) == ""
    longer = limited._replace(title="Real (long)", bitdepth=24)
    assert detail(longer, CD, [CD, longer]) == (
        "limited edition · Real (long) · 24 bit / 44.1 kHz"
    )
    single = CD._replace(album_id=0)
    assert detail(single, CD, [single, limited]) == ""
    assert (single.release, CD.release) == ("Singleton", "Asylum")


@pytest.mark.parametrize(
    ("other", "detail"),
    [
        ({}, ""),
        # Only written differently.
        ({"title": "I\u2019m real", "artist": "A and B"}, ""),
        ({"title": "I'm Real (radio edit)"}, "I'm Real (radio edit)"),
        ({"title": "?!"}, "?!"),
        ({"title": "X", "artist": "A feat. B"}, "X · A feat. B"),
        # The bitrate and the format of lossless ones say nothing.
        ({"format": "ALAC", "bitrate": 1_000_000}, ""),
        ({"bitdepth": 24, "samplerate": 96000}, "24 bit / 96 kHz"),
        (
            {"format": "MP3", "bitdepth": 0, "bitrate": 320_000},
            "MP3 · 320 kbit/s · 44.1 kHz",
        ),
        ({"format": "", "bitdepth": 0, "samplerate": 0, "bitrate": 0}, ""),
    ],
)
def test_what_s_different_about_a_version(other: dict[str, Any], detail: str) -> None:
    version = CD._replace(**other)
    assert recordings.version_detail(version, CD, [CD, version]) == detail


def test_what_s_different_between_versions() -> None:
    detail = recordings.version_detail
    mp3 = CD._replace(format="MP3", bitdepth=0, bitrate=320_000)
    assert detail(CD, CD, [CD, mp3]) == "FLAC · 16 bit / 44.1 kHz"
    assert detail(mp3, mp3, [mp3, mp3]) == ""
    worse = mp3._replace(bitrate=128_000)
    assert detail(worse, mp3, [mp3, worse]) == "128 kbit/s"
    dsd = CD._replace(format="DSD Stream File", bitdepth=1, samplerate=2_822_400)
    assert detail(dsd, CD, [CD, dsd]) == "DSD Stream File · 1 bit / 2822.4 kHz"
    # The track it's shown below isn't known (yet).
    assert detail(CD._replace(title="X"), None, [CD]) == ""


def test_versions_by_quality_then_length() -> None:
    index = recordings.index_versions(
        [
            recordings.Version(1, "r", "MP3", 0, 44100, 320_000, 200.0),
            recordings.Version(2, "r", "FLAC", 16, 44100, 900_000, 200.0),
            recordings.Version(3, "r", "FLAC", 24, 96000, 2_800_000, 199.0),
            recordings.Version(4, "r", "FLAC", 16, 44100, 900_000, 203.0),
            recordings.Version(5, "alone", "FLAC", 16, 44100, 900_000, 203.0),
        ]
    )
    assert index[1] == (3, 4, 2, 1)
    assert 5 not in index


FILE = recordings.Version(1, "r", "FLAC", 16, 44100, 900_000, 200.0, -8.0, 1.0, 2000)


@pytest.mark.parametrize(
    ("other", "better"),
    [
        # The first that differs decides, whatever the rest says.
        ({"format": "MP3", "bitdepth": 24, "gain": 0.0}, False),
        ({"bitdepth": 24, "samplerate": 32000, "gain": -12.0}, True),
        ({"samplerate": 48000, "gain": -12.0}, True),
        # A lossless file's bitrate says nothing.
        ({"bitrate": 1_100_000}, False),
        ({"bitrate": 1_100_000, "year": 1999}, True),
        # The dynamics, from 1 dB on.
        ({"gain": -7.0, "length": 100.0}, True),
        ({"gain": -7.1}, False),
        ({"gain": -9.0, "length": 300.0, "year": 1990}, False),
        # The same master at half the level.
        ({"gain": -8.0 + 20 * math.log10(2), "peak": 0.5}, False),
        # Not known: the next one decides.
        ({"gain": None, "length": 202.0}, True),
        ({"peak": 0.0, "length": 202.0}, True),
        ({"gain": -1.0, "peak": None}, False),
        ({"gain": math.inf, "length": 202.0}, True),
        ({"gain": -math.inf, "length": 202.0}, True),
        ({"peak": math.inf}, False),
        ({"length": math.inf}, False),
        # The length, from 2 s on, then the oldest release known.
        ({"length": 202.0, "year": 2010}, True),
        ({"length": 201.9, "year": 2010}, False),
        ({"length": 198.1, "year": 1999}, True),
        ({"year": 0}, False),
    ],
)
def test_the_better_of_two_versions(other: dict[str, Any], better: bool) -> None:
    second = FILE._replace(id=2, **other)
    for versions in ([FILE, second], [second, FILE]):
        ids = [v.id for v in recordings.best_first(versions)]
        assert ids == ([2, 1] if better else [1, 2])


def test_the_bitrate_of_lossy_versions() -> None:
    low = FILE._replace(format="MP3", bitdepth=0, bitrate=128_000, gain=-1.0)
    high = low._replace(id=2, bitrate=320_000, gain=-8.0)
    assert recordings.best_first([low, high]) == [high, low]


def test_the_bit_depth_and_sample_rate_of_lossy_versions() -> None:
    """They depend on the format, and don't outweigh the bitrate."""
    mp3 = FILE._replace(format="MP3", bitdepth=0, bitrate=320_000)
    aac = FILE._replace(id=2, format="AAC", bitrate=128_000, samplerate=48000)
    assert recordings.best_first([aac, mp3]) == [mp3, aac]


def test_dsd_is_between_lossy_and_lossless() -> None:
    flac = FILE._replace(gain=-12.0)
    dsd = FILE._replace(id=2, format="DSD Stream File", bitdepth=1)
    dsd = dsd._replace(samplerate=2_822_400, bitrate=5_644_800)
    better = dsd._replace(id=3, samplerate=5_644_800)
    mp3 = FILE._replace(id=4, format="MP3", bitdepth=0, bitrate=320_000)
    ordered = [flac, better, dsd, mp3]
    assert recordings.best_first(reversed(ordered)) == ordered


def test_values_of_another_type(library: Library) -> None:
    """SQLite keeps text in a column of numbers."""
    names = [f"Wish You Were Here ({name})" for name in ("single", "album", "hits")]
    single, album, hits = (library.items[name] for name in names)
    connection = sqlite3.connect(library.path)
    with connection:
        connection.execute(
            "UPDATE items SET rg_track_gain = '-7.1 dB', rg_track_peak = 'loud',"
            " year = '1999?', length = 'long', bitrate = 9e999, title = x'41ff'"
            " WHERE id = ?",
            (album,),
        )
        connection.execute(
            "UPDATE items SET bitdepth = '24 bit', samplerate = 'high' WHERE id = ?",
            (single,),
        )
    connection.close()
    reader = open_reader(read_config())
    try:
        versions = {v.id: v for v in recordings.load_versions(reader)}
        texts = recordings.read_version_text(reader._connection(), versions)
    finally:
        reader._close()
    odd = versions[album]
    assert (odd.gain, odd.peak, odd.year, odd.length, odd.bitrate) == (
        (None, None, 0, 0.0, 0)
    )
    assert (versions[single].bitdepth, versions[single].samplerate) == (0, 0)
    assert recordings.index_versions(versions.values())[hits] == (album, single, hits)
    assert (texts[album].title, texts[album].length) == ("A\ufffd", 0.0)
    for text in texts.values():
        recordings.version_detail(text, texts[album], texts.values())


def test_an_infinite_length(library: Library) -> None:
    """The rows can show it."""
    hey = library.items["Hey You"]
    connection = sqlite3.connect(library.path)
    with connection:
        connection.execute("UPDATE items SET length = 9e999 WHERE id = ?", (hey,))
    connection.close()
    reader = open_reader(read_config())
    try:
        length = track_text(reader, [hey])[hey].length
        assert format_length(length) == "0:00"
        assert recordings.read_version_text(reader._connection(), [hey])[hey][-1] == 0
    finally:
        reader._close()


def test_versions_a_little_apart() -> None:
    """Each as good as the next one, the first better than the last: the
    same order whichever way they come."""
    a = FILE._replace(id=1, gain=-8.0, year=2003)
    b = FILE._replace(id=2, gain=-8.6, year=2002)
    c = FILE._replace(id=3, gain=-9.2, year=2001)
    for versions in itertools.permutations([a, b, c]):
        assert recordings.best_first(versions) == [b, a, c]


def test_text_by_id(library: Library, reader: ReadLibrary) -> None:
    ids = [library.items["Hey You"], library.items["Windowlicker"], 9999]
    text = track_text(reader, ids)
    assert text == {
        ids[0]: TrackText("Hey You", "Pink Floyd", "The Wall", "Pink Floyd", 2, 1, 106),
        ids[1]: TrackText(
            "Windowlicker", "Aphex Twin", "Hits", "Various Artists", 1, 2, 112
        ),
    }
    wall = library.albums[("The Wall", "album")]
    releases = release_text(reader, [wall])
    assert releases[wall].title == "The Wall"
    assert releases[wall].albumartist == "Pink Floyd"
    assert releases[wall].year == 1979
    # Stored relative to the music directory, read back absolute.
    assert releases[wall].cover == library.music / "The Wall" / "cover.jpg"
    # Without `albumtypes`, its `albumtype`.
    assert (releases[wall].albumtypes, releases[wall].disambig) == (("album",), "")


def test_release_details_and_media_by_id(library: Library) -> None:
    import beets.library

    writable = beets.library.Library(str(library.path), str(library.music))
    wall = library.albums[("The Wall", "album")]
    album = writable.get_album(wall)
    assert album is not None
    album.albumtypes = ["album", "live"]
    album.albumdisambig = "remaster"
    album.original_year = 1978
    album.store()
    hey_you = library.items["Hey You"]
    item = writable.get_item(hey_you)
    assert item is not None
    item.media = "CD"
    item.disctitle = "Side C"
    item.store()
    writable._close()
    reader = open_reader(read_config())
    try:
        release = release_text(reader, [wall])[wall]
        assert release.albumtypes == ("album", "live")
        assert release.disambig == "remaster"
        assert release.original_year == 1978
        come_together = library.items["Come Together"]
        assert medium_text(reader, [hey_you, come_together, 9999]) == {
            hey_you: MediumText(2, "CD", "Side C"),
            come_together: MediumText(1, "", ""),
        }
    finally:
        reader._close()


def test_text_by_id_on_another_thread(library: Library, reader: ReadLibrary) -> None:
    """The music directory is a context variable threads don't inherit."""
    wall = library.albums[("The Wall", "album")]
    result: list[Path | None] = []
    thread = threading.Thread(
        target=lambda: result.append(release_text(reader, [wall])[wall].cover)
    )
    thread.start()
    thread.join()
    assert result == [library.music / "The Wall" / "cover.jpg"]


def test_text_of_many(library: Library, reader: ReadLibrary) -> None:
    """More ids than SQLite takes in one statement."""
    ids = [*library.items.values(), *range(10_000, 12_000)]
    assert len(track_text(reader, ids)) == len(library.items)


def test_playables(library: Library, beets_dir: Path) -> None:
    from roquette.library.database import open_writer

    with (beets_dir / "config.yaml").open("a", encoding="utf-8") as file:
        file.write("roquette:\n  library:\n    writable: yes\n")
    settings = read_config()
    writer = open_writer(settings)
    assert writer is not None
    first, second = library.items["Come Together"], library.items["Something"]
    item = writer.get_item(first)
    assert item is not None
    item.update({"rg_track_gain": -6.5, "rg_track_peak": 0.98, "rg_album_gain": -7.0})
    item.store()
    reader = open_reader(settings)
    # In the order asked for; ids not in the library are left out.
    playables = load_playables(reader, [second, 9999, first])
    assert [p.id for p in playables] == [second, first]
    assert playables[1].path == library.music / "Come Together.flac"
    assert playables[1].album_id == library.albums[("Abbey Road", "album")]
    assert playables[1].replaygain == ReplayGain(-6.5, 0.98, -7.0, None)
    assert playables[1].text[:4] == (
        "Come Together",
        "The Beatles",
        "Abbey Road",
        "The Beatles",
    )
    assert playables[0].replaygain.empty


def test_playlist_items(library: Library, reader: ReadLibrary) -> None:
    first, second = library.items["Come Together"], library.items["Hey You"]
    items = load_playlist_items(reader, [second, 9999, first])
    assert [i.id for i in items] == [second, first]
    hey_you = items[0]
    assert hey_you.album_id == library.albums[("The Wall", "album")]
    assert (hey_you.disc, hey_you.track) == (2, 1)
    assert hey_you.path == bytes(library.music / "Hey You.flac")
    singleton = load_playlist_items(reader, [library.items["Xtal"]])[0]
    assert singleton.album_id == 0


def test_playlist_items_by_path(library: Library, reader: ReadLibrary) -> None:
    wanted = [
        bytes(library.music / "Something.flac"),
        bytes(library.music / "missing.flac"),
        bytes(library.music / "Xtal.flac"),
    ]
    found = playlist_items_by_path(reader, wanted)
    assert sorted(found) == sorted([wanted[0], wanted[2]])
    assert found[wanted[0]].id == library.items["Something"]
    assert found[wanted[2]].path == wanted[2]
