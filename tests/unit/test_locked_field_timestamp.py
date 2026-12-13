"""Tests that a locked approved field still validates the caller timestamp.

The lock keeps the stored row. The caller input still has to name an instant.
"""

from __future__ import annotations

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import ApprovalOrigin, AudioFormat
from infiniteprep.domain.models import ApprovedField, FileAsset

FILE_ID = "file-a"
FIELD_NAME = "mix_name"
LOCKED_VALUE = "Dreamscape Mix"
STORED_TIME = "2026-10-28T00:00:00.000000+00:00"
OFFSETLESS = "2026-10-28T01:00:00"


def _locked_repo() -> Repository:
    """Return a repository that holds one locked approved field for FILE_ID."""
    repo = Repository(DatabaseManager(":memory:"))
    repo.upsert_file_asset(
        FileAsset(
            id=FILE_ID,
            current_path="/music/a.wav",
            original_path="/music/a.wav",
            file_size=1,
            content_hash="hash-a",
            format=next(iter(AudioFormat)),
            duration=None,
            original_tags={},
            import_batch_id="batch",
            source_group_id=None,
        )
    )
    repo.upsert_approved_field(_approved(LOCKED_VALUE, STORED_TIME, locked=True))
    return repo


def _approved(value: str, approved_at: str, *, locked: bool = False) -> ApprovedField:
    """Build an approved field for FILE_ID and FIELD_NAME."""
    return ApprovedField(
        file_id=FILE_ID,
        field_name=FIELD_NAME,
        approved_value=value,
        approval_origin=next(iter(ApprovalOrigin)),
        approved_at=approved_at,
        locked=locked,
    )


def test_locked_field_rejects_offsetless_time() -> None:
    """A locked row does not let an offsetless caller timestamp pass unchecked."""
    repo = _locked_repo()

    with pytest.raises(ValueError, match="offset"):
        repo.upsert_approved_field(_approved("Radio Edit", OFFSETLESS))

    stored = repo.get_approved_field(FILE_ID, FIELD_NAME)
    assert stored is not None
    assert stored.approved_value == LOCKED_VALUE


def test_locked_field_keeps_stored_row() -> None:
    """A valid caller timestamp still leaves the locked row unchanged."""
    repo = _locked_repo()

    returned = repo.upsert_approved_field(_approved("Radio Edit", "2026-10-28T01:00:00Z"))

    assert returned.approved_value == LOCKED_VALUE
    assert returned.approved_at == STORED_TIME
