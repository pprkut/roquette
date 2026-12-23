# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""One Roquette at a time: the running one listens on a socket in the
runtime directory, and a second start hands over to it instead of
opening a second window on the same live playlist and UI state.

A start sends one line of JSON: the launcher's activation token, if it
has one (`XDG_ACTIVATION_TOKEN`, `DESKTOP_STARTUP_ID`), the beets
config it would run on (`library_of`), and the beets query of
`--play`, if given. The running Roquette comes to the front, plays what
the query finds, and answers `ok`, or `error` and why. One on another
beets config answers `other` and its config instead: the live playlist
and the UI state aren't the library's, so it can't run beside it, and
it can't take the start's query to another library.

A socket nobody listens on is left from a Roquette that ended without
removing it, and is replaced: under a lock (`instance.lock` beside it,
never removed), so that of two starts replacing it at the same moment,
one runs and the other hands over to it.

Blocking, with the standard library only: the claim is made before
beets and Slint are imported. The running Roquette answers on the event
loop (`Instance.serve`).
"""

import asyncio
import fcntl
import json
import logging
import os
import socket
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# How long a start waits for the running Roquette to answer, and with
# --play, for it to look up the tracks (it may be starting itself).
TIMEOUT = 3.0
PLAY_TIMEOUT = 15.0

# The longest request read.
MAX_REQUEST = 64 * 1024


class InstanceError(Exception):
    """The running Roquette didn't take the request."""


class Refused(InstanceError):
    """The running Roquette refused the request (a query it can't play)."""


class OtherLibrary(InstanceError):
    """The running Roquette runs on another beets config (the message)."""


@dataclass(frozen=True, slots=True)
class Request:
    """What the running Roquette is asked to do."""

    # The launcher's activation token, for the window manager.
    token: str | None = None
    # A beets query: the live playlist is replaced with what it finds.
    play: str | None = None
    # The beets config the start would run on (`library_of`).
    library: str | None = None

    @classmethod
    def from_env(
        cls,
        play: str | None = None,
        environ: Mapping[str, str] = os.environ,
        *,
        library: str | None = None,
    ) -> "Request":
        """The request of this start: the token the launcher gave it."""
        token = next(
            (
                value
                for name in ("XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID")
                if (value := environ.get(name, "").strip())
            ),
            None,
        )
        return cls(token=token, play=play, library=library)

    def encode(self) -> bytes:
        fields = {"token": self.token, "play": self.play, "library": self.library}
        return (
            json.dumps({k: v for k, v in fields.items() if v is not None}).encode(
                "utf-8"
            )
            + b"\n"
        )

    @classmethod
    def decode(cls, line: bytes) -> "Request | None":
        """A request, or None for anything but one."""
        if not line.endswith(b"\n"):
            return None
        try:
            fields = json.loads(line)
        except ValueError:
            return None
        if not isinstance(fields, dict):
            return None
        values = token, play, library = (
            fields.get("token"),
            fields.get("play"),
            fields.get("library"),
        )
        if not all(value is None or isinstance(value, str) for value in values):
            return None
        return cls(token=token or None, play=play, library=library)


def library_of(
    beets_config: Path | None, environ: Mapping[str, str] = os.environ
) -> str:
    """The beets config a start runs on, as `beet` finds it, without
    beets: the directory in `$BEETSDIR` or beets' default, and the file
    given over it (`--beets-config`)."""
    directory = environ.get("BEETSDIR")
    if directory:
        path = Path(directory).expanduser()
    else:
        config = environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
        path = Path(config) / "beets"
    library = str(path.resolve())
    if beets_config is not None:
        library += f" with {beets_config.expanduser().resolve()}"
    return library


def socket_path(environ: Mapping[str, str] = os.environ) -> Path | None:
    """`$XDG_RUNTIME_DIR/roquette/instance`, or None without a runtime
    directory."""
    runtime = environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        return None
    return Path(runtime) / "roquette" / "instance"


class Instance:
    """The socket of the running Roquette, removed by `close`."""

    def __init__(
        self, listener: socket.socket, path: Path, library: str | None = None
    ) -> None:
        self.path = path
        # The beets config this Roquette runs on (`library_of`).
        self.library = library
        self._listener: socket.socket | None = listener
        # Another Roquette's socket at the same path (after this one's was
        # replaced) isn't removed.
        self._inode = path.lstat().st_ino
        self._server: asyncio.Server | None = None
        self._closed = False

    async def serve(
        self,
        activate: Callable[[Request], None],
        play: Callable[[str], Awaitable[str | None]],
    ) -> None:
        """Answer the starts that hand over, on the running event loop:
        `activate` brings the window to the front, `play` plays what a
        query finds and returns why it couldn't, or None. Starts that
        connected before are answered too."""
        listener = self._listener
        if listener is None:
            return
        self._listener = None

        async def answer(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            try:
                try:
                    line = await asyncio.wait_for(reader.readline(), TIMEOUT)
                except (TimeoutError, ValueError):
                    # Too slow, or too long.
                    return
                request = Request.decode(line)
                if request is None:
                    writer.write(b"error not a request\n")
                    return
                if request.library != self.library:
                    other = one_line(self.library or "unknown")
                    writer.write(b"other " + other.encode("utf-8") + b"\n")
                    return
                try:
                    activate(request)
                    problem = await play(request.play) if request.play else None
                except Exception as error:
                    # Answered all the same: a start without an answer
                    # would open a second window.
                    log.exception("a start's request failed")
                    problem = f"failed: {str(error) or type(error).__name__}"
                if problem is None:
                    writer.write(b"ok\n")
                else:
                    writer.write(b"error " + one_line(problem).encode("utf-8") + b"\n")
                await writer.drain()
            except OSError:
                pass
            finally:
                writer.close()

        self._server = await asyncio.start_unix_server(
            answer, sock=listener, limit=MAX_REQUEST
        )

    def close(self) -> None:
        # Once: another Roquette's socket, made since, could have the same
        # inode.
        if self._closed:
            return
        self._closed = True
        if self._server is not None:
            self._server.close()
            self._server = None
        if self._listener is not None:
            self._listener.close()
            self._listener = None
        try:
            if self.path.lstat().st_ino == self._inode:
                self.path.unlink()
        except OSError:
            pass


def one_line(text: str) -> str:
    return " ".join(text.split())


def claim(path: Path, request: Request) -> Instance | None:
    """Claim `path` for this Roquette, or hand `request` over to the
    Roquette that has it (None). Raises `InstanceError` if that one
    refused the request, `OSError` if the socket can't be used."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Twice: a Roquette starting at the same moment may bind first.
    for _ in range(2):
        try:
            hand_over(path, request)
            return None
        except (FileNotFoundError, ConnectionRefusedError):
            # None there, or one left behind.
            pass
        with locked(path):
            # Another start may have replaced it meanwhile: then this
            # one hands over to it.
            if not listening(path):
                path.unlink(missing_ok=True)
                return bind(path, request.library)
    raise InstanceError("another Roquette holds the socket but doesn't answer")


@contextmanager
def locked(path: Path) -> Iterator[None]:
    """Hold the lock that replacing the socket at `path` takes."""
    lock = path.with_name(path.name + ".lock")
    fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def listening(path: Path) -> bool:
    """Whether a Roquette listens on `path` (it isn't asked anything)."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(TIMEOUT)
        try:
            connection.connect(os.fsencode(path))
        except (FileNotFoundError, ConnectionRefusedError):
            return False
    return True


def hand_over(path: Path, request: Request) -> None:
    """Ask the Roquette listening on `path` to take `request`."""
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(PLAY_TIMEOUT if request.play else TIMEOUT)
        connection.connect(os.fsencode(path))
        connection.sendall(request.encode())
        answer = b""
        try:
            while not answer.endswith(b"\n") and len(answer) < MAX_REQUEST:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                answer += chunk
        except TimeoutError:
            raise InstanceError("the running Roquette didn't answer") from None
    text = answer.decode("utf-8", "replace").strip()
    if text == "ok":
        return
    if text.startswith("error "):
        raise Refused(text.removeprefix("error "))
    if text.startswith("other "):
        raise OtherLibrary(text.removeprefix("other "))
    raise InstanceError(f"the running Roquette answered {text!r}")


def bind(path: Path, library: str | None = None) -> Instance:
    """Bind the socket for a Roquette on `library`; raises `OSError`
    with `EADDRINUSE` if it's there."""
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        listener.bind(os.fsencode(path))
        listener.listen()
        listener.setblocking(False)
        return Instance(listener, path, library)
    except BaseException:
        listener.close()
        raise
