"""Cue values fail in the model, and a failed cue write keeps the earlier cues."""

from __future__ import annotations

import math
import sqlite3
from dataclasses import replace

import pytest

from infiniteprep.domain.enums import CueKind, CueSource
from infiniteprep.domain.models import CuePoint, CueSet
from tests.fixtures.fake_edit_feature import FILE_ID, OTHER_FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository

CUE = CuePoint(id="memory-1", position_seconds=1.0)
OTHER_CUE = replace(CUE, id="memory-2")


@pytest.mark.parametrize(
    "values",
    [{"kind": "hot"}, {"kind": "memory", "slot": 0}, {"kind": "loop"}, {"source": "guessed"}],
)
def test_model_checks_text_values(values: dict[str, object]) -> None:
    """Plain text passes through the same kind, slot, and source rules as an enum value."""
    with pytest.raises(ValueError, match=r"cue|Cue"):
        replace(CUE, **values)


def test_model_converts_text_values() -> None:
    """Known text becomes the enum value."""
    cue = replace(CUE, kind="hot", slot=0, source="imported")

    assert cue.kind is CueKind.HOT
    assert cue.source is CueSource.IMPORTED


def test_negative_zero_becomes_zero() -> None:
    """A cue at negative zero prints and stores like a cue at zero."""
    assert str(replace(CUE, position_seconds=-0.0).position_seconds) == "0.0"


def test_caught_failure_keeps_cues() -> None:
    """A batch that skips a failed cue write still commits the earlier cues and other writes."""
    repo = build_memory_repository()
    for file_id in (FILE_ID, OTHER_FILE_ID):
        add_track(repo, file_id)
    before = CueSet(saved=(CUE,))
    repo.replace_cues(FILE_ID, before)
    conn = repo.db.connect()
    conn.execute(
        "CREATE TEMP TRIGGER stop_cue BEFORE INSERT ON cues "
        "WHEN NEW.id = 'memory-2' AND NEW.file_id = 'track-1' "
        "BEGIN SELECT RAISE(ABORT, 'stop'); END"
    )
    conn.commit()

    with repo.batch(immediate=True) as batch, batch.savepoint():
        repo.replace_cues(OTHER_FILE_ID, before)
        with pytest.raises(sqlite3.IntegrityError, match="stop"):
            repo.replace_cues(FILE_ID, CueSet(saved=(OTHER_CUE,)))

    assert repo.get_cues(FILE_ID) == before
    assert repo.get_cues(OTHER_FILE_ID) == before


@pytest.mark.parametrize(
    "values",
    [
        {"id": 5},
        {"id": " "},
        {"name": 5},
        {"position_seconds": "1.0"},
        {"position_seconds": True},
        {"kind": "hot", "slot": 0.5},
        {"kind": "hot", "slot": True},
    ],
)
def test_model_rejects_wrong_types(values: dict[str, object]) -> None:
    """A value of the wrong type fails with the same error as a value out of range."""
    with pytest.raises(ValueError, match="cue"):
        replace(CUE, **values)


@pytest.mark.parametrize(
    ("position", "slot"), [(1.0, 0.5), (1.0, "a"), ("abc", 0), (math.inf, 0), (-0.5, 0)]
)
def test_database_rejects_wrong_types(position: object, slot: object) -> None:
    """The table refuses a position or a slot that would break the read of a track."""
    repo = build_memory_repository()
    add_track(repo, FILE_ID)
    conn = repo.db.connect()

    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"), conn:
        conn.execute(
            "INSERT INTO cues (file_id, id, state, position_seconds, kind, slot, source) "
            "VALUES (?, 'bad', 'saved', ?, 'hot', ?, 'manual')",
            (FILE_ID, position, slot),
        )
