"""Behavioral tests for the per-pixel overview columns and their blended colors."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pytest
from PySide6.QtGui import QColor, QImage

from infiniteprep.services.waveform_analysis import SpectrumWaveform, downsample_waveform
from infiniteprep.ui import audio_player
from infiniteprep.ui.audio_player import (
    DEFAULT_ENVELOPE_BINS,
    MINUTE_MARKER_COLOR,
    OVERVIEW_PLAYHEAD_COLOR,
    SPECTRUM_BAND_COLORS,
    UNPLAYED_BAR_COLOR,
    WAVEFORM_BACKGROUND_COLOR,
    ZOOM_MODE,
    WaveformOverviewBar,
)
from infiniteprep.ui.contrast import GRAPHIC_CONTRAST_MINIMUM, contrast_ratio

TRACK_SECONDS = 50.0
COLUMNS_PER_SECOND = 100
SAMPLE_COUNT = int(TRACK_SECONDS) * COLUMNS_PER_SECOND
WIDTH_PX = 400
WIDER_PX = 730
HEIGHT_PX = 100
CENTER_Y = HEIGHT_PX // 2
FALLBACK_LEVEL = 0.4
COLOR_TOLERANCE = 2
RED, GREEN = 0, 1

ShowBar = Callable[..., WaveformOverviewBar]


def make_waveform(seconds: float = TRACK_SECONDS) -> SpectrumWaveform:
    """Build a track with a bass third, a mid third, and a treble third."""
    count = int(seconds * COLUMNS_PER_SECOND)
    level = np.random.default_rng(3).uniform(0.3, 1.0, count).astype(np.float32)
    level[count // 5] = 1.0
    third = np.arange(count) * 3 // count
    bands = [np.where(third == index, level, 0.0) for index in range(3)]
    return SpectrumWaveform(*bands, level, seconds)


def grab_image(bar: WaveformOverviewBar) -> QImage:
    """Paint the widget through Qt and return its pixels."""
    return bar.grab().toImage()


def drawn_rows(image: QImage, x: int) -> int:
    """Count the pixels of one column that differ from the background."""
    background = QColor(WAVEFORM_BACKGROUND_COLOR)
    return sum(image.pixelColor(x, y) != background for y in range(image.height()))


@pytest.fixture
def show_bar(qtbot: Any) -> ShowBar:
    """Return a factory for a sized waveform bar with an optional spectrum."""

    def build(
        spectrum: SpectrumWaveform | None,
        duration: float = TRACK_SECONDS,
        width: int = WIDTH_PX,
    ) -> WaveformOverviewBar:
        bar = WaveformOverviewBar()
        qtbot.addWidget(bar)
        bar.resize(width, HEIGHT_PX)
        bar.set_playback(0.0, duration)
        bar.set_envelope([FALLBACK_LEVEL] * DEFAULT_ENVELOPE_BINS)
        if spectrum is not None:
            bar.spectrum = spectrum
            bar.set_spectrum_envelope(spectrum.overall, spectrum.duration_sec)
        return bar

    return build


@pytest.mark.parametrize("width", (WIDTH_PX, WIDER_PX))
def test_overview_columns_match_peaks(show_bar: ShowBar, width: int) -> None:
    """Each pixel column holds the overall peak of its own time span."""
    waveform = make_waveform()
    columns = show_bar(waveform, width=width).overview_columns()

    assert len(columns.heights) == width
    assert len(columns.colors) == width
    np.testing.assert_allclose(columns.heights, downsample_waveform(waveform, width).overall)


def test_overview_colors_match_bands(show_bar: ShowBar) -> None:
    """A column with one band takes that band's color, on screen as well."""
    bar = show_bar(make_waveform())
    columns = bar.overview_columns()
    image = grab_image(bar)

    for index, band in enumerate(SPECTRUM_BAND_COLORS):
        x = WIDTH_PX * (2 * index + 1) // 6
        expected = QColor(SPECTRUM_BAND_COLORS[band])
        assert columns.colors[x] == pytest.approx(expected.getRgb()[:3], abs=COLOR_TOLERANCE)
        painted = image.pixelColor(x, CENTER_Y).getRgb()[:3]
        assert painted == pytest.approx(expected.getRgb()[:3], abs=COLOR_TOLERANCE)


def test_overview_color_follows_balance(show_bar: ShowBar) -> None:
    """More treble against the same bass moves a column from red toward green."""
    treble = np.linspace(0.0, 1.0, SAMPLE_COUNT, dtype=np.float32)
    bass = np.full(SAMPLE_COUNT, 0.5, dtype=np.float32)
    silent = np.zeros(SAMPLE_COUNT, dtype=np.float32)
    waveform = SpectrumWaveform(bass, silent, treble, np.maximum(bass, treble), TRACK_SECONDS)
    colors = show_bar(waveform).overview_columns().colors.astype(float)

    assert colors[0][RED] > colors[0][GREEN]
    assert colors[-1][GREEN] > colors[-1][RED]
    green_share = colors[:, GREEN] / colors.sum(axis=1)
    assert np.all(np.diff(green_share) > -0.01)


def test_overview_resize_recomputes_columns(show_bar: ShowBar) -> None:
    """A new width yields new columns from the same analysis result."""
    waveform = make_waveform()
    bar = show_bar(waveform)
    grab_image(bar)
    bar.resize(WIDER_PX, HEIGHT_PX)
    image = grab_image(bar)

    assert bar.spectrum is waveform
    assert len(bar.overview_columns().heights) == WIDER_PX
    assert drawn_rows(image, WIDER_PX - 1) > 0


def test_playhead_move_keeps_columns(show_bar: ShowBar, monkeypatch: Any) -> None:
    """Playback repaints the playhead without another column pass."""
    calls: list[int] = []
    real_compute = audio_player.compute_overview_columns

    def count_compute(*args: Any, **kwargs: Any) -> Any:
        calls.append(1)
        return real_compute(*args, **kwargs)

    monkeypatch.setattr(audio_player, "compute_overview_columns", count_compute)
    bar = show_bar(make_waveform())
    before = grab_image(bar)
    first_columns = bar.overview_columns()
    bar.set_playback(TRACK_SECONDS / 2, TRACK_SECONDS)
    after = grab_image(bar)

    assert len(calls) == 1
    assert bar.overview_columns() is first_columns
    assert after.pixelColor(WIDTH_PX // 2, 0).name() == OVERVIEW_PLAYHEAD_COLOR
    assert before.pixelColor(WIDTH_PX // 2, 0).name() != OVERVIEW_PLAYHEAD_COLOR


def test_played_part_keeps_colors(show_bar: ShowBar) -> None:
    """The played part looks the same as before playback, apart from the playhead."""
    bar = show_bar(make_waveform())
    before = grab_image(bar)
    bar.set_playback(TRACK_SECONDS * 0.9, TRACK_SECONDS)
    after = grab_image(bar)

    for x in range(10, WIDTH_PX * 8 // 10, 7):
        assert after.pixelColor(x, CENTER_Y) == before.pixelColor(x, CENTER_Y)


def test_new_track_replaces_columns(show_bar: ShowBar) -> None:
    """Another analysis result at the same width replaces the cached picture."""
    bar = show_bar(make_waveform())
    before = grab_image(bar)
    silent = np.zeros(SAMPLE_COUNT, dtype=np.float32)
    level = np.ones(SAMPLE_COUNT, dtype=np.float32)
    bar.spectrum = SpectrumWaveform(silent, silent, level, level, TRACK_SECONDS)
    after = grab_image(bar)

    assert after.pixelColor(WIDTH_PX // 6, CENTER_Y) != before.pixelColor(WIDTH_PX // 6, CENTER_Y)


def test_fallback_overview_has_no_gaps(show_bar: ShowBar) -> None:
    """The overview before analysis fills every pixel column with one neutral color."""
    bar = show_bar(None)
    image = grab_image(bar)

    assert len(bar.overview_columns().heights) == WIDTH_PX
    painted = {image.pixelColor(x, CENTER_Y).name() for x in range(5, WIDTH_PX)}
    assert painted == {UNPLAYED_BAR_COLOR}


def test_analysis_cap_uses_fallback(show_bar: ShowBar) -> None:
    """Columns past the analyzed time keep the fallback level and neutral color."""
    bar = show_bar(make_waveform(TRACK_SECONDS / 2))
    columns = bar.overview_columns()
    neutral = QColor(UNPLAYED_BAR_COLOR).getRgb()[:3]

    assert tuple(columns.colors[WIDTH_PX // 2 - 1]) != neutral
    np.testing.assert_allclose(columns.heights[-WIDTH_PX // 3 :], FALLBACK_LEVEL)
    assert {tuple(int(v) for v in color) for color in columns.colors[WIDTH_PX // 2 :]} == {neutral}


def test_minute_markers_follow_duration(show_bar: ShowBar) -> None:
    """One line marks each full minute inside the track."""
    image = grab_image(show_bar(None, duration=200.0))
    background = QColor(WAVEFORM_BACKGROUND_COLOR)
    marked = [x for x in range(5, WIDTH_PX) if image.pixelColor(x, 0) != background]

    assert marked == [120, 240, 360]
    assert QColor(MINUTE_MARKER_COLOR).isValid()


@pytest.mark.parametrize("duration", (0.0, 5e-324, 1e300))
def test_overview_survives_odd_durations(show_bar: ShowBar, duration: float) -> None:
    """An unknown, tiny, or huge header duration still paints a full overview."""
    for spectrum in (None, make_waveform()):
        bar = show_bar(spectrum, duration=duration)
        assert drawn_rows(grab_image(bar), WIDTH_PX // 2) > 0


def test_empty_analysis_keeps_fallback(show_bar: ShowBar) -> None:
    """An analysis result without peaks leaves the fallback overview on screen."""
    empty = np.array([], dtype=np.float32)
    columns = show_bar(SpectrumWaveform(empty, empty, empty, empty, 0.0)).overview_columns()

    np.testing.assert_allclose(columns.heights, FALLBACK_LEVEL)


def test_zoom_uses_blended_colors(show_bar: ShowBar) -> None:
    """Zoom draws one column at the overall peak in the overview's color."""
    bar = show_bar(make_waveform())
    bar.view_mode = ZOOM_MODE
    names = []
    for index in range(3):
        bar.set_playback(TRACK_SECONDS * (2 * index + 1) / 6, TRACK_SECONDS)
        names.append(grab_image(bar).pixelColor(WIDTH_PX // 4, CENTER_Y).name())

    assert names == list(SPECTRUM_BAND_COLORS.values())


def test_overview_playhead_reaches_contrast() -> None:
    """The overview playhead reaches 3:1 on the waveform background."""
    ratio = contrast_ratio(QColor(OVERVIEW_PLAYHEAD_COLOR), QColor(WAVEFORM_BACKGROUND_COLOR))

    assert ratio >= GRAPHIC_CONTRAST_MINIMUM
