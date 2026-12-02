# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Bringing the window to the front on X11 (`roquette.ui.activation`)."""

import asyncio
import os

import pytest

from roquette.ui import activation


def test_can_activate() -> None:
    assert activation.can_activate({"DISPLAY": ":0"})
    assert not activation.can_activate({})
    assert not activation.can_activate({"DISPLAY": ":0", "WAYLAND_DISPLAY": "w"})
    assert not activation.can_activate({"WAYLAND_SOCKET": "3", "DISPLAY": ":0"})


def test_nothing_on_wayland(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    assert not activation.activate()


@pytest.mark.display
def test_the_window_of_this_process() -> None:
    """Found by its _NET_WM_PID; without a window manager, among the root
    window's children, and the message goes to the root window."""
    import slint

    from roquette.ui.window import load_ui

    window = load_ui("empty_window").EmptyWindow()
    window.show()
    found: list[bool] = []

    async def main() -> None:
        await asyncio.sleep(0.3)
        found.append(activation.activate())
        # No window of another process.
        found.append(activation.activate(os.getpid() + 1))
        slint.quit_event_loop()

    slint.run_event_loop(main())
    window.hide()
    assert found == [True, False]
