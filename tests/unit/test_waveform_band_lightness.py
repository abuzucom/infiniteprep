"""The waveform band colors stay apart by lightness as well as by hue."""

from __future__ import annotations

from itertools import pairwise

import numpy as np
from PySide6.QtGui import QColor

from infiniteprep.ui.audio_player import SPECTRUM_BAND_COLORS, blend_band_colors
from infiniteprep.ui.contrast import contrast_ratio

# Red-green color blindness removes the hue cue. Each step then relies on lightness.
MINIMUM_LIGHTNESS_STEP = 1.4
BLACK = QColor("#000000")


def test_band_lightness_rises_with_frequency() -> None:
    """Low, Mid, and High each add a clear lightness step."""
    colors = [QColor(color) for color in SPECTRUM_BAND_COLORS.values()]

    for lower, higher in pairwise(colors):
        assert contrast_ratio(higher, BLACK) > contrast_ratio(lower, BLACK)
        assert contrast_ratio(higher, lower) >= MINIMUM_LIGHTNESS_STEP


def test_blend_lightness_follows_balance() -> None:
    """A shift from bass through mids to treble never darkens the column."""
    treble = np.linspace(0.0, 1.0, 50)
    silent = np.zeros(50)
    colors = blend_band_colors(1.0 - treble, silent, treble)
    lightness = [contrast_ratio(QColor(*rgb), BLACK) for rgb in colors.tolist()]

    assert np.all(np.diff(lightness) >= 0.0)
