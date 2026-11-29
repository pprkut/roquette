# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Slint components and globals whose names are checked."""

from types import SimpleNamespace

import pytest

from roquette.ui.checked import Checked, checked


class Global:
    """Stands in for a Slint global: its names are class attributes."""

    title = ""
    volume = 0.0


class Component:
    title = ""
    Transport = Global()


for kind in (Global, Component):
    kind.__module__ = "slint"


def test_known_names() -> None:
    component = Component()
    wrapped = checked(component)
    assert isinstance(wrapped, Checked)
    wrapped.title = "Roquette"
    assert component.title == "Roquette"
    assert wrapped.title == "Roquette"
    # The global read through it is checked too.
    transport = wrapped.Transport
    assert isinstance(transport, Checked)
    transport.volume = 1.5
    assert Component.Transport.volume == 1.5


def test_unknown_names() -> None:
    wrapped = checked(Component())
    with pytest.raises(AttributeError, match="'subtitle'"):
        wrapped.subtitle = "Roquette"
    with pytest.raises(AttributeError, match="'Playlist'"):
        _ = wrapped.Playlist
    with pytest.raises(AttributeError, match="'rating'"):
        wrapped.Transport.rating = "?"


def test_anything_else_as_it_is() -> None:
    stand_in = SimpleNamespace()
    assert checked(stand_in) is stand_in
