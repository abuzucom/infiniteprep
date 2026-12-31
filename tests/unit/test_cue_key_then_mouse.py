"""A mouse press during a held arrow key keeps the move of the key."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from pytestqt.qtbot import QtBot

from tests.fixtures.cue_strip import INTRO, SAVED_A, TRACK_SECONDS, build_cue_strip, select_cue


def test_press_stores_key_move(qtbot: QtBot, tmp_path: Path) -> None:
    """The press picks another flag, and the first cue keeps its new time."""
    strip, player, _repository = build_cue_strip(qtbot, tmp_path)
    bar = player.waveform_bar
    select_cue(strip, INTRO.id)
    qtbot.keyPress(bar, Qt.Key.Key_Right)
    flag = QPoint(round(SAVED_A.position_seconds * bar.width() / TRACK_SECONDS) + 5, 5)
    qtbot.mouseClick(bar, Qt.MouseButton.LeftButton, pos=flag)
    qtbot.keyRelease(bar, Qt.Key.Key_Right)
    positions = {cue.id: cue.position_seconds for cue in strip.cues.saved}
    assert positions[INTRO.id] == pytest.approx(2.01)
    assert positions[SAVED_A.id] == SAVED_A.position_seconds
    assert strip.cue_list.currentData() == SAVED_A.id
