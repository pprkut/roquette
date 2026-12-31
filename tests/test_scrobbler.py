# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""What's sent to a service and when, and the outbox that keeps it, on a
fake service and a clock of the tests' own."""

import asyncio
import json
import stat
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path

import pytest

from roquette.library import LibraryError
from roquette.library.listens import ListenedTrack
from roquette.saving import StateThread
from roquette.scrobble.outbox import Outbox, decode, encode
from roquette.scrobble.scrobbler import Scrobbler, Submitter
from roquette.scrobble.service import (
    Answer,
    Listen,
    Refused,
    Rejected,
    ScrobbleError,
    Unavailable,
)
from roquette.threads import Inbox
from tests.test_scrobble_services import BARE, TRACK
from tests.test_statistics import FakeTimer


def track(n: int) -> ListenedTrack:
    return TRACK._replace(title=f"Track {n}")


class FakeService:
    name = "Fake"
    batch = 3

    def __init__(self) -> None:
        self.playing: list[str] = []
        # The titles of each request that got here, taken or not.
        self.asked: list[list[str]] = []
        self.taken: list[str] = []
        # Raised by the next requests; None lets one through.
        self.errors: list[ScrobbleError | None] = []
        self.answers: list[Answer] = []
        # Never taken.
        self.invalid: set[str] = set()
        self.connect_errors: list[ScrobbleError] = []

    async def connect(self) -> None:
        if self.connect_errors:
            raise self.connect_errors.pop(0)

    def wants(self, listen: Listen) -> bool:
        return listen.track.title != "Unwanted"

    def _fail(self) -> None:
        if self.errors and (error := self.errors.pop(0)) is not None:
            raise error

    def now_playing(self, track: ListenedTrack) -> None:
        self._fail()
        self.playing.append(track.title)

    def submit(self, listens: Sequence[Listen]) -> Answer:
        titles = [listen.track.title for listen in listens]
        self.asked.append(titles)
        self._fail()
        if self.invalid & set(titles):
            raise Rejected("invalid")
        self.taken += titles
        return self.answers.pop(0) if self.answers else Answer()


class Setup:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.inbox = Inbox(asyncio.get_running_loop())
        self.thread = StateThread()
        self.service = FakeService()
        self.timers: list[FakeTimer] = []
        self.told = 0
        self.outbox = Outbox(path, self.inbox, self.thread)
        self.submitter = Submitter(
            self.service, self.outbox, self.run, self.call_later, self.tell
        )

    async def run[T](self, function: Callable[[], T], /) -> T:
        await asyncio.sleep(0)
        return function()

    def call_later(self, delay: float, callback: Callable[[], None]) -> FakeTimer:
        self.timers.append(FakeTimer(delay, callback))
        return self.timers[-1]

    def tell(self) -> None:
        self.told += 1

    @property
    def waiting(self) -> list[float]:
        """The delays of the timers that run."""
        return [t.at for t in self.timers if not t.cancelled]

    async def ring(self) -> None:
        for timer in [t for t in self.timers if not t.cancelled]:
            timer.cancelled = True
            timer.callback()
        await self.settle()

    async def settle(self) -> None:
        for _ in range(100):
            await asyncio.sleep(0)

    async def add(self, *numbers: int) -> None:
        for n in numbers:
            self.submitter.add(Listen(track(n), n))
        await self.settle()

    async def on_disk(self) -> list[str]:
        """The titles in the file."""
        await self.thread.run(self.inbox, lambda: None)
        if not self.path.exists():
            return []
        lines = self.path.read_text(encoding="utf-8").splitlines()
        return [json.loads(line)["title"] for line in lines]


def with_setup(
    path: Path, scenario: Callable[[Setup], Awaitable[None]], *, load: bool = True
) -> None:
    async def main() -> None:
        setup = Setup(path)
        try:
            if load:
                await setup.outbox.load()
            await scenario(setup)
        finally:
            setup.submitter.close()
            setup.thread.close()
            setup.inbox.close()

    asyncio.run(main())


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "state" / "listens.jsonl"


# The outbox


def test_a_listen_as_a_line() -> None:
    for listened in (TRACK, BARE):
        line = encode(Listen(listened, 1000))
        assert line.endswith("\n") and line.count("\n") == 1
        listen = decode(line)
        assert listen is not None
        assert (listen.track, listen.at) == (listened, 1000)


@pytest.mark.parametrize(
    "line",
    [
        "",
        '{"listened_at": 1, "title": "a", "art',
        "[]",
        '{"listened_at": 1, "title": "a"}',
        '{"listened_at": true, "title": "a", "artist": "b"}',
        '{"listened_at": 1, "title": "a", "artist": "b", "track": "1"}',
        '{"listened_at": 1, "title": "a", "artist": "b", "length": "1"}',
        '{"listened_at": 1, "title": "a", "artist": "b", "artists": "c"}',
        '{"listened_at": 1, "title": "a", "artist": "b", "artists": [1]}',
    ],
)
def test_not_a_listen(line: str) -> None:
    assert decode(line) is None


def test_the_outbox_keeps_listens(path: Path) -> None:
    async def before(setup: Setup) -> None:
        setup.service.errors = [Unavailable("offline")]
        await setup.add(1)
        setup.service.errors = [Unavailable("offline")]
        await setup.add(2)
        assert await setup.on_disk() == ["Track 1", "Track 2"]

    async def after(setup: Setup) -> None:
        # Added before the file is read: after those in it.
        setup.submitter.add(Listen(track(3), 3))
        await setup.settle()
        assert setup.service.asked == []
        await setup.outbox.load()
        assert await setup.on_disk() == ["Track 1", "Track 2", "Track 3"]
        setup.submitter.wake()
        await setup.settle()
        assert setup.service.taken == ["Track 1", "Track 2", "Track 3"]
        assert await setup.on_disk() == []
        assert not path.exists()

    with_setup(path, before)
    # It says what's listened to: only for the user.
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    with_setup(path, after, load=False)


def test_a_line_cut_off(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """By a crash: it's left out, and the next listen isn't added to it."""
    path.parent.mkdir()
    path.write_text(encode(Listen(track(1), 1)) + '{"listened_at": 2, "ti')

    async def scenario(setup: Setup) -> None:
        await setup.outbox.load()
        setup.outbox.add(Listen(track(3), 3))
        assert await setup.on_disk() == ["Track 1", "Track 3"]

    with_setup(path, scenario, load=False)
    assert "1 lines that aren't listens" in capsys.readouterr().err


def test_an_outbox_that_cant_be_read(
    path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """Listens are sent, and what's there isn't touched."""
    path.mkdir(parents=True)

    async def scenario(setup: Setup) -> None:
        await setup.outbox.load()
        await setup.add(1)
        assert setup.service.taken == ["Track 1"]

    with_setup(path, scenario, load=False)
    assert path.is_dir()
    assert f"reading {path}" in capsys.readouterr().err


# Sending


def test_listens_are_sent_at_once_and_in_batches(path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        await setup.add(1)
        assert setup.service.asked == [["Track 1"]]
        setup.submitter.add(Listen(track(0)._replace(title="Unwanted"), 1))
        await setup.settle()
        for n in range(2, 7):
            setup.outbox.add(Listen(track(n), n))
        setup.submitter.wake()
        await setup.settle()
        assert setup.service.asked[1:] == [
            ["Track 2", "Track 3", "Track 4"],
            ["Track 5", "Track 6"],
        ]
        assert await setup.on_disk() == []
        # Nothing runs when there's nothing to do.
        assert setup.timers == []

    with_setup(path, scenario)


def test_offline(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    async def scenario(setup: Setup) -> None:
        setup.service.errors = [Unavailable("no route")] * 9
        await setup.add(1)
        delays = []
        for _ in range(8):
            assert len(setup.waiting) == 1
            delays += setup.waiting
            await setup.ring()
        assert delays == [60, 120, 240, 480, 960, 1920, 3600, 3600]
        # A new listen is a reason to try, without another timer beside.
        await setup.add(2)
        assert setup.service.taken == ["Track 1", "Track 2"]
        assert setup.waiting == []
        # The delays start over.
        setup.service.errors = [Unavailable("no route")]
        await setup.add(3)
        assert setup.waiting == [60]

    with_setup(path, scenario)
    # Said once each time it goes away.
    assert capsys.readouterr().err.count("no route") == 2


def test_what_plays_shows_the_service_is_back(path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        setup.service.errors = [Unavailable("offline")]
        await setup.add(1)
        setup.submitter.now_playing(track(2))
        await setup.settle()
        assert setup.service.playing == ["Track 2"]
        assert setup.service.taken == ["Track 1"]
        assert setup.waiting == []

    with_setup(path, scenario)


def test_not_before_the_service_says(path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        setup.service.errors = [Unavailable("too often", 7.0)]
        await setup.add(1)
        await setup.add(2)
        setup.submitter.now_playing(track(3))
        await setup.settle()
        assert len(setup.service.asked) == 1
        assert setup.service.playing == []
        assert setup.waiting == [7]
        await setup.ring()
        assert setup.service.taken == ["Track 1", "Track 2"]

    with_setup(path, scenario)


def test_what_plays_can_be_too_often_too(path: Path) -> None:
    """A listen that waits for that request isn't sent before the time the
    service names either."""

    async def scenario(setup: Setup) -> None:
        setup.service.errors = [Unavailable("too often", 7.0)]
        setup.submitter.now_playing(track(1))
        setup.submitter.add(Listen(track(1), 1))
        await setup.settle()
        assert setup.service.asked == []
        assert setup.waiting == [7]
        await setup.ring()
        assert setup.service.taken == ["Track 1"]

    with_setup(path, scenario)


def test_closing_while_a_request_is_on_its_way(path: Path) -> None:
    """Nothing is waited for, and the listen is there at the next start."""

    async def scenario(setup: Setup) -> None:
        answered = asyncio.Event()

        async def run[T](function: Callable[[], T], /) -> T:
            await answered.wait()
            return function()

        async def read(item_id: int) -> ListenedTrack | None:
            if item_id == 2:
                await answered.wait()
            return track(item_id)

        submitter = Submitter(setup.service, setup.outbox, run, setup.call_later)
        scrobbler = Scrobbler(read, [submitter])
        scrobbler.played(1, 1.0)
        await setup.settle()
        # Another track is still being read.
        scrobbler.playing(2)
        await setup.settle()
        scrobbler.close()
        answered.set()
        await setup.settle()
        assert (setup.service.asked, setup.service.playing) == ([], [])
        assert await setup.on_disk() == ["Track 1"]
        assert setup.waiting == []

    with_setup(path, scenario)


def test_refused(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """Nothing more is asked, and the listens are kept."""

    async def scenario(setup: Setup) -> None:
        setup.service.errors = [Refused("doesn't know the token")]
        await setup.add(1)
        await setup.add(2)
        setup.submitter.now_playing(track(3))
        await setup.settle()
        assert setup.service.asked == [["Track 1"]]
        assert setup.service.playing == []
        assert (setup.waiting, setup.told) == ([], 1)
        assert setup.submitter.problem == "Fake doesn't know the token"
        assert await setup.on_disk() == ["Track 1", "Track 2"]

    with_setup(path, scenario)
    assert "doesn't know the token" in capsys.readouterr().err


def test_connecting(path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        setup.service.connect_errors = [Unavailable("locked"), Refused("no key")]
        await setup.add(1)
        assert setup.service.asked == []
        assert setup.waiting == [60]
        await setup.ring()
        assert setup.submitter.problem == "Fake no key"

    with_setup(path, scenario)


def test_an_invalid_listen(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """The others with it are taken."""

    async def scenario(setup: Setup) -> None:
        setup.service.invalid = {"Track 2"}
        for n in range(1, 6):
            setup.outbox.add(Listen(track(n), n))
        setup.submitter.wake()
        await setup.settle()
        assert setup.service.taken == ["Track 1", "Track 3", "Track 4", "Track 5"]
        # Together again after the batch it was in.
        assert setup.service.asked[-1] == ["Track 4", "Track 5"]
        assert await setup.on_disk() == []

    with_setup(path, scenario)
    assert "Pink Floyd – Track 2: invalid" in capsys.readouterr().err


def test_ignored_and_the_daily_limit(
    path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    async def scenario(setup: Setup) -> None:
        setup.service.answers = [Answer({0: "too old"}, frozenset({2}))]
        for n in range(1, 5):
            setup.outbox.add(Listen(track(n), n))
        setup.submitter.wake()
        await setup.settle()
        assert len(setup.service.asked) == 1
        assert await setup.on_disk() == ["Track 3", "Track 4"]
        assert setup.waiting == [3600]
        await setup.ring()
        assert await setup.on_disk() == []

    with_setup(path, scenario)
    assert "Track 1: too old" in capsys.readouterr().err


def test_an_unexpected_error_loses_nothing(path: Path) -> None:
    async def scenario(setup: Setup) -> None:
        setup.service.errors = [KeyError("what")]  # type: ignore[list-item]
        await setup.add(1)
        assert await setup.on_disk() == ["Track 1"]
        await setup.ring()
        assert setup.service.taken == ["Track 1"]

    with_setup(path, scenario)


def test_only_what_plays_now_is_told(path: Path) -> None:
    """Not a track that was left while the request before it took long."""

    async def scenario(setup: Setup) -> None:
        for n in (1, 2, 3):
            setup.submitter.now_playing(track(n))
        await setup.settle()
        assert setup.service.playing == ["Track 3"]
        # Failing isn't made up for.
        setup.service.errors = [Unavailable("offline"), Rejected("no")]
        setup.submitter.now_playing(track(4))
        await setup.settle()
        setup.submitter.now_playing(track(5))
        await setup.settle()
        assert setup.service.playing == ["Track 3"]
        assert setup.waiting == []

    with_setup(path, scenario)


# The scrobbler


def test_the_scrobbler(path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    async def scenario(setup: Setup) -> None:
        library: dict[int, ListenedTrack] = {n: track(n) for n in (1, 2)}
        library[3] = track(3)._replace(artist="")
        reads: list[int] = []
        broken = False

        async def read(item_id: int) -> ListenedTrack | None:
            reads.append(item_id)
            if broken:
                raise LibraryError("gone")
            return library.get(item_id)

        closed: list[bool] = []
        scrobbler = Scrobbler(
            read, [setup.submitter], on_close=lambda: closed.append(True)
        )
        await scrobbler.start()
        scrobbler.playing(1)
        await setup.settle()
        assert setup.service.playing == ["Track 1"]
        # As it was when it started playing, though it's gone by now.
        del library[1]
        scrobbler.played(1, 1000.7)
        await setup.settle()
        assert (setup.service.taken, reads) == (["Track 1"], [1])
        # Counted without having been told as playing.
        scrobbler.played(2, 2000.0)
        await setup.settle()
        assert setup.service.taken == ["Track 1", "Track 2"]
        # Without an artist, or not in the library.
        for item_id in (3, 4):
            scrobbler.playing(item_id)
            scrobbler.played(item_id, 3000.0)
            await setup.settle()
        assert len(setup.service.taken) == 2
        broken = True
        scrobbler.playing(2)
        await setup.settle()
        broken = False
        # Read again.
        scrobbler.played(2, 4000.0)
        await setup.settle()
        assert setup.service.taken[2:] == ["Track 2"]
        setup.service.errors = [Refused("no")]
        scrobbler.playing(2)
        await setup.settle()
        assert scrobbler.problems == ["Fake no"]
        scrobbler.close()
        assert closed == [True]

    with_setup(path, scenario, load=False)
    assert "reading the track: gone" in capsys.readouterr().err
