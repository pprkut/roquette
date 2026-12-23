# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""One Roquette at a time: a second start hands over to the first."""

import asyncio
import socket
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from roquette import app, instance
from roquette.__main__ import parse_args
from roquette.instance import (
    Instance,
    InstanceError,
    OtherLibrary,
    Refused,
    Request,
)


class Serving:
    """An instance answering on an event loop of its own thread; the
    requests it took, what it answers a query, and what bringing the
    window to the front or playing raises."""

    def __init__(self, first: Instance) -> None:
        self.first = first
        self.taken: list[Request] = []
        self.played: list[str] = []
        self.problem: str | None = None
        self.activate_fails: Exception | None = None
        self.play_fails: Exception | None = None
        self.loop = asyncio.new_event_loop()
        started = threading.Event()

        def activate(request: Request) -> None:
            if self.activate_fails is not None:
                raise self.activate_fails
            self.taken.append(request)

        async def play(query: str) -> str | None:
            if self.play_fails is not None:
                raise self.play_fails
            self.played.append(query)
            return self.problem

        async def serve() -> None:
            await first.serve(activate, play)
            started.set()

        self.thread = threading.Thread(target=self.loop.run_forever)
        self.thread.start()
        asyncio.run_coroutine_threadsafe(serve(), self.loop).result()
        started.wait()

    def close(self) -> None:
        async def close() -> None:
            self.first.close()

        asyncio.run_coroutine_threadsafe(close(), self.loop).result()
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join()
        self.loop.close()


@pytest.fixture
def path(tmp_path: Path) -> Path:
    # Unix sockets' paths are short: pytest's own may be too long.
    return tmp_path / "r" / "instance"


@pytest.fixture
def serving(path: Path) -> Iterator[Serving]:
    first = instance.claim(path, Request())
    assert first is not None
    running = Serving(first)
    yield running
    running.close()


def test_a_second_start_hands_over(path: Path, serving: Serving) -> None:
    assert path.parent.stat().st_mode & 0o777 == 0o700
    assert instance.claim(path, Request(token="abc")) is None
    assert instance.claim(path, Request(play="artist:Björk")) is None
    assert serving.taken == [Request(token="abc"), Request(play="artist:Björk")]
    assert serving.played == ["artist:Björk"]


def test_a_query_that_cant_be_played_is_refused(serving: Serving, path: Path) -> None:
    serving.problem = "no tracks\nfound"
    with pytest.raises(Refused) as refused:
        instance.claim(path, Request(play="nothing"))
    assert str(refused.value) == "no tracks found"
    # Brought to the front all the same.
    assert serving.taken == [Request(play="nothing")]


def test_a_request_that_fails(serving: Serving, path: Path) -> None:
    """It's answered all the same, or the start would open a second
    window."""
    serving.play_fails = RuntimeError("the database\nis malformed")
    with pytest.raises(Refused, match=r"^failed: the database is malformed$"):
        instance.claim(path, Request(play="q"))
    serving.activate_fails = ZeroDivisionError()
    with pytest.raises(Refused, match=r"^failed: ZeroDivisionError$"):
        instance.claim(path, Request())


def test_a_start_on_another_beets_config(path: Path) -> None:
    first = instance.claim(path, Request(library="/one"))
    assert first is not None
    running = Serving(first)
    try:
        assert instance.claim(path, Request(library="/one")) is None
        with pytest.raises(OtherLibrary, match=r"^/one$"):
            instance.claim(path, Request(token="t", play="q", library="/two"))
        # Neither brought to the front nor played there.
        assert running.taken == [Request(library="/one")]
        assert running.played == []
    finally:
        running.close()


def test_the_socket_goes_with_the_instance(path: Path) -> None:
    first = instance.claim(path, Request())
    assert first is not None
    first.close()
    assert not path.exists()
    second = instance.claim(path, Request())
    assert second is not None
    # Another Roquette replaced the socket: this one leaves it alone.
    path.unlink()
    other = instance.bind(path)
    second.close()
    assert path.exists()
    other.close()
    assert not path.exists()


def test_closed_once(path: Path) -> None:
    """A Roquette whose start failed gives the socket up, and closes it
    again when it ends: the next one's stays, even with the same inode."""
    failed = instance.claim(path, Request())
    assert failed is not None
    failed.close()
    following = instance.claim(path, Request())
    assert following is not None
    failed._inode = path.lstat().st_ino
    failed.close()
    assert path.exists()
    following.close()


def test_a_socket_left_behind_is_replaced(path: Path) -> None:
    path.parent.mkdir()
    left = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    left.bind(str(path))
    left.close()
    assert path.exists()
    first = instance.claim(path, Request())
    assert first is not None
    first.close()


def test_two_starts_replacing_a_socket_left_behind(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # This start found the socket left behind, but another replaced it
    # before this one took the lock: this one hands over to it.
    first = instance.claim(path, Request())
    assert first is not None
    running = Serving(first)
    try:
        hand_over = instance.hand_over
        refused: list[Request] = []

        def left_behind(path: Path, request: Request) -> None:
            if not refused:
                refused.append(request)
                raise ConnectionRefusedError
            hand_over(path, request)

        monkeypatch.setattr(instance, "hand_over", left_behind)
        assert instance.claim(path, Request(token="second")) is None
        assert running.taken == [Request(token="second")]
        assert path.with_name("instance.lock").stat().st_mode & 0o777 == 0o600
    finally:
        running.close()


def test_a_roquette_that_doesnt_answer(
    path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(instance, "TIMEOUT", 0.1)
    path.parent.mkdir()
    # Listens, but never answers.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as stuck:
        stuck.bind(str(path))
        stuck.listen()
        with pytest.raises(InstanceError, match="didn't answer"):
            instance.claim(path, Request())


def test_requests() -> None:
    for request in (
        Request(),
        Request("t-1"),
        Request("t", "year:1970..1979"),
        Request(library="/home/u/.config/beets with /tmp/c.yaml"),
    ):
        assert Request.decode(request.encode()) == request
    assert Request.decode(b'{"library": 1}\n') is None
    assert Request.decode(b'{"token": ""}\n') == Request()
    assert Request.decode(b"{}") is None
    assert Request.decode(b"[1]\n") is None
    assert Request.decode(b'{"play": 1}\n') is None
    assert Request.decode(b"activate\n") is None
    assert Request.from_env(environ={}) == Request()
    assert Request.from_env("q", {"DESKTOP_STARTUP_ID": "id"}) == Request("id", "q")
    assert Request.from_env(
        environ={"XDG_ACTIVATION_TOKEN": " ", "DESKTOP_STARTUP_ID": "id"}
    ) == Request("id")
    assert Request.from_env(environ={}, library="/b") == Request(library="/b")


def test_library_of(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    beets = tmp_path / "beets"
    config = tmp_path / "config"
    assert instance.library_of(None, {"BEETSDIR": "beets"}) == str(beets)
    assert instance.library_of(None, {"XDG_CONFIG_HOME": str(config)}) == str(
        config / "beets"
    )
    monkeypatch.setenv("HOME", str(tmp_path))
    assert instance.library_of(None, {}) == str(tmp_path / ".config" / "beets")
    assert instance.library_of(Path("c.yaml"), {"BEETSDIR": str(beets)}) == (
        f"{beets} with {tmp_path / 'c.yaml'}"
    )


def test_socket_path() -> None:
    assert instance.socket_path({}) is None
    assert instance.socket_path({"XDG_RUNTIME_DIR": "/run/user/1"}) == Path(
        "/run/user/1/roquette/instance"
    )


def test_measured_runs_stay_apart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    measured = (["--measure"], ["--floor"], ["--autoscroll", "tree"], ["--scale", "2"])
    for args in measured:
        assert app.claim_instance(parse_args(args)) == (None, None)
    assert not (tmp_path / "roquette").exists()
    monkeypatch.delenv("XDG_RUNTIME_DIR")
    assert app.claim_instance(parse_args([])) == (None, None)


def test_claim_instance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setenv("BEETSDIR", str(tmp_path / "beets"))
    status, first = app.claim_instance(parse_args([]))
    assert status is None and first is not None
    running = Serving(first)
    try:
        args = parse_args(["--play", "x", "--module", "covers", "--preamp", "2"])
        assert app.claim_instance(args) == (0, None)
        err = capsys.readouterr().err
        assert "running already: its window comes to the front, and plays 'x'" in err
        assert "--module, --preamp only apply when Roquette starts" in err
        assert running.played == ["x"]

        running.problem = "nothing found"
        assert app.claim_instance(parse_args(["--play", "y"])) == (1, None)
        assert capsys.readouterr().err == "roquette: --play: nothing found\n"

        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        assert app.claim_instance(parse_args([])) == (0, None)
        err = capsys.readouterr().err
        assert "on Wayland, its window can't be brought to the front" in err
        assert "only apply" not in err

        monkeypatch.setenv("BEETSDIR", str(tmp_path / "other"))
        assert app.claim_instance(parse_args(["--play", "z"])) == (1, None)
        assert capsys.readouterr().err == (
            f"roquette: Roquette is running already, on the beets config in"
            f" {tmp_path / 'beets'}: quit it to start one on this one\n"
        )
        assert running.played == ["x", "y"]
    finally:
        running.close()


def test_a_socket_that_cant_be_used(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # The runtime directory is a file.
    (tmp_path / "file").touch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "file"))
    assert app.claim_instance(parse_args([])) == (None, None)
    assert "this start opens a second window" in capsys.readouterr().err
