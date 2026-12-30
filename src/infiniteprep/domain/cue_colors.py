"""The rekordbox color palette for hot cues and memory cues (D110, D340)."""

from __future__ import annotations

from enum import StrEnum
from typing import Final


class CueColor(StrEnum):
    """One color that rekordbox can store on a memory cue.

    Hot cues share this palette, so one color model serves the app and every export.
    """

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
        return _REKORDBOX_VALUES[self][0]

    @property
    def rgb(self) -> int:
        """Return the color as a 0xRRGGBB number."""
        return _REKORDBOX_VALUES[self][1]


# The IDs follow the color table that the DJ Link Ecosystem Analysis documents in its
# "rekordbox Export Structure" page. The RGB values follow the "Colour" attribute in the
# XML format list from rekordbox. That list says Rose, Lemon, Turquoise, and Violet for
# pink, yellow, aqua, and purple.
_REKORDBOX_VALUES: Final[dict[CueColor, tuple[int, int]]] = {
    CueColor.PINK: (1, 0xFF007F),
    CueColor.RED: (2, 0xFF0000),
    CueColor.ORANGE: (3, 0xFFA500),
    CueColor.YELLOW: (4, 0xFFFF00),
    CueColor.GREEN: (5, 0x00FF00),
    CueColor.AQUA: (6, 0x25FDE9),
    CueColor.BLUE: (7, 0x0000FF),
    CueColor.PURPLE: (8, 0x660099),
}
