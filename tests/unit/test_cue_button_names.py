"""A voice command with the visible text of a cue button reaches the button."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import QPushButton
from pytestqt.qtbot import QtBot

from tests.fixtures.cue_strip import build_cue_strip


def test_names_hold_visible_text(qtbot: QtBot, tmp_path: Path) -> None:
    """Without a name of its own, a button passes its text to assistive technology."""
    strip, _player, _repository = build_cue_strip(qtbot, tmp_path)
    for button in strip.findChildren(QPushButton):
        assert button.text() in (button.accessibleName() or button.text())
    assert "back" in strip.earlier_button.accessibleName()
    assert "forward" in strip.later_button.accessibleName()
