# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Bringing the window to the front, when Roquette is started again or
MPRIS asks for it (`Raise`).

Slint's Python bindings have no call for it, and hiding the last window
to show it again ends the event loop. So, as ren does:

- On X11, the window manager is asked as a pager (the task bar) asks
  it, with a `_NET_ACTIVE_WINDOW` message of source 2, which window
  managers obey even with focus stealing prevention: it brings the
  window to the front, unminimised, and goes to its virtual desktop. The
  window is the one with this process' `_NET_WM_PID`. Through libxcb
  with ctypes: Xlib's errors would go to winit's handler (or end the
  process), xcb's come back with the reply.
- On Wayland, a compositor activates a window only with an activation
  token given for its surface, which Slint doesn't let Python reach:
  nothing happens there.
"""

import ctypes
import ctypes.util
import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

# The X protocol's constants.
_CLIENT_MESSAGE = 33
_SUBSTRUCTURE_NOTIFY = 1 << 19
_SUBSTRUCTURE_REDIRECT = 1 << 20
_ATOM_CARDINAL = 6
_ATOM_WINDOW = 33
# _NET_ACTIVE_WINDOW's source indication: a pager.
_SOURCE_PAGER = 2


def can_activate(environ: Mapping[str, str] = os.environ) -> bool:
    """Whether the window can be brought to the front: on X11, which
    winit uses where Wayland isn't there."""
    on_wayland = environ.get("WAYLAND_DISPLAY") or environ.get("WAYLAND_SOCKET")
    return bool(environ.get("DISPLAY")) and not on_wayland


def activate(pid: int | None = None) -> bool:
    """Ask the window manager to bring the window of process `pid` (this
    one) to the front; whether a window was found and asked for."""
    if not can_activate():
        return False
    xcb = _load()
    if xcb is None:
        return False
    with _connection(xcb) as (connection, root):
        if connection is None:
            return False
        pid = os.getpid() if pid is None else pid
        window = _find_window(xcb, connection, root, pid)
        if window is None:
            return False
        atom = _atom(xcb, connection, b"_NET_ACTIVE_WINDOW")
        if atom is None:
            return False
        event = _ClientMessage(
            response_type=_CLIENT_MESSAGE,
            format=32,
            window=window,
            type=atom,
            # The source, the time (none: the pager's request counts),
            # the window active now (none).
            data=(ctypes.c_uint32 * 5)(_SOURCE_PAGER, 0, 0, 0, 0),
        )
        xcb.xcb_send_event(
            connection,
            0,
            root,
            _SUBSTRUCTURE_NOTIFY | _SUBSTRUCTURE_REDIRECT,
            ctypes.cast(ctypes.byref(event), ctypes.c_char_p),
        )
        return bool(xcb.xcb_flush(connection) > 0)


class _ClientMessage(ctypes.Structure):
    """xcb_client_message_event_t, 32 bytes."""

    _fields_ = (
        ("response_type", ctypes.c_uint8),
        ("format", ctypes.c_uint8),
        ("sequence", ctypes.c_uint16),
        ("window", ctypes.c_uint32),
        ("type", ctypes.c_uint32),
        ("data", ctypes.c_uint32 * 5),
    )


class _Screen(ctypes.Structure):
    """The start of xcb_screen_t."""

    _fields_ = (("root", ctypes.c_uint32),)


class _ScreenIterator(ctypes.Structure):
    _fields_ = (
        ("data", ctypes.POINTER(_Screen)),
        ("rem", ctypes.c_int),
        ("index", ctypes.c_int),
    )


class _Cookie(ctypes.Structure):
    _fields_ = (("sequence", ctypes.c_uint),)


class _AtomReply(ctypes.Structure):
    _fields_ = (
        ("response_type", ctypes.c_uint8),
        ("pad0", ctypes.c_uint8),
        ("sequence", ctypes.c_uint16),
        ("length", ctypes.c_uint32),
        ("atom", ctypes.c_uint32),
    )


class _PropertyReply(ctypes.Structure):
    _fields_ = (
        ("response_type", ctypes.c_uint8),
        ("format", ctypes.c_uint8),
        ("sequence", ctypes.c_uint16),
        ("length", ctypes.c_uint32),
        ("type", ctypes.c_uint32),
        ("bytes_after", ctypes.c_uint32),
        ("value_len", ctypes.c_uint32),
        ("pad0", ctypes.c_uint8 * 12),
    )


class _TreeReply(ctypes.Structure):
    _fields_ = (
        ("response_type", ctypes.c_uint8),
        ("pad0", ctypes.c_uint8),
        ("sequence", ctypes.c_uint16),
        ("length", ctypes.c_uint32),
        ("root", ctypes.c_uint32),
        ("parent", ctypes.c_uint32),
        ("children_len", ctypes.c_uint16),
        ("pad1", ctypes.c_uint8 * 14),
    )


_xcb: Any = None

# Frees xcb's replies and errors.
_free = ctypes.CDLL(None).free
_free.argtypes = [ctypes.c_void_p]
_free.restype = None


def _load() -> Any:
    """libxcb with the signatures used, or None without it."""
    global _xcb
    if _xcb is not None:
        return _xcb
    name = ctypes.util.find_library("xcb")
    if name is None:
        return None
    try:
        xcb = ctypes.CDLL(name)
    except OSError:
        return None
    p, u32, u8 = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint8
    error = ctypes.POINTER(p)
    signatures: dict[str, tuple[Any, list[Any]]] = {
        "xcb_connect": (p, [ctypes.c_char_p, ctypes.POINTER(ctypes.c_int)]),
        "xcb_connection_has_error": (ctypes.c_int, [p]),
        "xcb_disconnect": (None, [p]),
        "xcb_get_setup": (p, [p]),
        "xcb_setup_roots_iterator": (_ScreenIterator, [p]),
        "xcb_screen_next": (None, [ctypes.POINTER(_ScreenIterator)]),
        "xcb_intern_atom": (_Cookie, [p, u8, ctypes.c_uint16, ctypes.c_char_p]),
        "xcb_intern_atom_reply": (ctypes.POINTER(_AtomReply), [p, _Cookie, error]),
        "xcb_get_property": (_Cookie, [p, u8, u32, u32, u32, u32, u32]),
        "xcb_get_property_reply": (
            ctypes.POINTER(_PropertyReply),
            [p, _Cookie, error],
        ),
        "xcb_get_property_value": (p, [ctypes.POINTER(_PropertyReply)]),
        "xcb_query_tree": (_Cookie, [p, u32]),
        "xcb_query_tree_reply": (ctypes.POINTER(_TreeReply), [p, _Cookie, error]),
        "xcb_query_tree_children": (
            ctypes.POINTER(u32),
            [ctypes.POINTER(_TreeReply)],
        ),
        "xcb_send_event": (_Cookie, [p, u8, u32, u32, ctypes.c_char_p]),
        "xcb_flush": (ctypes.c_int, [p]),
    }
    for function, (restype, argtypes) in signatures.items():
        method = getattr(xcb, function)
        method.restype = restype
        method.argtypes = argtypes
    _xcb = xcb
    return xcb


@contextmanager
def _connection(xcb: Any) -> Iterator[tuple[Any, int]]:
    """A connection to the display of $DISPLAY and its screen's root
    window, or None."""
    screen = ctypes.c_int(0)
    connection = xcb.xcb_connect(None, ctypes.byref(screen))
    try:
        if not connection or xcb.xcb_connection_has_error(connection):
            yield None, 0
            return
        roots = xcb.xcb_setup_roots_iterator(xcb.xcb_get_setup(connection))
        for _ in range(screen.value):
            if roots.rem <= 1:
                break
            xcb.xcb_screen_next(ctypes.byref(roots))
        yield connection, roots.data.contents.root
    finally:
        if connection:
            xcb.xcb_disconnect(connection)


def _reply(xcb: Any, function: str, connection: Any, cookie: _Cookie) -> Any:
    """The reply to a request, or None for an error (freed)."""
    error = ctypes.c_void_p()
    reply = getattr(xcb, function)(connection, cookie, ctypes.byref(error))
    if error:
        _free(error)
    return reply if reply else None


def _atom(xcb: Any, connection: Any, name: bytes) -> int | None:
    """The atom of `name`, if the server has it (none made)."""
    cookie = xcb.xcb_intern_atom(connection, 1, len(name), name)
    reply = _reply(xcb, "xcb_intern_atom_reply", connection, cookie)
    if reply is None:
        return None
    try:
        atom = int(reply.contents.atom)
        return atom or None
    finally:
        _free(reply)


def _cardinals(
    xcb: Any, connection: Any, window: int, atom: int, kind: int
) -> list[int]:
    """A property of 32-bit values of a window; empty without it."""
    cookie = xcb.xcb_get_property(connection, 0, window, atom, kind, 0, 1 << 16)
    reply = _reply(xcb, "xcb_get_property_reply", connection, cookie)
    if reply is None:
        return []
    try:
        if reply.contents.format != 32 or reply.contents.type != kind:
            return []
        values = ctypes.cast(
            xcb.xcb_get_property_value(reply), ctypes.POINTER(ctypes.c_uint32)
        )
        return [int(value) for value in values[: reply.contents.value_len]]
    finally:
        _free(reply)


def _children(xcb: Any, connection: Any, window: int) -> list[int]:
    cookie = xcb.xcb_query_tree(connection, window)
    reply = _reply(xcb, "xcb_query_tree_reply", connection, cookie)
    if reply is None:
        return []
    try:
        children = xcb.xcb_query_tree_children(reply)
        return [int(child) for child in children[: reply.contents.children_len]]
    finally:
        _free(reply)


def _find_window(xcb: Any, connection: Any, root: int, pid: int) -> int | None:
    """The top-level window of process `pid`: among the window manager's
    clients, or without one, the root window's children."""
    pid_atom = _atom(xcb, connection, b"_NET_WM_PID")
    if pid_atom is None:
        return None
    clients_atom = _atom(xcb, connection, b"_NET_CLIENT_LIST")
    windows = (
        _cardinals(xcb, connection, root, clients_atom, _ATOM_WINDOW)
        if clients_atom is not None
        else []
    ) or _children(xcb, connection, root)
    for window in windows:
        if _cardinals(xcb, connection, window, pid_atom, _ATOM_CARDINAL) == [pid]:
            return window
    return None
