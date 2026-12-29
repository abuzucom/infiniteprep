"""Behavioral test for the migration that adds edit storage to an existing library (D349)."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.migrations import MIGRATIONS, m0007_edit_lifecycle
from infiniteprep.db.migrations.backup import read_backup_version
from infiniteprep.db.migrations.runner import migrate_database
from infiniteprep.db.repositories import Repository
from infiniteprep.services.edit_lifecycle import EditLifecycle
from tests.fixtures.fake_edit_feature import FILE_ID, FakeMarkerFeature

PRIOR_VERSION = m0007_edit_lifecycle.VERSION - 1
INSERT_FILE_SQL = (
    "INSERT INTO file_assets (id, current_path, original_path, file_size, content_hash, "
    "format, import_batch_id, imported_at) "
    "VALUES (?, '/music/a.wav', '/music/a.wav', 1, 'hash', 'wav', 'batch', "
    "'2026-12-29T12:00:00.000000+00:00')"
)


def test_existing_library_gains_edit_storage(tmp_path: Path) -> None:
    """A library from the prior version keeps its track and accepts a draft."""
    db_path = tmp_path / "library.sqlite3"
    with closing(sqlite3.connect(db_path)) as conn:
        migrate_database(conn, None, migrations=MIGRATIONS[:PRIOR_VERSION])
        with conn:
            conn.execute(INSERT_FILE_SQL, (FILE_ID,))

    with DatabaseManager(db_path) as database:
        repository = Repository(database)
        edits = EditLifecycle(repository, FakeMarkerFeature(repository))
        state = edits.apply(FILE_ID, {"markers": [1]})

    assert state.has_draft
    assert read_backup_version(db_path) == PRIOR_VERSION
