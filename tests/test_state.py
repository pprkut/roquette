# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The UI state file."""

import asyncio
import json
import re
from pathlib import Path

import pytest

from roquette.settings import state
from roquette.settings.state import StateFile, UiState
from roquette.threads import Inbox


def test_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "state" / "state.json"
    saved = UiState(0.5, "playlist", "releases", "browse", 1000.0, 700.5, 200.0, 300.0)
    state.write(path, saved)
    assert state.read(path) == saved
    # The window's size isn't known until it was shown.
    state.write(path, UiState())
    assert "window_width" not in json.loads(path.read_text())
    assert state.read(path) == UiState()


def test_defaults(tmp_path: Path) -> None:
    assert state.read(tmp_path / "none.json") == UiState()
    defaults = UiState()
    assert (defaults.volume, defaults.repeat, defaults.shuffle) == (1.0, "off", "off")


def test_values_that_cant_be_used(caplog: pytest.LogCaptureFixture) -> None:
    """They're the defaults; the rest counts."""
    data = {
        "volume": -1,
        "repeat": "album",
        "shuffle": "releases",
        "module": None,
        "window_width": 900,
        "window_height": True,
        "navigation_width": float("nan"),
        "playlist_width": "wide",
        "from_a_later_version": 1,
    }
    assert state.from_json(data) == UiState(
        shuffle="releases", window_width=900.0, window_height=None
    )
    assert "the UI state's volume isn't usable: -1" in caplog.text
    assert "playlist_width isn't usable: 'wide'" in caplog.text
    assert state.from_json({"volume": 0}).volume == 0.0
    assert state.from_json({"volume": False}).volume == 1.0
    # Sizes are held in.
    assert state.from_json(
        {
            "window_width": 10,
            "window_height": 50_000,
            "navigation_width": 1,
            "playlist_width": 5000,
        }
    ) == UiState(
        window_width=200.0,
        window_height=20_000.0,
        navigation_width=100.0,
        playlist_width=700.0,
    )
    assert state.from_json([1, 2]) == UiState()


def test_a_module_there_was() -> None:
    """Browse has taken the place of Covers."""
    assert state.from_json({"module": "covers"}) == UiState(module="browse")


@pytest.mark.parametrize("content", [b"{", b"\xff\xfe", b"[]"])
def test_a_file_that_cant_be_read(
    tmp_path: Path, content: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "state.json"
    path.write_bytes(content)
    assert state.read(path) == UiState()
    assert "UI state" in caplog.text


def test_only_changes_are_written(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    saved = UiState(volume=0.5)

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        file = StateFile(path, inbox, saved, delay=0.0)
        file.changed(UiState(volume=0.5))
        await asyncio.sleep(0.05)
        assert not path.exists()
        file.changed(UiState(volume=0.25))
        file.delay = 10
        file.changed(UiState(volume=0.125))
        file.close()
        inbox.close()

    asyncio.run(main())
    assert state.read(path) == UiState(volume=0.125)


def test_written_as_it_closes(tmp_path: Path) -> None:
    """The last change, given as it closes after the event loop ended."""
    path = tmp_path / "state.json"
    saved = UiState(volume=0.5)

    async def make() -> tuple[StateFile, Inbox]:
        inbox = Inbox(asyncio.get_running_loop())
        return StateFile(path, inbox, saved), inbox

    file, inbox = asyncio.run(make())
    file.close(saved)
    inbox.close()
    assert not path.exists()
    file, inbox = asyncio.run(make())
    file.close(UiState(volume=0.25))
    inbox.close()
    assert state.read(path) == UiState(volume=0.25)


def test_pane_limits_are_the_splitters() -> None:
    slint = (Path(state.__file__).parents[1] / "ui" / "main_window.slint").read_text(
        encoding="utf-8"
    )
    found = re.findall(
        r"size <=> root\.(nav|playlist)-width;\s*"
        r"min-size: (\d+)px;\s*max-size: (\d+)px;",
        slint,
    )
    names = {"nav": "navigation_width", "playlist": "playlist_width"}
    assert len(found) == 4
    for pane, low, high in found:
        assert state._LIMITS[names[pane]] == (float(low), float(high))


def test_a_failed_write_is_tried_again_as_it_closes(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "state.json"
    saved, changed = UiState(), UiState(volume=0.25)

    async def main() -> None:
        inbox = Inbox(asyncio.get_running_loop())
        file = StateFile(path, inbox, saved, delay=0.0)
        # A directory where the file goes: it can't be written.
        path.mkdir()
        file.changed(changed)
        async with asyncio.timeout(5):
            while "couldn't save the UI state" not in caplog.text:
                await asyncio.sleep(0.01)
        path.rmdir()
        file.close(changed)
        inbox.close()

    asyncio.run(main())
    assert state.read(path) == changed
