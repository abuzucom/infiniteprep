"""A fake edit feature with its own table, for the edit lifecycle tests."""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat
from infiniteprep.domain.models import FileAsset
from infiniteprep.services.edit_lifecycle import EditFeature, EditLifecycle

FILE_ID = "track-1"
OTHER_FILE_ID = "track-2"
CRASH_EXIT_CODE = 23
CREATE_TABLE_SQL = (
    "CREATE TABLE IF NOT EXISTS fake_markers (file_id TEXT PRIMARY KEY, body TEXT NOT NULL)"
)


class FakeMarkerFeature(EditFeature):
    """Store marker lists in a table that only this feature reads."""

    name = "fake_markers"

    def __init__(self, repository: Repository) -> None:
        """Create the feature table on first use."""
        self._repository = repository
        self.drafts: list[tuple[str, dict[str, Any] | None]] = []
        self.fail_next_save = False
        conn = repository.db.connect()
        conn.execute(CREATE_TABLE_SQL)
        conn.commit()

    def read_saved(self, file_id: str) -> dict[str, Any] | None:
        """Return the saved markers of one track."""
        row = (
            self._repository.db.connect()
            .execute("SELECT body FROM fake_markers WHERE file_id = ?", (file_id,))
            .fetchone()
        )
        return None if row is None else json.loads(row["body"])

    def write_saved(self, file_id: str, payload: Mapping[str, Any] | None) -> None:
        """Replace the saved markers inside the caller's transaction."""
        conn = self._repository.db.connect()
        conn.execute("DELETE FROM fake_markers WHERE file_id = ?", (file_id,))
        if payload is not None:
            conn.execute(
                "INSERT INTO fake_markers (file_id, body) VALUES (?, ?)",
                (file_id, json.dumps(payload)),
            )
        if self.fail_next_save:
            self.fail_next_save = False
            raise OSError("The fake save failed after its write.")

    def write_draft(self, file_id: str, payload: Mapping[str, Any] | None) -> None:
        """Record each draft the lifecycle hands over."""
        self.drafts.append((file_id, None if payload is None else dict(payload)))


class CrashingFeature(FakeMarkerFeature):
    """End the process after the feature write and before the commit."""

    def write_saved(self, file_id: str, payload: Mapping[str, Any] | None) -> None:
        """Write the markers, then exit without any cleanup."""
        super().write_saved(file_id, payload)
        os._exit(CRASH_EXIT_CODE)


def add_track(repository: Repository, file_id: str) -> None:
    """Store the file row that an edit belongs to."""
    repository.upsert_file_asset(
        FileAsset(
            id=file_id,
            current_path=f"/music/{file_id}.wav",
            original_path=f"/music/{file_id}.wav",
            file_size=1,
            content_hash=file_id,
            format=AudioFormat.WAV,
            duration=None,
            original_tags={},
            import_batch_id="batch-1",
            source_group_id=None,
        )
    )


def crash_during_save(db_path: Path) -> None:
    """Save the stored draft with a feature that kills this process."""
    repository = Repository(DatabaseManager(db_path))
    EditLifecycle(repository, CrashingFeature(repository)).save(FILE_ID)


if __name__ == "__main__":
    crash_during_save(Path(sys.argv[1]))
