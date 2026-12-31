"""A cue that the waveform selects is spoken, with the reason for unusable beat buttons."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from infiniteprep.ui import cue_review as cue_review_module
from tests.fixtures.cue_strip import INTRO, build_cue_strip, select_cue


@pytest.fixture
def spoken(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Collect each announcement of the strip."""
    texts: list[str] = []

    def record(_widget: QWidget, text: str) -> None:
        texts.append(text)

    monkeypatch.setattr(cue_review_module, "announce", record)
    return texts


def test_arrow_selection_is_spoken(qtbot: QtBot, tmp_path: Path, spoken: list[str]) -> None:
    """Down names the new cue and says why the beat buttons are off."""
    strip, player, _repository = build_cue_strip(qtbot, tmp_path)
    select_cue(strip, INTRO.id)
    assert spoken == []
    qtbot.keyClick(player.waveform_bar, Qt.Key.Key_Down)
    assert spoken == ["Saved hot cue A, 0:06.000. This track has no BPM yet."]
