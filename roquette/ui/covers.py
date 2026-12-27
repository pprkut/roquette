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
    """By album id; `loaded` is told of each cover that was loading."""

    def __init__(
        self,
        size: int,
        thumbnails: Path | None,
        inbox: Inbox | None,
        cache_bytes: int,
        loaded: Callable[[int], None],
    ) -> None:
        self.size = size
        self._thumbnails = thumbnails
        self._inbox = inbox
        self._tell = loaded
        self._loader: CoverLoader[int] | None = None
        self._cache: ImageCache[int, slint.Image] = ImageCache(cache_bytes)
        # Releases whose cover can't be read.
        self._missing: set[int] = set()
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
        image = self._cache.get(album_id)
        if image is not None:
            return Cover(image, True, False)
        if path is None or album_id in self._missing:
            return Cover(self._empty, False, False)
        self._request(album_id, path)
        return Cover(self._empty, True, True)

    @property
    def none(self) -> Cover:
        """For a row without a cover."""
        return Cover(self._empty, False, False)

    def retry(self) -> None:
        """Those that couldn't be read may be there now."""
        self._missing.clear()

    def drop(self) -> None:
        self._cache.clear()
        self._missing.clear()
        if self._loader is not None:
            self._loader.cancel_all()

    def close(self) -> None:
        if self._loader is not None:
            self._loader.close()
            self._loader = None
        self._cache.clear()

    def _request(self, album_id: int, path: Path) -> None:
        if self._inbox is None:
            return
        if self._loader is None:
            inbox = self._inbox

            def deliver(album_id: int, pixels: Pixels | None) -> None:
                inbox.post(self._loaded, album_id, pixels)

            self._loader = CoverLoader(self.size, self._thumbnails, deliver)
        self._loader.request(album_id, path)

    def _loaded(self, album_id: int, pixels: Pixels | None) -> None:
        if pixels is None:
            self._missing.add(album_id)
        else:
            shape = (pixels.height, pixels.width, 3)
            image = slint.Image.load_from_array(
                memoryview(pixels.data).cast("B", shape)
            )
            self._cache.put(album_id, image, len(pixels.data))
            self.loaded += 1
        self._tell(album_id)
