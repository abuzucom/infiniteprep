"""The search for unfinished file changes reads the matching journal rows only."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.migrations import MIGRATIONS
from infiniteprep.db.migrations.runner import migrate_database
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import OperationStatus

VERSION_BEFORE_INDEX = 6
WRITE_TIME = "2026-12-29T12:00:00.000000+00:00"
INSERT_FILE_SQL = (
    "INSERT INTO file_assets (id, current_path, original_path, file_size, content_hash, "
    "format, import_batch_id, imported_at) "
    "VALUES ('file-a', '/music/a.wav', '/music/a.wav', 1, 'hash-a', 'wav', 'batch', ?)"
)
INSERT_RECORD_SQL = (
    "INSERT INTO change_records (operation_id, file_id, previous_path, new_path, "
    "backup_reference, operation_status, timestamp) "
    "VALUES (?, 'file-a', '/music/a.wav', '/music/a.wav', '', ?, ?)"
)


def read_status_query_plan(manager: DatabaseManager) -> str:
    """Return the steps SQLite takes for the query that the repository runs."""
    repository = Repository(manager)
    conn = manager.connect()
    statements: list[str] = []
    conn.set_trace_callback(statements.append)
    repository.list_change_records_with_status(OperationStatus.IN_PROGRESS)
    conn.set_trace_callback(None)
    [status_query] = statements
    rows = conn.execute(f"EXPLAIN QUERY PLAN {status_query}").fetchall()
    return "\n".join(row[3] for row in rows)


def assert_index_serves_query(plan: str) -> None:
    """Check that the plan uses the status index and neither scans nor sorts the journal."""
    assert "USING INDEX change_records_status" in plan
    assert "SCAN" not in plan
    assert "TEMP B-TREE" not in plan


def test_new_library_searches_by_status(tmp_path: Path) -> None:
    """A new library finds the records in one status through the index."""
    with DatabaseManager(tmp_path / "library.sqlite3") as manager:
        assert_index_serves_query(read_status_query_plan(manager))


def test_upgraded_library_searches_by_status(tmp_path: Path) -> None:
    """A library from before the index keeps its journal and gains the index."""
    library = tmp_path / "library.sqlite3"
    expected = [
        ("change-a", str(OperationStatus.COMPLETED)),
        ("change-b", str(OperationStatus.IN_PROGRESS)),
    ]
    with closing(sqlite3.connect(library)) as conn:
        migrate_database(conn, None, migrations=MIGRATIONS[:VERSION_BEFORE_INDEX])
        with conn:
            conn.execute(INSERT_FILE_SQL, (WRITE_TIME,))
            conn.executemany(INSERT_RECORD_SQL, [(*record, WRITE_TIME) for record in expected])

    with DatabaseManager(library) as manager:
        plan = read_status_query_plan(manager)
        conn = manager.connect()
        rows = conn.execute(
            "SELECT operation_id, operation_status FROM change_records ORDER BY rowid"
        ).fetchall()

    assert_index_serves_query(plan)
    assert [tuple(row) for row in rows] == expected
