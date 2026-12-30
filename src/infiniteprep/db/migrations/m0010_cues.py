"""Create storage for saved and candidate cues with names and colors (D340)."""

import sqlite3
from typing import Final

VERSION: Final[int] = 10
ROW_COUNT_QUERIES: Final[dict[str, str]] = {
    "cues": "SELECT COUNT(*) FROM cues",
}

STATEMENTS: Final = (
    # The key leaves out the state. An accepted candidate keeps its ID, so one ID never names
    # a saved cue and a candidate at once. slot counts hot cues from zero. Memory cues have none.
    # color holds a rekordbox ID: 1 to 8 on a memory cue and 1 to 62 on a hot cue.
    # SQLite keeps text in a number column, and text sorts above every number. The typeof checks
    # refuse it. SQLite reads 9e999 as infinity.
    """CREATE TABLE cues (
        file_id TEXT NOT NULL REFERENCES file_assets(id) ON DELETE CASCADE,
        id TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('candidate', 'saved')),
        position_seconds REAL NOT NULL CHECK (
            typeof(position_seconds) = 'real'
            AND position_seconds >= 0 AND position_seconds < 9e999
        ),
        kind TEXT NOT NULL CHECK (kind IN ('hot', 'memory')),
        slot INTEGER CHECK (typeof(slot) IN ('integer', 'null')),
        name TEXT,
        color INTEGER CHECK (typeof(color) IN ('integer', 'null')),
        source TEXT NOT NULL CHECK (source IN ('analyzed', 'imported', 'manual', 'template')),
        PRIMARY KEY (file_id, id),
        CHECK ((kind = 'hot' AND slot IS NOT NULL AND slot >= 0)
            OR (kind = 'memory' AND slot IS NULL)),
        CHECK (color IS NULL OR color BETWEEN 1 AND CASE kind WHEN 'hot' THEN 62 ELSE 8 END)
    )""",
    # A player holds one hot cue per slot. Candidates can compete for a slot until review.
    """CREATE UNIQUE INDEX cues_saved_slot
        ON cues(file_id, slot) WHERE state = 'saved' AND kind = 'hot'""",
)


def apply(conn: sqlite3.Connection) -> None:
    """Run the cue DDL inside the migration runner's transaction."""
    for statement in STATEMENTS:
        conn.execute(statement)
