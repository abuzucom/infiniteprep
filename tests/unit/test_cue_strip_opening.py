"""Opening the cue strip reads the cues again, and the cue list describes the counts."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import NoReturn

import pytest
from pytestqt.qtbot import QtBot

from infiniteprep.domain.models import CueSet
from tests.fixtures.cue_strip import INTRO, build_cue_strip
from tests.fixtures.fake_edit_feature import FILE_ID


def test_opening_reads_new_cues(qtbot: QtBot, tmp_path: Path) -> None:
    """A cue that arrives while the strip is closed shows on the next open."""
    strip, player, repository = build_cue_strip(qtbot, tmp_path, CueSet())
    player.cue_review_button.click()
    repository.replace_cues(FILE_ID, CueSet(saved=(INTRO,)))
    player.cue_review_button.click()
    assert strip.cues.saved == (INTRO,)
    assert strip.cue_list.findData(INTRO.id) >= 0


def test_opening_retries_failed_read(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a failed read, closing and opening the strip brings the controls back."""
    strip, player, repository = build_cue_strip(qtbot, tmp_path)

    def fail(*_arguments: object) -> NoReturn:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "get_beat_grid", fail)
        strip.refresh()
    assert not strip.add_button.isEnabled()
    player.cue_review_button.click()
    player.cue_review_button.click()
    assert strip.add_button.isEnabled()
    assert strip.cue_list.count() > 0


def test_cue_list_describes_counts(qtbot: QtBot, tmp_path: Path) -> None:
    """A screen reader hears the counts at the cue list, without a visit to the status line."""
    strip, _player, _repository = build_cue_strip(qtbot, tmp_path)
    assert strip.cue_list.accessibleDescription() == "2 saved, 3 suggested."
    strip.delete_button.click()
    assert strip.cue_list.accessibleDescription() == strip.status_label.text()
