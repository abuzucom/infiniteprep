"""The waveform marks stay visible with red-green color blindness and on their own hue."""

from __future__ import annotations

from itertools import pairwise
from typing import Any

import numpy as np
import pytest
from PySide6.QtGui import QColor

from infiniteprep.services.waveform_analysis import SpectrumWaveform
from infiniteprep.ui.audio_player import (
    MINUTE_MARKER_COLOR,
    OVERVIEW_PLAYHEAD_COLOR,
    SPECTRUM_BAND_COLORS,
    WAVEFORM_BACKGROUND_COLOR,
    WaveformOverviewBar,
)
from infiniteprep.ui.contrast import (
    BLUE_WEIGHT,
    CONTRAST_FLARE,
    GRAPHIC_CONTRAST_MINIMUM,
    GREEN_WEIGHT,
    RED_WEIGHT,
    blend_over,
    contrast_ratio,
)

# Machado, Oliveira, and Fernandes (2009), full severity. The matrices apply to linear RGB.
COLOR_BLINDNESS = {
    "protanopia": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "deuteranopia": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
}
LUMINANCE_WEIGHTS = np.array([RED_WEIGHT, GREEN_WEIGHT, BLUE_WEIGHT])
# The step that test_waveform_band_lightness.py sets for full color vision.
MINIMUM_LIGHTNESS_STEP = 1.4
TRACK_SECONDS = 50.0
SAMPLE_COUNT = 5000
WIDTH_PX, HEIGHT_PX = 400, 100
PLAYHEAD_X = WIDTH_PX // 2


def simulate_luminance(color: QColor, kind: str) -> float:
    """Return the relative luminance that a color keeps with the given color blindness."""
    scaled = np.array(color.getRgbF()[:3])
    linear = np.where(scaled <= 0.04045, scaled / 12.92, ((scaled + 0.055) / 1.055) ** 2.4)
    seen = np.clip(np.array(COLOR_BLINDNESS[kind]) @ linear, 0.0, 1.0)
    return float(LUMINANCE_WEIGHTS @ seen)


@pytest.mark.parametrize("kind", tuple(COLOR_BLINDNESS))
def test_band_steps_survive_simulation(kind: str) -> None:
    """Low, Mid, and High keep a clear lightness step without the red-green cue."""
    levels = [simulate_luminance(QColor(color), kind) for color in SPECTRUM_BAND_COLORS.values()]
    steps = [
        (higher + CONTRAST_FLARE) / (lower + CONTRAST_FLARE) for lower, higher in pairwise(levels)
    ]

    assert min(steps) >= MINIMUM_LIGHTNESS_STEP, steps


def test_playhead_edges_split_bass(qtbot: Any) -> None:
    """Dark edges separate the red playhead from full-height red columns."""
    peaks = np.ones(SAMPLE_COUNT, dtype=np.float32)
    silent = np.zeros_like(peaks)
    bar = WaveformOverviewBar()
    qtbot.addWidget(bar)
    bar.resize(WIDTH_PX, HEIGHT_PX)
    bar.set_playback(TRACK_SECONDS / 2, TRACK_SECONDS)
    bar.spectrum = SpectrumWaveform(peaks, silent, silent, peaks, TRACK_SECONDS)
    bar.set_spectrum_envelope(peaks, TRACK_SECONDS)
    image = bar.grab().toImage()
    center = HEIGHT_PX // 2
    row = [image.pixelColor(PLAYHEAD_X + offset, center) for offset in range(-2, 3)]
    bass = QColor(SPECTRUM_BAND_COLORS["Low"])
    edge = QColor(WAVEFORM_BACKGROUND_COLOR)

    assert row == [bass, edge, QColor(OVERVIEW_PLAYHEAD_COLOR), edge, bass]
    assert contrast_ratio(edge, bass) >= GRAPHIC_CONTRAST_MINIMUM


def test_minute_line_reaches_contrast() -> None:
    """The translucent minute line reaches 3:1 on the waveform background."""
    background = QColor(WAVEFORM_BACKGROUND_COLOR)
    line = blend_over(QColor(MINUTE_MARKER_COLOR), background)

    assert contrast_ratio(line, background) >= GRAPHIC_CONTRAST_MINIMUM
