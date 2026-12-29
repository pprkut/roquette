# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Cover images, decoded off the UI thread at the size they're shown at.

Covers come from the shared freedesktop thumbnail cache when it has a
current thumbnail of the file, and are added to it otherwise, so file
managers and roquette share the work
(https://specifications.freedesktop.org/thumbnail-spec/latest/). It has
thumbnails of several sizes; the smallest that needn't be scaled up is
used, but none below "large": 256 px for a cover shown at up to that
many physical pixels, 512 ("x-large") above it, as on a 2× display.
"""

import contextlib
import ctypes
import hashlib
import os
import tempfile
import threading
import urllib.parse
from collections import OrderedDict
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image, PngImagePlugin

# The thumbnails' sizes, and their directories in the cache.
SIZES = ((256, "large"), (512, "x-large"), (1024, "xx-large"))

# zlib's level for the thumbnails written. Pillow's default (6) took
# 12.4 ms a thumbnail of the dev library's, as long as decoding its cover;
# 1 takes 3.8 ms, for files 6 % larger that read back as fast.
THUMBNAIL_COMPRESSION = 1


@dataclass(frozen=True, slots=True)
class Pixels:
    """RGB pixels, 3 bytes each, row by row."""

    width: int
    height: int
    data: bytes


def file_uri(path: Path) -> str:
    """The URI the thumbnail cache knows `path` by, as GLib makes it.

    The cache names thumbnails by the MD5 of this URI, so it must be
    escaped exactly as other programs escape it: `Path.as_uri()` escapes
    characters such as `'`, `(` and `,` that GLib leaves as they are.
    """
    quoted = urllib.parse.quote(os.fsencode(path.absolute()), safe="/!$&'()*+,:=@~")
    return f"file://{quoted}"


def thumbnail_size(size: int) -> tuple[int, str]:
    """The size of the thumbnails for covers of `size` pixels, and their
    directory: the largest for a cover that's larger still."""
    return next((s for s in SIZES if s[0] >= size), SIZES[-1])


def thumbnail_path(thumbnails: Path, original: Path, size: int) -> Path:
    """The thumbnail of `original` for a cover of `size` pixels."""
    name = hashlib.md5(file_uri(original).encode()).hexdigest()
    return thumbnails / thumbnail_size(size)[1] / f"{name}.png"


def load_cover(original: Path, size: int, thumbnails: Path | None) -> Pixels:
    """The cover in `original`, scaled to fit `size` × `size` pixels.

    Raises OSError (or a Pillow error) if it can't be read.
    """
    mtime = int(original.stat().st_mtime)
    image = None
    thumbnail = None
    if thumbnails is not None:
        thumbnail = thumbnail_path(thumbnails, original, size)
        image = _read_thumbnail(thumbnail, mtime)
    if image is None:
        with Image.open(original) as full:
            # JPEG decodes straight to a fraction of its size.
            large, _ = thumbnail_size(size)
            full.draft("RGB", (large, large))
            image = full.convert("RGB")
        image.thumbnail((large, large), Image.Resampling.LANCZOS)
        if thumbnail is not None:
            _write_thumbnail(thumbnail, original, mtime, image)
    image = image.convert("RGB")
    image.thumbnail((size, size), Image.Resampling.LANCZOS)
    return Pixels(image.width, image.height, image.tobytes())


def _read_thumbnail(path: Path, mtime: int) -> Image.Image | None:
    try:
        with Image.open(path) as thumbnail:
            if thumbnail.info.get("Thumb::MTime") != str(mtime):
                return None
            thumbnail.load()
            return thumbnail.copy()
    except (OSError, SyntaxError, ValueError):
        return None


def _write_thumbnail(
    path: Path, original: Path, mtime: int, image: Image.Image
) -> None:
    info = PngImagePlugin.PngInfo()
    info.add_text("Thumb::URI", file_uri(original))
    info.add_text("Thumb::MTime", str(mtime))
    info.add_text("Thumb::Size", str(original.stat().st_size))
    info.add_text("Software", "Roquette")
    # Written next to its place and renamed, so other programs never see
    # half a thumbnail; private, as the spec asks.
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=path.parent, suffix=".png")
    except OSError:
        return
    temp = Path(name)
    try:
        with os.fdopen(fd, "wb") as file:
            image.save(file, "PNG", pnginfo=info, compress_level=THUMBNAIL_COMPRESSION)
        temp.replace(path)
    except OSError:
        temp.unlink(missing_ok=True)


def _malloc_trim() -> Callable[[int], int] | None:
    try:
        trim: Callable[[int], int] = ctypes.CDLL(None).malloc_trim
    except (OSError, AttributeError):
        # Not glibc.
        return None
    return trim


_MALLOC_TRIM = _malloc_trim()


type Deliver[K] = Callable[[K, Pixels | None], None]


class CoverLoader[K: Hashable]:
    """Loads covers on a worker thread at low priority, newest request first.

    Only the newest `max_pending` requests are kept: while the user
    scrolls, covers that scrolled out of view again before their turn are
    dropped. The limit must be at least the number of covers on screen
    (`set_max_pending`), or some of those are dropped, too. `deliver` is
    called on the worker thread with the key and the pixels (None if the
    cover can't be read); it hands them to the event loop.
    """

    def __init__(
        self,
        size: int,
        thumbnails: Path | None,
        deliver: Deliver[K],
        max_pending: int = 64,
    ) -> None:
        self.size = size
        self._thumbnails = thumbnails
        self._deliver = deliver
        self._max_pending = max_pending
        self._pending: OrderedDict[K, Path] = OrderedDict()
        self._loading: K | None = None
        self._wake = threading.Condition()
        self._closed = False
        self._thread = threading.Thread(
            target=self._run, name="roquette covers", daemon=True
        )
        self._thread.start()

    def request(self, key: K, path: Path) -> None:
        with self._wake:
            if key == self._loading:
                return
            self._pending[key] = path
            self._pending.move_to_end(key)
            while len(self._pending) > self._max_pending:
                self._pending.popitem(last=False)
            self._wake.notify()

    def set_max_pending(self, max_pending: int) -> None:
        with self._wake:
            self._max_pending = max_pending

    def cancel_all(self) -> None:
        with self._wake:
            self._pending.clear()

    def close(self) -> None:
        with self._wake:
            self._closed = True
            self._pending.clear()
            self._wake.notify()
        self._thread.join()

    def _run(self) -> None:
        # Below the UI and GStreamer's threads.
        with contextlib.suppress(OSError):
            os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 10)
        loaded = False
        while True:
            with self._wake:
                if not self._pending and loaded and _MALLOC_TRIM is not None:
                    # glibc keeps the memory that decoding large covers
                    # freed: give it back once there's nothing left to do.
                    # Without this, scrolling once through the covers of a
                    # library left over 80 MiB behind. It only gives back
                    # much with one arena for all threads
                    # (`roquette.memory`).
                    _MALLOC_TRIM(0)
                    loaded = False
                while not self._pending and not self._closed:
                    self._wake.wait()
                if self._closed:
                    return
                key, path = self._pending.popitem(last=True)
                self._loading = key
            loaded = True
            try:
                pixels: Pixels | None = load_cover(path, self.size, self._thumbnails)
            except Exception:
                pixels = None
            # Delivered before it's no longer loading, so a request for it
            # in between can't load it again.
            self._deliver(key, pixels)
            with self._wake:
                self._loading = None


class ImageCache[K: Hashable, V]:
    """A cache of decoded images, bounded by their size in bytes.

    The least recently used image goes first, but at least `min_entries`
    stay, so the images on screen are never evicted.
    """

    def __init__(self, max_bytes: int, min_entries: int = 64) -> None:
        self.max_bytes = max_bytes
        self.min_entries = min_entries
        self.bytes = 0
        self._entries: OrderedDict[K, tuple[V, int]] = OrderedDict()

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, key: K) -> bool:
        return key in self._entries

    def get(self, key: K) -> V | None:
        entry = self._entries.get(key)
        if entry is None:
            return None
        self._entries.move_to_end(key)
        return entry[0]

    def put(self, key: K, value: V, size: int) -> None:
        old = self._entries.pop(key, None)
        if old is not None:
            self.bytes -= old[1]
        self._entries[key] = (value, size)
        self.bytes += size
        while self.bytes > self.max_bytes and len(self._entries) > self.min_entries:
            _, (_, evicted) = self._entries.popitem(last=False)
            self.bytes -= evicted

    def discard(self, key: K) -> None:
        entry = self._entries.pop(key, None)
        if entry is not None:
            self.bytes -= entry[1]

    def clear(self) -> None:
        self._entries.clear()
        self.bytes = 0
