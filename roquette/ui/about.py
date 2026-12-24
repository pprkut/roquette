# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The versions the About dialog shows, for bug reports."""

import platform
from importlib import metadata

import beets


def details(*, gstreamer: bool) -> str:
    """The versions of what Roquette runs on, a line each; GStreamer's only
    once it's loaded, as loading it takes a while."""
    versions = [
        f"beets {beets.__version__}",
        f"Slint {metadata.version('slint')}",
        f"Python {platform.python_version()}",
    ]
    if gstreamer:
        import gi

        gi.require_version("Gst", "1.0")
        from gi.repository import Gst

        numbers = ".".join(map(str, Gst.version()[:3]))
        versions.insert(1, f"GStreamer {numbers}")
    return "\n".join(versions)
