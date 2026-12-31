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

import asyncio
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from roquette import __version__
from tests.conftest import RELEASES, SINGLETONS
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
    directory = playable_library(tmp_path_factory.mktemp("playable"))
    with (directory / "config.yaml").open("a", encoding="utf-8") as config:
        config.write("playlist:\n  playlist_dir: lists\n")
    lists = directory / "lists"
    lists.mkdir()
    # Everything, for the module to scroll through.
    names = [name for release in RELEASES for name, *_ in release.tracks]
    names += [name for name, _ in SINGLETONS]
    (lists / "All.m3u").write_text(
        "".join(f"{name}.flac\n" for name in names), encoding="utf-8"
    )
    return directory


def environment(beets_dir: Path, home: Path, renderer: str) -> dict[str, str]:
    """Without the session bus (on the desktop): MPRIS clients there
    don't hear of these Roquettes."""
    environ = dict(os.environ)
    environ.pop("DBUS_SESSION_BUS_ADDRESS", None)
    return {
        **environ,
        "BEETSDIR": str(beets_dir),
        "XDG_STATE_HOME": str(home / "state"),
        "XDG_CACHE_HOME": str(home / "cache"),
        "XDG_RUNTIME_DIR": str(home / "run"),
        "SLINT_BACKEND": f"winit-{renderer}",
    }


def roquette(
    beets_dir: Path, home: Path, renderer: str, *args: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "roquette", "--measure", *args],
        cwd=REPOSITORY,
        env=environment(beets_dir, home, renderer),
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
@pytest.mark.parametrize("module", ["tree", "browse", "playlists"])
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
    # A row for each entry, and the headers of the releases.
    rows = re.search(r"\(0 empty\) of (\d+),", output)
    assert rows is not None and int(rows[1]) > entries * SCALE, output
    assert problems(output) == [], output


# Starts roquette, opens the About dialog, and quits.
OPEN_ABOUT = """
import sys
from datetime import timedelta
import slint
from roquette.__main__ import main
from roquette.ui import window as ui

show = ui.MainWindow.show
def show_and_open(self):
    show(self)
    def open_about():
        self.window.open_about()
        print("shown:", self.window.about_shown)
        print(self.window.version, self.window.about_details)
        slint.Timer.single_shot(timedelta(seconds=1), slint.quit_event_loop)
    slint.Timer.single_shot(timedelta(seconds=1), open_about)
ui.MainWindow.show = show_and_open

sys.exit(main(sys.argv[1:]))
"""


def test_about(beets_dir: Path, tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", OPEN_ABOUT, "--audio-sink", "fakesink"],
        cwd=REPOSITORY,
        env=environment(beets_dir, tmp_path, "software"),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "shown: True" in result.stdout
    assert f"{__version__} beets " in result.stdout
    assert problems(result.stderr) == [], result.stderr


# Starts roquette, and says when Play/Pause is called.
SAY_PLAY_PAUSE = """
import sys
from roquette.__main__ import main
from roquette.ui.transport import TransportControls

TransportControls._play_pause = lambda self: print("play/pause", flush=True)
sys.exit(main(sys.argv[1:]))
"""


def xdotool(*args: str) -> str:
    return subprocess.run(
        ["xdotool", *args], capture_output=True, text=True, check=True, timeout=20
    ).stdout


def test_space_plays_and_pauses(beets_dir: Path, tmp_path: Path) -> None:
    if shutil.which("xdotool") is None or not os.environ.get("DISPLAY"):
        pytest.skip("needs xdotool and X11")
    # It would type into whatever window has the focus.
    active = subprocess.run(["xdotool", "getactivewindow"], capture_output=True)
    if active.returncode == 0:
        pytest.skip("a window manager runs: not a display of its own")
    output = tmp_path / "output"
    environ = environment(beets_dir, tmp_path, "software")
    environ.pop("WAYLAND_DISPLAY", None)
    with output.open("w") as file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                SAY_PLAY_PAUSE,
                "--measure",
                "--module",
                "tree",
                "--audio-sink",
                "fakesink",
            ],
            cwd=REPOSITORY,
            env=environ,
            stdout=file,
            stderr=subprocess.STDOUT,
        )

    def wait_for(text: str, count: int = 1) -> None:
        deadline = time.monotonic() + 30
        while output.read_text().count(text) < count:
            assert process.poll() is None, output.read_text()
            assert time.monotonic() < deadline, output.read_text()
            time.sleep(0.05)

    def press(*keys: str, presses: int) -> None:
        """Press the keys; Play/Pause has been called `presses` times then."""
        xdotool("key", "--delay", "50", *keys)
        wait_for("play/pause", presses)
        time.sleep(0.3)
        assert output.read_text().count("play/pause") == presses

    try:
        wait_for("library loaded")
        window = xdotool(
            "search", "--sync", "--onlyvisible", "--name", "^Roquette$"
        ).split()[0]
        xdotool("windowfocus", "--sync", window)
        # In the tree, which has the focus.
        press("space", presses=1)
        press("ctrl+space", "shift+space", "alt+space", presses=1)
        # In the search field it's a space; down goes to the tree again.
        xdotool("mousemove", "700", "22", "click", "1")
        press("a", "space", "b", presses=1)
        press("Down", "space", presses=2)
        # In the live playlist.
        xdotool("mousemove", "170", "500", "click", "1")
        press("space", presses=3)
        # Held down.
        xdotool("keydown", "space")
        time.sleep(1.2)
        xdotool("keyup", "space")
        press("Down", presses=4)
    finally:
        process.terminate()
        process.wait(timeout=20)
    assert problems(output.read_text()) == []


# Starts roquette with skips counted after half a second, and
# says which track starts.
SAY_STARTED = """
import sys
from roquette.__main__ import main
from roquette.queue import statistics

statistics.SKIP_AFTER = 0.5
started = statistics.PlayTracker.started
def say(self, source, track, length):
    print("started", track, flush=True)
    started(self, source, track, length)
statistics.PlayTracker.started = say
sys.exit(main(sys.argv[1:]))
"""


def test_rating_and_counting(tmp_path: Path) -> None:
    """Rated with the stars, in the transport bar and in the playlist,
    a play and a skip counted: all of it in the beets library."""
    if shutil.which("xdotool") is None or not os.environ.get("DISPLAY"):
        pytest.skip("needs xdotool and X11")
    active = subprocess.run(["xdotool", "getactivewindow"], capture_output=True)
    if active.returncode == 0:
        pytest.skip("a window manager runs: not a display of its own")
    beets_dir = playable_library(tmp_path / "playable")
    with (beets_dir / "config.yaml").open("a", encoding="utf-8") as config:
        config.write("roquette:\n  library:\n    writable: yes\n")
    output = tmp_path / "output"
    environ = environment(beets_dir, tmp_path, "software")
    environ.pop("WAYLAND_DISPLAY", None)
    with output.open("w") as file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                SAY_STARTED,
                "--play",
                "album:Wall",
                "--audio-sink",
                "fakesink sync=true",
            ],
            cwd=REPOSITORY,
            env=environ,
            stdout=file,
            stderr=subprocess.STDOUT,
        )

    def stored(field: str) -> dict[str, str]:
        connection = sqlite3.connect(
            f"{(beets_dir / 'library.db').as_uri()}?mode=ro", uri=True
        )
        try:
            return dict(
                connection.execute(
                    "SELECT title, value FROM item_attributes"
                    " JOIN items ON items.id = entity_id WHERE key = ?",
                    (field,),
                ).fetchall()
            )
        finally:
            connection.close()

    def wait_until(true: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 30
        while not true():
            assert process.poll() is None, output.read_text()
            assert time.monotonic() < deadline, output.read_text()
            time.sleep(0.05)

    def click(x: int, y: int, button: str = "1", clicks: int = 1) -> None:
        xdotool("mousemove", str(x), str(y))
        time.sleep(0.2)
        xdotool("click", "--repeat", str(clicks), "--delay", "80", button)
        time.sleep(0.2)

    try:
        wait_until(lambda: "started" in output.read_text())
        window = xdotool("search", "--onlyvisible", "--name", "^Roquette$").split()[0]
        shell = xdotool("getwindowgeometry", "--shell", window)
        height = int(dict(p.split("=") for p in shell.split())["HEIGHT"])
        # The right half of the fourth star, at 68 + 3 * 15 px.
        click(68 + 3 * 15 + 11, height - 15)
        wait_until(lambda: stored("fmps_rating") == {"In the Flesh?": "0.8"})
        wait_until(lambda: stored("play_count") == {"In the Flesh?": "1"})
        # The right half of the third star in the playlist's rows, and of
        # the fifth in the second track's, below the release's header and
        # the first track.
        star = 340 - 16 - 5 * 13 + 2 * 13 + 10
        rated = {"In the Flesh?": "0.8", "The Thin Ice": "1.0"}
        click(star + 2 * 13, 26 + 2 * 42 + 29)
        wait_until(lambda: stored("fmps_rating") == rated)
        # The third track's.
        click(star, 26 + 3 * 42 + 29)
        rated["Hey You"] = "0.6"
        wait_until(lambda: stored("fmps_rating") == rated)
        # Next: the first track was played, so only the second is skipped.
        click(426, height - 32)
        wait_until(lambda: output.read_text().count("started") == 2)
        time.sleep(0.6)
        click(426, height - 32)
        wait_until(lambda: stored("skip_count") == {"The Thin Ice": "1"})
        assert stored("play_count") == {"In the Flesh?": "1"}
        # In the fourth's, a double-click is one click; another one later
        # clears the rating.
        click(star, 26 + 4 * 42 + 29, clicks=2)
        both = rated | {"Is There Anybody Out There?": "0.6"}
        wait_until(lambda: stored("fmps_rating") == both)
        time.sleep(0.8)
        assert stored("fmps_rating") == both
        click(star, 26 + 4 * 42 + 29)
        wait_until(lambda: stored("fmps_rating") == rated)
    finally:
        process.terminate()
        process.wait(timeout=20)
    assert problems(output.read_text()) == []


def test_saving_the_playlist(tmp_path: Path) -> None:
    """The live playlist saved from its menu, under the name typed, and
    over the same one again once that's confirmed; its track added to it
    from the track's menu, and that edited."""
    if shutil.which("xdotool") is None or not os.environ.get("DISPLAY"):
        pytest.skip("needs xdotool and X11")
    active = subprocess.run(["xdotool", "getactivewindow"], capture_output=True)
    if active.returncode == 0:
        pytest.skip("a window manager runs: not a display of its own")
    beets_dir = playable_library(tmp_path / "playable")
    with (beets_dir / "config.yaml").open("a", encoding="utf-8") as config:
        config.write("roquette:\n  library:\n    writable: yes\n")
        config.write("playlist:\n  playlist_dir: lists\n")
    output = tmp_path / "output"
    environ = environment(beets_dir, tmp_path, "software")
    environ.pop("WAYLAND_DISPLAY", None)
    with output.open("w") as file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                SAY_STARTED,
                "--play",
                "title:hey",
                "--audio-sink",
                "fakesink sync=true",
            ],
            cwd=REPOSITORY,
            env=environ,
            stdout=file,
            stderr=subprocess.STDOUT,
        )

    def wait_until(true: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 30
        while not true():
            assert process.poll() is None, output.read_text()
            assert time.monotonic() < deadline, output.read_text()
            time.sleep(0.05)

    def click(x: int, y: int, button: str = "1") -> None:
        xdotool("mousemove", str(x), str(y))
        time.sleep(0.2)
        xdotool("click", button)
        time.sleep(0.5)

    saved = beets_dir / "lists" / "Mine.m3u"
    text = "#EXTM3U\n#ROQUETTE:unpinned\nHey You.flac\n"

    def save() -> None:
        # Below the last row; "Save Playlist…" is the menu's second entry.
        click(170, 400, "3")
        click(210, 400 + 52)
        xdotool("type", "--delay", "50", "Mine")
        xdotool("key", "Return")

    try:
        wait_until(lambda: "started" in output.read_text())
        window = xdotool("search", "--onlyvisible", "--name", "^Roquette$").split()[0]
        xdotool("windowfocus", "--sync", window)
        shell = xdotool("getwindowgeometry", "--shell", window)
        size = dict(p.split("=") for p in shell.split())
        width, height = int(size["WIDTH"]), int(size["HEIGHT"])
        save()
        wait_until(saved.is_file)
        assert saved.read_text() == text
        saved.write_text("")
        save()
        time.sleep(0.5)
        assert saved.read_text() == ""
        # "Replace", at the bottom right of the module: beside "Cancel",
        # left of the navigation, above the transport bar.
        click(width - 163 - 6 - 100, height - 64 - 22)
        wait_until(lambda: saved.read_text() == text)
        # "Add to Playlist" is the track's third entry, the playlist saved
        # the first one beside it.
        click(170, 26 + 21, "3")
        xdotool("mousemove", "210", str(26 + 21 + 84))
        time.sleep(1.0)
        xdotool("mousemove", "480", str(26 + 21 + 84 + 4))
        time.sleep(0.2)
        xdotool("click", "1")
        added = text + text.removeprefix("#EXTM3U\n")
        wait_until(lambda: saved.read_text() == added)
        # "Edit", the last button above its tracks, which are right of the
        # tree then, below their release: the first removed, and back again.
        time.sleep(1.0)
        click(890, 119)
        click(850, 125 + 42)
        xdotool("key", "Delete")
        wait_until(lambda: saved.read_text() == text)
        xdotool("key", "ctrl+z")
        wait_until(lambda: saved.read_text() == added)
        # Caps Lock doesn't turn undoing and redoing around.
        xdotool("key", "Caps_Lock")
        for redo in ("ctrl+shift+z", "ctrl+y"):
            xdotool("key", redo)
            wait_until(lambda: saved.read_text() == text)
            xdotool("key", "ctrl+z")
            wait_until(lambda: saved.read_text() == added)
    finally:
        process.terminate()
        process.wait(timeout=20)
    assert problems(output.read_text()) == []


def test_picking_a_version(tmp_path: Path) -> None:
    """The versions of a track shown below it, and one picked, which is
    saved, or played from its menu; not while it plays. And the menu below
    the last row."""
    if shutil.which("xdotool") is None or not os.environ.get("DISPLAY"):
        pytest.skip("needs xdotool and X11")
    active = subprocess.run(["xdotool", "getactivewindow"], capture_output=True)
    if active.returncode == 0:
        pytest.skip("a window manager runs: not a display of its own")
    beets_dir = playable_library(tmp_path / "playable")
    # Only a play that's counted says that it started.
    with (beets_dir / "config.yaml").open("a", encoding="utf-8") as config:
        config.write("roquette:\n  library:\n    writable: yes\n")
    connection = sqlite3.connect(beets_dir / "library.db")
    items = dict(connection.execute("SELECT title, id FROM items").fetchall())
    connection.close()
    saved = tmp_path / "state" / "roquette" / "playlist.m3u8"
    saved.parent.mkdir(parents=True)
    # Saved with the MP3 by a Roquette without versions.
    names = ("single", "album", "hits")
    single, album, hits = (items[f"Wish You Were Here ({name})"] for name in names)
    saved.write_text(f"#EXTM3U\n#ROQUETTE:item={hits}\n/gone.mp3\n")
    output = tmp_path / "output"
    environ = environment(beets_dir, tmp_path, "software")
    environ.pop("WAYLAND_DISPLAY", None)
    with output.open("w") as file:
        process = subprocess.Popen(
            [sys.executable, "-c", SAY_STARTED, "--audio-sink", "fakesink sync=true"],
            cwd=REPOSITORY,
            env=environ,
            stdout=file,
            stderr=subprocess.STDOUT,
        )

    def wait_until(text: str, path: Path) -> None:
        deadline = time.monotonic() + 30
        while text not in path.read_text():
            assert process.poll() is None, output.read_text()
            assert time.monotonic() < deadline, path.read_text()
            time.sleep(0.05)

    def click(x: int, y: int, button: str = "1") -> None:
        xdotool("mousemove", str(x), str(y))
        time.sleep(0.2)
        xdotool("click", button)
        time.sleep(0.2)

    def choose(x: int, y: int, item: int) -> None:
        """The menu's item this far below its top, opened at x, y."""
        click(x, y, "3")
        click(x + 60, y + item)

    try:
        xdotool("search", "--sync", "--onlyvisible", "--name", "^Roquette$")
        time.sleep(2)
        # The triangle before the length; the versions are the rows below:
        # the single, the album, the hits.
        click(282, 26 + 14)
        click(170, 26 + 42 + 21)
        wait_until(f"item={single} pinned", saved)
        click(170, 26 + 2 * 42 + 21)
        wait_until(f"item={album} pinned", saved)
        # The first item of the single's menu is Play.
        choose(170, 26 + 42 + 21, 20)
        wait_until(f"started {single}", output)
        wait_until(f"item={single} pinned", saved)
        # It keeps its version while it plays.
        click(170, 26 + 3 * 42 + 21)
        choose(170, 26 + 3 * 42 + 21, 20)
        # That closed the menu, or this does.
        click(170, 26 + 14)
        time.sleep(1)
        assert output.read_text().count("started") == 1
        assert f"item={single} pinned" in saved.read_text()
        # Below the rows, the third and last item is Clear Playlist.
        choose(170, 26 + 5 * 42, 84)
        deadline = time.monotonic() + 30
        while "item=" in saved.read_text():
            assert time.monotonic() < deadline
            time.sleep(0.05)
    finally:
        process.terminate()
        process.wait(timeout=20)
    assert problems(output.read_text()) == []


# Starts roquette, and quits it with the button of the error it shows,
# once a moment has passed with the event loop running.
QUIT_THE_ERROR = """
import sys
from datetime import timedelta
import slint
from roquette.__main__ import main
from roquette.instance import socket_path
from roquette.ui import window as ui

def quit_soon(window, shown):
    def press():
        print("shown:", getattr(window, shown))
        print("next start on its own:", not socket_path().exists())
        window.quit()
    slint.Timer.single_shot(timedelta(seconds=1), press)

error_window = ui.error_window
def before_the_main_window(*args):
    window = error_window(*args)
    quit_soon(window, "message")
    return window
ui.error_window = before_the_main_window

show_startup_error = ui.MainWindow.show_startup_error
def in_the_main_window(self, message):
    show_startup_error(self, message)
    quit_soon(self.window, "startup_error")
ui.MainWindow.show_startup_error = in_the_main_window

sys.exit(main(sys.argv[1:]))
"""


@pytest.mark.parametrize(
    ("config", "args", "message"),
    [
        ("roquette: {ui: {renderer: qt}}", [], "In the beets config, roquette.ui"),
        ("library: nowhere.db", [], "There's no beets library at"),
        ("", ["--audio-sink", "nosuchsink"], "Playback can't be set up: "),
    ],
)
def test_a_failed_start_is_shown(
    beets_dir: Path, tmp_path: Path, config: str, args: list[str], message: str
) -> None:
    """In a window that stays until it's closed, and that the next start
    isn't handed over to; without a library, the live playlist saved is
    left as it was."""
    (tmp_path / "run").mkdir(mode=0o700)
    saved = tmp_path / "state" / "roquette" / "playlist.m3u8"
    saved.parent.mkdir(parents=True)
    saved.write_text("#EXTM3U\n/nowhere/a.flac\n")
    over = tmp_path / "over.yaml"
    over.write_text(config + "\n")
    result = subprocess.run(
        [sys.executable, "-c", QUIT_THE_ERROR, "--beets-config", str(over), *args],
        cwd=REPOSITORY,
        env=environment(beets_dir, tmp_path, "software"),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 1, result.stderr
    assert f"shown: {message}" in result.stdout, result.stdout + result.stderr
    assert "next start on its own: True" in result.stdout
    assert problems(result.stderr) == [], result.stderr
    if "library" in message or "config" in message:
        # Once the library is there, what it doesn't have is dropped.
        assert saved.read_text() == "#EXTM3U\n/nowhere/a.flac\n"


def test_a_second_start_hands_over(beets_dir: Path, tmp_path: Path) -> None:
    """Not measured, the first Roquette listens; a second start hands its
    --play over to it and ends."""
    env = environment(beets_dir, tmp_path, "software")
    (tmp_path / "run").mkdir(mode=0o700)
    first = subprocess.Popen(
        [sys.executable, "-m", "roquette", "--audio-sink", "fakesink sync=true"],
        cwd=REPOSITORY,
        env=env,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        socket = tmp_path / "run" / "roquette" / "instance"
        deadline = time.monotonic() + 30
        while not socket.exists() and first.poll() is None:
            assert time.monotonic() < deadline
            time.sleep(0.05)
        second = subprocess.run(
            [sys.executable, "-m", "roquette", "--play", "album:Wall", "--preamp", "1"],
            cwd=REPOSITORY,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert second.returncode == 0, second.stderr
        assert "Roquette is running already" in second.stderr
        assert "and plays 'album:Wall'" in second.stderr
        assert "--preamp only apply when Roquette starts" in second.stderr
        refused = subprocess.run(
            [sys.executable, "-m", "roquette", "--play", "album:Nothing"],
            cwd=REPOSITORY,
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert refused.returncode == 1
        assert refused.stderr == "roquette: --play: 'album:Nothing' finds no tracks\n"
    finally:
        first.send_signal(signal.SIGTERM)
        _, output = first.communicate(timeout=30)
    assert first.returncode == 0, output
    assert problems(output) == [], output
    assert not socket.exists()
    saved = (tmp_path / "state" / "roquette" / "playlist.m3u8").read_text()
    assert saved.count("#ROQUETTE:item=") == 4, saved


def test_mpris(beets_dir: Path, tmp_path: Path, bus_address: str) -> None:
    """On a session bus, the player plays, pauses and quits through
    MPRIS."""
    from dbus_fast.aio import MessageBus

    env = {
        **environment(beets_dir, tmp_path, "software"),
        "DBUS_SESSION_BUS_ADDRESS": bus_address,
    }
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "roquette",
            "--measure",
            "--play",
            "album:Wall",
            "--audio-sink",
            "fakesink sync=true",
        ],
        cwd=REPOSITORY,
        env=env,
        stderr=subprocess.PIPE,
        text=True,
    )
    name = "org.mpris.MediaPlayer2.roquette"
    path = "/org/mpris/MediaPlayer2"

    async def drive() -> None:
        bus = await MessageBus(bus_address).connect()
        try:
            dbus: Any = bus.get_proxy_object(
                "org.freedesktop.DBus",
                "/org/freedesktop/DBus",
                await bus.introspect("org.freedesktop.DBus", "/org/freedesktop/DBus"),
            ).get_interface("org.freedesktop.DBus")
            while not await dbus.call_name_has_owner(name):
                assert process.poll() is None
                await asyncio.sleep(0.05)
            proxy = bus.get_proxy_object(name, path, await bus.introspect(name, path))
            player: Any = proxy.get_interface("org.mpris.MediaPlayer2.Player")
            while await player.get_playback_status() != "Playing":
                await asyncio.sleep(0.05)
            metadata = await player.get_metadata()
            assert metadata["xesam:album"].value == "The Wall"
            assert metadata["mpris:trackid"].value.startswith(
                "/io/github/pprkut/roquette/track/"
            )
            await player.call_pause()
            while await player.get_playback_status() != "Paused":
                await asyncio.sleep(0.05)
            await player.set_volume(0.5)
            assert await player.get_volume() == 0.5
            root: Any = proxy.get_interface("org.mpris.MediaPlayer2")
            await root.call_quit()
        finally:
            bus.disconnect()

    try:
        asyncio.run(asyncio.wait_for(drive(), 60))
        # Quit ends it.
        _, output = process.communicate(timeout=30)
    finally:
        if process.poll() is None:
            process.kill()
            _, output = process.communicate()
    assert process.returncode == 0, output
    assert f"MPRIS on the session bus ({name})" in output, output
    assert problems(output) == [], output


# Starts roquette, and says which page Browse shows.
SAY_PAGE = """
import sys
from roquette.__main__ import main
from roquette.ui.modules.browse import BrowseModule

show = BrowseModule._show_page
def show_and_say(self):
    show(self)
    page = self.view.page
    title = self.view.title if page in ("artist", "tracks") else ""
    print("page:", page, title, len(self.model.window), flush=True)
BrowseModule._show_page = show_and_say
sys.exit(main(sys.argv[1:]))
"""


def test_browsing(beets_dir: Path, tmp_path: Path) -> None:
    """From an artist to a release and back, with the keys and the mouse."""
    if shutil.which("xdotool") is None or not os.environ.get("DISPLAY"):
        pytest.skip("needs xdotool and X11")
    active = subprocess.run(["xdotool", "getactivewindow"], capture_output=True)
    if active.returncode == 0:
        pytest.skip("a window manager runs: not a display of its own")
    output = tmp_path / "output"
    environ = environment(beets_dir, tmp_path, "software")
    environ.pop("WAYLAND_DISPLAY", None)
    with output.open("w") as file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-c",
                SAY_PAGE,
                "--module",
                "browse",
                "--audio-sink",
                "fakesink",
            ],
            cwd=REPOSITORY,
            env=environ,
            stdout=file,
            stderr=subprocess.STDOUT,
        )

    pages: list[str] = []

    def shows(page: str) -> None:
        """The next page shown."""
        pages.append(page)
        deadline = time.monotonic() + 30
        while (said := output.read_text()).count("page: ") < len(pages):
            assert process.poll() is None, said
            assert time.monotonic() < deadline, said
            time.sleep(0.05)
        last = [line for line in said.splitlines() if line.startswith("page: ")][-1]
        assert last.startswith(f"page: {page}"), said
        time.sleep(0.3)

    try:
        # Without the library, and with it.
        shows("artists")
        shows("artists")
        window = xdotool(
            "search", "--sync", "--onlyvisible", "--name", "^Roquette$"
        ).split()[0]
        xdotool("windowfocus", "--sync", window)
        # Four cells a row: Pink Floyd is the last in the first.
        xdotool("key", "--delay", "50", "Down", "Right", "Right", "Right", "Return")
        shows("artist Pink Floyd")
        # The tabs "Recordings" and "Releases", which has its place still.
        xdotool("mousemove", "490", "90", "click", "1")
        shows("recordings")
        xdotool("mousemove", "390", "90", "click", "1")
        shows("artist Pink Floyd")
        # The second: a click opens it.
        xdotool("mousemove", "620", "250", "click", "1")
        shows("tracks The Wall 0")
        # Left is a key of the tracks', but not with Alt.
        xdotool("key", "--delay", "50", "Down", "alt+Left")
        shows("artist Pink Floyd")
        xdotool("key", "BackSpace")
        shows("artists")
        # A right click only selects; Escape closes the menu.
        xdotool("mousemove", "620", "250", "click", "3")
        time.sleep(0.3)
        xdotool("key", "Escape")
        time.sleep(0.3)
        # The second click of a double-click opens nothing on the new page.
        xdotool("click", "--repeat", "2", "--delay", "150", "1")
        shows("artist Aphex Twin")
        time.sleep(0.5)
        assert output.read_text().count("page: ") == len(pages)
        xdotool("key", "BackSpace")
        shows("artists")
        # To the filter, and from there to the grid.
        xdotool("key", "ctrl+f")
        xdotool("type", "--delay", "50", "wall")
        time.sleep(0.5)
        xdotool("key", "--delay", "50", "Down", "Return")
        shows("artist Pink Floyd")
        # The tab "Releases".
        xdotool("mousemove", "517", "20", "click", "1")
        shows("releases")
        # "Artists" has its page still, and its keys.
        xdotool("mousemove", "441", "20", "click", "1")
        shows("artist Pink Floyd")
        xdotool("key", "BackSpace")
        shows("artists")
        xdotool("mousemove", "517", "20", "click", "1")
        shows("releases")
        # The artist's name below the cover of The Wall.
        xdotool("mousemove", "390", "298", "click", "1")
        shows("artist Pink Floyd")
        # From the recordings to the filter: what's typed is its text.
        xdotool("mousemove", "490", "90", "click", "1")
        shows("recordings")
        xdotool("key", "ctrl+f")
        shows("releases")
        xdotool("key", "ctrl+a")
        xdotool("type", "--delay", "50", "hits")
        time.sleep(0.5)
        xdotool("key", "--delay", "50", "Down", "Return")
        shows("tracks Hits")
    finally:
        process.terminate()
        process.wait(timeout=20)
    assert problems(output.read_text()) == []


# Starts roquette with ListenBrainz at another address.
OTHER_LISTENBRAINZ = """
import sys
from roquette.__main__ import main
from roquette.scrobble import listenbrainz

listenbrainz.ListenBrainz.__init__.__defaults__ = (sys.argv.pop(1),)
sys.exit(main(sys.argv[1:]))
"""


def test_scrobbling(tmp_path: Path) -> None:
    """What plays now and the listen reach ListenBrainz, here a server of
    the test's own, on a library Roquette may not write to; one it can't
    send is there at the next start."""
    import json
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    beets_dir = playable_library(tmp_path / "playable")
    with (beets_dir / "config.yaml").open("a", encoding="utf-8") as config:
        config.write(
            "listenbrainz:\n  token: not-a-real-one\n"
            "roquette:\n  scrobbling:\n    listenbrainz: yes\n"
        )
    received: list[tuple[str | None, dict[str, Any]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            data = self.rfile.read(int(self.headers["Content-Length"]))
            received.append((self.headers["Authorization"], json.loads(data)))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')

        def log_message(self, format: str, *args: Any) -> None:
            pass

    outbox = tmp_path / "state" / "roquette" / "listens-listenbrainz.jsonl"

    def play(url: str, until: Callable[[], bool]) -> str:
        output = tmp_path / "output"
        environ = environment(beets_dir, tmp_path, "software")
        with output.open("w") as file:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    OTHER_LISTENBRAINZ,
                    url,
                    "--play",
                    "title:Hey",
                    "--audio-sink",
                    "fakesink sync=true",
                ],
                cwd=REPOSITORY,
                env={**environ, "no_proxy": "127.0.0.1"},
                stdout=file,
                stderr=subprocess.STDOUT,
            )
        try:
            deadline = time.monotonic() + 40
            while not until() and process.poll() is None:
                assert time.monotonic() < deadline, output.read_text()
                time.sleep(0.1)
        finally:
            process.terminate()
            assert process.wait(timeout=20) == 0
        assert problems(output.read_text()) == []
        return output.read_text()

    # Nobody listens there.
    printed = play("http://127.0.0.1:1/", outbox.exists)
    assert "scrobbling: ListenBrainz" in printed
    assert outbox.read_text().count("\n") == 1
    server = HTTPServer(("127.0.0.1", 0), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/"
        play(url, lambda: len(received) >= 3 and not outbox.exists())
    finally:
        server.shutdown()
        server.server_close()
    assert {token for token, _ in received} == {"Token not-a-real-one"}
    kinds = [sent["listen_type"] for _, sent in received]
    assert sorted(kinds) == ["playing_now", "single", "single"]
    titles = {
        listen["track_metadata"]["track_name"]
        for _, sent in received
        for listen in sent["payload"]
    }
    assert titles == {"Hey You"}
