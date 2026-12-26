# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

import asyncio
import sys
from pathlib import Path

import pytest
from dbus_fast import Message
from dbus_fast.aio import MessageBus

from roquette import APP_ID, desktop
from roquette.__main__ import main

REPOSITORY = Path(__file__).parent.parent
FILES = [
    f"applications/{APP_ID}.desktop",
    f"icons/hicolor/scalable/apps/{APP_ID}.svg",
    f"icons/hicolor/symbolic/apps/{APP_ID}-symbolic.svg",
]


@pytest.fixture(autouse=True)
def no_session_bus(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The desktop the tests run on isn't told of their icons."""
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", f"unix:path={tmp_path}/no-bus")


def files(share: Path) -> list[str]:
    return sorted(
        str(path.relative_to(share)) for path in share.rglob("*") if not path.is_dir()
    )


def test_data_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    default = tmp_path / ".local" / "share"
    assert desktop.data_home({}) == default
    assert desktop.data_home({"XDG_DATA_HOME": ""}) == default
    assert desktop.data_home({"XDG_DATA_HOME": "relative"}) == default
    assert desktop.data_home({"XDG_DATA_HOME": "/data"}) == Path("/data")


def test_command_installed(tmp_path: Path) -> None:
    # pipx's link, not what it points to.
    (tmp_path / "venv").touch()
    link = tmp_path / "roquette"
    link.symlink_to(tmp_path / "venv")
    assert desktop.command(str(link), {}) == ([str(link)], None)


def test_command_relative(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    words, directory = desktop.command("bin/roquette", {"BEETSDIR": "beets"})
    assert words == ["env", f"BEETSDIR={tmp_path}/beets", f"{tmp_path}/bin/roquette"]
    assert directory is None


def test_command_checkout() -> None:
    words, directory = desktop.command(str(REPOSITORY / "roquette/__main__.py"), {})
    assert words == [sys.executable, "-m", "roquette"]
    assert directory == REPOSITORY


@pytest.mark.parametrize(
    ("word", "value"),
    [
        ("/usr/bin/roquette", "/usr/bin/roquette"),
        ("/a b/roquette", '"/a b/roquette"'),
        ("/100%/roquette", "/100%%/roquette"),
        ("/$a/`b`", r'"/\\$a/\\`b\\`"'),
        ("/a\\b", r'"/a\\\\b"'),
        ('/a"b', r'"/a\\"b"'),
    ],
)
def test_exec_value(word: str, value: str) -> None:
    assert desktop.exec_value(["env", word]) == f"env {value}"


def test_install(tmp_path: Path) -> None:
    # A link to an installation's file is replaced, not followed.
    other = tmp_path / "other"
    other.write_text("other")
    share = tmp_path / "share"
    (share / "applications").mkdir(parents=True)
    (share / FILES[0]).symlink_to(other)
    for _ in range(2):
        path = desktop.install(share, ["/bin/roquette"], Path("/check out"))
    assert other.read_text() == "other"
    assert files(share) == FILES
    assert path == share / FILES[0]
    lines = path.read_text().splitlines()
    assert [line for line in lines if line.startswith(("Exec=", "Path="))] == [
        "Exec=/bin/roquette",
        "Path=/check out",
    ]
    assert f"Icon={APP_ID}" in lines


def test_uninstall(tmp_path: Path) -> None:
    desktop.install(tmp_path, ["roquette"], None)
    kept = tmp_path / "applications" / "other.desktop"
    kept.touch()
    # A link whose target is gone is removed too.
    (tmp_path / FILES[1]).unlink()
    (tmp_path / FILES[1]).symlink_to(tmp_path / "gone")
    assert desktop.uninstall(tmp_path) == [tmp_path / name for name in FILES]
    assert files(tmp_path) == ["applications/other.desktop"]
    assert desktop.uninstall(tmp_path) == []


def test_options(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.delenv("BEETSDIR", raising=False)
    monkeypatch.setattr(sys, "argv", ["/opt/bin/roquette"])
    assert main(["--install-desktop"]) == 0
    assert capsys.readouterr().out == f"installed {tmp_path / FILES[0]}\n"
    assert "\nExec=/opt/bin/roquette\n" in (tmp_path / FILES[0]).read_text()
    assert main(["--uninstall-desktop"]) == 0
    assert files(tmp_path) == []
    with pytest.raises(SystemExit):
        main(["--install-desktop", "--uninstall-desktop"])


def test_refresh_icons(bus_address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", bus_address)

    async def main() -> Message:
        bus = await MessageBus(bus_address).connect()
        received: asyncio.Future[Message] = asyncio.get_running_loop().create_future()

        def handle(message: Message) -> None:
            if message.member == "iconChanged" and not received.done():
                received.set_result(message)

        bus.add_message_handler(handle)
        try:
            await bus.call(
                Message(
                    destination="org.freedesktop.DBus",
                    path="/org/freedesktop/DBus",
                    interface="org.freedesktop.DBus",
                    member="AddMatch",
                    signature="s",
                    body=["type='signal',interface='org.kde.KIconLoader'"],
                )
            )
            await asyncio.to_thread(desktop.refresh_icons)
            return await asyncio.wait_for(received, 10)
        finally:
            bus.disconnect()

    message = asyncio.run(main())
    assert (message.path, message.signature) == ("/KIconLoader", "i")


def test_install_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    (tmp_path / "file").touch()
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "file"))
    assert main(["--install-desktop"]) == 1
    assert capsys.readouterr().err.startswith("roquette: ")
