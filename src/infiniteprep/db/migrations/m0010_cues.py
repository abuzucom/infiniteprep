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
    """CREATE TABLE cues (
        file_id TEXT NOT NULL REFERENCES file_assets(id) ON DELETE CASCADE,
        id TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('candidate', 'saved')),
        position_seconds REAL NOT NULL CHECK (position_seconds >= 0),
        kind TEXT NOT NULL CHECK (kind IN ('hot', 'memory')),
        slot INTEGER,
        name TEXT,
        color TEXT CHECK (color IN (
            'pink', 'red', 'orange', 'yellow', 'green', 'aqua', 'blue', 'purple'
        )),
        source TEXT NOT NULL CHECK (source IN ('analyzed', 'imported', 'manual', 'template')),
        PRIMARY KEY (file_id, id),
        CHECK ((kind = 'hot' AND slot IS NOT NULL AND slot >= 0)
            OR (kind = 'memory' AND slot IS NULL))
    )""",
    # A player holds one hot cue per slot. Candidates can compete for a slot until review.
    """CREATE UNIQUE INDEX cues_saved_slot
        ON cues(file_id, slot) WHERE state = 'saved' AND kind = 'hot'""",
)


def apply(conn: sqlite3.Connection) -> None:
    """Run the cue DDL inside the migration runner's transaction."""
    for statement in STATEMENTS:
        conn.execute(statement)
