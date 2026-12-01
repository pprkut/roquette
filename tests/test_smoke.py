# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""roquette starts, shows its window, plays and scrolls each module.

Needs a display: `just test-display` runs these under Xvfb, as CI does
for pull requests, master, weekly and on demand. Without one they're
skipped. roquette runs as it's started, in a process of its own, on the
test library with its files (`tests.playable`), playing into a fakesink
that keeps time, and scrolling a module from top to bottom
(`--autoscroll`), after which it quits.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.playable import playable_library

pytestmark = [
    pytest.mark.display,
    pytest.mark.skipif(
        not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
        reason="no display (just test-display runs these under Xvfb)",
    ),
]

REPOSITORY = Path(__file__).resolve().parent.parent

# The test library is 16 tracks in 6 releases: shown 50 times over, the
# views have something to scroll.
SCALE = 50


@pytest.fixture(scope="module")
def beets_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return playable_library(tmp_path_factory.mktemp("playable"))


def roquette(
    beets_dir: Path, home: Path, renderer: str, *args: str
) -> subprocess.CompletedProcess[str]:
    env = {
        **os.environ,
        "BEETSDIR": str(beets_dir),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_CACHE_HOME": str(home / "cache"),
        "SLINT_BACKEND": f"winit-{renderer}",
    }
    return subprocess.run(
        [sys.executable, "-m", "roquette", "--measure", *args],
        cwd=REPOSITORY,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def problems(stderr: str) -> list[str]:
    """Lines of the output that say something went wrong: an exception
    in a callback doesn't stop roquette, Slint prints it."""
    return [
        line
        for line in stderr.splitlines()
        if "Traceback" in line
        or ("Error" in line and "xdg desktop settings" not in line)
        or "can't play" in line
    ]


@pytest.mark.parametrize("renderer", ["software", "femtovg"])
@pytest.mark.parametrize("module", ["tree", "covers"])
def test_start_play_and_scroll(
    beets_dir: Path, tmp_path: Path, renderer: str, module: str
) -> None:
    result = roquette(
        beets_dir,
        tmp_path,
        renderer,
        "--play",
        "album:Wall",
        "--audio-sink",
        "fakesink sync=true",
        "--scale",
        str(SCALE),
        "--autoscroll",
        module,
        "--autoscroll-speed",
        "4000",
        "--autoscroll-settle",
        "2",
    )
    output = result.stderr
    assert result.returncode == 0, output
    for mark in [
        "window created",
        "library loaded (16 tracks, 6 releases)",
        "audio sink: fakesink",
        "playing track 1 of 4",
        f"autoscroll started ({module}",
        "autoscroll over",
    ]:
        assert mark in output, output
    assert problems(output) == [], output
    # The live playlist is kept.
    assert (tmp_path / "state" / "roquette" / "playlist.m3u8").is_file()


@pytest.mark.parametrize("renderer", ["software", "femtovg"])
def test_scroll_the_playlist(beets_dir: Path, tmp_path: Path, renderer: str) -> None:
    """The live playlist restored with the library in it 50 times over,
    its pane scrolled."""
    import beets.library

    library = beets.library.Library(str(beets_dir / "library.db"))
    lines = ["#EXTM3U"]
    for item in library.items():
        lines += [f"#ROQUETTE:item={item.id}", os.fsdecode(item.path)]
    entries = (len(lines) - 1) // 2
    saved = tmp_path / "state" / "roquette" / "playlist.m3u8"
    saved.parent.mkdir(parents=True)
    saved.write_text("\n".join([lines[0], *lines[1:] * SCALE]) + "\n")
    library._close()
    result = roquette(
        beets_dir,
        tmp_path,
        renderer,
        "--audio-sink",
        "fakesink",
        "--autoscroll",
        "playlist",
        "--autoscroll-speed",
        "4000",
        "--autoscroll-settle",
        "1",
    )
    output = result.stderr
    assert result.returncode == 0, output
    assert "autoscroll over; playlist rows read:" in output, output
    assert f"of {entries * SCALE}," in output, output
    assert problems(output) == [], output
