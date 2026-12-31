# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The library as the rest of roquette uses it, from the event loop.

Everything blocking runs on the reader or the writer worker
(`roquette.library.workers`) and is awaited: the config is read before
(`config.read_config`, at the start, as it holds settings the window
needs), the plugins are loaded on the reader before its library opens,
the index is loaded there with the grouping and the recording index,
queries and the text of the rows on screen are read there. Writes need
`roquette.library.writable`.

Outside changes to the database arrive through the watch
(`roquette.library.watch`); SQLite's `data_version` tells whether
another program committed, rather than roquette's own writes (or a WAL
checkpoint) changing the file: it changes for a connection when any
other connection commits. With a writer, its connection asks, as the
reader's would see the writer's commits too. When another file
replaced the database, the reader and the writer connect again.
"""

import asyncio
import sqlite3
import sys
from array import array
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import beets.library

from roquette.library import LibraryError, config, database, grouping, recordings
from roquette.library.index import (
    LibraryIndex,
    MediumText,
    Playable,
    PlaylistItem,
    ReleaseText,
    TrackText,
    load_index,
    load_playables,
    load_playlist_items,
    medium_text,
    playlist_items_by_path,
    release_text,
    track_text,
)
from roquette.library.listens import ListenedTrack, read_listened_track
from roquette.library.query import Query, Stopped, parse, query_ids, query_releases
from roquette.library.ratings import FIELD, field_value, read_ratings
from roquette.library.recordings import VersionText, read_version_text
from roquette.library.releases import (
    Catalogue,
    ReleaseDetails,
    load_catalogue,
    read_release_details,
)
from roquette.library.screen import ScreenReader
from roquette.library.statistics import TrackStatistics, read_statistics
from roquette.library.watch import DatabaseWatch
from roquette.library.workers import Jobs, Worker
from roquette.library.writes import WriteLibrary, store_fields
from roquette.playlists import files as playlist_files
from roquette.playlists.config import SmartPlaylist
from roquette.playlists.contents import Contents, saved_contents, smart_contents
from roquette.threads import Inbox

# Quitting waits this long for the writes on their way: `beet` may hold
# the database's lock.
FINISH_WRITES = 2.0


READ_ONLY = (
    "roquette doesn't write to this beets library;"
    " set roquette.library.writable in the beets config to allow it"
)


class ReadOnlyError(LibraryError):
    pass


@dataclass(frozen=True, slots=True)
class Collection:
    """The index and what's derived from it, loaded together."""

    index: LibraryIndex
    groups: grouping.Groups
    # The groups by the artists credited with them, for the tree.
    artists: grouping.ArtistGroups
    # Each track of a recording with versions to its versions, best first.
    versions: dict[int, tuple[int, ...]]

    def position(self, item_id: int) -> int | None:
        """A track's position in the index, if it's there."""
        try:
            return self.index.tracks.ids.index(item_id)
        except ValueError:
            return None

    def release_of(self, item_id: int) -> int | None:
        """The release a track is on, None for a singleton."""
        position = self.position(item_id)
        if position is None:
            return None
        return self.index.tracks.album_ids[position] or None

    def album_tracks(self, album_id: int) -> list[int]:
        """The ids of a release's tracks, in its order."""
        group = self.groups.of_album(album_id)
        return [] if group is None else self._group_tracks(group)

    def whole(self, ids: Iterable[int]) -> list[bool]:
        """For each of the tracks `ids`, whether all of its release, or
        of its medium, is among them. A single track isn't a whole one."""
        wanted = list(ids)
        among = set(wanted)
        tracks = self.index.tracks
        found: set[int] = set()
        for group in range(len(self.groups)):
            if not self.groups.album_ids[group]:
                continue
            media = grouping.media(tracks, self.groups, group)
            spans = [range(medium.start, medium.stop) for medium in media]
            for span in (*spans, self.groups.tracks(group)):
                on_it = tracks.ids[span.start : span.stop]
                if len(on_it) > 1 and among.issuperset(on_it):
                    found.update(on_it)
        return [i in found for i in wanted]

    def _group_tracks(self, group: int) -> list[int]:
        span = self.groups.tracks(group)
        return self.index.tracks.ids[span.start : span.stop].tolist()


def load_collection(library: beets.library.Library) -> Collection:
    index = load_index(library)
    versions = recordings.index_versions(recordings.load_versions(library))
    groups = grouping.group(index.tracks)
    artists = grouping.by_artist(index.tracks, index.releases, index.credits, groups)
    return Collection(index, groups, artists, versions)


def data_version(library: beets.library.Library) -> int:
    row = library._connection().execute("PRAGMA data_version").fetchone()
    return int(row[0])


def close_connections(library: beets.library.Library) -> None:
    library._close()


@dataclass(frozen=True, slots=True, eq=False)
class _NewRating:
    """A rating given, compared by identity: the same stars again are
    another one."""

    rating: int


def _count(item: Any, field: str) -> int:
    """The count after one more; a value that isn't a number starts over."""
    try:
        return int(item.get(field, 0) or 0) + 1
    except (TypeError, ValueError):
        return 1


def _failed(future: asyncio.Future[None], what: str) -> bool:
    """Whether a write failed, which is reported."""
    error = future.exception()
    if error is not None:
        print(f"roquette: {what} couldn't be saved: {error}", file=sys.stderr)
    return error is not None


class EditedPlaylist(Protocol):
    """A playlist while it's edited (`roquette.ui.playlist_editing`)."""

    @property
    def path(self) -> Path: ...

    async def add(
        self, files: Sequence[tuple[bytes, bool]]
    ) -> playlist_files.Written: ...


class LibraryService:
    def __init__(self, inbox: Inbox, settings: config.LibraryConfig) -> None:
        """On the beets config `config.read_config` read."""
        self._inbox = inbox
        self._reader: Worker[database.ReadLibrary] = Worker("reader", inbox)
        self._writer: Worker[WriteLibrary] | None = None
        # Writes the playlists' files, also while `beet` holds the
        # database's lock.
        self._files = Jobs("playlists", inbox)
        self.settings = settings
        self.plugins: list[str] = []
        self._watch: DatabaseWatch | None = None
        self._version = 0
        self._checks: set[asyncio.Task[None]] = set()
        self._preloaded: asyncio.Future[Collection] | None = None
        # The rows on screen, read on the event loop's thread.
        self.screen = ScreenReader(settings)
        # Called with the tracks whose rating roquette changed: its own
        # writes aren't outside changes, which `watch` tells of.
        self.on_rated: Callable[[Sequence[int]], None] | None = None
        # The same for the plays counted, once they're in the database.
        self.on_played: Callable[[Sequence[int]], None] | None = None
        # Called when a playlist's file was written, or couldn't be.
        self.on_playlist_written: list[Callable[[], None]] = []
        # The playlist that's edited, if one is: what's added to it is an
        # edit too.
        self.playlist_edited: EditedPlaylist | None = None
        # The ratings on their way to the database.
        self._rating: dict[int, _NewRating] = {}
        # The versions of recordings (`Collection.versions`), which are
        # rated together.
        self._versions: dict[int, tuple[int, ...]] = {}

    @property
    def writable(self) -> bool:
        return self._writer is not None

    async def open(self) -> config.LibraryConfig:
        """Load the plugins and open the libraries; raises `LibraryError`
        with a message for the user.

        The index is loaded on the reader as soon as it's open, without
        a round trip through the event loop, which takes a while as the
        window draws its first frames; `collection()` returns it.
        """
        write_library: WriteLibrary | None = None

        def open_libraries() -> database.ReadLibrary:
            nonlocal write_library
            self.plugins = config.load_plugins()
            # The write library first: opening it updates the database to
            # the installed beets' schema, as any `beet` command would,
            # and the read-only library refuses a database it would
            # update. It makes its connections on the writer's thread.
            write_library = database.open_writer(self.settings)
            library = database.open_reader(self.settings)
            if write_library is None:
                self._version = data_version(library)
            return library

        opening = asyncio.ensure_future(self._reader.start(open_libraries))
        # On the reader's thread right after the opening.
        preloaded = asyncio.ensure_future(self._reader.run(load_collection))
        try:
            await opening
        except BaseException:
            preloaded.cancel()
            raise
        self._preloaded = preloaded
        if write_library is not None:
            library = write_library
            writer: Worker[WriteLibrary] = Worker("writer", self._inbox)
            self._writer = writer

            def adopt() -> WriteLibrary:
                self._version = data_version(library)
                return library

            await writer.start(adopt)
        return self.settings

    def close(self) -> None:
        if self._watch is not None:
            self._watch.close()
            self._watch = None
        for task in self._checks:
            task.cancel()
        if self._preloaded is not None:
            self._preloaded.cancel()
            self._preloaded = None
        self.screen.close()
        self._reader.close()
        if not self._files.finish(FINISH_WRITES):
            print(
                "roquette: the playlists' directory didn't answer: the last"
                " changes to playlists may not be saved",
                file=sys.stderr,
            )
        self._files.close()
        if self._writer is not None:
            if not self._writer.finish(FINISH_WRITES):
                print(
                    "roquette: the beets library stayed locked: the last"
                    " ratings or play counts may not be in it",
                    file=sys.stderr,
                )
            self._writer.close()

    # Reading

    async def collection(self) -> Collection:
        """The index; the first time, the one loaded while opening."""
        preloaded, self._preloaded = self._preloaded, None
        if preloaded is not None:
            collection = await preloaded
        else:
            collection = await self._reader.run(load_collection)
        self._versions = collection.versions
        return collection

    async def parse(self, text: str) -> Query:
        return await self._reader.run(lambda library: parse(library, text))

    async def query(
        self, query: Query | str, stop: Callable[[], bool] = lambda: False
    ) -> array[int]:
        """The ids of the tracks the query finds, in its order; raises
        `QueryError` for one beets can't parse, `Stopped` if `stop` said so."""
        return await self._query(lambda library: query_ids(library, query, stop), stop)

    async def query_releases(
        self, text: str, stop: Callable[[], bool] = lambda: False
    ) -> array[int]:
        """The ids of the releases a query of albums finds (as `beet ls
        -a`); raises as `query`."""
        return await self._query(
            lambda library: query_releases(library, text, stop), stop
        )

    async def _query[T](
        self,
        job: Callable[[beets.library.Library], T],
        stop: Callable[[], bool],
    ) -> T:
        try:
            return await self._reader.run(job, stop)
        except sqlite3.OperationalError:
            # Stopped while the database was locked.
            if stop():
                raise Stopped from None
            raise

    async def catalogue(self, album_ids: Sequence[int]) -> Catalogue:
        """What Browse sorts and groups the releases `album_ids` by."""
        wanted = list(album_ids)
        return await self._reader.run(lambda library: load_catalogue(library, wanted))

    async def artist_tracks(self, artist: str) -> dict[int, str]:
        """The titles of the tracks credited to an artist, by id
        (`recordings.read_artist_tracks`)."""

        def read(library: beets.library.Library) -> dict[int, str]:
            with library.transaction():
                return recordings.read_artist_tracks(library._connection(), artist)

        return await self._reader.run(read)

    async def track_text(self, ids: Iterable[int]) -> dict[int, TrackText]:
        wanted = list(ids)
        return await self._reader.run(lambda library: track_text(library, wanted))

    async def release_text(self, ids: Iterable[int]) -> dict[int, ReleaseText]:
        wanted = list(ids)
        return await self._reader.run(lambda library: release_text(library, wanted))

    async def release_details(self, ids: Iterable[int]) -> dict[int, ReleaseDetails]:
        """What the pages of the releases `ids` show of them."""
        wanted = list(ids)

        def read(library: beets.library.Library) -> dict[int, ReleaseDetails]:
            with library.music_dir_context(), library.transaction():
                return read_release_details(library._connection(), wanted)

        return await self._reader.run(read)

    async def medium_text(self, ids: Iterable[int]) -> dict[int, MediumText]:
        """The media of the tracks `ids` (one track of each medium)."""
        wanted = list(ids)
        return await self._reader.run(lambda library: medium_text(library, wanted))

    async def version_text(self, ids: Iterable[int]) -> dict[int, VersionText]:
        """What tells the versions `ids` of a recording apart."""
        wanted = list(ids)

        def read(library: beets.library.Library) -> dict[int, VersionText]:
            with library.transaction():
                return read_version_text(library._connection(), wanted)

        return await self._reader.run(read)

    def track_text_now(self, ids: Iterable[int]) -> dict[int, TrackText] | None:
        """`track_text` on the event loop's thread, without waiting: None
        while another program holds a lock (`roquette.library.screen`)."""
        return self.screen.track_text(ids)

    def release_text_now(self, ids: Iterable[int]) -> dict[int, ReleaseText] | None:
        return self.screen.release_text(ids)

    def release_details_now(
        self, ids: Iterable[int]
    ) -> dict[int, ReleaseDetails] | None:
        return self.screen.release_details(ids)

    def medium_text_now(self, ids: Iterable[int]) -> dict[int, MediumText] | None:
        return self.screen.medium_text(ids)

    def version_text_now(self, ids: Iterable[int]) -> dict[int, VersionText] | None:
        return self.screen.version_text(ids)

    async def playables(self, ids: Sequence[int]) -> list[Playable]:
        wanted = list(ids)
        return await self._reader.run(lambda library: load_playables(library, wanted))

    async def playlist_items(self, ids: Sequence[int]) -> list[PlaylistItem]:
        wanted = list(ids)
        return await self._reader.run(
            lambda library: load_playlist_items(library, wanted)
        )

    async def playlist_items_by_path(
        self, paths: Sequence[bytes]
    ) -> dict[bytes, PlaylistItem]:
        wanted = list(paths)
        return await self._reader.run(
            lambda library: playlist_items_by_path(library, wanted)
        )

    async def listened_track(self, item_id: int) -> ListenedTrack | None:
        """What a listen says of a track, None if it's not there."""

        def read(library: beets.library.Library) -> ListenedTrack | None:
            return read_listened_track(library._connection(), item_id)

        return await self._reader.run(read)

    async def ratings(self, ids: Iterable[int]) -> dict[int, int]:
        """The ratings of the tracks `ids` in half stars, 0 for "not
        rated" (`roquette.library.ratings`); a rating just given counts
        before it's in the database."""
        wanted = list(ids)

        def read(library: beets.library.Library) -> dict[int, int]:
            with library.transaction():
                return read_ratings(library._connection(), wanted)

        found = await self._reader.run(read)
        return found | self.new_ratings(wanted)

    def ratings_now(self, ids: Iterable[int]) -> dict[int, int] | None:
        """`ratings` as `track_text_now`."""
        wanted = list(ids)
        new = self.new_ratings(wanted)
        if len(new) == len(set(wanted)):
            return new
        found = self.screen.ratings(wanted)
        return None if found is None else found | new

    async def statistics(self, ids: Iterable[int]) -> dict[int, TrackStatistics]:
        """The ratings, as `ratings` has them, and the plays of the
        tracks `ids`."""
        wanted = list(ids)

        def read(library: beets.library.Library) -> dict[int, TrackStatistics]:
            with library.transaction():
                return read_statistics(library._connection(), wanted)

        return self._newly_rated(await self._reader.run(read))

    def statistics_now(self, ids: Iterable[int]) -> dict[int, TrackStatistics] | None:
        """`statistics` as `track_text_now`."""
        found = self.screen.statistics(ids)
        return None if found is None else self._newly_rated(found)

    def _newly_rated(
        self, found: dict[int, TrackStatistics]
    ) -> dict[int, TrackStatistics]:
        for item_id, rating in self.new_ratings(found).items():
            found[item_id] = found[item_id]._replace(rating=rating)
        return found

    def new_ratings(self, ids: Iterable[int]) -> dict[int, int]:
        """Of the tracks `ids`, those rated whose rating isn't in the
        database yet."""
        return {i: self._rating[i].rating for i in ids if i in self._rating}

    # beets' playlists (`settings.playlists`)

    @property
    def playlists_writable(self) -> bool:
        """Whether M3U playlists can be saved."""
        settings = self.settings.playlists
        return self.writable and settings.directory is not None and not settings.locked

    async def playlists(self) -> list[playlist_files.SavedPlaylist]:
        """The M3U playlists there are now; raises `PlaylistError`."""
        settings = self.settings.playlists
        return await self._reader.run(
            lambda library: playlist_files.list_playlists(settings)
        )

    async def playlists_changed_last(self) -> list[playlist_files.SavedPlaylist]:
        """As `playlists`, the one changed last first."""
        settings = self.settings.playlists
        return await self._reader.run(
            lambda library: playlist_files.last_changed(settings)
        )

    async def saved_playlist(self, path: Path, collection: Collection) -> Contents:
        """The tracks of an M3U playlist; raises `PlaylistError`."""
        settings = self.settings.playlists
        return await self._reader.run(
            lambda library: saved_contents(library, collection, settings, path)
        )

    async def smart_playlist(
        self,
        playlist: SmartPlaylist,
        collection: Collection,
        stop: Callable[[], bool] = lambda: False,
    ) -> Contents:
        """The tracks of a smart playlist now; raises as `query`."""
        return await self._query(
            lambda library: smart_contents(library, collection, playlist, stop), stop
        )

    def save_playlist(
        self, name: str, files: Sequence[tuple[bytes, bool]]
    ) -> asyncio.Future[playlist_files.Written]:
        """Save an M3U playlist of the files, each pinned to its version or
        not; raises `PlaylistExists` rather than write over one. The write
        is queued when this returns, as `store`'s."""
        settings, saved = self.settings.playlists, list(files)
        return self._write_playlist(lambda: playlist_files.write(settings, name, saved))

    def replace_playlist(
        self, path: Path, files: Sequence[tuple[bytes, bool]]
    ) -> asyncio.Future[playlist_files.Written]:
        """Save one over the playlist at `path`; as `save_playlist`."""
        settings, saved = self.settings.playlists, list(files)
        return self._write_playlist(
            lambda: playlist_files.replace(settings, path, saved)
        )

    def add_to_playlist(
        self, path: Path, files: Sequence[tuple[bytes, bool]]
    ) -> asyncio.Future[playlist_files.Written]:
        """Add the files, each pinned to its version or not, to the end of
        an M3U playlist; as `save_playlist`."""
        settings, added = self.settings.playlists, list(files)
        return self._write_playlist(lambda: playlist_files.add(settings, path, added))

    def overwrite_playlist(
        self, path: Path, data: bytes, before: bytes
    ) -> asyncio.Future[None]:
        """Save an M3U playlist that was edited; raises `PlaylistChanged`
        if its file isn't what it was `before`. As `save_playlist`."""
        return self._write_playlist(
            lambda: playlist_files.overwrite(path, data, before)
        )

    def _write_playlist[T](self, write: Callable[[], T]) -> asyncio.Future[T]:
        if self._writer is None:
            raise ReadOnlyError(READ_ONLY)
        if self.settings.playlists.locked:
            raise playlist_files.PlaylistError(self.settings.playlists.locked)
        written = self._files.queue(write)

        def done(future: asyncio.Future[T]) -> None:
            if not future.cancelled():
                for call in list(self.on_playlist_written):
                    call()

        written.add_done_callback(done)
        return written

    # Writing

    def _written_by(self) -> Worker[WriteLibrary]:
        if self._writer is None:
            raise ReadOnlyError(READ_ONLY)
        return self._writer

    def store(
        self,
        item_ids: int | Iterable[int],
        update: Callable[[Any], Mapping[str, Any]],
    ) -> asyncio.Future[None]:
        """Set fields of an item, or of several, in one transaction:
        `update` gets each item as it is in the database (on the writer's
        thread) and returns the new values, None to remove one. Waits
        while `beet` holds the lock. The write is queued when this
        returns: `close` waits for it."""
        return self._written_by().submit(
            lambda library: store_fields(library, item_ids, update)
        )

    def rate(self, ids: Iterable[int], rating: int) -> None:
        """Rate the recordings of the tracks `ids`, in half stars: all the
        versions in the library, as of the last `collection()`. 0 clears
        the rating. The views hear of it right away, and again if it
        couldn't be kept."""
        asked = dict.fromkeys(ids)
        versions = (v for i in asked for v in self._versions.get(i, ()))
        rated = list(asked | dict.fromkeys(versions))
        value = field_value(rating)
        stored = self.store(rated, lambda item: {FIELD: value})
        new = _NewRating(rating)
        self._rating.update(dict.fromkeys(rated, new))

        def done(future: asyncio.Future[None]) -> None:
            for item_id in rated:
                # Not if it was rated again meanwhile.
                if self._rating.get(item_id) is new:
                    del self._rating[item_id]
            if _failed(future, "the rating"):
                self._rated(rated)

        stored.add_done_callback(done)
        self._rated(rated)

    def _rated(self, ids: Sequence[int]) -> None:
        if self.on_rated is not None:
            self.on_rated(ids)

    def count_play(self, item_id: int, at: float) -> None:
        """One more play of a track, begun `at` (seconds since the
        epoch), as beets' `mpdstats` counts them."""

        def played(item: Any) -> dict[str, int]:
            return {"play_count": _count(item, "play_count"), "last_played": int(at)}

        def done(future: asyncio.Future[None]) -> None:
            if not _failed(future, "the play count") and self.on_played is not None:
                self.on_played([item_id])

        self.store(item_id, played).add_done_callback(done)

    def count_skip(self, item_id: int) -> None:
        """One more time a track was skipped."""
        self.store(
            item_id, lambda item: {"skip_count": _count(item, "skip_count")}
        ).add_done_callback(lambda future: _failed(future, "the skip count"))

    # Outside changes

    def watch(self, changed: Callable[[], None], delay: float = 1.0) -> None:
        """Call `changed` when another program changed the database."""

        def check(replaced: bool) -> None:
            task = asyncio.get_running_loop().create_task(
                self._check(changed, replaced)
            )
            self._checks.add(task)
            task.add_done_callback(self._checks.discard)

        self._watch = DatabaseWatch(self.settings.database, check, delay)

    async def _check(self, changed: Callable[[], None], replaced: bool) -> None:
        if replaced:
            # Connections opened before still read the old file: beets
            # opens new ones as they're needed.
            self.screen.close()
            await self._reader.run(close_connections)
            if self._writer is not None:
                await self._writer.run(close_connections)
        version = await self._changes(data_version)
        if replaced or version != self._version:
            self._version = version
            changed()

    async def _changes[T](self, job: Callable[[beets.library.Library], T]) -> T:
        # The writer's connection sees others' commits but not its own.
        if self._writer is not None:
            return await self._writer.run(job)
        return await self._reader.run(job)
