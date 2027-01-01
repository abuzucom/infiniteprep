"""Mouse movement during a held arrow key leaves the cue on its key position."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from tests.fixtures.cue_strip import INTRO, build_cue_strip, select_cue


def test_hover_keeps_key_position(qtbot: QtBot, tmp_path: Path) -> None:
    """Only the key step counts, and the key release stores it."""
    strip, player, _repository = build_cue_strip(qtbot, tmp_path)
    bar = player.waveform_bar
    select_cue(strip, INTRO.id)
    qtbot.keyPress(bar, Qt.Key.Key_Right)
    point = QPointF(bar.width() * 0.75, bar.height() / 2)
    hover = QMouseEvent(
        QEvent.Type.MouseMove,
        point,
        bar.mapToGlobal(point),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(bar, hover)
    qtbot.keyRelease(bar, Qt.Key.Key_Right)
    positions = {cue.id: cue.position_seconds for cue in strip.cues.saved}
    assert positions[INTRO.id] == pytest.approx(2.01)
