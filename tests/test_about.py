# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

import re

from roquette.ui import about


def test_details() -> None:
    names = [line.split()[0] for line in about.details(gstreamer=False).splitlines()]
    assert names == ["beets", "Slint", "Python"]


def test_details_with_gstreamer() -> None:
    lines = about.details(gstreamer=True).splitlines()
    assert len(lines) == 4
    assert re.fullmatch(r"GStreamer 1\.\d+\.\d+", lines[1])
