"""A failure of the library database reaches the log in full and the user in plain words."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest
from pytestqt.qtbot import QtBot

from tests.fixtures.cue_strip import CUES, build_cue_strip

TRIGGER_SQL = (
    "CREATE TRIGGER refuse_steps BEFORE INSERT ON edit_history "
    "BEGIN SELECT RAISE(ABORT, 'edit_history internals'); END"
)


def test_database_text_stays_logged(
    qtbot: QtBot, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """The status line names a next step. The database text stays in the log."""
    strip, _player, repository = build_cue_strip(qtbot, tmp_path)
    repository.db.connect().execute(TRIGGER_SQL)
    with caplog.at_level(logging.WARNING):
        strip.add_button.click()
    assert strip.status_label.text() == (
        "Couldn't add a cue. The library didn't answer. Try again, or restart InfinitePrep."
    )
    assert "edit_history internals" in caplog.text
    assert strip.cues == CUES
