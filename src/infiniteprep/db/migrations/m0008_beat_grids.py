"""Create storage for per-beat grids with a meter and a draft and saved state (D273)."""

import sqlite3
from typing import Final

VERSION: Final[int] = 8
ROW_COUNT_QUERIES: Final[dict[str, str]] = {
    "beat_grids": "SELECT COUNT(*) FROM beat_grids",
}

STATEMENTS: Final = (
    # beats holds a JSON array of [position in seconds, 1 for a downbeat or 0] pairs. One row
    # per grid keeps a large library small. The column comes last, so SQLite reads the other
    # columns without the overflow pages of a long array.
    """CREATE TABLE beat_grids (
        file_id TEXT NOT NULL REFERENCES file_assets(id) ON DELETE CASCADE,
        state TEXT NOT NULL CHECK (state IN ('draft', 'saved')),
        source TEXT NOT NULL
            CHECK (source IN ('analyzed', 'estimated', 'imported', 'manual')),
        beats_per_bar INTEGER NOT NULL DEFAULT 4 CHECK (beats_per_bar >= 1),
        meter_confidence REAL CHECK (meter_confidence BETWEEN 0 AND 1),
        confidence REAL CHECK (confidence BETWEEN 0 AND 1),
        unsure INTEGER NOT NULL DEFAULT 0 CHECK (unsure IN (0, 1)),
        analyzer_name TEXT NOT NULL DEFAULT '',
        analyzer_version TEXT NOT NULL DEFAULT '',
        updated_at TEXT NOT NULL,
        beats TEXT NOT NULL,
        PRIMARY KEY (file_id, state)
    )""",
    # Each library refresh lists the unsure grids. The index answers that query alone.
    """CREATE INDEX beat_grids_unsure
        ON beat_grids(state, file_id, source) WHERE unsure = 1""",
)


def apply(conn: sqlite3.Connection) -> None:
    """Run the beat grid DDL inside the migration runner's transaction."""
    for statement in STATEMENTS:
        conn.execute(statement)
