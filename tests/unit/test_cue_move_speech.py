"""A screen reader hears the new time of a cue after each stored move."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from infiniteprep.domain.enums import BeatGridSource, BeatGridState
from infiniteprep.domain.models import BeatGrid, BeatMarker, CuePoint
from infiniteprep.ui import cue_review as cue_review_module
from infiniteprep.ui.cue_review import describe_cue
from tests.fixtures.cue_strip import INTRO, build_cue_strip, select_cue
from tests.fixtures.fake_edit_feature import FILE_ID


@pytest.fixture
def spoken(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Collect each announcement of the strip."""
    texts: list[str] = []

    def record(_widget: QWidget, text: str) -> None:
        texts.append(text)

    monkeypatch.setattr(cue_review_module, "announce", record)
    return texts


def test_arrow_move_is_spoken(qtbot: QtBot, tmp_path: Path, spoken: list[str]) -> None:
    """The key release speaks the cue at its new place, and that a save is due."""
    strip, player, _repository = build_cue_strip(qtbot, tmp_path)
    select_cue(strip, INTRO.id)
    qtbot.keyClick(player.waveform_bar, Qt.Key.Key_Right)
    assert spoken == ["Saved memory cue, 0:02.010, Intro. 2 saved, 3 suggested. Unsaved changes."]


def test_beat_move_is_spoken(qtbot: QtBot, tmp_path: Path, spoken: list[str]) -> None:
    """A beat button speaks the new time as well."""
    strip, _player, repository = build_cue_strip(qtbot, tmp_path)
    beats = tuple(BeatMarker(at) for at in (2.0, 2.5))
    repository.upsert_beat_grid(
        BeatGrid(FILE_ID, BeatGridState.SAVED, BeatGridSource.MANUAL, beats)
    )
    strip.refresh()
    select_cue(strip, INTRO.id)
    strip.later_button.click()
    assert spoken == ["Saved memory cue, 0:02.500, Intro. 2 saved, 3 suggested. Unsaved changes."]


@pytest.mark.parametrize(("seconds", "shown"), [(2.01, "0:02.010"), (59.9999, "1:00.000")])
def test_cue_time_is_rounded(seconds: float, shown: str) -> None:
    """A step of 10 milliseconds shows as 10, although 2.01 is stored slightly lower."""
    assert describe_cue(CuePoint(id="cue", position_seconds=seconds)) == f"M  {shown}"
