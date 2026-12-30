"""The cue palette matches the color table that rekordbox publishes (D110, D340)."""

from __future__ import annotations

import pytest

from infiniteprep.domain.cue_colors import HOT_CUE_COLOR_COUNT, CueColor, HotCueColor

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


@pytest.mark.parametrize(
    ("code", "rgb"),
    [(1, 0x305AFF), (9, 0x00E0FF), (22, 0x28E214), (42, 0xE62828), (49, 0xDE44CF), (62, 0x6473FF)],
)
def test_hot_shade_matches_code(code: int, rgb: int) -> None:
    """A hot cue color code gives the shade that Beat Link and rekordcrate both list."""
    assert HotCueColor(code).rgb == rgb


def test_hot_shades_are_distinct() -> None:
    """The palette holds 62 shades, and no two codes share one."""
    shades = {HotCueColor(code).rgb for code in range(1, HOT_CUE_COLOR_COUNT + 1)}

    assert HOT_CUE_COLOR_COUNT == 62
    assert len(shades) == HOT_CUE_COLOR_COUNT


@pytest.mark.parametrize("code", [0, 63, -1])
def test_hot_code_stays_in_range(code: int) -> None:
    """A code that rekordbox does not define never forms a color."""
    with pytest.raises(ValueError, match="1 to 62"):
        HotCueColor(code)
