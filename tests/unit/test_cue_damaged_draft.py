"""Undo and Discard stay available for a cue draft that the app cannot read."""

from __future__ import annotations

from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from infiniteprep.db.repositories import Repository
from infiniteprep.ui.cue_review import CueReviewStrip
from tests.fixtures.cue_strip import CUES, INTRO, build_cue_strip, select_cue
from tests.fixtures.fake_edit_feature import FILE_ID


def _open_damaged_draft(qtbot: QtBot, tmp_path: Path) -> tuple[CueReviewStrip, Repository]:
    """Store a draft, remove its candidate list, and read it again."""
    strip, _player, repository = build_cue_strip(qtbot, tmp_path)
    select_cue(strip, INTRO.id)
    strip.delete_button.click()
    with repository.batch(immediate=True):
        position = repository.edits.get_position(FILE_ID, "cues")
        assert position is not None
        repository.edits.add_step(FILE_ID, "cues", position.current, '{"saved": []}')
    strip.refresh()
    return strip, repository


@pytest.mark.parametrize("button_name", ["undo_button", "discard_button"])
def test_damaged_draft_can_leave(qtbot: QtBot, tmp_path: Path, button_name: str) -> None:
    """The status line names undo and discard, and each one returns the saved cues."""
    strip, _repository = _open_damaged_draft(qtbot, tmp_path)
    assert "Undo or discard this edit." in strip.status_label.text()
    assert not strip.save_button.isEnabled()
    assert not strip.add_button.isEnabled()
    button = getattr(strip, button_name)
    assert button.isEnabled()
    button.click()
    assert strip.cues == CUES
    assert strip.add_button.isEnabled()


def test_batch_keeps_unread_status(qtbot: QtBot, tmp_path: Path) -> None:
    """The start of a batch never turns unread cues into a track without cues."""
    strip, _repository = _open_damaged_draft(qtbot, tmp_path)
    strip.set_edits_locked(True)
    assert strip.status_label.text() == "Cues not read"
    assert not strip.undo_button.isEnabled()
    assert not strip.discard_button.isEnabled()
