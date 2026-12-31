# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Secrets in the desktop's Secret Service (KDE's wallet, GNOME's
keyring, KeePassXC), for what isn't in the beets config: Last.fm's
session key.

Through dbus-fast, which is there for MPRIS, rather than `keyring`, whose
SecretStorage brings `cryptography` and costs 17 MiB
(docs/decisions/0019-scrobbling.md). The secret crosses the user's own
session bus as it is ("plain"), as the specification allows
(https://specifications.freedesktop.org/secret-service-spec/).
"""

import asyncio
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any, Protocol

from dbus_fast import BusType, Message, MessageType, Variant
from dbus_fast.aio import MessageBus

BUS_NAME = "org.freedesktop.secrets"
PATH = "/org/freedesktop/secrets"
SERVICE = "org.freedesktop.Secret.Service"
COLLECTION = "org.freedesktop.Secret.Collection"
ITEM = "org.freedesktop.Secret.Item"
PROMPT = "org.freedesktop.Secret.Prompt"
# Instead of an object's path: there's none.
NOTHING = "/"

# Seconds for a call; the service may have to be started for it.
TIMEOUT = 30.0


class SecretError(Exception):
    """The Secret Service isn't there, or doesn't give or take a secret;
    the message is for the user."""


class SecretStore(Protocol):
    """Each secret is known by its attributes, which aren't secret. The
    methods raise `SecretError`, and may wait for the user to unlock the
    store."""

    async def get(self, attributes: Mapping[str, str]) -> str | None: ...

    async def set(
        self, attributes: Mapping[str, str], label: str, secret: str
    ) -> None: ...

    async def delete(self, attributes: Mapping[str, str]) -> bool:
        """Whether there was one."""
        ...


class SecretService:
    """Connected to the bus only for the time of each call."""

    def __init__(self, bus_address: str | None = None) -> None:
        self._address = bus_address

    async def get(self, attributes: Mapping[str, str]) -> str | None:
        async with self._connected() as connection:
            items = await connection.find(attributes)
            if not items:
                return None
            session = await connection.session()
            secret = await connection.call(items[0], ITEM, "GetSecret", "o", [session])
            return bytes(secret[0][2]).decode(errors="replace")

    async def set(self, attributes: Mapping[str, str], label: str, secret: str) -> None:
        async with self._connected() as connection:
            collection = (
                await connection.call(PATH, SERVICE, "ReadAlias", "s", ["default"])
            )[0]
            if collection == NOTHING:
                raise SecretError("there's no default wallet or keyring")
            await connection.unlock([collection])
            session = await connection.session()
            properties = {
                f"{ITEM}.Label": Variant("s", label),
                f"{ITEM}.Attributes": Variant("a{ss}", dict(attributes)),
            }
            value = [session, b"", secret.encode(), "text/plain; charset=utf8"]
            _, prompt = await connection.call(
                collection,
                COLLECTION,
                "CreateItem",
                "a{sv}(oayays)b",
                [properties, value, True],
            )
            await connection.prompt(prompt)

    async def delete(self, attributes: Mapping[str, str]) -> bool:
        async with self._connected() as connection:
            items = await connection.find(attributes)
            for item in items:
                prompt = (await connection.call(item, ITEM, "Delete"))[0]
                await connection.prompt(prompt)
            return bool(items)

    @asynccontextmanager
    async def _connected(self) -> AsyncIterator["_Connection"]:
        try:
            bus = await MessageBus(self._address, bus_type=BusType.SESSION).connect()
        except Exception as error:
            # What dbus-fast raises without a bus: OSError, its own errors,
            # and more.
            raise SecretError(f"there's no session bus: {error}") from error
        try:
            yield _Connection(bus)
        finally:
            bus.disconnect()


class _Connection:
    def __init__(self, bus: MessageBus) -> None:
        self._bus = bus

    async def call(
        self,
        path: str,
        interface: str,
        member: str,
        signature: str = "",
        body: list[Any] | None = None,
        *,
        destination: str = BUS_NAME,
    ) -> list[Any]:
        message = Message(
            destination=destination,
            path=path,
            interface=interface,
            member=member,
            signature=signature,
            body=body or [],
        )
        try:
            async with asyncio.timeout(TIMEOUT):
                reply = await self._bus.call(message)
        except TimeoutError as error:
            raise SecretError("the Secret Service doesn't answer") from error
        except (OSError, EOFError) as error:
            raise SecretError(f"the session bus is gone: {error}") from error
        if reply is None or reply.message_type is MessageType.ERROR:
            reason = reply.body[0] if reply is not None and reply.body else "no reason"
            raise SecretError(f"the Secret Service: {reason}")
        return list(reply.body)

    async def session(self) -> str:
        """The session secrets are exchanged in; it ends with the
        connection."""
        found = await self.call(
            PATH, SERVICE, "OpenSession", "sv", ["plain", Variant("s", "")]
        )
        return str(found[1])

    async def find(self, attributes: Mapping[str, str]) -> list[str]:
        """The items with the attributes, unlocked."""
        unlocked, locked = await self.call(
            PATH, SERVICE, "SearchItems", "a{ss}", [dict(attributes)]
        )
        if not unlocked and locked:
            await self.unlock(locked)
            return [str(path) for path in locked]
        return [str(path) for path in unlocked]

    async def unlock(self, objects: list[str]) -> None:
        _, prompt = await self.call(PATH, SERVICE, "Unlock", "ao", [objects])
        await self.prompt(prompt)

    async def prompt(self, path: str) -> None:
        """Have the service ask the user, if it wants to, and wait for the
        answer, however long it takes."""
        if path == NOTHING:
            return
        completed: asyncio.Future[bool] = asyncio.get_running_loop().create_future()

        def received(message: Message) -> None:
            if (
                message.message_type is MessageType.SIGNAL
                and message.path == path
                and message.interface == PROMPT
                and message.member == "Completed"
                and not completed.done()
            ):
                completed.set_result(bool(message.body[0]))

        self._bus.add_message_handler(received)
        try:
            await self.call(
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "AddMatch",
                "s",
                [f"type='signal',interface='{PROMPT}',path='{path}'"],
                destination="org.freedesktop.DBus",
            )
            await self.call(path, PROMPT, "Prompt", "s", [""])
            gone = asyncio.ensure_future(
                self._bus.wait_for_disconnect()  # type: ignore[no-untyped-call]
            )
            try:
                await asyncio.wait(
                    [completed, gone], return_when=asyncio.FIRST_COMPLETED
                )
            finally:
                gone.cancel()
            if not completed.done():
                raise SecretError("the session bus is gone")
            if completed.result():
                raise SecretError("the wallet or keyring wasn't unlocked")
        finally:
            self._bus.remove_message_handler(received)
