# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The covers of releases in a view's rows, as Slint images: loaded when
a row shows them, on a worker made once the first one is, and kept in a
cache bounded by its size in bytes."""

from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import slint

from roquette.covers import CoverLoader, ImageCache, Pixels
from roquette.threads import Inbox


class Cover(NamedTuple):
    # Empty unless it's there.
    image: slint.Image
    # There's one, or it's being loaded: else the placeholder is shown.
    has_cover: bool
    # `loaded` will be called once it's there, or can't be read.
    loading: bool


class ReleaseCovers:
    """By album id; `loaded` is told of each cover that was loading.

    A release's cover may become another file, or none, while it's cached
    or loading: each is known by its path, too."""

    def __init__(
        self,
        size: int,
        thumbnails: Path | None,
        inbox: Inbox,
        cache_bytes: int,
        loaded: Callable[[int], None],
        min_entries: int = 64,
    ) -> None:
        """At least `min_entries` stay cached (`ImageCache`)."""
        self.size = size
        self._thumbnails = thumbnails
        self._inbox = inbox
        self._tell = loaded
        self._loader: CoverLoader[tuple[int, Path]] | None = None
        self._cache: ImageCache[int, tuple[Path, slint.Image]] = ImageCache(
            cache_bytes, min_entries
        )
        # How many the loader keeps waiting, at least.
        self._shown = 64
        # The covers asked for last, while they're loaded.
        self._wanted: dict[int, Path] = {}
        # The covers that can't be read.
        self._missing: dict[int, Path] = {}
        self._empty = slint.Image()
        # How many were loaded, for the measurements.
        self.loaded = 0

    @property
    def cached(self) -> tuple[int, int]:
        """How many covers are cached, and their size in bytes."""
        return len(self._cache), self._cache.bytes

    @property
    def max_bytes(self) -> int:
        return self._cache.max_bytes

    def get(self, album_id: int, path: Path | None) -> Cover:
        """The cover in the file `path` of the release `album_id`."""
        cached = self._cache.get(album_id)
        if cached is not None:
            if cached[0] == path:
                return Cover(cached[1], True, False)
            self._cache.discard(album_id)
        if path is None:
            self._wanted.pop(album_id, None)
            return self.none
        if self._missing.get(album_id) == path:
            return self.none
        self._request(album_id, path)
        return Cover(self._empty, True, True)

    @property
    def none(self) -> Cover:
        """For a row without a cover."""
        return Cover(self._empty, False, False)

    def set_shown(self, covers: int) -> None:
        """Up to `covers` are shown at once: that many are loaded."""
        self._shown = max(64, covers)
        if self._loader is not None:
            self._loader.set_max_pending(self._shown)

    def retry(self) -> None:
        """Those that couldn't be read may be there now."""
        self._missing.clear()

    def cancel(self) -> None:
        """The covers that are waiting aren't shown any more."""
        if self._loader is not None:
            self._loader.cancel_all()

    def drop(self) -> None:
        self._cache.clear()
        self._wanted.clear()
        self._missing.clear()
        self.cancel()

    def close(self) -> None:
        if self._loader is not None:
            self._loader.close()
            self._loader = None
        self._cache.clear()
        self._wanted.clear()

    def _request(self, album_id: int, path: Path) -> None:
        self._wanted[album_id] = path
        if self._loader is None:
            inbox = self._inbox

            def deliver(cover: tuple[int, Path], pixels: Pixels | None) -> None:
                inbox.post(self._loaded, *cover, pixels)

            self._loader = CoverLoader(
                self.size, self._thumbnails, deliver, self._shown
            )
        self._loader.request((album_id, path), path)

    def _loaded(self, album_id: int, path: Path, pixels: Pixels | None) -> None:
        if self._wanted.get(album_id) != path:
            # The release has another cover by now, which `loaded` will be
            # told of, or none.
            return
        del self._wanted[album_id]
        if pixels is None:
            self._missing[album_id] = path
        else:
            shape = (pixels.height, pixels.width, 3)
            image = slint.Image.load_from_array(
                memoryview(pixels.data).cast("B", shape)
            )
            self._cache.put(album_id, (path, image), len(pixels.data))
            self.loaded += 1
        self._tell(album_id)
