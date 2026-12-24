"""The waveform draws the expected heights, rims, and lines in the overview and Zoom."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from infiniteprep.services.waveform_analysis import SpectrumWaveform, downsample_waveform
from infiniteprep.ui.audio_player import (
    DEFAULT_ENVELOPE_BINS,
    SPECTRUM_BAND_COLORS,
    SPECTRUM_OVERLAY_ALPHA,
    WAVEFORM_BACKGROUND_COLOR,
    ZOOM_MODE,
    WaveformOverviewBar,
    blend_band_colors,
    spread_column_peaks,
)
from infiniteprep.ui.contrast import blend_over

TRACK_SECONDS = 50.0
SAMPLES_PER_SECOND = 100
SAMPLE_COUNT = int(TRACK_SECONDS) * SAMPLES_PER_SECOND
WIDTH_PX = 400
HEIGHT_PX = 100
TALLER_PX = 160
FALLBACK_LEVEL = 0.4
COLOR_TOLERANCE = 2
LOUD, QUIET = 0.75, 0.25
# A half height covers 45 percent of the widget. The core doubles it around the center.
LOUD_CORE_ROWS, QUIET_CORE_ROWS, FULL_CORE_ROWS = 67, 22, 90
# The rim adds one pixel above and one pixel below each core.
RIM_ROWS = 2
LOUD_X, QUIET_X = 100, 300
LOUD_RIM_Y, LOUD_CORE_Y = 15, 16


def make_bass(level: np.ndarray) -> SpectrumWaveform:
    """Build a track that holds bass alone at the given level."""
    peaks = level.astype(np.float32)
    silent = np.zeros_like(peaks)
    return SpectrumWaveform(peaks, silent, silent, peaks, TRACK_SECONDS)


def make_step_levels() -> np.ndarray:
    """Return a loud first half and a quiet second half."""
    return np.where(np.arange(SAMPLE_COUNT) < SAMPLE_COUNT // 2, LOUD, QUIET)


def build_bar(
    qtbot: Any,
    spectrum: SpectrumWaveform | None,
    duration: float = TRACK_SECONDS,
    height: int = HEIGHT_PX,
    level: float = FALLBACK_LEVEL,
) -> WaveformOverviewBar:
    """Return a sized waveform bar with a flat fallback envelope."""
    bar = WaveformOverviewBar()
    qtbot.addWidget(bar)
    bar.resize(WIDTH_PX, height)
    bar.set_playback(0.0, duration)
    bar.set_envelope([level] * DEFAULT_ENVELOPE_BINS)
    if spectrum is not None:
        bar.spectrum = spectrum
        bar.set_spectrum_envelope(spectrum.overall, spectrum.duration_sec)
    return bar


def grab_image(bar: WaveformOverviewBar) -> QImage:
    """Paint the widget through Qt and return its pixels."""
    return bar.grab().toImage()


def drawn_rows(image: QImage, x: int) -> int:
    """Count the pixels of one column that differ from the background."""
    background = QColor(WAVEFORM_BACKGROUND_COLOR)
    return sum(image.pixelColor(x, y) != background for y in range(image.height()))


def test_fallback_columns_follow_envelope(qtbot: Any) -> None:
    """A rising envelope reaches the pixel columns in order and at the right place."""
    bar = build_bar(qtbot, None)
    bar.set_envelope(np.linspace(0.0, 1.0, DEFAULT_ENVELOPE_BINS).tolist())
    last_bin = DEFAULT_ENVELOPE_BINS - 1
    positions = (np.arange(WIDTH_PX) + 0.5) * DEFAULT_ENVELOPE_BINS / WIDTH_PX - 0.5
    expected = np.clip(positions, 0, last_bin) / last_bin

    np.testing.assert_allclose(bar.overview_columns().heights, expected, atol=1e-9)


def test_overview_draws_peak_heights(qtbot: Any) -> None:
    """Each column covers the rows of its peak plus one rim pixel at each end."""
    image = grab_image(build_bar(qtbot, make_bass(make_step_levels())))

    assert drawn_rows(image, LOUD_X) == LOUD_CORE_ROWS + RIM_ROWS
    assert drawn_rows(image, QUIET_X) == QUIET_CORE_ROWS + RIM_ROWS


def test_overview_rim_is_translucent(qtbot: Any) -> None:
    """The rim shows the band color over the background. The core shows it solid."""
    image = grab_image(build_bar(qtbot, make_bass(make_step_levels())))
    core = QColor(SPECTRUM_BAND_COLORS["Low"])
    rim = QColor(core)
    rim.setAlpha(SPECTRUM_OVERLAY_ALPHA)
    expected_rim = blend_over(rim, QColor(WAVEFORM_BACKGROUND_COLOR))

    assert image.pixelColor(LOUD_X, LOUD_CORE_Y) == core
    painted_rim = image.pixelColor(LOUD_X, LOUD_RIM_Y).getRgb()
    assert painted_rim == pytest.approx(expected_rim.getRgb(), abs=COLOR_TOLERANCE)


def test_rim_reaches_two_columns() -> None:
    """A peak raises the rim of the two columns on each side."""
    heights = np.array([0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 0.5])

    assert spread_column_peaks(heights).tolist() == [0.0, 1.0, 1.0, 1.0, 1.0, 1.0, 0.5, 0.5]


def test_zoom_draws_peak_heights(qtbot: Any) -> None:
    """Zoom columns show the peaks of their own time, with a spike in one column."""
    levels = np.where(np.arange(SAMPLE_COUNT) < 2250, QUIET, LOUD)
    levels[2801] = 1.0
    bar = build_bar(qtbot, make_bass(levels))
    bar.view_mode = ZOOM_MODE
    bar.zoom_seconds = 10
    bar.set_playback(TRACK_SECONDS / 2, TRACK_SECONDS)
    image = grab_image(bar)

    # The window runs from 20 s to 30 s at 40 columns per second.
    rows = {x: drawn_rows(image, x) for x in (50, 98, 102, 319, 320, 321)}
    assert rows == {
        50: QUIET_CORE_ROWS,
        98: QUIET_CORE_ROWS,
        102: LOUD_CORE_ROWS,
        319: LOUD_CORE_ROWS,
        320: FULL_CORE_ROWS,
        321: LOUD_CORE_ROWS,
    }


def test_new_envelope_redraws_overview(qtbot: Any) -> None:
    """A new fallback envelope replaces the picture already on screen."""
    bar = build_bar(qtbot, None, level=QUIET)
    before = grab_image(bar)
    bar.set_envelope([LOUD] * DEFAULT_ENVELOPE_BINS)
    after = grab_image(bar)

    assert after != before
    assert after == grab_image(build_bar(qtbot, None, level=LOUD))


def test_height_change_redraws_overview(qtbot: Any) -> None:
    """A new height at the same width redraws the picture at that height."""
    waveform = make_bass(make_step_levels())
    bar = build_bar(qtbot, waveform)
    grab_image(bar)
    bar.resize(WIDTH_PX, TALLER_PX)

    assert grab_image(bar) == grab_image(build_bar(qtbot, waveform, height=TALLER_PX))


def test_playhead_move_keeps_picture(qtbot: Any, monkeypatch: Any) -> None:
    """Playback repaints reuse the drawn picture."""
    draws: list[int] = []
    real_draw = WaveformOverviewBar._draw_overview_columns

    def count_draw(*args: Any) -> None:
        draws.append(1)
        real_draw(*args)

    monkeypatch.setattr(WaveformOverviewBar, "_draw_overview_columns", count_draw)
    bar = build_bar(qtbot, make_bass(make_step_levels()))
    grab_image(bar)
    bar.set_playback(TRACK_SECONDS / 2, TRACK_SECONDS)
    grab_image(bar)

    assert len(draws) == 1


@pytest.mark.parametrize(
    ("duration", "line_count"),
    ((60.0, 0), (61.0, 1), (6000.0, 99), (6001.0, 0)),
)
def test_minute_lines_respect_spacing(qtbot: Any, duration: float, line_count: int) -> None:
    """Lines appear after the first minute and stop below four pixels per minute."""
    bar = build_bar(qtbot, None, duration=duration)
    # The playhead sits on the last column, away from every minute line.
    bar.set_playback(duration * (WIDTH_PX - 0.5) / WIDTH_PX, duration)
    image = grab_image(bar)
    background = QColor(WAVEFORM_BACKGROUND_COLOR)
    marked = [x for x in range(WIDTH_PX - 2) if image.pixelColor(x, 0) != background]

    assert len(marked) == line_count


def test_unknown_duration_shows_analysis(qtbot: Any) -> None:
    """An unknown duration spreads the analysis over the full width."""
    waveform = make_bass(make_step_levels())
    heights = build_bar(qtbot, waveform, duration=0.0).overview_columns().heights

    np.testing.assert_allclose(heights, downsample_waveform(waveform, WIDTH_PX).overall)


def test_tiny_duration_shows_start(qtbot: Any) -> None:
    """A denormal duration covers only the first analyzed sample."""
    levels = make_step_levels()
    levels[0] = 1.0
    heights = build_bar(qtbot, make_bass(levels), duration=5e-324).overview_columns().heights

    np.testing.assert_allclose(heights, 1.0)


def test_huge_duration_keeps_fallback(qtbot: Any) -> None:
    """A huge duration leaves the analysis in the first column alone."""
    bar = build_bar(qtbot, make_bass(make_step_levels()), duration=1e300)
    heights = bar.overview_columns().heights

    assert heights[0] == pytest.approx(LOUD)
    # The first fallback bin spreads over the first five columns.
    np.testing.assert_allclose(heights[5:], FALLBACK_LEVEL)


def test_mixed_bands_match_reference() -> None:
    """A mixed column takes the color that the treble gain of 1.6 gives."""
    color = blend_band_colors(np.array([0.5]), np.array([0.25]), np.array([0.25]))[0]

    assert color.tolist() == pytest.approx([246, 168, 48], abs=COLOR_TOLERANCE)
