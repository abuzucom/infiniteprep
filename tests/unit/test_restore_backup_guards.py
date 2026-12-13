"""Tests that Restore from backup refuses a tampered backup or journal path before any change."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, OperationStatus
from infiniteprep.hashing import compute_sha256
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.write_service import WriteService
from tests.fixtures.audio_factory import create_wav_fixture
from tests.unit.test_restore_interrupted_confinement import TAMPER_STATEMENTS

BACKUP_REFERENCE_UPDATE = "UPDATE change_records SET backup_reference = ? WHERE operation_id = ?"
CRATE_FOLDER = "crate"
BACKUP_FOLDER = "backups"
TRACK_NAME = "track.wav"
TRACK_DURATION_SEC = 1.0
PRE_RESTORE_GLOB = "*_pre_restore_*"
TRAVERSAL_MESSAGE = re.escape("Path traversal '..' is not permitted")


@dataclass(frozen=True)
class WrittenTrack:
    """One track after a finished tag write, with the bytes it held before the write."""

    write_svc: WriteService
    track: Path
    operation_id: str
    original_bytes: bytes
    written_hash: str


def write_one_track(tmp_path: Path) -> WrittenTrack:
    """Import one WAV, approve a new artist, and apply the real write through apply_batch."""
    repo = Repository(DatabaseManager(":memory:"))
    tag_adapter = MetadataTagAdapter()
    track = create_wav_fixture(
        tmp_path / CRATE_FOLDER / TRACK_NAME,
        duration_sec=TRACK_DURATION_SEC,
        tags={"artist": "Old", "title": "T"},
    )
    original_bytes = track.read_bytes()
    asset = ImportService(repo, tag_adapter).import_paths([track]).imported_files[0]
    ReviewService(repo).set_manual_field_value(asset.id, FieldName.ARTIST.value, "Sasha")
    write_svc = WriteService(repo, tag_adapter, backup_dir=tmp_path / BACKUP_FOLDER)
    [record] = write_svc.apply_batch(write_svc.build_batch_preview([asset.id]))
    # A restore that slipped past a guard would change these bytes back to the original.
    assert track.read_bytes() != original_bytes
    return WrittenTrack(
        write_svc, track, record.operation_id, original_bytes, compute_sha256(track)
    )


def tamper_journal(written: WrittenTrack, statement: str, value: str) -> None:
    """Rewrite one stored journal column the way an edited database file would."""
    conn = written.write_svc.repo.db.connect()
    conn.execute(statement, (value, written.operation_id))
    conn.commit()


def stored_backup_path(written: WrittenTrack) -> Path:
    """Return the backup path the journal record names."""
    record = written.write_svc.repo.get_change_record(written.operation_id)
    assert record is not None
    return Path(record.backup_reference)


def assert_restore_changed_nothing(written: WrittenTrack) -> None:
    """Check the track bytes, the journal status, and the backup folder after a refusal."""
    assert compute_sha256(written.track) == written.written_hash
    stored = written.write_svc.repo.get_change_record(written.operation_id)
    assert stored is not None
    assert stored.operation_status == OperationStatus.COMPLETED
    assert list(written.write_svc.backup_dir.glob(PRE_RESTORE_GLOB)) == []


def test_restore_refuses_outside_backup(tmp_path: Path) -> None:
    """A backup reference outside the backup folder raises and copies nothing."""
    written = write_one_track(tmp_path)
    # The outside file holds the original bytes and passes the hash check. Only the folder
    # guard stops the restore.
    outside = tmp_path / "elsewhere" / TRACK_NAME
    outside.parent.mkdir()
    outside.write_bytes(written.original_bytes)
    tamper_journal(written, BACKUP_REFERENCE_UPDATE, str(outside))

    with pytest.raises(ValueError, match="escapes backup directory"):
        written.write_svc.restore_operation(written.operation_id)

    assert outside.read_bytes() == written.original_bytes
    assert_restore_changed_nothing(written)


def test_restore_refuses_missing_backup(tmp_path: Path) -> None:
    """A deleted backup file raises FileNotFoundError and leaves the track as written."""
    written = write_one_track(tmp_path)
    backup = stored_backup_path(written)
    assert backup.is_file()
    backup.unlink()

    with pytest.raises(FileNotFoundError, match="Backup file missing"):
        written.write_svc.restore_operation(written.operation_id)

    assert not backup.exists()
    assert_restore_changed_nothing(written)


def test_restore_refuses_traversal_path(tmp_path: Path) -> None:
    """A journal path with a parent step raises even when it resolves to the same track."""
    written = write_one_track(tmp_path)
    # The detour resolves back to the track inside the library root. Only the '..' guard
    # stops the restore.
    detour = tmp_path / CRATE_FOLDER / ".." / CRATE_FOLDER / TRACK_NAME
    tamper_journal(written, TAMPER_STATEMENTS["previous_path"], str(detour))

    with pytest.raises(ValueError, match=TRAVERSAL_MESSAGE):
        written.write_svc.restore_operation(written.operation_id)

    assert stored_backup_path(written).read_bytes() == written.original_bytes
    assert_restore_changed_nothing(written)
