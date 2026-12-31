# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The Secret Service's client, on a bus and a service of the tests' own."""

import asyncio
import os
import signal
from collections.abc import Awaitable, Callable
from typing import Annotated, Any

import pytest
from dbus_fast import DBusError, Message
from dbus_fast.aio import MessageBus
from dbus_fast.annotations import DBusSignature
from dbus_fast.service import ServiceInterface, dbus_method, dbus_signal

from roquette.settings import secrets as module
from roquette.settings.secrets import (
    BUS_NAME,
    COLLECTION,
    ITEM,
    PATH,
    PROMPT,
    SERVICE,
    SecretError,
    SecretService,
)

Str = Annotated[str, DBusSignature("s")]
Path = Annotated[str, DBusSignature("o")]
Paths = Annotated[list[str], DBusSignature("ao")]
Attributes = Annotated[dict[str, str], DBusSignature("a{ss}")]
Properties = Annotated[dict[str, Any], DBusSignature("a{sv}")]
Secret = Annotated[list[Any], DBusSignature("(oayays)")]

MINE = {"application": "roquette", "service": "last.fm"}
WALLET = f"{PATH}/collection/wallet"


class Keyring:
    """What the fake service holds."""

    def __init__(self, bus: MessageBus) -> None:
        self.bus = bus
        self.items: dict[str, Item] = {}
        self.locked = False
        self.has_default = True
        # Whether the user unlocks it when asked.
        self.dismisses = False
        self.prompts = 0
        # Prompts and calls it leaves without an answer.
        self.ignores = False

    def prompt(self) -> str:
        """The path of a prompt that unlocks it."""
        self.prompts += 1
        path = f"{PATH}/prompt/p{self.prompts}"
        self.bus.export(path, Prompt(self))
        return path


class Prompt(ServiceInterface):
    def __init__(self, keyring: Keyring) -> None:
        super().__init__(PROMPT)
        self.keyring = keyring

    @dbus_method()
    def Prompt(self, window: Str) -> None:
        keyring = self.keyring
        if keyring.ignores:
            return
        if not keyring.dismisses:
            keyring.locked = False
        asyncio.get_running_loop().call_later(0.01, self.Completed, keyring.dismisses)

    @dbus_signal()
    def Completed(self, dismissed: bool) -> Annotated[Any, DBusSignature("bv")]:
        from dbus_fast import Variant

        return [dismissed, Variant("s", "")]


class Item(ServiceInterface):
    def __init__(self, keyring: Keyring, path: str, properties: Any, secret: Any):
        super().__init__(ITEM)
        self.keyring = keyring
        self.path = path
        self.label = properties[f"{ITEM}.Label"].value
        self.attributes = properties[f"{ITEM}.Attributes"].value
        self.secret = secret

    @dbus_method()
    def GetSecret(self, session: Path) -> Secret:
        if self.keyring.locked:
            raise DBusError("org.freedesktop.Secret.Error.IsLocked", "locked")
        return [session, *self.secret[1:]]

    @dbus_method()
    def Delete(self) -> Path:
        del self.keyring.items[self.path]
        return "/"


class Collection(ServiceInterface):
    def __init__(self, keyring: Keyring) -> None:
        super().__init__(COLLECTION)
        self.keyring = keyring

    @dbus_method()
    def CreateItem(
        self,
        properties: Properties,
        secret: Secret,
        replace: Annotated[bool, DBusSignature("b")],
    ) -> Annotated[list[str], DBusSignature("oo")]:
        keyring = self.keyring
        if keyring.locked:
            raise DBusError("org.freedesktop.Secret.Error.IsLocked", "locked")
        attributes = properties[f"{ITEM}.Attributes"].value
        same = [p for p, i in keyring.items.items() if i.attributes == attributes]
        path = same[0] if same and replace else f"{WALLET}/{len(keyring.items)}"
        if same:
            keyring.bus.unexport(path)
        keyring.items[path] = Item(keyring, path, properties, secret)
        keyring.bus.export(path, keyring.items[path])
        return [path, "/"]


class Service(ServiceInterface):
    def __init__(self, keyring: Keyring) -> None:
        super().__init__(SERVICE)
        self.keyring = keyring

    @dbus_method()
    def OpenSession(
        self, algorithm: Str, input: Annotated[Any, DBusSignature("v")]
    ) -> Annotated[list[Any], DBusSignature("vo")]:
        assert algorithm == "plain"
        return [input, f"{PATH}/session/1"]

    @dbus_method()
    def SearchItems(
        self, attributes: Attributes
    ) -> Annotated[list[Any], DBusSignature("aoao")]:
        found = [
            path
            for path, item in self.keyring.items.items()
            if attributes.items() <= item.attributes.items()
        ]
        return [[], found] if self.keyring.locked else [found, []]

    @dbus_method()
    def Unlock(self, objects: Paths) -> Annotated[list[Any], DBusSignature("aoo")]:
        if not self.keyring.locked:
            return [objects, "/"]
        return [[], self.keyring.prompt()]

    @dbus_method()
    async def ReadAlias(self, name: Str) -> Path:
        if self.keyring.ignores:
            await asyncio.sleep(60)
        return WALLET if self.keyring.has_default else "/"


def with_keyring(
    address: str, scenario: Callable[[Keyring, SecretService], Awaitable[None]]
) -> None:
    async def main() -> None:
        bus = await MessageBus(address).connect()
        keyring = Keyring(bus)
        bus.export(PATH, Service(keyring))
        bus.export(WALLET, Collection(keyring))
        await bus.request_name(BUS_NAME)
        try:
            await asyncio.wait_for(scenario(keyring, SecretService(address)), 20)
        finally:
            bus.disconnect()

    asyncio.run(main())


def test_a_secret(bus_address: str) -> None:
    async def scenario(keyring: Keyring, secrets: SecretService) -> None:
        assert await secrets.get(MINE) is None
        assert not await secrets.delete(MINE)
        await secrets.set({**MINE, "service": "other"}, "Other", "no")
        await secrets.set(MINE, "Roquette: Last.fm", "first")
        assert await secrets.get(MINE) == "first"
        await secrets.set(MINE, "Roquette: Last.fm", "sécond")
        assert await secrets.get(MINE) == "sécond"
        assert [item.label for item in keyring.items.values()] == [
            "Other",
            "Roquette: Last.fm",
        ]
        assert await secrets.delete(MINE)
        assert await secrets.get(MINE) is None
        assert len(keyring.items) == 1
        assert keyring.prompts == 0

    with_keyring(bus_address, scenario)


def test_unlocking(bus_address: str) -> None:
    async def scenario(keyring: Keyring, secrets: SecretService) -> None:
        keyring.locked = True
        await secrets.set(MINE, "Roquette", "secret")
        assert keyring.prompts == 1
        keyring.locked = True
        assert await secrets.get(MINE) == "secret"
        assert keyring.prompts == 2
        # The user doesn't want to.
        keyring.locked = keyring.dismisses = True
        with pytest.raises(SecretError, match="wasn't unlocked"):
            await secrets.get(MINE)

    with_keyring(bus_address, scenario)


def test_no_default_keyring(bus_address: str) -> None:
    async def scenario(keyring: Keyring, secrets: SecretService) -> None:
        keyring.has_default = False
        with pytest.raises(SecretError, match="no default"):
            await secrets.set(MINE, "Roquette", "secret")

    with_keyring(bus_address, scenario)


def test_no_answer(bus_address: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "TIMEOUT", 0.2)

    async def scenario(keyring: Keyring, secrets: SecretService) -> None:
        keyring.ignores = True
        with pytest.raises(SecretError, match="doesn't answer"):
            await secrets.set(MINE, "Roquette", "secret")

    with_keyring(bus_address, scenario)


def test_the_bus_ends_during_a_prompt(bus_address: str) -> None:
    """At the end of the session: it isn't waited for forever."""

    async def scenario(keyring: Keyring, secrets: SecretService) -> None:
        reply = await keyring.bus.call(
            Message(
                destination="org.freedesktop.DBus",
                path="/org/freedesktop/DBus",
                interface="org.freedesktop.DBus",
                member="GetConnectionUnixProcessID",
                signature="s",
                body=["org.freedesktop.DBus"],
            )
        )
        daemon = reply.body[0]
        await secrets.set(MINE, "Roquette", "secret")
        keyring.locked = keyring.ignores = True
        waiting = asyncio.ensure_future(secrets.get(MINE))
        while not keyring.prompts:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.1)
        assert not waiting.done()
        os.kill(daemon, signal.SIGTERM)
        with pytest.raises(SecretError, match="session bus is gone"):
            await waiting

    with_keyring(bus_address, scenario)


def test_no_secret_service(bus_address: str) -> None:
    with pytest.raises(SecretError, match=r"org\.freedesktop\.secrets"):
        asyncio.run(SecretService(bus_address).get(MINE))


def test_no_bus(tmp_path: Any) -> None:
    address = f"unix:path={tmp_path / 'none'}"
    with pytest.raises(SecretError, match="no session bus"):
        asyncio.run(SecretService(address).get(MINE))
