"""Protect populated libraries at schema versions 3 to 5 through the remaining migrations.

Each start version keeps its rows and gains the search_query and stale columns with defaults.
"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.migrations import (
    LATEST_VERSION,
    MIGRATIONS,
    m0003_change_record_updated_at,
    m0004_library_import,
    m0005_saved_search,
)
from infiniteprep.db.migrations.backup import read_backup_version
from infiniteprep.db.migrations.runner import migrate_database
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, KeyMode, PitchClass
from infiniteprep.domain.models import (
    AnalysisResult,
    CollectionKind,
    ImportedLibrary,
    TrackCollection,
)
from tests.fixtures.sqlite_version import read_user_version

LIBRARY_NAME = "library.sqlite3"
# Each start version leaves m0004, m0005, or m0006 to run on existing rows.
PRIOR_VERSIONS = (
    m0003_change_record_updated_at.VERSION,
    m0004_library_import.VERSION,
    m0005_saved_search.VERSION,
)
WRITE_TIME = "2026-11-16T12:00:00.000000+00:00"
FILE_ID = "file-a"
FILE_PATH = "/music/a.wav"
# allow_repeats holds the non-default value. A rebuilt table that loses it fails the check.
PLAYLIST = TrackCollection("playlist-a", "Warmup", CollectionKind.PLAYLIST, None, True)
EXPECTED_RESULT = AnalysisResult(
    id="analysis-a",
    file_id=FILE_ID,
    analyzer_name="local-dsp",
    analyzer_version="1",
    configuration={},
    bpm=124.5,
    key_tonic=PitchClass.F_SHARP,
    key_mode=KeyMode.MINOR,
    analysis_strength=0.75,
    beat_positions_optional=None,
    warnings=[],
    analyzed_at=WRITE_TIME,
    stale=False,
)
IMPORTED = ImportedLibrary(
    "library-a", "rekordbox_xml", "/exports/rekordbox.xml", "6.8.1", WRITE_TIME
)
# The column type, NOT NULL flag, and default text that m0005 and m0006 define.
SEARCH_QUERY_COLUMN = ("TEXT", 0, None)
STALE_COLUMN = ("INTEGER", 1, "0")

INSERT_FILE_SQL = (
    "INSERT INTO file_assets (id, current_path, original_path, file_size, content_hash, "
    "format, import_batch_id, imported_at) VALUES (?, ?, ?, 1, 'hash-a', ?, 'batch', ?)"
)
INSERT_ANALYSIS_SQL = (
    "INSERT INTO analysis_results (id, file_id, analyzer_name, analyzer_version, bpm, "
    "key_tonic, key_mode, analysis_strength, analyzed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
INSERT_COLLECTION_SQL = (
    "INSERT INTO collections (id, name, name_key, kind, allow_repeats) VALUES (?, ?, ?, ?, ?)"
)
INSERT_IMPORTED_SQL = (
    "INSERT INTO imported_libraries (id, format_id, source_path, detected_version, imported_at) "
    "VALUES (?, ?, ?, ?, ?)"
)


def insert_prior_rows(conn: sqlite3.Connection, version: int) -> None:
    """Insert one row into each tracked table that exists at the given schema version."""
    conn.execute(
        INSERT_FILE_SQL, (FILE_ID, FILE_PATH, FILE_PATH, AudioFormat.WAV.value, WRITE_TIME)
    )
    conn.execute(
        INSERT_ANALYSIS_SQL,
        (
            EXPECTED_RESULT.id,
            EXPECTED_RESULT.file_id,
            EXPECTED_RESULT.analyzer_name,
            EXPECTED_RESULT.analyzer_version,
            EXPECTED_RESULT.bpm,
            PitchClass.F_SHARP.value,
            KeyMode.MINOR.value,
            EXPECTED_RESULT.analysis_strength,
            EXPECTED_RESULT.analyzed_at,
        ),
    )
    conn.execute(
        INSERT_COLLECTION_SQL,
        (PLAYLIST.id, PLAYLIST.name, PLAYLIST.name.casefold(), PLAYLIST.kind.value, 1),
    )
    if version >= m0004_library_import.VERSION:
        conn.execute(
            INSERT_IMPORTED_SQL,
            (
                IMPORTED.id,
                IMPORTED.format_id,
                IMPORTED.source_path,
                IMPORTED.detected_version,
                IMPORTED.imported_at,
            ),
        )


def build_library_at(db_path: Path, version: int) -> None:
    """Migrate a new library file only up to version through the runner, then add rows."""
    with closing(sqlite3.connect(db_path)) as conn:
        # A None path skips the backup. The real open later takes the backup under test.
        migrate_database(conn, None, migrations=MIGRATIONS[:version])
        with conn:
            insert_prior_rows(conn, version)


def list_expected_imports(version: int) -> list[ImportedLibrary]:
    """Return the imported libraries a start at version holds after migration."""
    if version >= m0004_library_import.VERSION:
        return [IMPORTED]
    return []


def read_column_shapes(db_path: Path, table: str) -> dict[str, tuple[str, int, str | None]]:
    """Return the type, NOT NULL flag, and default text of each column in table."""
    with closing(sqlite3.connect(db_path)) as conn:
        rows = conn.execute("SELECT * FROM pragma_table_info(?)", (table,)).fetchall()
    # pragma_table_info columns: cid, name, type, notnull, dflt_value, pk.
    return {row[1]: (row[2], row[3], row[4]) for row in rows}


def read_new_column_values(db_path: Path) -> tuple[object, ...]:
    """Return search_query and search_notation of the playlist and stale of the analysis row."""
    with closing(sqlite3.connect(db_path)) as conn:
        collection = conn.execute(
            "SELECT search_query, search_notation FROM collections WHERE id = ?", (PLAYLIST.id,)
        ).fetchone()
        analysis = conn.execute(
            "SELECT stale FROM analysis_results WHERE id = ?", (EXPECTED_RESULT.id,)
        ).fetchone()
    return (*collection, *analysis)


@pytest.mark.parametrize("start_version", PRIOR_VERSIONS)
def test_prior_version_library_keeps_rows(tmp_path: Path, start_version: int) -> None:
    """A populated library at an older version keeps every row through the remaining steps."""
    library = tmp_path / LIBRARY_NAME
    build_library_at(library, start_version)
    assert read_user_version(library) == start_version

    with DatabaseManager(library) as db:
        repo = Repository(db)
        collections = repo.collections.list_collections()
        saved_searches = repo.collections.saved_searches()
        current_results = repo.list_current_analysis_results(FILE_ID)
        imported_libraries = repo.list_imported_libraries()

    assert read_user_version(library) == LATEST_VERSION
    assert read_backup_version(library) == start_version
    assert collections == [PLAYLIST]
    assert saved_searches == []
    assert current_results == [EXPECTED_RESULT]
    assert imported_libraries == list_expected_imports(start_version)


@pytest.mark.parametrize("start_version", PRIOR_VERSIONS)
def test_prior_version_gains_new_columns(tmp_path: Path, start_version: int) -> None:
    """An older library gains search_query and stale with the defaults the migrations define."""
    library = tmp_path / LIBRARY_NAME
    build_library_at(library, start_version)

    with DatabaseManager(library):
        pass

    assert read_column_shapes(library, "collections")["search_query"] == SEARCH_QUERY_COLUMN
    assert read_column_shapes(library, "analysis_results")["stale"] == STALE_COLUMN
    # Existing collections stay manual playlists and existing results stay current.
    assert read_new_column_values(library) == (None, None, 0)
