"""A failed read never tells the user that the track has no cues."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import NoReturn

import pytest
from pytestqt.qtbot import QtBot

from infiniteprep.domain.models import CueSet
from tests.fixtures.cue_strip import build_cue_strip


def test_failed_read_shows_unread_list(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The empty list says that the cues are unread. A read track without cues says so."""
    strip, _player, repository = build_cue_strip(qtbot, tmp_path, CueSet())
    assert strip.cue_list.placeholderText() == "No cues yet"

    def fail(*_arguments: object) -> NoReturn:
        raise sqlite3.OperationalError("database is locked")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "get_beat_grid", fail)
        strip.refresh()
    assert strip.cue_list.placeholderText() == "Cues not read"
    strip.refresh()
    assert strip.cue_list.placeholderText() == "No cues yet"
