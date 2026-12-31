# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The module host: lazy modules, their context, updates only when shown."""

import asyncio
from collections.abc import Sequence
from typing import Any, cast

import pytest

from roquette.modules.host import (
    Context,
    Follow,
    Module,
    ModuleHost,
    ModuleInfo,
    Services,
)


class Recorder(Module):
    """Writes down what the host told it."""

    def __init__(self, services: Services, log: list[tuple[str, Any]]) -> None:
        super().__init__(services)
        self.log = log

    def shown(self) -> None:
        self.log.append(("shown", None))

    def hidden(self) -> None:
        self.log.append(("hidden", None))

    def drop_caches(self) -> None:
        self.log.append(("dropped", None))

    def collection_changed(self, collection: Any) -> None:
        self.log.append(("collection", collection))

    def context_changed(self, context: Context | None) -> None:
        self.log.append(("context", context))

    def rated(self, ids: Sequence[int]) -> None:
        self.log.append(("rated", ids))

    def close(self) -> None:
        self.log.append(("closed", None))


class NoActions:
    stopped = True

    def jump(
        self,
        ids: Sequence[int],
        play: int,
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> bool:
        return False

    def append(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = None,
        if_stopped: bool = False,
        every: bool = False,
    ) -> None:
        pass

    def play_next(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        every: bool = False,
    ) -> None:
        pass

    def replace(
        self,
        ids: Sequence[int],
        *,
        pinned: bool | Sequence[bool] = False,
        play: int | None = 0,
        every: bool = False,
    ) -> None:
        pass

    def files(self) -> list[tuple[bytes, bool]]:
        return []


def make_host(
    follows: Follow = Follow.SELECTION, drop_after: float = 60.0
) -> tuple[ModuleHost, dict[str, list[tuple[str, Any]]], list[str]]:
    logs: dict[str, list[tuple[str, Any]]] = {"a": [], "b": []}
    made: list[str] = []

    def create(name: str) -> Any:
        def make(services: Services) -> Module:
            made.append(name)
            return Recorder(services, logs[name])

        return make

    host = ModuleHost(
        [
            ModuleInfo("a", "A", create("a")),
            ModuleInfo("b", "B", create("b"), follows),
        ],
        NoActions(),
        lambda ids, **how: None,
        drop_after=drop_after,
    )
    return host, logs, made


LIBRARY = cast(Any, object())


def test_modules_are_made_when_first_shown() -> None:
    host, logs, made = make_host()
    host.show("b")
    # Nothing before the library is open.
    assert made == []
    host.open(LIBRARY, cast(Any, "first"))
    assert made == ["b"]
    assert logs["b"] == [("collection", "first"), ("context", None), ("shown", None)]
    host.show("a")
    assert made == ["b", "a"]
    assert logs["b"][-1] == ("hidden", None)
    host.show("b")
    assert made == ["b", "a"]
    assert logs["b"][-1] == ("shown", None)
    host.close()
    assert logs["a"][-1] == logs["b"][-1] == ("closed", None)


def test_only_the_module_shown_gets_updates() -> None:
    host, logs, _ = make_host()
    host.open(LIBRARY, cast(Any, "first"))
    host.show("b")
    host.show("a")
    logs["b"].clear()
    host.set_collection(cast(Any, "second"))
    host.set_collection(cast(Any, "third"))
    host.select(Context(track=1))
    assert logs["b"] == []
    assert logs["a"][-2:] == [("collection", "third"), ("context", Context(track=1))]
    # Shown again, it hears what changed meanwhile, once.
    host.show("b")
    assert logs["b"] == [
        ("collection", "third"),
        ("context", Context(track=1)),
        ("shown", None),
    ]
    # Shown again without changes, nothing but that.
    host.show("a")
    logs["a"].clear()
    host.show("a")
    host.show("b")
    host.show("a")
    assert logs["a"] == [("hidden", None), ("shown", None)]


def test_all_modules_hear_of_ratings() -> None:
    """A hidden one too: it has no other way to know."""
    host, logs, _ = make_host()
    host.open(LIBRARY, cast(Any, "first"))
    host.show("b")
    host.rated([1, 2])
    assert logs["a"][-1] == logs["b"][-1] == ("rated", [1, 2])


def test_the_context_follows_the_selection_or_playback() -> None:
    host, logs, _ = make_host(follows=Follow.PLAYBACK)
    host.open(LIBRARY, cast(Any, "first"))
    host.show("b")
    services = Services(host, "a")
    services.select(Context(track=1, release=2, artist="X"))
    host.playing(Context(track=5))
    assert host.context_of("a") == Context(track=1, release=2, artist="X")
    assert services.context == host.context_of("a")
    assert host.context_of("b") == Context(track=5)
    assert ("context", Context(track=5)) in logs["b"]
    # Pinned, it stays.
    host.pin("b", Context(release=9))
    host.playing(None)
    assert host.context_of("b") == Context(release=9)
    host.pin("b", None)
    assert host.context_of("b") is None
    # Following the selection instead.
    host.follow("b", Follow.SELECTION)
    assert logs["b"][-1] == ("context", Context(track=1, release=2, artist="X"))
    # The same context again isn't news.
    logs["b"].clear()
    host.select(Context(track=1, release=2, artist="X"))
    assert logs["b"] == []


def test_a_hidden_module_drops_its_caches_after_a_while(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # What the module had when the memory was given back.
    trimmed: list[Any] = []

    async def main() -> None:
        host, logs, _ = make_host(drop_after=0.05)
        monkeypatch.setattr(
            "roquette.modules.host.trim", lambda: trimmed.append(logs["b"][-1])
        )
        host.open(LIBRARY, cast(Any, "first"))
        host.show("b")
        host.show("a")
        await asyncio.sleep(0.1)
        assert logs["b"][-1] == ("dropped", None)
        assert trimmed == [("dropped", None)]
        assert ("dropped", None) not in logs["a"]
        # Shown again before the time is up, it keeps them.
        host.show("b")
        host.show("a")
        host.show("b")
        await asyncio.sleep(0.1)
        assert logs["b"].count(("dropped", None)) == 1
        assert logs["b"][-1] == ("shown", None)
        assert logs["a"][-1] == ("dropped", None)
        host.close()

    asyncio.run(main())


def test_a_module_beside_another(monkeypatch: pytest.MonkeyPatch) -> None:
    async def main() -> None:
        host, logs, made = make_host(drop_after=0.05)
        monkeypatch.setattr("roquette.modules.host.trim", lambda: None)

        def last(name: str) -> tuple[str, Any]:
            return logs[name][-1]

        host.open(LIBRARY, cast(Any, "first"))
        module = host.module("a")
        assert isinstance(module, Recorder)
        assert module.services.show_beside("b") is host.module("b")
        assert host.current == "a" and host.shown is module
        assert logs["b"] == [
            ("collection", "first"),
            ("context", None),
            ("shown", None),
        ]
        # It gets the updates, too, and keeps its caches.
        host.set_collection(cast(Any, "second"))
        assert last("a") == last("b") == ("collection", "second")
        host.select(Context(track=1))
        assert last("a") == last("b") == ("context", Context(track=1))
        # Shown on its own, it was there all along.
        host.show("b")
        assert last("a")[0] == "hidden"
        assert last("b") == ("context", Context(track=1))
        host.show("a")
        assert last("a")[0] == "shown"
        assert module.services.show_beside(None) is None
        assert last("b")[0] == "hidden"
        await asyncio.sleep(0.1)
        assert last("b")[0] == "dropped"
        assert ("dropped", None) not in logs["a"]
        assert made == ["a", "b"]
        host.close()

    asyncio.run(main())


def test_unknown_modules() -> None:
    host, _, _ = make_host()
    for other in ("a", "c"):
        with pytest.raises(ValueError, match="no module"):
            host.show_beside("a", other)
    with pytest.raises(ValueError, match="no module"):
        host.show("c")
    with pytest.raises(RuntimeError, match="isn't open"):
        _ = host.library
    with pytest.raises(RuntimeError, match="isn't loaded"):
        _ = host.collection
    with pytest.raises(ValueError, match="no modules"):
        ModuleHost([], NoActions(), lambda ids, **how: None)


def test_what_a_module_gets_from_the_host() -> None:
    """Its services: the library and its collection, the actions, and
    following and pinning its own context."""
    host, logs, _ = make_host()
    assert host.module("a") is None
    host.open(LIBRARY, cast(Any, "first"))
    module = host.module("a")
    assert isinstance(module, Recorder)
    assert host.shown is module
    services = module.services
    assert services.library is LIBRARY
    assert cast(Any, services.collection) == "first"
    assert isinstance(services.actions, NoActions)
    host.playing(Context(track=5))
    services.follow(Follow.PLAYBACK)
    assert logs["a"][-1] == ("context", Context(track=5))
    services.pin(Context(release=9))
    assert logs["a"][-1] == ("context", Context(release=9))
    host.close()
