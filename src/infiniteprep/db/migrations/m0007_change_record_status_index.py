"""Add an index on the status of the change journal records.

The app looks for unfinished file changes by status. The journal only grows, so that search
must not read every record.
"""

import sqlite3
from typing import Final

VERSION: Final[int] = 7
# The step adds no table, so backup verification needs no new count query.
ROW_COUNT_QUERIES: Final[dict[str, str]] = {}

STATEMENTS: Final = (
    # Each index entry ends with the rowid, so the newest-first order needs no sort.
    "CREATE INDEX change_records_status ON change_records(operation_status)",
)


def apply(conn: sqlite3.Connection) -> None:
    """Run the index DDL inside the migration runner's transaction."""
    for statement in STATEMENTS:
        conn.execute(statement)
