"""Beat grids keep their markers, meter, and state in the library database (D273, D349)."""

from __future__ import annotations

import math
import sqlite3
from collections.abc import Callable
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.migrations import MIGRATIONS, m0006_analysis_result_stale
from infiniteprep.db.migrations.backup import read_backup_version
from infiniteprep.db.migrations.runner import migrate_database
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, BeatGridSource, BeatGridState
from infiniteprep.domain.models import BeatGrid, BeatMarker, FileAsset
from tests.fixtures.memory_repository import build_memory_repository
from tests.fixtures.sqlite_version import read_user_version

FILE_ID = "file-a"
OTHER_FILE_ID = "file-b"
PRIOR_VERSION = m0006_analysis_result_stale.VERSION
FIRST_WRITE = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
FIRST_WRITE_TEXT = "2026-12-29T10:00:00.000000+00:00"
# Each gap differs from the one before. A stored constant tempo cannot reproduce the list.
VARIABLE_BEATS = (
    BeatMarker(0.1),
    BeatMarker(0.6123456789012345, is_downbeat=True),
    BeatMarker(1.1),
    BeatMarker(1.5800000000000003),
    BeatMarker(2.0709999999999997, is_downbeat=True),
)


def build_asset(file_id: str) -> FileAsset:
    """Return a minimal file asset with a path made from its ID."""
    path = f"/music/{file_id}.wav"
    return FileAsset(
        id=file_id,
        current_path=path,
        original_path=path,
        file_size=1,
        content_hash=f"hash-{file_id}",
        format=AudioFormat.WAV,
        duration=3.0,
        original_tags={},
        import_batch_id="batch",
        source_group_id=None,
    )


def build_grid(file_id: str = FILE_ID, state: BeatGridState = BeatGridState.SAVED) -> BeatGrid:
    """Return a variable-tempo waltz grid with every field away from its default."""
    return BeatGrid(
        file_id=file_id,
        state=state,
        source=BeatGridSource.ANALYZED,
        beats=VARIABLE_BEATS,
        beats_per_bar=3,
        meter_confidence=0.7,
        confidence=0.85,
        unsure=True,
        analyzer_name="beat-tracker",
        analyzer_version="1.2.0",
    )


@pytest.fixture
def repo() -> Repository:
    """Return a repository that holds two files and no grid."""
    repository = build_memory_repository()
    for file_id in (FILE_ID, OTHER_FILE_ID):
        repository.upsert_file_asset(build_asset(file_id))
    return repository


def test_variable_tempo_grid_survives_restart(tmp_path: Path) -> None:
    """A reopened library returns every beat position and field exactly as stored."""
    library = tmp_path / "library.sqlite3"
    with DatabaseManager(library) as db:
        writer = Repository(db, clock=lambda: FIRST_WRITE)
        writer.upsert_file_asset(build_asset(FILE_ID))
        stored = writer.upsert_beat_grid(build_grid())

    with DatabaseManager(library) as db:
        loaded = Repository(db).get_beat_grid(FILE_ID)

    assert loaded == stored
    assert loaded == replace(build_grid(), updated_at=FIRST_WRITE_TEXT)


def test_grid_meter_defaults_to_four(repo: Repository) -> None:
    """A grid without a detected meter stores four beats per bar and no confidence."""
    repo.upsert_beat_grid(
        BeatGrid(FILE_ID, BeatGridState.SAVED, BeatGridSource.MANUAL, VARIABLE_BEATS)
    )

    loaded = repo.get_beat_grid(FILE_ID)

    assert loaded is not None
    assert loaded.beats_per_bar == 4
    assert loaded.meter_confidence is None
    assert loaded.confidence is None
    assert loaded.unsure is False


def test_draft_stays_apart_from_saved(repo: Repository) -> None:
    """A draft write and a draft delete both leave the saved grid as it was."""
    saved = repo.upsert_beat_grid(build_grid())
    draft = repo.upsert_beat_grid(
        replace(build_grid(state=BeatGridState.DRAFT), beats=VARIABLE_BEATS[:2])
    )

    assert repo.get_beat_grid(FILE_ID) == saved
    assert repo.get_beat_grid(FILE_ID, BeatGridState.DRAFT) == draft

    assert repo.delete_beat_grid(FILE_ID, BeatGridState.DRAFT) is True
    assert repo.get_beat_grid(FILE_ID, BeatGridState.DRAFT) is None
    assert repo.get_beat_grid(FILE_ID) == saved


def test_second_write_replaces_grid(repo: Repository) -> None:
    """One file keeps one saved grid. The later write wins in full."""
    repo.upsert_beat_grid(build_grid())
    second = BeatGrid(
        FILE_ID, BeatGridState.SAVED, BeatGridSource.IMPORTED, (BeatMarker(0.25, True),)
    )

    stored = repo.upsert_beat_grid(second)

    assert repo.get_beat_grid(FILE_ID) == stored
    assert replace(stored, updated_at="") == second


def test_absent_grid_reads_as_none(repo: Repository) -> None:
    """A file without a grid returns None, and a delete reports nothing removed."""
    assert repo.get_beat_grid(FILE_ID) is None
    assert repo.delete_beat_grid(FILE_ID, BeatGridState.SAVED) is False


def test_failed_batch_keeps_both_grids(repo: Repository) -> None:
    """Grid writes join an open batch. An error restores the saved grid and the draft."""
    saved = repo.upsert_beat_grid(build_grid())
    draft = repo.upsert_beat_grid(build_grid(state=BeatGridState.DRAFT))

    with pytest.raises(RuntimeError, match="stop"), repo.batch(immediate=True):
        repo.upsert_beat_grid(replace(draft, state=BeatGridState.SAVED, confidence=0.1))
        repo.delete_beat_grid(FILE_ID, BeatGridState.DRAFT)
        raise RuntimeError("stop")

    assert repo.get_beat_grid(FILE_ID) == saved
    assert repo.get_beat_grid(FILE_ID, BeatGridState.DRAFT) == draft


def test_unsure_listing_reads_saved_grids(repo: Repository) -> None:
    """The listing names each saved unsure grid and skips sure grids and drafts."""
    repo.upsert_beat_grid(build_grid())
    repo.upsert_beat_grid(replace(build_grid(OTHER_FILE_ID), unsure=False))
    repo.upsert_beat_grid(build_grid(OTHER_FILE_ID, BeatGridState.DRAFT))

    assert repo.unsure_grid_sources() == {FILE_ID: BeatGridSource.ANALYZED}


def test_deleted_file_drops_grids(repo: Repository) -> None:
    """A removed library row takes its grids along."""
    repo.upsert_beat_grid(build_grid())
    conn = repo.db.connect()
    with conn:
        conn.execute("DELETE FROM file_assets WHERE id = ?", (FILE_ID,))

    assert repo.get_beat_grid(FILE_ID) is None


@pytest.mark.parametrize(
    "build",
    [
        lambda: BeatMarker(-0.1),
        lambda: BeatMarker(math.nan),
        lambda: BeatMarker(math.inf),
        lambda: replace(build_grid(), beats=()),
        lambda: replace(build_grid(), beats=(BeatMarker(1.0), BeatMarker(1.0))),
        lambda: replace(build_grid(), beats=(BeatMarker(2.0), BeatMarker(1.0))),
        lambda: replace(build_grid(), beats_per_bar=0),
        lambda: replace(build_grid(), confidence=1.01),
        lambda: replace(build_grid(), confidence=math.nan),
        lambda: replace(build_grid(), meter_confidence=-0.01),
    ],
)
def test_invalid_grid_values_raise(build: Callable[[], object]) -> None:
    """Positions, meter, and confidence outside their range never form a grid."""
    with pytest.raises(ValueError, match=r"grid|beat"):
        build()


def test_prior_library_gains_grid_storage(tmp_path: Path) -> None:
    """A version 6 library keeps its file, gets a backup, and accepts a grid."""
    library = tmp_path / "library.sqlite3"
    with closing(sqlite3.connect(library)) as conn:
        migrate_database(conn, None, migrations=MIGRATIONS[:PRIOR_VERSION])
        with conn:
            conn.execute(
                "INSERT INTO file_assets (id, current_path, original_path, file_size, "
                "content_hash, format, import_batch_id, imported_at) "
                "VALUES (?, '/music/a.wav', '/music/a.wav', 1, 'hash', 'wav', 'batch', ?)",
                (FILE_ID, FIRST_WRITE_TEXT),
            )
    assert read_user_version(library) == PRIOR_VERSION

    with DatabaseManager(library) as db:
        repository = Repository(db)
        assert repository.get_beat_grid(FILE_ID) is None
        stored = repository.upsert_beat_grid(build_grid())
        assert repository.get_beat_grid(FILE_ID) == stored
        assert repository.get_file_by_id(FILE_ID) is not None

    assert read_backup_version(library) == PRIOR_VERSION
