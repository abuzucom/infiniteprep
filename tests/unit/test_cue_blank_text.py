"""The cue table refuses an ID or a name that the cue model refuses."""

from __future__ import annotations

import sqlite3
import sys

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.models import CuePoint
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository

INSERT_CUE_SQL = (
    "INSERT INTO cues (file_id, id, state, position_seconds, kind, name, source) "
    "VALUES (?, ?, 'saved', 1.0, 'memory', ?, 'manual')"
)
WHITESPACE = "".join(chr(code) for code in range(sys.maxunicode + 1) if chr(code).isspace())
UNREADABLE_TEXT = ["", "   ", *WHITESPACE, WHITESPACE, b"intro"]


@pytest.fixture
def repo() -> Repository:
    """Return a repository that holds one track and no cue."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    return repository


def insert_cue(repo: Repository, cue_id: str | bytes, name: str | bytes | None) -> None:
    """Write one cue row without the cue model."""
    conn = repo.db.connect()
    with conn:
        conn.execute(INSERT_CUE_SQL, (FILE_ID, cue_id, name))


@pytest.mark.parametrize("cue_id", UNREADABLE_TEXT, ids=ascii)
def test_database_rejects_blank_id(repo: Repository, cue_id: str | bytes) -> None:
    """A row without a readable ID never reaches the table."""
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        insert_cue(repo, cue_id, None)


@pytest.mark.parametrize("name", UNREADABLE_TEXT, ids=ascii)
def test_database_rejects_blank_name(repo: Repository, name: str | bytes) -> None:
    """A row with a name that the model refuses never reaches the table."""
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        insert_cue(repo, "memory-1", name)


@pytest.mark.parametrize("name", [None, " Drop ", "\u266b", "\x00"], ids=ascii)
def test_database_keeps_readable_name(repo: Repository, name: str | None) -> None:
    """The table takes each name that the model takes."""
    insert_cue(repo, "memory-1", name)

    cue = CuePoint(id="memory-1", position_seconds=1.0, name=name)
    assert repo.get_cues(FILE_ID).saved == (cue,)
