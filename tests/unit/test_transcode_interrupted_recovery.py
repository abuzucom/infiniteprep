"""Faults after the in-place transcode moves its output leave a recoverable journal.

The FLAC to WAV transcode moves the WAV into place, removes the FLAC source, and then
completes the journal record. Each test injects one fault at the file system or the
SQLite boundary after the move. The restore tests then run the real write service.
"""

from __future__ import annotations

import errno
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, OperationStatus
from infiniteprep.domain.models import ChangeRecord
from infiniteprep.hashing import compute_sha256
from infiniteprep.services.write_service import PendingRecoveryError
from tests.unit.transcode_restore_support import (
    PRE_RESTORE_WAV_GLOB,
    FormatChangeSetup,
    build_format_change_setup,
    temporary_outputs,
    transcode_in_place_to_wav,
    visible_crate_files,
)

JOURNAL_FAULT_MESSAGE = "disk I/O error"


@pytest.fixture
def setup(tmp_path: Path) -> Iterator[FormatChangeSetup]:
    """Yield one imported FLAC source with its transcoder and write service."""
    yield from build_format_change_setup(tmp_path)


def deny_source_unlink(monkeypatch: pytest.MonkeyPatch, source: Path) -> None:
    """Make the first removal of source fail as a locked file does."""
    original_unlink = Path.unlink
    denied: list[Path] = []

    def unlink_unless_source(path: Path, *args: object, **kwargs: object) -> None:
        if path == source and not denied:
            denied.append(path)
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        original_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink_unless_source)


def fail_completed_journal_write(monkeypatch: pytest.MonkeyPatch, repo: Repository) -> None:
    """Make the first COMPLETED journal update fail as a full or broken disk does."""
    original_upsert = repo.upsert_change_record
    failed: list[str] = []

    def upsert_unless_completed(record: ChangeRecord) -> ChangeRecord:
        if record.operation_status == OperationStatus.COMPLETED and not failed:
            failed.append(record.operation_id)
            raise sqlite3.OperationalError(JOURNAL_FAULT_MESSAGE)
        return original_upsert(record)

    monkeypatch.setattr(repo, "upsert_change_record", upsert_unless_completed)


def single_interrupted_record(setup: FormatChangeSetup) -> ChangeRecord:
    """Return the one IN_PROGRESS journal record the failed transcode left."""
    [record] = setup.writer.list_interrupted_operations()
    return record


def assert_asset_matches_original(setup: FormatChangeSetup) -> None:
    """Check that the library row describes the original FLAC file again."""
    asset = setup.repo.get_file_by_id(setup.file_id)
    assert asset is not None
    assert Path(asset.current_path) == setup.source
    assert asset.content_hash == setup.original_hash
    assert asset.format == AudioFormat.FLAC
    assert asset.file_size == setup.original_size


def test_unlink_fault_keeps_journal_pending(
    setup: FormatChangeSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed source removal surfaces and leaves an IN_PROGRESS record that blocks writes."""
    deny_source_unlink(monkeypatch, setup.source)

    with pytest.raises(PermissionError):
        transcode_in_place_to_wav(setup)

    assert compute_sha256(setup.source) == setup.original_hash
    assert setup.transcoded.is_file()
    assert temporary_outputs(setup) == []
    record = single_interrupted_record(setup)
    assert Path(record.previous_path) == setup.source
    assert Path(record.new_path) == setup.transcoded
    assert compute_sha256(Path(record.backup_reference)) == setup.original_hash
    with pytest.raises(PendingRecoveryError):
        setup.writer.ensure_no_pending_recovery()


def test_restore_interrupted_after_unlink_fault(
    setup: FormatChangeSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovery after a failed source removal restores the FLAC and its library row."""
    deny_source_unlink(monkeypatch, setup.source)
    with pytest.raises(PermissionError):
        transcode_in_place_to_wav(setup)
    record = single_interrupted_record(setup)

    restored = setup.writer.restore_interrupted(record.operation_id)

    assert restored.operation_status == OperationStatus.ROLLED_BACK
    assert compute_sha256(setup.source) == setup.original_hash
    assert setup.writer.list_interrupted_operations() == []
    assert_asset_matches_original(setup)
    # The source still existed at recovery. Nothing proves the WAV came from this
    # transcode. _remove_written_rename keeps such a file for a manual check.
    assert setup.transcoded.is_file()


def test_journal_fault_leaves_one_file(
    setup: FormatChangeSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failed COMPLETED journal update surfaces with one audio file and a pending record."""
    fail_completed_journal_write(monkeypatch, setup.repo)

    with pytest.raises(sqlite3.OperationalError, match=JOURNAL_FAULT_MESSAGE):
        transcode_in_place_to_wav(setup)

    assert visible_crate_files(setup) == [setup.transcoded.name]
    assert temporary_outputs(setup) == []
    record = single_interrupted_record(setup)
    assert compute_sha256(Path(record.backup_reference)) == setup.original_hash
    with pytest.raises(PendingRecoveryError):
        setup.writer.ensure_no_pending_recovery()


def test_restore_interrupted_after_journal_fault(
    setup: FormatChangeSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Recovery after a failed journal update restores the FLAC and saves the WAV first."""
    fail_completed_journal_write(monkeypatch, setup.repo)
    with pytest.raises(sqlite3.OperationalError):
        transcode_in_place_to_wav(setup)
    record = single_interrupted_record(setup)
    transcoded_hash = compute_sha256(setup.transcoded)

    restored = setup.writer.restore_interrupted(record.operation_id)

    assert restored.operation_status == OperationStatus.ROLLED_BACK
    assert compute_sha256(setup.source) == setup.original_hash
    assert setup.writer.list_interrupted_operations() == []
    assert_asset_matches_original(setup)
    [saved_copy] = setup.backup_dir.glob(PRE_RESTORE_WAV_GLOB)
    assert compute_sha256(saved_copy) == transcoded_hash
    # An unfinished record stores no output hash. The restore keeps the WAV in place.
    assert setup.transcoded.is_file()


def test_restore_operation_removes_transcoded_wav(setup: FormatChangeSetup) -> None:
    """Restoring a finished format change brings back the FLAC and removes the WAV."""
    result = transcode_in_place_to_wav(setup)
    assert result.change_record_id is not None
    assert not setup.source.exists()

    restored = setup.writer.restore_operation(result.change_record_id)

    assert restored.operation_status == OperationStatus.RESTORED
    assert compute_sha256(setup.source) == setup.original_hash
    assert not setup.transcoded.exists()
    assert visible_crate_files(setup) == [setup.source.name]
    asset = setup.repo.get_file_by_id(setup.file_id)
    assert asset is not None
    assert Path(asset.current_path) == setup.source
    assert asset.content_hash == setup.original_hash
