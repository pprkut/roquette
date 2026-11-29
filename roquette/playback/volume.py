# SPDX-FileCopyrightText: Copyright 2026  Heinz Wiesinger, Amsterdam, The Netherlands
# SPDX-License-Identifier: MIT

"""The volume control's scale, and what it shows of the ReplayGain.

The volume is shown in percent on the desktop's scale: PulseAudio's and
PipeWire's volumes are a cubic curve (`pa_sw_volume_to_linear`), so 50 %
is a factor of 0.125 (-18 dB), and Plasma's "raise maximum volume" goes
to 150 % (+10.6 dB). The engine gets the linear factor; above 100 % it
amplifies.

With the playing track's ReplayGain (`AppliedGain`, M2) the control
shows the level of both, the mode, whether the peak limited the gain,
and from which volume on the track clips (docs/decisions/0007-main-window.md).
No Slint here.
"""

import math
from dataclasses import dataclass

from roquette.playback.gain import AppliedGain, Mode, Origin

# The end of the volume control.
MAX_PERCENT = 150.0


def factor(percent: float) -> float:
    """A volume in percent to the linear factor."""
    return float((min(max(percent, 0.0), MAX_PERCENT) / 100) ** 3)


def percent(factor: float) -> float:
    """A linear factor in percent, within the control's range."""
    return float(min(max(factor, 0.0), (MAX_PERCENT / 100) ** 3) ** (1 / 3) * 100)


def decibels(factor: float) -> float | None:
    """A linear factor in dB; None for silence."""
    return 20 * math.log10(factor) if factor > 0 else None


# U+2212, a proper minus.
MINUS = "\N{MINUS SIGN}"


def signed(db: float) -> str:
    """dB with a sign, and a proper minus."""
    text = f"{db:+.1f}"
    if text in ("+0.0", "-0.0"):
        return "±0.0"
    return text.replace("-", MINUS)


@dataclass(frozen=True, slots=True)
class Level:
    """What the volume control shows."""

    volume_text: str
    # The mode and the level of gain and volume; empty while nothing plays.
    level_text: str = ""
    # The volume in percent above which the track clips; below 0 if it
    # doesn't within the control's range, or the peak isn't known.
    clip_at: float = -1.0
    limited: bool = False
    # The track clips at this volume.
    clipping: bool = False
    details: tuple[str, ...] = ()


_MODES = {Mode.ALBUM: "album", Mode.TRACK: "track"}


def level(volume: float, gain: AppliedGain | None) -> Level:
    """The volume control's text for a volume in percent, with the
    ReplayGain applied to the playing track, if anything plays."""
    volume = min(max(volume, 0.0), MAX_PERCENT)
    linear = factor(volume)
    volume_db = decibels(linear)
    volume_text = f"{volume:.0f} %"
    volume_line = (
        f"Volume {volume_text} ({signed(volume_db)} dB)"
        if volume_db is not None
        else f"Volume {volume_text} (muted)"
    )
    if gain is None:
        return Level(volume_text, details=(volume_line, "Nothing plays"))

    details = [_gain_line(gain)]
    if gain.origin is Origin.BEETS:
        details.append("From the beets database")
    elif gain.origin is Origin.TAGS:
        details.append("From the file's tags")
    if gain.limited and gain.peak is not None:
        details.append(f"Limited to {signed(gain.db)} dB by the peak ({gain.peak:.3f})")
    elif gain.peak is not None:
        peak = signed(20 * math.log10(gain.peak))
        details.append(f"Peak {gain.peak:.3f} ({peak} dBFS)")
    details.append(volume_line)

    if volume_db is None:
        total_text = "muted"
    else:
        total = gain.db + volume_db
        total_text = f"{signed(total)} dB"
        details.append(f"ReplayGain and volume: {total_text}")

    clip_at = -1.0
    clipping = False
    clip_volume = gain.clip_volume
    if clip_volume is None:
        details.append("Where it clips isn't known (no peak)")
    else:
        clip_percent = clip_volume ** (1 / 3) * 100
        clipping = linear > clip_volume * (1 + 1e-9)
        if clip_percent < MAX_PERCENT:
            clip_at = clip_percent
            if clipping:
                details.append(f"Clips at this volume (above {clip_percent:.0f} %)")
            else:
                details.append(f"Clips above {clip_percent:.0f} %")
        else:
            details.append(f"Doesn't clip up to {MAX_PERCENT:.0f} %")

    if gain.origin is Origin.OFF:
        mode = "off"
    elif gain.used is None:
        mode = "no ReplayGain"
    else:
        mode = _MODES[gain.used]
    return Level(
        volume_text,
        f"{mode} {total_text}",
        clip_at,
        gain.limited,
        clipping,
        tuple(details),
    )


def _gain_line(gain: AppliedGain) -> str:
    if gain.origin is Origin.OFF:
        return "ReplayGain off"
    values = gain.gain - gain.preamp
    preamp = f"pre-amp {signed(gain.preamp)} dB"
    if gain.used is None:
        return f"No ReplayGain values: {signed(values)} dB, {preamp}"
    line = f"{_MODES[gain.used].title()} gain {signed(values)} dB, {preamp}"
    if gain.mode is not gain.used and gain.mode in _MODES:
        line += f" (no {_MODES[gain.mode]} gain)"
    return line
