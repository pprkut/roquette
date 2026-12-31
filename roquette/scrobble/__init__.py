# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""Scrobbling: telling ListenBrainz and Last.fm what was listened to.

`scrobbler` follows what plays on the event loop; each service
(`listenbrainz`, `lastfm`, behind `service.ScrobbleService`) has an
outbox (`outbox`) that keeps the listens until it has taken them, also
from one start to the next. Imported only when scrobbling is set up.
"""
