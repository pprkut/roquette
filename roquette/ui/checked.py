# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Slint components and globals whose names are checked.

Slint's Python wrappers take any attribute (slint 1.19.1b1): a misspelt
property is set on the Python object and nothing happens, a misspelt
callback is never called. `checked()` wraps them so that a name the
`.slint` file doesn't declare raises `AttributeError`; a global read
from a checked component is checked too. Anything else (the tests'
stand-ins) is returned as it is.
"""

from typing import Any


def checked(target: Any) -> Any:
    if type(target).__module__ != "slint":
        return target
    return Checked(target)


class Checked:
    __slots__ = ("_names", "_target")

    def __init__(self, target: Any) -> None:
        object.__setattr__(self, "_target", target)
        object.__setattr__(self, "_names", frozenset(dir(type(target))))

    def _check(self, name: str) -> None:
        if name not in self._names:
            raise AttributeError(
                f"the Slint {type(self._target).__name__} has no property,"
                f" callback or global {name!r}"
            )

    def __getattr__(self, name: str) -> Any:
        self._check(name)
        return checked(getattr(self._target, name))

    def __setattr__(self, name: str, value: Any) -> None:
        self._check(name)
        setattr(self._target, name, value)
