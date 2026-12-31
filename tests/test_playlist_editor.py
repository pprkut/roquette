# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The edits of a saved playlist, what's in its file after them, and
undoing them."""

import os
from pathlib import Path

import pytest

from roquette.library.index import PlaylistItem
from roquette.playlists import files
from roquette.playlists.config import PlaylistsConfig
from roquette.playlists.contents import Contents
from roquette.playlists.editor import STEPS, New, PlaylistEditor
from roquette.queue.playlist import Entry
from tests.test_playlists import config_in

TEXT = """#EXTM3U
#EXTINF:3,One
#ROQUETTE:pinned
one.flac
# Of a release that's there as a whole.
two.flac
gone.flac
#ROQUETTE:unpinned
three.flac
# end
"""


def item(number: int, name: str) -> PlaylistItem:
    return PlaylistItem(number, 0, 0, 0, name.encode())


@pytest.fixture
def config(tmp_path: Path) -> PlaylistsConfig:
    return config_in(tmp_path)


def read(config: PlaylistsConfig, text: str = TEXT) -> Contents:
    """As `saved_contents` does: two.flac is pinned without saying so."""
    assert config.directory is not None
    config.directory.mkdir(exist_ok=True)
    path = config.directory / "Mine.m3u"
    path.write_text(text)
    file = files.read(config, path)
    ids = {b"one.flac": 1, b"two.flac": 2, b"three.flac": 3, b"new.flac": 4}
    entries = []
    for number, row in enumerate(file.rows, 1):
        name = os.path.basename(row.path)  # noqa: PTH119 -- bytes
        found = PlaylistItem(ids.get(name, -number), 0, 0, 0, name)
        entries.append(Entry(found, row.pinned if row.pinned is not None else True))
    return Contents(entries, file)


def names(editor: PlaylistEditor) -> list[str]:
    return [entry.item.path.decode() for entry in editor.entries]


def new(config: PlaylistsConfig, name: str, number: int, *, pinned: bool) -> New:
    assert config.base is not None
    row = files.new_row(config, os.fsencode(config.base / name), pinned)
    assert row is not None
    return New(item(number, name), row)


def test_what_the_file_has_after_an_edit(config: PlaylistsConfig) -> None:
    editor = PlaylistEditor(read(config))
    assert editor.data.decode() == TEXT
    assert not editor.can_undo and not editor.undo() and not editor.redo()
    # The others keep their comments; the pin that wasn't said is, now.
    assert editor.remove([0])
    kept = TEXT.replace("#EXTINF:3,One\n#ROQUETTE:pinned\none.flac\n", "")
    kept = kept.replace("two.flac", "#ROQUETTE:pinned\ntwo.flac")
    assert editor.data.decode() == kept
    # Undone, the file is what it was.
    assert editor.can_undo and editor.undo()
    assert editor.data.decode() == TEXT
    assert editor.can_redo and editor.redo()
    assert editor.data.decode() == kept
    contents = editor.contents
    assert contents.file is not None and contents.file.data.decode() == kept
    assert contents.entries == editor.entries
    assert len(contents.file.rows) == 3


def test_moving_copying_and_adding(config: PlaylistsConfig) -> None:
    editor = PlaylistEditor(read(config))
    one, two, gone, three = editor.entries
    # As the live playlist does: before the entry there.
    assert editor.move([0, 2], 4)
    assert editor.entries == [two, three, one, gone]
    assert editor.move([3, 1], 0)
    assert editor.entries == [three, gone, two, one]
    # Where they are already.
    assert not editor.move([1], 1) and not editor.move([1], 2)
    assert not editor.remove([])
    assert editor.copy([0], 4)
    assert names(editor)[-1] == "three.flac" and editor.entries[-1] is not three
    added = [
        new(config, "new.flac", 4, pinned=True),
        new(config, "x.flac", 5, pinned=False),
    ]
    assert editor.insert(added, gone)
    assert not editor.insert([], gone)
    assert editor.insert(added[:1], Entry(item(9, "not there")))
    assert [entry.item.id for entry in editor.entries] == [3, 4, 5, -3, 2, 1, 3, 4]
    assert [entry.pinned for entry in editor.entries[1:3]] == [True, False]
    end = "#ROQUETTE:pinned\nnew.flac\n# end\n"
    assert editor.data.decode().endswith(end)
    while editor.undo():
        pass
    assert editor.entries == [one, two, gone, three]
    assert editor.data.decode() == TEXT


def test_an_entry_s_version(config: PlaylistsConfig) -> None:
    editor = PlaylistEditor(read(config))
    three = editor.entries[3]
    other = new(config, "new.flac", 4, pinned=True)
    assert editor.pin(three, other)
    assert (three.item.id, three.pinned) == (4, True)
    assert "#ROQUETTE:pinned\nnew.flac\n# end" in editor.data.decode()
    # It plays the best one, the file keeps its line.
    assert editor.unpin({three: item(3, "three.flac")})
    assert (three.item.id, three.pinned) == (3, False)
    assert "#ROQUETTE:unpinned\nnew.flac\n# end" in editor.data.decode()
    assert editor.undo()
    assert (three.item.id, three.pinned) == (4, True)
    # A new edit: what was undone can't be done again.
    assert editor.remove([0]) and not editor.can_redo
    assert editor.undo() and editor.undo()
    assert (three.item.id, three.pinned) == (3, False)
    assert editor.data.decode() == TEXT


def test_only_so_many_steps(config: PlaylistsConfig) -> None:
    editor = PlaylistEditor(read(config))
    for _ in range(STEPS + 5):
        editor.copy([0], 1)
    undone = 0
    while editor.undo():
        undone += 1
    assert undone == STEPS and len(editor.entries) == 4 + 5


def test_the_file_read_again(config: PlaylistsConfig) -> None:
    editor = PlaylistEditor(read(config))
    entries = editor.entries
    # The library has another path of one; nothing else changed.
    again = read(config)
    again.entries[0].item = item(1, "moved")
    assert editor.read_again(again)
    assert editor.entries == entries and entries[0].item.path == b"moved"
    assert not editor.can_undo and editor.data.decode() == TEXT
    editor.remove([0])
    assert editor.read_again(read(config, editor.data.decode()))
    assert editor.can_undo
    # Another program wrote it: from there on.
    text = TEXT.replace("gone.flac", "new.flac")
    assert not editor.read_again(read(config, text))
    assert not editor.can_undo and editor.data.decode() == text
    ids = [entry.item.id for entry in editor.entries]
    assert ids == [1, 2, 4, 3]
    assert editor.entries[1] is entries[1] and editor.entries[3] is entries[3]


def test_a_pin_the_file_does_not_say_changes(config: PlaylistsConfig) -> None:
    """The library changed: the release isn't there as a whole any more."""
    editor = PlaylistEditor(read(config))
    again = read(config)
    again.entries[1].pinned = False
    # That one is there now.
    again.entries[2].item, again.entries[2].pinned = item(5, "gone.flac"), True
    assert editor.read_again(again)
    assert editor.data.decode() == TEXT
    editor.remove([0])
    lines = editor.data.decode().splitlines()
    assert lines[lines.index("two.flac") - 1] == "#ROQUETTE:unpinned"
    assert lines[lines.index("gone.flac") - 1] == "#ROQUETTE:pinned"
    assert [entry.pinned for entry in editor.entries] == [False, True, False]


def test_a_pin_that_is_new_after_an_edit(config: PlaylistsConfig) -> None:
    """The file doesn't have it before the next edit, and is still the one
    that was edited."""
    editor = PlaylistEditor(read(config))
    editor.remove([0])
    text = editor.data
    for _ in range(2):
        again = read(config, text.decode())
        # It's in the library now.
        again.entries[1].item = item(5, "gone.flac")
        assert editor.read_again(again)
        assert editor.data == text and editor.can_undo
    editor.remove([0])
    lines = editor.data.decode().splitlines()
    assert lines[lines.index("gone.flac") - 1] == "#ROQUETTE:pinned"
