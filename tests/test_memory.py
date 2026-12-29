# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

import ctypes
import platform
from types import SimpleNamespace
from typing import Any

import pytest

from roquette import memory


@pytest.mark.skipif(platform.libc_ver()[0] != "glibc", reason="glibc only")
def test_one_arena() -> None:
    assert memory.one_arena()


def test_one_arena_without_mallopt(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not glibc: nothing to set."""

    def library(name: Any) -> Any:
        return SimpleNamespace()

    monkeypatch.setattr(ctypes, "CDLL", library)
    assert not memory.one_arena()


def test_trim(monkeypatch: pytest.MonkeyPatch) -> None:
    memory.trim()
    trimmed: list[int] = []

    def library(name: Any) -> Any:
        return SimpleNamespace(malloc_trim=trimmed.append)

    monkeypatch.setattr(ctypes, "CDLL", library)
    memory.trim()
    assert trimmed == [0]


def test_trim_without_malloc_trim(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not glibc: nothing is done."""

    def library(name: Any) -> Any:
        return SimpleNamespace()

    monkeypatch.setattr(ctypes, "CDLL", library)
    memory.trim()
