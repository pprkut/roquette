# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The .desktop file and the icons, installed for the user.

A distribution's package puts them under /usr/share. pipx keeps them in its
environment, where no desktop looks, and the checkout isn't installed at all:
for those, `roquette --install-desktop` writes them to ~/.local/share.
"""

import asyncio
import contextlib
import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from roquette import APP_ID

_PACKAGE = Path(__file__).parent.parent
_DESKTOP_FILE = Path("applications", f"{APP_ID}.desktop")
_HICOLOR = Path("icons", "hicolor")
_ICONS = {
    _HICOLOR / "scalable" / "apps" / f"{APP_ID}.svg": _PACKAGE / "ui" / "roquette.svg",
    _HICOLOR / "symbolic" / "apps" / f"{APP_ID}-symbolic.svg": _PACKAGE
    / "desktop"
    / f"{APP_ID}-symbolic.svg",
}


def data_home(environ: Mapping[str, str] = os.environ) -> Path:
    """The user's data directory; as the XDG specification has it, a relative
    $XDG_DATA_HOME doesn't count."""
    path = Path(environ.get("XDG_DATA_HOME", ""))
    return path if path.is_absolute() else Path.home() / ".local" / "share"


def command(
    program: str | None = None, environ: Mapping[str, str] = os.environ
) -> tuple[list[str], Path | None]:
    """The command that starts this Roquette again, and the directory to start
    it in, if that matters.

    The command's full path, as ~/.local/bin isn't in every desktop session's
    $PATH; symbolic links are kept, since pipx's outlives the environment it
    points into. A $BEETSDIR is passed on: the session may not have it.
    """
    path = Path(sys.argv[0] if program is None else program).absolute()
    directory = None
    words = [str(path)]
    if path.name == "__main__.py":  # python3 -m roquette
        words = [sys.executable, "-m", "roquette"]
        directory = _PACKAGE.parent
    if beetsdir := environ.get("BEETSDIR"):
        words = ["env", f"BEETSDIR={Path(beetsdir).expanduser().absolute()}", *words]
    return words, directory


def exec_value(words: Sequence[str]) -> str:
    """The words as the Exec key of a .desktop file."""
    return " ".join(map(_exec_word, words))


def _exec_word(word: str) -> str:
    # A % starts a field code.
    word = word.replace("%", "%%")
    if re.fullmatch(r"[\w@%+=:,./-]+", word):
        return word
    # Quoted, and then escaped once more as every string of the file.
    return _string('"' + re.sub(r'(["`$\\])', r"\\\1", word) + '"')


def _string(value: str) -> str:
    return value.replace("\\", "\\\\")


def install(share: Path, words: Sequence[str], directory: Path | None) -> Path:
    """Install the files under share, and return the .desktop file's path."""
    entry = (_PACKAGE / "desktop" / _DESKTOP_FILE.name).read_text(encoding="utf-8")
    lines = f"Exec={exec_value(words)}\n"
    if directory is not None:
        lines += f"Path={_string(str(directory))}\n"
    assert "\nExec=roquette\n" in entry
    entry = entry.replace("\nExec=roquette\n", f"\n{lines}")
    for target, source in _ICONS.items():
        _write(share / target, source.read_bytes())
    # Tells desktops to look for new icons.
    os.utime(share / _HICOLOR)
    _write(share / _DESKTOP_FILE, entry.encode())
    return share / _DESKTOP_FILE


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Not through a link to the file of an installation.
    path.unlink(missing_ok=True)
    path.write_bytes(content)


def uninstall(share: Path) -> list[Path]:
    """Remove what install() wrote, and return what was there."""
    removed = []
    for target in (_DESKTOP_FILE, *_ICONS):
        path = share / target
        if path.exists() or path.is_symlink():
            path.unlink()
            removed.append(path)
    return removed


def refresh_icons() -> None:
    """Have the KDE programs that run read their icons again.

    Plasma and KRunner only look in the icon directories that were there
    when they started: without this, a first icon in scalable/ isn't found
    until the next login. Without a session bus, or KDE, nothing happens.
    """
    with contextlib.suppress(Exception):
        asyncio.run(asyncio.wait_for(_announce_icons(), 5))


async def _announce_icons() -> None:
    from dbus_fast import BusType, Message
    from dbus_fast.aio import MessageBus

    bus = await MessageBus(bus_type=BusType.SESSION).connect()
    try:
        # What KIconLoader::emitChange() sends; 0 is the group of the
        # desktop's icons, but all are read again.
        await bus.send(
            Message.new_signal(
                "/KIconLoader", "org.kde.KIconLoader", "iconChanged", "i", [0]
            )
        )
        # Answered once the bus has the signal.
        await bus.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus.Peer",
                member="Ping",
            )
        )
    finally:
        bus.disconnect()


def run(*, remove: bool) -> int:
    """--install-desktop and --uninstall-desktop."""
    share = data_home()
    try:
        if remove:
            for path in uninstall(share):
                print(f"removed {path}")
        else:
            print(f"installed {install(share, *command())}")
    except OSError as error:
        print(f"roquette: {error}", file=sys.stderr)
        return 1
    refresh_icons()
    return 0
