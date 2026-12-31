"""A move of a cue survives a refresh, a starting batch, and an unknown track length."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, QSize, Qt
from pytestqt.qtbot import QtBot

from infiniteprep.db.repositories import Repository
from infiniteprep.ui.audio_player import AudioPreviewWidget
from infiniteprep.ui.cue_review import CueReviewStrip
from tests.fixtures.cue_strip import CUES, SAVED_A, TRACK_SECONDS, build_cue_strip, select_cue

Parts = tuple[CueReviewStrip, AudioPreviewWidget, Repository]


@pytest.fixture
def parts(qtbot: QtBot, tmp_path: Path) -> Parts:
    """Return an open strip, its player, and its library."""
    return build_cue_strip(qtbot, tmp_path)


def hold_cue(qtbot: QtBot, player: AudioPreviewWidget, seconds: float) -> QPoint:
    """Press the flag of the saved hot cue, drag it to a time, and keep the button down."""
    bar = player.waveform_bar
    scale = bar.width() / TRACK_SECONDS
    start = QPoint(round(SAVED_A.position_seconds * scale) + 5, 5)
    end = QPoint(round(seconds * scale) + 5, 5)
    qtbot.mousePress(bar, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(bar, end)
    return end


def saved_position(strip: CueReviewStrip) -> float:
    """Return the present position of the saved hot cue."""
    return next(cue.position_seconds for cue in strip.cues.saved if cue.id == SAVED_A.id)


def test_refresh_keeps_running_drag(qtbot: QtBot, parts: Parts) -> None:
    """A refresh in the middle of a drag leaves the cue in the hand."""
    strip, player, _repository = parts
    end = hold_cue(qtbot, player, 12.0)
    strip.refresh()
    qtbot.mouseRelease(player.waveform_bar, Qt.MouseButton.LeftButton, pos=end)
    assert saved_position(strip) == pytest.approx(12.0, abs=0.05)
    assert player.current_position_sec == 0.0


def test_batch_start_stores_drag(qtbot: QtBot, parts: Parts) -> None:
    """A batch that starts in the middle of a drag stores the move first."""
    strip, player, _repository = parts
    hold_cue(qtbot, player, 12.0)
    strip.set_edits_locked(True)
    assert saved_position(strip) == pytest.approx(12.0, abs=0.05)


def test_unknown_length_keeps_position(qtbot: QtBot, parts: Parts) -> None:
    """Without a known track length, an arrow key moves the cue by one step, not to zero."""
    strip, player, _repository = parts
    select_cue(strip, SAVED_A.id)
    player.duration_sec = 0.0
    player.waveform_bar.set_playback(0.0, 0.0)
    qtbot.keyClick(player.waveform_bar, Qt.Key.Key_Right)
    assert saved_position(strip) == pytest.approx(6.01)


def test_unknown_length_hides_flags(parts: Parts) -> None:
    """Without a known track length, no flag shows, so no press picks a cue."""
    strip, player, _repository = parts
    layer = player.waveform_bar.cue_layer
    assert not layer.press(QPointF(3, 3), QSize(1000, 100), (0.0, 0.0))
    assert strip.cues == CUES


def test_play_waits_for_media(qtbot: QtBot, tmp_path: Path) -> None:
    """Play cue right after a load still starts at the cue."""
    strip, player, _repository = build_cue_strip(qtbot, tmp_path, enable_multimedia_backend=True)
    media = player.player
    assert media is not None and player.audio_output is not None
    player.audio_output.setMuted(True)
    select_cue(strip, SAVED_A.id)
    strip.play_button.click()
    try:
        qtbot.waitUntil(lambda: media.position() > 100)
        assert media.position() >= SAVED_A.position_seconds * 1000
    finally:
        player.stop_playback()
