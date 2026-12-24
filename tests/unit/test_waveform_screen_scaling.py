"""The overview fills the widget at high-resolution screen scales."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from infiniteprep.services.waveform_analysis import SpectrumWaveform
from infiniteprep.ui.audio_player import (
    SPECTRUM_BAND_COLORS,
    WAVEFORM_BACKGROUND_COLOR,
    WaveformOverviewBar,
)

SAMPLE_COUNT = 5000
SHORT_TRACK_SECONDS = 50.0
WIDTH_PX, HEIGHT_PX = 400, 100
CENTER_Y = HEIGHT_PX // 2
# The playhead at the start and its dark edge cover the first two columns.
FIRST_CLEAR_X = 2
LOUD, QUIET = 0.75, 0.25
LOUD_X, QUIET_X = 100, 300
# Each count holds the core rows plus one rim row at each end, at scale 1.
LOUD_ROWS, QUIET_ROWS = 69, 24
BASS = QColor(SPECTRUM_BAND_COLORS["Low"])
BACKGROUND = QColor(WAVEFORM_BACKGROUND_COLOR)


class ScaledOverviewBar(WaveformOverviewBar):
    """Report a fixed screen scale. The offscreen test platform has only scale 1."""

    screen_scale = 1.0

    def devicePixelRatioF(self) -> float:
        """Return the scale of the simulated screen."""
        return self.screen_scale


def paint_bass(qtbot: Any, scale: float, levels: np.ndarray, duration: float) -> QImage:
    """Paint a bass-only overview through Qt at the given screen scale."""
    peaks = levels.astype(np.float32)
    silent = np.zeros_like(peaks)
    bar = ScaledOverviewBar()
    qtbot.addWidget(bar)
    bar.screen_scale = scale
    bar.resize(WIDTH_PX, HEIGHT_PX)
    bar.set_playback(0.0, duration)
    bar.spectrum = SpectrumWaveform(peaks, silent, silent, peaks, duration)
    bar.set_spectrum_envelope(peaks, duration)
    image = QImage(bar.size() * scale, QImage.Format.Format_ARGB32_Premultiplied)
    image.setDevicePixelRatio(scale)
    bar.render(image)
    return image


@pytest.mark.parametrize("scale", (1.25, 1.5, 2.0))
def test_scaled_overview_fills_width(qtbot: Any, scale: float) -> None:
    """A steady track reaches the right edge without a gap between columns."""
    image = paint_bass(qtbot, scale, np.ones(SAMPLE_COUNT), SHORT_TRACK_SECONDS)
    row = int(CENTER_Y * scale)
    first = int(np.ceil(FIRST_CLEAR_X * scale))
    gaps = [x for x in range(first, image.width()) if image.pixelColor(x, row) != BASS]

    assert image.width() == int(WIDTH_PX * scale)
    assert gaps == []


def test_scaled_overview_keeps_heights(qtbot: Any) -> None:
    """Scale 2 doubles the rows of each peak at its scaled position."""
    levels = np.where(np.arange(SAMPLE_COUNT) < SAMPLE_COUNT // 2, LOUD, QUIET)
    image = paint_bass(qtbot, 2.0, levels, SHORT_TRACK_SECONDS)
    rows = [
        sum(image.pixelColor(2 * x, y) != BACKGROUND for y in range(image.height()))
        for x in (LOUD_X, QUIET_X)
    ]

    assert rows == [2 * LOUD_ROWS, 2 * QUIET_ROWS]


def test_scaled_minute_line_position(qtbot: Any) -> None:
    """Scale 2 keeps the minute line and both dark edges at the middle of two minutes."""
    image = paint_bass(qtbot, 2.0, np.ones(SAMPLE_COUNT), duration=120.0)
    row = [image.pixelColor(x, 2 * CENTER_Y) for x in range(WIDTH_PX - 3, WIDTH_PX + 5)]
    line = row[3]

    assert line not in (BASS, BACKGROUND)
    assert row == [BASS, BACKGROUND, BACKGROUND, line, line, BACKGROUND, BACKGROUND, BASS]
