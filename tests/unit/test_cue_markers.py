"""The waveform draws the cues, and the mouse picks and drags them."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QImage
from pytestqt.qtbot import QtBot

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import HOT_CUE_COLOR_COUNT, CueColor, HotCueColor
from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.ui.audio_player import (
    WAVEFORM_BACKGROUND_COLOR,
    ZOOM_MODE,
    AudioPreviewWidget,
)
from infiniteprep.ui.contrast import contrast_ratio
from infiniteprep.ui.cue_markers import format_cue_label, lighten_for_background
from infiniteprep.ui.cue_review import CueReviewStrip
from tests.fixtures.cue_strip import CUES, INTRO, SAVED_A, TRACK_SECONDS, build_cue_strip

Parts = tuple[CueReviewStrip, AudioPreviewWidget, Repository]
FLAG_POINT_PX = 5
SAVED_RED = CuePoint(id="saved", position_seconds=5, color=CueColor.RED)
SUGGESTED_RED = CuePoint(id="suggested", position_seconds=15, color=CueColor.RED)


@pytest.fixture
def parts(qtbot: QtBot, tmp_path: Path) -> Parts:
    """Return an open strip, its player, and its library."""
    return build_cue_strip(qtbot, tmp_path)


def flag_point(player: AudioPreviewWidget, seconds: float) -> QPoint:
    """Return a point on the flag of a cue in the overview."""
    x = round(seconds * player.waveform_bar.width() / TRACK_SECONDS)
    return QPoint(x + FLAG_POINT_PX, FLAG_POINT_PX)


def count_red_rows(image: QImage, x: int) -> int:
    """Return how many rows near one column hold a clear red."""
    rows = 0
    for y in range(image.height()):
        colors = (image.pixelColor(column, y) for column in range(x - 1, x + 2))
        rows += any(c.red() > 200 and c.green() < 90 and c.blue() < 90 for c in colors)
    return rows


def test_candidate_line_has_gaps(qtbot: QtBot, tmp_path: Path) -> None:
    """A saved cue draws a full line. A suggested cue of the same color draws a dashed one."""
    cues = CueSet((SAVED_RED,), (SUGGESTED_RED,))
    strip, player, _repository = build_cue_strip(qtbot, tmp_path, cues)
    strip.cue_list.setCurrentIndex(-1)
    image = player.waveform_bar.grab().toImage()
    scale = image.width() / TRACK_SECONDS
    solid = count_red_rows(image, round(SAVED_RED.position_seconds * scale))
    dashed = count_red_rows(image, round(SUGGESTED_RED.position_seconds * scale))
    assert solid > 0.9 * image.height()
    assert 0.3 * image.height() < dashed < 0.9 * solid


def test_drag_moves_one_cue(qtbot: QtBot, parts: Parts) -> None:
    """A drag of a flag moves that cue and leaves the playhead alone."""
    strip, player, _repository = parts
    bar = player.waveform_bar
    start = flag_point(player, SAVED_A.position_seconds)
    end = flag_point(player, 12.0)
    qtbot.mousePress(bar, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(bar, end)
    qtbot.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=end)

    moved = next(cue for cue in strip.cues.saved if cue.id == SAVED_A.id)
    assert moved.position_seconds == pytest.approx(12.0, abs=TRACK_SECONDS / bar.width())
    assert INTRO in strip.cues.saved
    assert strip.cues.candidates == CUES.candidates
    assert player.current_position_sec == 0.0


def test_drag_stops_at_end(qtbot: QtBot, parts: Parts) -> None:
    """A drag past the right edge leaves the cue at the end of the track."""
    strip, player, _repository = parts
    bar = player.waveform_bar
    start = flag_point(player, SAVED_A.position_seconds)
    qtbot.mousePress(bar, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(bar, QPoint(bar.width() + 200, FLAG_POINT_PX))
    qtbot.mouseRelease(bar, Qt.MouseButton.LeftButton)
    moved = next(cue for cue in strip.cues.saved if cue.id == SAVED_A.id)
    assert moved.position_seconds == pytest.approx(TRACK_SECONDS)


def test_zoom_drag_moves_cue(qtbot: QtBot, parts: Parts) -> None:
    """In zoom, the drag follows the visible seconds."""
    strip, player, _repository = parts
    player.seek_to_seconds(SAVED_A.position_seconds)
    player.view_combo.setCurrentText(ZOOM_MODE)
    bar = player.waveform_bar
    bar.repaint()
    start = QPoint(bar.width() // 2 + FLAG_POINT_PX, FLAG_POINT_PX)
    end = start + QPoint(bar.width() // 8, 0)
    qtbot.mousePress(bar, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(bar, end)
    qtbot.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=end)
    moved = next(cue for cue in strip.cues.saved if cue.id == SAVED_A.id)
    expected = SAVED_A.position_seconds + player.waveform_zoom_seconds / 8
    assert moved.position_seconds == pytest.approx(expected, abs=0.05)


def test_click_selects_without_edit(qtbot: QtBot, parts: Parts) -> None:
    """A click on a flag selects its cue. It moves neither the cue nor the playhead."""
    strip, player, _repository = parts
    qtbot.mouseClick(
        player.waveform_bar,
        Qt.MouseButton.LeftButton,
        pos=flag_point(player, SAVED_A.position_seconds),
    )
    assert strip.cue_list.currentData() == SAVED_A.id
    assert strip.cues == CUES
    assert not strip.undo_button.isEnabled()
    assert player.current_position_sec == 0.0


def test_closed_strip_keeps_seek(qtbot: QtBot, parts: Parts) -> None:
    """With the strip closed, a click on a flag seeks as before."""
    strip, player, _repository = parts
    player.cue_review_button.click()
    assert not strip.isVisible()
    point = flag_point(player, SAVED_A.position_seconds)
    qtbot.mouseClick(player.waveform_bar, Qt.MouseButton.LeftButton, pos=point)
    assert player.current_position_sec > SAVED_A.position_seconds
    assert strip.cues == CUES


def test_line_colors_stay_visible() -> None:
    """Every cue color reaches 3:1 on the waveform background."""
    background = QColor(WAVEFORM_BACKGROUND_COLOR)
    shades = [HotCueColor(code) for code in range(1, HOT_CUE_COLOR_COUNT + 1)]
    for color in (*CueColor, *shades):
        line = lighten_for_background(QColor.fromRgb(color.rgb), background)
        assert contrast_ratio(line, background) >= 3.0, color


@pytest.mark.parametrize(
    ("kind", "slot", "label"),
    [(CueKind.MEMORY, None, "M"), (CueKind.HOT, 0, "A"), (CueKind.HOT, 7, "H")],
)
def test_label_names_pad(kind: CueKind, slot: int | None, label: str) -> None:
    """A hot cue shows its pad letter."""
    assert format_cue_label(CuePoint("cue", 1.0, kind, slot)) == label
