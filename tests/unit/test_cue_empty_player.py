"""A cleared player shows an empty cue list, also after a failed read."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import NoReturn

import pytest
from pytestqt.qtbot import QtBot

from tests.fixtures.cue_strip import build_cue_strip


def test_cleared_player_ends_failure(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The text about unread cues belongs to the track, and leaves with it."""
    strip, _player, repository = build_cue_strip(qtbot, tmp_path)

    def fail(*_arguments: object) -> NoReturn:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(repository, "get_beat_grid", fail)
    strip.refresh()
    assert strip.cue_list.placeholderText() == "Cues not read"
    strip.show_track(None)
    assert strip.cue_list.placeholderText() == "No cues yet"
    assert strip.status_label.text() == ""
    assert not strip.add_button.isEnabled()
