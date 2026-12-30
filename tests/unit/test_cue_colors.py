"""The cue palette matches the color table that rekordbox publishes (D110, D340)."""

from __future__ import annotations

from infiniteprep.domain.cue_colors import CueColor

# Names and IDs follow the rekordbox color table. RGB values follow its XML format list.
REKORDBOX_COLORS = {
    "pink": (1, 0xFF007F),
    "red": (2, 0xFF0000),
    "orange": (3, 0xFFA500),
    "yellow": (4, 0xFFFF00),
    "green": (5, 0x00FF00),
    "aqua": (6, 0x25FDE9),
    "blue": (7, 0x0000FF),
    "purple": (8, 0x660099),
}


def test_palette_matches_rekordbox() -> None:
    """Each color carries the published ID and RGB value, and no other color exists."""
    palette = {color.value: (color.rekordbox_id, color.rgb) for color in CueColor}

    assert palette == REKORDBOX_COLORS
