"""The rekordbox colors for memory cues and hot cues (D110, D340).

rekordbox keeps two color sets. A memory cue takes one of eight named colors. A hot cue takes
one of 62 numbered shades. Each cue stores the exact ID that rekordbox uses.
"""

from __future__ import annotations

import colorsys
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from infiniteprep.domain.enums import CueKind


class CueColor(StrEnum):
    """One color that rekordbox can store on a memory cue."""

    PINK = "pink"
    RED = "red"
    ORANGE = "orange"
    YELLOW = "yellow"
    GREEN = "green"
    AQUA = "aqua"
    BLUE = "blue"
    PURPLE = "purple"

    @property
    def rekordbox_id(self) -> int:
        """Return the row ID of this color in the rekordbox color table."""
        return _MEMORY_CUE_VALUES[self][0]

    @property
    def rgb(self) -> int:
        """Return the color as a 0xRRGGBB number."""
        return _MEMORY_CUE_VALUES[self][1]


# The IDs follow the color table that the DJ Link Ecosystem Analysis documents in its
# "rekordbox Export Structure" page. The RGB values follow the "Colour" attribute in the
# XML format list from rekordbox. That list describes track colors and says Rose, Lemon,
# Turquoise, and Violet for pink, yellow, aqua, and purple. The match is an inference.
_MEMORY_CUE_VALUES: Final[dict[CueColor, tuple[int, int]]] = {
    CueColor.PINK: (1, 0xFF007F),
    CueColor.RED: (2, 0xFF0000),
    CueColor.ORANGE: (3, 0xFFA500),
    CueColor.YELLOW: (4, 0xFFFF00),
    CueColor.GREEN: (5, 0x00FF00),
    CueColor.AQUA: (6, 0x25FDE9),
    CueColor.BLUE: (7, 0x0000FF),
    CueColor.PURPLE: (8, 0x660099),
}
_MEMORY_COLOR_BY_ID: Final[dict[int, CueColor]] = {color.rekordbox_id: color for color in CueColor}

# The shades follow the hot cue color codes 0x01 to 0x3e in order. The Beat Link 8.0.0 source
# and the rekordcrate documentation list the same values.
# fmt: off
_HOT_CUE_SHADES: Final[tuple[int, ...]] = (
    0x305AFF, 0x5073FF, 0x508CFF, 0x50A0FF, 0x50B4FF, 0x50B0F2, 0x50AEE8, 0x45ACDB,
    0x00E0FF, 0x19DAF0, 0x32D2E6, 0x21B4B9, 0x20AAA0, 0x1FA392, 0x19A08C, 0x14A584,
    0x14AA7D, 0x10B176, 0x30D26E, 0x37DE5A, 0x3CEB50, 0x28E214, 0x7DC13D, 0x8CC832,
    0x9BD723, 0xA5E116, 0xA5DC0A, 0xAAD208, 0xB4C805, 0xB4BE04, 0xBAB404, 0xC3AF04,
    0xE1AA00, 0xFFA000, 0xFF9600, 0xFF8C00, 0xFF7500, 0xE0641B, 0xE0461E, 0xE0301E,
    0xE02823, 0xE62828, 0xFF376F, 0xFF2D6F, 0xFF127B, 0xF51E8C, 0xEB2DA0, 0xE637B4,
    0xDE44CF, 0xDE448D, 0xE630B4, 0xE619DC, 0xE600FF, 0xDC00FF, 0xCC00FF, 0xB432FF,
    0xB93CFF, 0xC542FF, 0xAA5AFF, 0xAA72FF, 0x8272FF, 0x6473FF,
)
# fmt: on
HOT_CUE_COLOR_COUNT: Final[int] = len(_HOT_CUE_SHADES)


@dataclass(frozen=True)
class HotCueColor:
    """One shade that rekordbox can store on a hot cue. rekordbox gives the shades no names."""

    # The hot cue color code from 1 to 62. A hot cue without a color holds no HotCueColor.
    rekordbox_id: int

    def __post_init__(self) -> None:
        """Reject a code that rekordbox does not define."""
        if type(self.rekordbox_id) is not int or not 1 <= self.rekordbox_id <= HOT_CUE_COLOR_COUNT:
            raise ValueError(
                f"A hot cue color code must be a whole number from 1 to {HOT_CUE_COLOR_COUNT}."
            )

    @property
    def rgb(self) -> int:
        """Return the shade as a 0xRRGGBB number."""
        return _HOT_CUE_SHADES[self.rekordbox_id - 1]


_HOT_CUE_COLORS: Final[tuple[HotCueColor, ...]] = tuple(
    HotCueColor(code) for code in range(1, HOT_CUE_COLOR_COUNT + 1)
)
_CHANNEL_MAX: Final[int] = 255


def _split_rgb(rgb: int) -> tuple[float, float]:
    """Return the hue and the brightness of a 0xRRGGBB number, each from 0 to 1."""
    red, green, blue = (channel / _CHANNEL_MAX for channel in rgb.to_bytes(3, "big"))
    hue, _saturation, brightness = colorsys.rgb_to_hsv(red, green, blue)
    return hue, brightness


def match_cue_color(
    kind: CueKind, color: CueColor | HotCueColor | None
) -> CueColor | HotCueColor | None:
    """Return the color of a cue kind with the closest hue. Brightness settles a tie.

    A match on the full RGB distance turns yellow into lime and purple into blue.
    """
    if color is None or isinstance(color, HotCueColor) == (kind is CueKind.HOT):
        return color
    hue, brightness = _split_rgb(color.rgb)

    def measure_distance(option: CueColor | HotCueColor) -> tuple[float, float, int]:
        option_hue, option_brightness = _split_rgb(option.rgb)
        # Hue runs in a circle, so 0 and 1 are the same red.
        gap = abs(option_hue - hue)
        return min(gap, 1.0 - gap), abs(option_brightness - brightness), option.rekordbox_id

    options = _HOT_CUE_COLORS if kind is CueKind.HOT else tuple(CueColor)
    return min(options, key=measure_distance)


def read_cue_color(kind: CueKind, rekordbox_id: int | None) -> CueColor | HotCueColor | None:
    """Return the color with a rekordbox ID. The same ID means another color per cue kind."""
    if rekordbox_id is None:
        return None
    if kind is CueKind.HOT:
        return HotCueColor(rekordbox_id)
    # A dictionary finds True and 1.0 under the key 1. Only a whole number is an ID.
    color = _MEMORY_COLOR_BY_ID.get(rekordbox_id) if type(rekordbox_id) is int else None
    if color is None:
        raise ValueError(f"A memory cue has no color with the ID {rekordbox_id!r}.")
    return color
