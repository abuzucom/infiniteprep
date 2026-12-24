"""Blended waveform colors keep their lightness order with red-green color blindness."""

from __future__ import annotations

import numpy as np
import pytest
from PySide6.QtGui import QColor

from infiniteprep.ui.audio_player import HIGH_BAND_GAIN, blend_band_colors
from infiniteprep.ui.contrast import CONTRAST_FLARE
from tests.unit.test_waveform_color_vision import (
    COLOR_BLINDNESS,
    MINIMUM_LIGHTNESS_STEP,
    simulate_luminance,
)

BLEND_COUNT = 21
# Low to Mid and Mid to High each span half of the balance range.
HALF_RANGE = BLEND_COUNT // 2


def simulate_blend_lightness(kind: str) -> np.ndarray:
    """Return the simulated lightness of evenly spaced blends from bass to treble."""
    balance = np.linspace(0.0, 1.0, BLEND_COUNT)
    # The blend multiplies treble by the gain. The division makes each balance exact.
    colors = blend_band_colors(1.0 - balance, np.zeros(BLEND_COUNT), balance / HIGH_BAND_GAIN)
    levels = [simulate_luminance(QColor(*rgb), kind) for rgb in colors.tolist()]
    return np.array(levels) + CONTRAST_FLARE


@pytest.mark.parametrize("kind", tuple(COLOR_BLINDNESS))
def test_blends_brighten_toward_treble(kind: str) -> None:
    """Each step toward treble gets lighter without the red-green cue."""
    lightness = simulate_blend_lightness(kind)

    assert np.all(np.diff(lightness) > 0.0), lightness


@pytest.mark.parametrize("kind", tuple(COLOR_BLINDNESS))
def test_distant_blends_keep_step(kind: str) -> None:
    """Blends half the range apart keep the lightness step of neighboring bands."""
    lightness = simulate_blend_lightness(kind)
    steps = lightness[HALF_RANGE:] / lightness[:-HALF_RANGE]

    assert steps.min() >= MINIMUM_LIGHTNESS_STEP, steps
