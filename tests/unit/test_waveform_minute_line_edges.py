"""Minute lines stay visible on waveform columns of every band color."""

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
from infiniteprep.ui.contrast import GRAPHIC_CONTRAST_MINIMUM, contrast_ratio

SAMPLE_COUNT = 5000
WIDTH_PX, HEIGHT_PX = 400, 100
CENTER_Y = HEIGHT_PX // 2


def grab_full_band(qtbot: Any, band: str, duration: float) -> QImage:
    """Paint a full-height overview that holds one band alone."""
    full = np.ones(SAMPLE_COUNT, dtype=np.float32)
    peaks = [full if name == band else np.zeros_like(full) for name in SPECTRUM_BAND_COLORS]
    bar = WaveformOverviewBar()
    qtbot.addWidget(bar)
    bar.resize(WIDTH_PX, HEIGHT_PX)
    bar.set_playback(0.0, duration)
    bar.spectrum = SpectrumWaveform(*peaks, full, duration)
    bar.set_spectrum_envelope(full, duration)
    return bar.grab().toImage()


@pytest.mark.parametrize("band", tuple(SPECTRUM_BAND_COLORS))
def test_minute_line_splits_band(qtbot: Any, band: str) -> None:
    """Dark edges separate the minute line from columns of any band color."""
    image = grab_full_band(qtbot, band, duration=120.0)
    line_x = WIDTH_PX // 2
    row = [image.pixelColor(line_x + offset, CENTER_Y) for offset in range(-2, 3)]
    color = QColor(SPECTRUM_BAND_COLORS[band])
    edge = QColor(WAVEFORM_BACKGROUND_COLOR)

    assert [row[0], row[1], row[3], row[4]] == [color, edge, edge, color]
    assert contrast_ratio(row[2], edge) >= GRAPHIC_CONTRAST_MINIMUM
    assert contrast_ratio(edge, color) >= GRAPHIC_CONTRAST_MINIMUM


@pytest.mark.parametrize(("spacing", "has_edges"), ((12, True), (10, False)))
def test_dense_minute_lines_drop_edges(qtbot: Any, spacing: int, has_edges: bool) -> None:
    """Edges stop below 12 pixels per minute, so the waveform stays readable."""
    image = grab_full_band(qtbot, "High", duration=60.0 * WIDTH_PX / spacing)
    edge = QColor(WAVEFORM_BACKGROUND_COLOR)
    line_x = 10 * spacing
    sides = [image.pixelColor(x, CENTER_Y) == edge for x in (line_x - 1, line_x + 1)]

    assert sides == [has_edges, has_edges]
    assert image.pixelColor(line_x, CENTER_Y) != QColor(SPECTRUM_BAND_COLORS["High"])
