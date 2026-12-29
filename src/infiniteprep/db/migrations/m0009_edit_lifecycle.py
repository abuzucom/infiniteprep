"""Store the drafts and the undo history that every edit feature shares (D351)."""

import sqlite3
from typing import Final

VERSION: Final[int] = 9
ROW_COUNT_QUERIES: Final[dict[str, str]] = {
    "edit_states": "SELECT COUNT(*) FROM edit_states",
    "edit_history": "SELECT COUNT(*) FROM edit_history",
}

STATEMENTS: Final = (
    # position names the history step on screen. saved_position names the step that equals
    # the saved state, or NULL once the history no longer holds that step. A draft exists
    # exactly when the two differ.
    """CREATE TABLE edit_states (
        file_id TEXT NOT NULL REFERENCES file_assets(id) ON DELETE CASCADE,
        feature TEXT NOT NULL,
        position INTEGER NOT NULL,
        saved_position INTEGER,
        updated_at TEXT NOT NULL,
        PRIMARY KEY (file_id, feature)
    )""",
    # A NULL payload records that the track held no data for the feature.
    """CREATE TABLE edit_history (
        file_id TEXT NOT NULL,
        feature TEXT NOT NULL,
        position INTEGER NOT NULL,
        payload TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (file_id, feature, position),
        FOREIGN KEY (file_id, feature)
            REFERENCES edit_states(file_id, feature) ON DELETE CASCADE
    )""",
)


def apply(conn: sqlite3.Connection) -> None:
    """Run the edit storage DDL inside the migration runner's transaction."""
    for statement in STATEMENTS:
        conn.execute(statement)
