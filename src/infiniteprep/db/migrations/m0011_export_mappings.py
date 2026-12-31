"""Store the approximate export values that the DJ approved (D169, D170)."""

import sqlite3
from typing import Final

VERSION: Final[int] = 11
ROW_COUNT_QUERIES: Final[dict[str, str]] = {
    "export_mappings": "SELECT COUNT(*) FROM export_mappings",
}

STATEMENTS: Final = (
    # The key leaves out target_value. One source value has one approved target at a time.
    """CREATE TABLE export_mappings (
        exporter TEXT NOT NULL,
        exporter_version TEXT NOT NULL,
        destination_profile TEXT NOT NULL,
        field_name TEXT NOT NULL,
        source_value TEXT NOT NULL,
        target_value TEXT NOT NULL,
        approved_at TEXT NOT NULL,
        PRIMARY KEY (exporter, exporter_version, destination_profile, field_name, source_value)
    )""",
)


def apply(conn: sqlite3.Connection) -> None:
    """Run the export mapping DDL inside the migration runner's transaction."""
    for statement in STATEMENTS:
        conn.execute(statement)
