# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""beets' playlists: the settings, the M3U files, the smart playlists'
queries, compared with what beets' own plugins make of them."""

import asyncio
import os
import subprocess
import sys
from collections.abc import Awaitable, Callable
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import beets.library
import pytest

from roquette.library import LibraryError
from roquette.library.config import load_plugins, read_config
from roquette.library.index import PlaylistItem
from roquette.library.query import QueryError, Stopped
from roquette.library.service import Collection, LibraryService, ReadOnlyError
from roquette.playlists import files
from roquette.playlists.config import PlaylistsConfig, SmartPlaylist
from roquette.playlists.contents import Contents, keep_entries
from roquette.playlists.files import (
    PlaylistChanged,
    PlaylistError,
    PlaylistExists,
    Row,
    SavedPlaylist,
)
from roquette.queue.playlist import Entry
from roquette.threads import Inbox
from tests.conftest import PLAYLIST_QUERY, Library


def add_config(beets_dir: Path, text: str) -> None:
    with (beets_dir / "config.yaml").open("a", encoding="utf-8") as file:
        file.write(text)


def enable(beets_dir: Path, plugin: str) -> None:
    path = beets_dir / "config.yaml"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("info]", f"info, {plugin}]"), encoding="utf-8")


def entries(config: PlaylistsConfig, path: Path) -> list[Row]:
    """Without their lines in the file."""
    return [row._replace(lines=()) for row in files.read(config, path).rows]


def there(contents: Contents) -> tuple[list[int], list[bool], int]:
    """The tracks in the library, whether each is pinned, and how many
    files aren't in it."""
    found = contents.there
    missing = len(contents.entries) - len(found)
    return [e.item.id for e in found], [e.pinned for e in found], missing


# The settings


def test_nothing_is_configured(beets_dir: Path) -> None:
    config = read_config().playlists
    assert config == PlaylistsConfig()
    assert files.list_playlists(config) == []
    with pytest.raises(PlaylistError, match="no playlist_dir"):
        files.write(config, "Mine", [])


@pytest.mark.parametrize(
    ("relative_to", "base"),
    [
        ("", "music"),
        ("  relative_to: library\n", "music"),
        ("  relative_to: playlist\n", "beets/lists"),
        ("  relative_to: other\n", "beets/other"),
    ],
)
def test_the_directories(
    beets_dir: Path, tmp_path: Path, relative_to: str, base: str
) -> None:
    """A relative one is relative to the config's, as beets has it."""
    add_config(beets_dir, f"playlist:\n  playlist_dir: lists\n{relative_to}")
    config = read_config().playlists
    assert config.directory == beets_dir / "lists"
    assert config.base == tmp_path / base
    assert config.error == ""


def test_the_smart_playlists_settings(beets_dir: Path) -> None:
    add_config(
        beets_dir,
        "smartplaylist:\n"
        "  playlist_dir: smart\n"
        "  playlists:\n"
        "    - {name: All.m3u, query: ''}\n"
        "    - {name: $artist.M3U8, query: [a, b], album_query: c}\n"
        "    - {name: None of them}\n",
    )
    config = read_config().playlists
    assert config.smart == (
        SmartPlaylist("All.m3u", ("",)),
        SmartPlaylist("$artist.M3U8", ("a", "b"), ("c",)),
        SmartPlaylist("None of them"),
    )
    assert [p.title for p in config.smart] == ["All", "$artist", "None of them"]
    assert beets_dir / "smart" / "All.m3u" in config.generated


@pytest.mark.parametrize(
    ("text", "saved", "smart"),
    [
        ("playlist:\n  playlist_dir: [1]\n", "playlist_dir", ""),
        ("playlist: 3\n", "playlist", ""),
        ("smartplaylist:\n  playlists: 3\n", "", "playlists"),
        ("smartplaylist:\n  playlists: [{query: a}]\n", "", "without a name"),
        ("smartplaylist:\n  playlists: [{name: a, query: 3}]\n", "", "query of a"),
    ],
)
def test_settings_that_cannot_be_used(
    beets_dir: Path, text: str, saved: str, smart: str
) -> None:
    """They're told, and roquette starts."""
    add_config(beets_dir, text)
    config = read_config().playlists
    assert saved in config.error and bool(saved) == bool(config.error)
    assert smart in config.smart_error and bool(smart) == bool(config.smart_error)


def test_the_files_beets_makes(library: Library, beets_dir: Path) -> None:
    """In the directory of the saved ones: those it does make aren't
    listed, nor saved over; those that only could be its are."""
    enable(beets_dir, "playlist, smartplaylist")
    directory = beets_dir / "lists"
    # `beet splupdate` takes a relative one as relative to where it runs.
    add_config(
        beets_dir,
        f"playlist:\n  playlist_dir: {directory}\n"
        "smartplaylist:\n"
        f"  playlist_dir: {directory}\n"
        "  output: extm3u\n"
        "  playlists:\n"
        "    - {name: 'New?.m3u', query: ''}\n"
        "    - {name: '.a%upper{b}: c.m3u', query: ''}\n"
        "    - {name: 'By $artist.m3u', query: ''}\n"
        "    - {name: '$title.m3u8', query: ''}\n"
        "replace:\n"
        "  '[\\?:]': '-'\n"
        "  '^\\.': _\n",
    )
    beet(beets_dir, "splupdate")
    made = {path.name for path in directory.iterdir()}
    assert {"New-.m3u", "_aB- c.m3u", "By Pink Floyd.m3u", "Xtal.m3u8"} <= made
    config = read_config().playlists
    assert config.smart_error == ""
    assert files.list_playlists(config) == []
    for name in ("New-", "By Pink Floyd"):
        with pytest.raises(PlaylistError, match="is a smart playlist's file"):
            files.write(config, name, [])
    with pytest.raises(PlaylistError, match="is a smart playlist's file"):
        files.replace(config, directory / "By Pink Floyd.m3u", [])
    # Saved here, also once they're empty; not like one of them.
    path, _ = files.write(config, "By Me", [(b"/a.flac", True)])
    files.write(config, "By Nobody", [])
    (directory / "Other.m3u").write_text("a.flac\n")
    found = [playlist.title for playlist in files.list_playlists(config)]
    assert found == ["By Me", "By Nobody", "Other"]
    files.replace(config, path, [(b"/b.flac", False)])
    assert entries(config, path) == [Row(b"/b.flac", False)]


@pytest.mark.parametrize(
    "replacement",
    [
        "'(': ''",
        "1: a",
        "a: 1",
        "a: '\\1'",
        "a: '\\g<b>'",
        "a: [b]",
        "'a{99999999999}': ''",
        "a: !!binary YQ==",
        "!!binary YQ==: a",
    ],
)
def test_a_replacement_that_cannot_be_used(beets_dir: Path, replacement: str) -> None:
    add_config(
        beets_dir,
        "smartplaylist:\n  playlist_dir: .\n  playlists: [{name: a}]\n"
        f"replace: {{{replacement}}}\n",
    )
    config = read_config().playlists
    assert "replace" in config.smart_error and len(config.smart) == 1
    assert config.locked == ""


@pytest.mark.parametrize(
    ("made_in", "smart", "locked"),
    [
        ("lists", "[{name: a}]", True),
        # A smart one's name may have a directory.
        (".", "[{name: lists/a}]", True),
        ("smart", "[{name: a}]", False),
        # beets makes none.
        ("lists", "[]", False),
        ("lists", "[{query: a}]", True),
    ],
)
def test_when_the_files_beets_makes_are_not_known(
    beets_dir: Path, made_in: str, smart: str, locked: bool
) -> None:
    add_config(
        beets_dir,
        "playlist:\n  playlist_dir: lists\n"
        f"smartplaylist:\n  playlist_dir: {made_in}\n  playlists: {smart}\n"
        "replace: {a: '\\1'}\n",
    )
    config = read_config().playlists
    assert bool(config.locked) is locked


# The files


def config_in(tmp_path: Path, base: str = "music", **values: Any) -> PlaylistsConfig:
    return PlaylistsConfig(tmp_path / "lists", tmp_path / base, **values)


def test_the_playlists_there_are(tmp_path: Path) -> None:
    config = config_in(
        tmp_path, generated=frozenset({tmp_path / "lists" / "Smart.m3u"})
    )
    # Before there is a directory.
    assert files.list_playlists(config) == []
    directory = tmp_path / "lists"
    (directory / "folder.m3u").mkdir(parents=True)
    names = ["b.m3u", "A.M3U8", "Two.m3u", "Two.m3u8", "notes.txt", "Smart.m3u"]
    for name in names:
        (directory / name).touch()
    (Path(os.fsdecode(os.fsencode(directory) + b"/\xff.m3u"))).touch()
    found = files.list_playlists(config)
    assert [playlist.title for playlist in found] == [
        "A",
        "b",
        "Two.m3u",
        "Two.m3u8",
        "�",
    ]
    assert found[0] == SavedPlaylist("A", directory / "A.M3U8")
    not_one = PlaylistsConfig(directory / "b.m3u", tmp_path)
    with pytest.raises(PlaylistError, match="Not a directory"):
        files.list_playlists(not_one)


def test_a_playlist_written_is_read(tmp_path: Path) -> None:
    config = config_in(tmp_path)
    music = os.fsencode(tmp_path / "music")
    saved = [
        (music + b"/A/one.flac", True),
        (music + b"/#1/two.flac", False),
        (music + b"/A/one.flac", False),
        (music + b"/\xff \xc3\xa9.flac", True),
        (music + b"2/elsewhere.flac", False),
    ]
    # Lines that can't be written.
    impossible = [(music + b"/a\nb.flac", False), (music + b"/space ", False)]
    path, left_out = files.write(config, " Mine ", [*saved, *impossible])
    assert (path, left_out) == (tmp_path / "lists" / "Mine.m3u", 2)
    assert entries(config, path) == [Row(*row) for row in saved]
    lines = path.read_bytes().splitlines()
    assert lines[:5] == [
        b"#EXTM3U",
        b"#ROQUETTE:pinned",
        b"A/one.flac",
        b"#ROQUETTE:unpinned",
        b"./#1/two.flac",
    ]
    assert lines[-1] == music + b"2/elsewhere.flac"
    # Relative to the playlist, wherever the file is.
    beside = config_in(tmp_path, "lists")
    path, _ = files.write(beside, "Beside", saved)
    assert path.read_bytes().splitlines()[2] == b"../music/A/one.flac"
    assert entries(beside, path) == [Row(*row) for row in saved]


def test_playlists_others_made(tmp_path: Path) -> None:
    config = config_in(tmp_path)
    music = os.fsencode(tmp_path / "music")
    path = tmp_path / "list.m3u"
    path.write_bytes(
        b"\xef\xbb\xbf#EXTM3U\r\n#EXTINF:3,One\r\none.flac\r\n\r\n"
        b"  sub/../two.flac  \n"
        # The entry of the first of these was taken out by beets.
        b"#ROQUETTE:pinned\n#ROQUETTE:unpinned\n/three.flac\n"
        b"#ROQUETTE:item=4 pinned current\n#EXTINF:3,Four\nfour.flac"
    )
    assert entries(config, path) == [
        Row(music + b"/one.flac"),
        # As beets reads it: only the end of a line is stripped.
        Row(music + b"/  sub/../two.flac".replace(b"  sub/../", b"")),
        Row(b"/three.flac", False),
        Row(music + b"/four.flac", True),
    ]
    with pytest.raises(PlaylistError, match=r"gone\.m3u can't be read"):
        files.read(config, tmp_path / "gone.m3u")


def test_adding_to_a_playlist(tmp_path: Path) -> None:
    config = config_in(tmp_path)
    music = os.fsencode(tmp_path / "music")
    path = tmp_path / "lists" / "Mine.m3u"
    path.parent.mkdir()
    before = b"\xef\xbb\xbf#EXTM3U\r\n#EXTINF:3,One\r\none.flac\r\n/\xff.flac\n# end\n"
    path.write_bytes(before)
    added = [(music + b"/two.flac", True), (b"/a\nb.flac", False)]
    assert files.add(config, path, added) == (path, 1)
    assert path.read_bytes() == before.replace(
        b"# end", b"#ROQUETTE:pinned\ntwo.flac\n# end"
    )
    # Nothing that can be written.
    changed = path.stat().st_mtime_ns
    assert files.add(config, path, added[1:]) == (path, 1)
    assert path.stat().st_mtime_ns == changed
    # Without a header, or the end of the last line.
    for start in (b"one.flac", b"\xef\xbb\xbfone.flac"):
        path.write_bytes(start)
        files.add(config, path, [(b"/two.flac", False)])
        assert path.read_bytes().removeprefix(b"\xef\xbb\xbf") == (
            b"#EXTM3U\none.flac\n#ROQUETTE:unpinned\n/two.flac\n"
        )
    path.unlink()
    with pytest.raises(PlaylistError, match="can't be read"):
        files.add(config, path, added)


def test_saving_over_what_was_read(tmp_path: Path) -> None:
    config = config_in(tmp_path)
    path, _ = files.write(config, "Mine", [(b"/one.flac", True)])
    before = path.read_bytes()
    files.overwrite(path, b"new", before)
    assert path.read_bytes() == b"new"
    with pytest.raises(PlaylistChanged, match="“Mine” was changed"):
        files.overwrite(path, b"newer", before)
    assert path.read_bytes() == b"new"
    path.unlink()
    with pytest.raises(PlaylistError, match="can't be read"):
        files.overwrite(path, b"newer", b"new")


def test_the_playlists_changed_last(tmp_path: Path) -> None:
    config = config_in(tmp_path)
    assert files.last_changed(config) == []
    for name, when in (("a", 5), ("b", 9), ("c", 5), ("d", 1)):
        path, _ = files.write(config, name, [])
        os.utime(path, (when, when))
    found = files.last_changed(config)
    assert [playlist.title for playlist in found] == ["b", "a", "c", "d"]


def test_one_that_cannot_be_read_hides_no_other(tmp_path: Path) -> None:
    config = config_in(tmp_path)
    path, _ = files.write(config, "Mine", [])
    path.with_name("Loop.m3u").symlink_to("Loop.m3u")
    path.with_name("Gone.m3u").symlink_to("nothing")
    assert files.list_playlists(config) == [("Mine", path)]


def test_the_file_of_a_name(tmp_path: Path) -> None:
    directory = tmp_path / "lists"
    directory.mkdir()
    (directory / "Old.m3u8").touch()
    (directory / "Both.m3u").touch()
    (directory / "Both.m3u8").touch()
    config = config_in(tmp_path, generated=frozenset({directory / "Smart.m3u"}))

    def name(text: str) -> str:
        return files.file_of(config, text).name

    assert name("New") == "New.m3u"
    assert name("New.m3u8") == "New.m3u"
    assert name("Old") == name("Old.m3u") == "Old.m3u8"
    assert name("Both") == "Both.m3u"
    assert name("Both.m3u8") == "Both.m3u8"
    assert name("Dr. No") == "Dr. No.m3u"
    for wrong in ["", "  ", ".m3u", "a/b", "../a", ".hidden", "a\tb", "Smart"]:
        with pytest.raises(PlaylistError):
            name(wrong)


def test_a_playlist_is_not_replaced_unasked(tmp_path: Path) -> None:
    config = config_in(tmp_path)
    path, _ = files.write(config, "Mine", [(b"/one.flac", False)])
    before = path.read_bytes()
    with pytest.raises(PlaylistExists, match="“Mine”"):
        files.write(config, "Mine", [])
    assert path.read_bytes() == before
    # Into the file a link is to.
    link = path.with_name("Link.m3u")
    link.symlink_to(path)
    files.replace(config, link, [(b"/two.flac", True)])
    assert link.is_symlink()
    assert entries(config, path) == [Row(b"/two.flac", True)]
    with pytest.raises(PlaylistError, match="can't be saved: File name too long"):
        files.write(config, "a" * 300, [])
    path.unlink()
    link.unlink()
    path.parent.rmdir()
    path.parent.touch()
    with pytest.raises(PlaylistError, match="can't be saved"):
        files.write(config, "Mine", [])


# Through the library service

type Test = Callable[[LibraryService, Collection], Awaitable[None]]


def run(main: Test) -> None:
    async def with_library() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        service = LibraryService(inbox, read_config())
        try:
            await service.open()
            await main(service, await service.collection())
        finally:
            service.close()
            inbox.close()

    asyncio.run(with_library())


WRITABLE = "roquette:\n  library:\n    writable: yes\n"


def test_saved_playlists(library: Library, beets_dir: Path) -> None:
    enable(beets_dir, "playlist")
    add_config(beets_dir, WRITABLE + "playlist:\n  playlist_dir: lists\n")
    items = library.items
    wall = [items[n] for n in ("Hey You", "Is There Anybody Out There?")]
    ids = [items["Something"], *wall, items["Something"], items["Xtal"]]

    async def main(service: LibraryService, collection: Collection) -> None:
        paths = {i.id: i.path for i in await service.playlist_items(ids)}
        flags = [True, False, True, False, False]
        saved = [(paths[i], pin) for i, pin in zip(ids, flags, strict=True)]
        path, left_out = await service.save_playlist("Mine", saved)
        assert left_out == 0
        assert await service.playlists() == [("Mine", path)]
        contents = await service.saved_playlist(path, collection)
        assert there(contents) == (ids, flags, 0)
        # What beets' plugin finds.
        found = sorted(await service.query("playlist:Mine"))
        assert found == (sorted(set(ids)) if PLAYLIST_QUERY else [])
        with pytest.raises(PlaylistExists):
            await service.save_playlist("Mine", saved)
        await service.replace_playlist(path, saved[:1])
        contents = await service.saved_playlist(path, collection)
        assert there(contents) == (ids[:1], [True], 0)
        # Without the pins: a whole medium has them.
        lines = [os.fsdecode(p) for p, _ in saved] + ["/gone.flac", "gone.flac"]
        path.write_text("\n".join(lines))
        contents = await service.saved_playlist(path, collection)
        assert there(contents) == (ids, [False, True, True, False, False], 2)
        # Those are entries too, each its own.
        gone = contents.entries[-2:]
        names = [Path(os.fsdecode(entry.item.path)).name for entry in gone]
        assert names == ["gone.flac"] * 2 and gone[0].item.id != gone[1].item.id
        # One that isn't pinned is the best version, as it would play.
        first, second, best = ids[0], wall[0], ids[-1]
        versions: dict[int, tuple[int, ...]] = {i: (best, i) for i in (first, second)}
        better = replace(collection, versions=versions)
        contents = await service.saved_playlist(path, better)
        assert there(contents)[0] == [best, *wall, best, best]
        path.write_text("")
        assert (await service.saved_playlist(path, collection)).entries == []

    run(main)


def test_a_playlist_read_again_keeps_its_entries() -> None:
    def entry(item_id: int, path: bytes = b"", *, pinned: bool = False) -> Entry:
        return Entry(PlaylistItem(item_id, 0, 0, 0, path), pinned)

    before = [entry(1), entry(2), entry(1), entry(-4, b"/a"), entry(-5, b"/b")]
    # 3 is new, one of the two of 1 and /a are gone.
    now = [entry(2, pinned=True), entry(3), entry(1, b"/moved"), entry(-4, b"/b")]
    kept = keep_entries(before, now)
    assert kept == [before[1], now[1], before[0], before[4]]
    assert before[1].pinned and before[0].item.path == b"/moved"
    assert before[4].item.id == -4


def beet(beets_dir: Path, *args: str) -> str:
    return subprocess.run(
        [sys.executable, "-m", "beets", *args],
        env=os.environ | {"BEETSDIR": str(beets_dir)},
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def test_beets_keeps_the_files_current(library: Library, beets_dir: Path) -> None:
    """With the plugin's `auto`: of a track that `beet` moves the path is
    changed, that of a file that's gone is taken out; the others keep
    their pins."""
    enable(beets_dir, "playlist")
    add_config(beets_dir, WRITABLE + "playlist:\n  playlist_dir: lists\n  auto: yes\n")
    ids = [library.items[n] for n in ("Something", "Hey You", "Xtal")]
    saved: list[Path] = []

    async def save(service: LibraryService, collection: Collection) -> None:
        paths = {i.id: i.path for i in await service.playlist_items(ids)}
        for path in paths.values():
            file = Path(os.fsdecode(path))
            file.parent.mkdir(parents=True, exist_ok=True)
            file.touch()
        entries = [
            (paths[i], pin) for i, pin in zip(ids, (True, False, True), strict=True)
        ]
        saved.append((await service.save_playlist("Mine", entries)).path)

    run(save)
    listed = beet(beets_dir, "ls", "-f", "$title", "playlist:Mine")
    found = ["Hey You", "Something", "Xtal"] if PLAYLIST_QUERY else []
    assert sorted(listed.splitlines()) == found
    before = saved[0].read_bytes()
    beet(beets_dir, "move", "title:=~hey you")
    # `beet remove --delete` tells the plugin before the file is gone, so
    # it stays in the playlist.
    (library.music / "Something.flac").unlink()
    beet(beets_dir, "remove", "--force", "title:=~something")
    assert saved[0].read_bytes() != before

    async def read(service: LibraryService, collection: Collection) -> None:
        contents = await service.saved_playlist(saved[0], collection)
        assert there(contents) == (ids[1:], [False, True], 0)

    run(read)


def test_nothing_is_saved_unless_the_library_is_writable(
    library: Library, beets_dir: Path
) -> None:
    add_config(beets_dir, "playlist:\n  playlist_dir: lists\n")

    async def main(service: LibraryService, collection: Collection) -> None:
        with pytest.raises(ReadOnlyError, match="writable"):
            service.save_playlist("Mine", [])
        assert not (beets_dir / "lists").exists()

    run(main)


SMART: list[dict[str, Any]] = [
    {"name": "a", "query": "floyd year-"},
    {"name": "b", "query": ["title:something", "beatles title+", "title::^H"]},
    {"name": "c", "album_query": "year+"},
    {
        "name": "d",
        "query": "title:hey",
        "album_query": ["albumtype:compilation", "albumartist:pink floyd year- album+"],
    },
    {"name": "e"},
    {"name": "f", "query": "mood:happy"},
]


def test_smart_playlists_find_what_beets_finds(
    library: Library, beets_dir: Path
) -> None:
    from beetsplug.smartplaylist import SmartPlaylistPlugin

    writable = beets.library.Library(str(library.path), str(library.music))
    for name in ("Hey You", "Something"):
        item = writable.get_item(library.items[name])
        assert item is not None
        item["mood"] = "happy"
        item.store()
    parse = cast(Any, SmartPlaylistPlugin)._parse_one_query

    def as_tuple(value: Any) -> tuple[str, ...]:
        return (
            () if value is None else (value,) if isinstance(value, str) else (*value,)
        )

    async def main(service: LibraryService, collection: Collection) -> None:
        for smart in SMART:
            queries = [
                parse(SimpleNamespace(), smart, key, model)
                for key, model in (
                    ("query", beets.library.Item),
                    ("album_query", beets.library.Album),
                )
            ]
            expected = [
                item.id or 0
                for item in SmartPlaylistPlugin.get_playlist_items(writable, *queries)
            ]
            playlist = SmartPlaylist(
                "x", as_tuple(smart.get("query")), as_tuple(smart.get("album_query"))
            )
            found = await service.smart_playlist(playlist, collection)
            # The order of tracks with the same year is the collection's.
            assert sorted(there(found)[0]) == sorted(expected), smart
        titles = {item_id: name for name, item_id in library.items.items()}
        both = SmartPlaylist("x", ("title:hey", "title:hey"), ("abbey year+",))
        found = await service.smart_playlist(both, collection)
        assert [titles[i] for i in there(found)[0]] == [
            "Hey You",
            "Come Together",
            "Something",
            "Octopus's Garden",
        ]
        assert there(found)[1] == [False, True, True, True]
        with pytest.raises(QueryError):
            await service.smart_playlist(SmartPlaylist("x", ("year:abc",)), collection)
        with pytest.raises(Stopped):
            await service.smart_playlist(
                SmartPlaylist("x", ("mood:happy",)), collection, lambda: True
            )

    run(main)


def test_the_plugins_defaults_do_not_count(library: Library, beets_dir: Path) -> None:
    """The settings are read before the plugins add theirs (`playlist_dir:
    .`, wherever roquette was started)."""
    enable(beets_dir, "playlist, smartplaylist")
    settings = read_config()
    load_plugins()
    assert settings.playlists == PlaylistsConfig()
    assert issubclass(PlaylistExists, LibraryError)
