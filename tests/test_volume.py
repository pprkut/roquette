# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The volume control's scale, and what it shows of the ReplayGain."""

import pytest

from roquette.playback import volume
from roquette.playback.gain import OFF, Mode, Origin, ReplayGain, apply
from roquette.playback.volume import MINUS, Level, level


def test_scale() -> None:
    assert volume.factor(0) == 0.0
    assert volume.factor(100) == 1.0
    assert volume.factor(50) == 0.125
    assert volume.factor(150) == 3.375
    assert volume.factor(200) == 3.375
    assert volume.factor(-5) == 0.0
    assert volume.percent(0.125) == pytest.approx(50)
    assert volume.percent(1.0) == 100.0
    assert volume.percent(3.375) == pytest.approx(150)
    assert volume.percent(10.0) == pytest.approx(150)
    assert volume.percent(-1) == 0.0
    assert volume.decibels(1.0) == 0.0
    assert volume.decibels(0.0) is None


def test_signed() -> None:
    assert volume.signed(-4.44) == f"{MINUS}4.4"
    assert volume.signed(3.0) == "+3.0"
    assert volume.signed(-0.01) == "±0.0"


def test_nothing_plays() -> None:
    assert level(100, None) == Level(
        "100 %", details=("Volume 100 % (±0.0 dB)", "Nothing plays")
    )
    assert level(0, None).details[0] == "Volume 0 % (muted)"


def test_album_gain() -> None:
    gain = apply(ReplayGain(-6.0, 0.5, -8.0, 0.6), Mode.ALBUM, preamp=4.0)
    shown = level(100, gain)
    assert shown.level_text == f"album {MINUS}4.0 dB"
    assert not shown.limited and not shown.clipping
    # 1 / (10^(-4/20) * 0.6) = 2.64: 138 %.
    assert shown.clip_at == pytest.approx(138.2, abs=0.1)
    assert shown.details == (
        f"Album gain {MINUS}8.0 dB, pre-amp +4.0 dB",
        "From the beets database",
        f"Peak 0.600 ({MINUS}4.4 dBFS)",
        "Volume 100 % (±0.0 dB)",
        f"ReplayGain and volume: {MINUS}4.0 dB",
        "Clips above 138 %",
    )
    louder = level(140, gain)
    assert louder.clipping
    assert louder.details[-1] == "Clips at this volume (above 138 %)"
    assert louder.level_text == "album +4.8 dB"


def test_limited_by_the_peak() -> None:
    """The track's values where the album's are missing; the peak limits."""
    gain = apply(ReplayGain(2.0, 0.9), Mode.ALBUM, preamp=4.0, origin=Origin.TAGS)
    shown = level(100, gain)
    assert shown.limited
    assert shown.level_text == "track +0.9 dB"
    assert shown.details[:3] == (
        "Track gain +2.0 dB, pre-amp +4.0 dB (no album gain)",
        "From the file's tags",
        "Limited to +0.9 dB by the peak (0.900)",
    )
    # Limited, it clips just above 100 %.
    assert shown.clip_at == pytest.approx(100)
    assert not shown.clipping
    assert level(101, gain).clipping


def test_fallback_and_off() -> None:
    fallback = level(100, apply(None, Mode.TRACK, preamp=4.0, fallback=-6.0))
    assert fallback.level_text == f"no ReplayGain {MINUS}2.0 dB"
    assert (
        fallback.details[0] == f"No ReplayGain values: {MINUS}6.0 dB, pre-amp +4.0 dB"
    )
    assert fallback.details[-1] == "Where it clips isn't known (no peak)"
    assert fallback.clip_at == -1
    off = level(0, OFF)
    assert off.level_text == "off muted"
    assert off.details[0] == "ReplayGain off"


def test_quiet_tracks_dont_clip_within_the_range() -> None:
    gain = apply(ReplayGain(-12.0, 0.2), Mode.TRACK)
    shown = level(150, gain)
    assert shown.clip_at == -1
    assert not shown.clipping
    assert shown.details[-1] == "Doesn't clip up to 150 %"
