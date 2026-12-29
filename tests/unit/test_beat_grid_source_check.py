"""The database accepts exactly the beat grid sources that the app can read."""

from __future__ import annotations

import sqlite3

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, BeatGridSource
from tests.fixtures.memory_repository import build_memory_repository

FILE_ID = "file-a"
WRITE_TIME = "2026-12-29T10:00:00.000000+00:00"


@pytest.fixture
def repo() -> Repository:
    """Return a repository that holds one file."""
    repository = build_memory_repository()
    conn = repository.db.connect()
    with conn:
        conn.execute(
            "INSERT INTO file_assets (id, current_path, original_path, file_size, "
            "content_hash, format, import_batch_id, imported_at) "
            "VALUES (?, '/music/a.wav', '/music/a.wav', 1, 'hash', ?, 'batch', ?)",
            (FILE_ID, AudioFormat.WAV.value, WRITE_TIME),
        )
    return repository


def insert_grid(repo: Repository, source: str) -> None:
    """Insert an unsure saved grid with plain SQL, past the checks of the model."""
    conn = repo.db.connect()
    with conn:
        conn.execute(
            "INSERT INTO beat_grids (file_id, state, source, unsure, updated_at, beats) "
            "VALUES (?, 'saved', ?, 1, ?, '[[0.5, 1]]')",
            (FILE_ID, source, WRITE_TIME),
        )


@pytest.mark.parametrize("source", list(BeatGridSource))
def test_database_accepts_known_sources(repo: Repository, source: BeatGridSource) -> None:
    """Each source of the app passes the database check and reads back."""
    insert_grid(repo, source.value)

    assert repo.unsure_grid_sources() == {FILE_ID: source}


def test_database_rejects_unknown_source(repo: Repository) -> None:
    """An unknown source fails at the write. The unsure listing keeps working."""
    with pytest.raises(sqlite3.IntegrityError, match="CHECK constraint failed"):
        insert_grid(repo, "guessed")

    assert repo.unsure_grid_sources() == {}
