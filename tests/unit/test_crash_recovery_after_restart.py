"""Tests that an interrupted write survives a restart and recovers from a reopened library file.

Each test crashes a real write against an SQLite file, closes that connection, and recovers
through a new DatabaseManager, Repository, and WriteService on the same file and backups.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.adapters.transcoder.safe_transcoder import SafeTranscoderAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, OperationStatus
from infiniteprep.hashing import compute_sha256
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.write_service import WriteService
from tests.fixtures.audio_factory import create_flac_fixture, create_wav_fixture
from tests.unit.test_interrupted_write_recovery import (
    CORRUPT_BYTES,
    CORRUPT_HASH,
    crash_mid_write,
)
from tests.unit.test_transcode_interrupted_recovery import (
    JOURNAL_FAULT_MESSAGE,
    fail_completed_journal_write,
)
from tests.unit.transcode_restore_support import (
    BACKUP_FOLDER,
    CRATE_FOLDER,
    SOURCE_DURATION_SEC,
    SOURCE_NAME,
    FormatChangeSetup,
    transcode_in_place_to_wav,
)

DATABASE_NAME = "library.sqlite3"
TRACK_DURATION_SEC = 1.0
APPROVED_ARTIST = "Sasha"
# The batch test needs one finished write before the crash on the second file.
BATCH_TRACK_COUNT = 2


def open_write_service(root: Path) -> WriteService:
    """Return a WriteService on a fresh connection to the library file below root."""
    repo = Repository(DatabaseManager(root / DATABASE_NAME))
    return WriteService(repo, MetadataTagAdapter(), backup_dir=root / BACKUP_FOLDER)


def reopen_write_service(write_svc: WriteService, root: Path) -> WriteService:
    """Close the connection of write_svc the way a process exit does and open a new one."""
    write_svc.repo.db.close()
    return open_write_service(root)


def import_approved_tracks(
    write_svc: WriteService, root: Path, count: int
) -> list[tuple[Path, str]]:
    """Import count tagged WAVs, approve a new artist on each, and return (path, id) pairs."""
    paths = [
        create_wav_fixture(
            root / CRATE_FOLDER / f"track_{index}.wav",
            duration_sec=TRACK_DURATION_SEC,
            tags={"artist": "Old", "title": f"T{index}"},
        )
        for index in range(count)
    ]
    report = ImportService(write_svc.repo, write_svc.tag_adapter).import_paths(paths)
    # The import stores resolved paths. Resolving both sides keeps the match exact.
    ids_by_path = {Path(a.current_path).resolve(): a.id for a in report.imported_files}
    tracks = [(path, ids_by_path[path.resolve()]) for path in paths]
    for _, file_id in tracks:
        ReviewService(write_svc.repo).set_manual_field_value(
            file_id, FieldName.ARTIST.value, APPROVED_ARTIST
        )
    return tracks


def crash_second_batch_write(
    write_svc: WriteService, file_ids: list[str], victim: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Run a real apply_batch whose first file finishes and whose second file dies mid-write.

    The second call corrupts the victim before the interrupt, as a crash after the staged
    copy replaced the source would.
    """
    real_writer = write_svc.tag_adapter._write_tags_by_format
    calls: list[Path] = []

    def write_first_crash_second(staged: Path, tags: dict[str, str]) -> None:
        calls.append(staged)
        if len(calls) == 1:
            real_writer(staged, tags)
            return
        victim.write_bytes(CORRUPT_BYTES)
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(write_svc.tag_adapter, "_write_tags_by_format", write_first_crash_second)
        plans = write_svc.build_batch_preview(file_ids)
        with pytest.raises(KeyboardInterrupt):
            write_svc.apply_batch(plans)


def build_file_backed_transcode(root: Path) -> FormatChangeSetup:
    """Import one FLAC into a library file and wire the transcoder and writer to it."""
    repo = Repository(DatabaseManager(root / DATABASE_NAME))
    source = create_flac_fixture(
        root / CRATE_FOLDER / SOURCE_NAME, duration_sec=SOURCE_DURATION_SEC
    )
    report = ImportService(repo, MetadataTagAdapter()).import_paths([source])
    backup_dir = root / BACKUP_FOLDER
    return FormatChangeSetup(
        repo=repo,
        transcoder=SafeTranscoderAdapter(repo, backup_dir=backup_dir),
        writer=WriteService(repo, backup_dir=backup_dir),
        source=source,
        file_id=report.imported_files[0].id,
        original_hash=compute_sha256(source),
        original_size=source.stat().st_size,
        backup_dir=backup_dir,
    )


def assert_recovery_persisted(write_svc: WriteService, root: Path, operation_id: str) -> None:
    """Check that the ROLLED_BACK status reached the file by reading it on a new connection."""
    reopened = reopen_write_service(write_svc, root)
    stored = reopened.repo.get_change_record(operation_id)
    assert stored is not None
    assert stored.operation_status == OperationStatus.ROLLED_BACK
    assert reopened.list_interrupted_operations() == []
    reopened.repo.db.close()


def test_restart_restores_single_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A single write that crashed before restart is listed and restored after reopening."""
    first = open_write_service(tmp_path)
    [(track, file_id)] = import_approved_tracks(first, tmp_path, 1)
    original_hash = compute_sha256(track)
    operation_id = crash_mid_write(first, file_id, track, monkeypatch)
    assert compute_sha256(track) == CORRUPT_HASH

    second = reopen_write_service(first, tmp_path)

    assert [r.operation_id for r in second.list_interrupted_operations()] == [operation_id]
    restored = second.restore_interrupted(operation_id)
    assert restored.operation_status == OperationStatus.ROLLED_BACK
    assert compute_sha256(track) == original_hash
    assert_recovery_persisted(second, tmp_path, operation_id)


def test_restart_restores_batch_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A batch crash keeps the finished file and restores only the interrupted one."""
    first = open_write_service(tmp_path)
    tracks = import_approved_tracks(first, tmp_path, BATCH_TRACK_COUNT)
    victim = tracks[1][0]
    victim_hash = compute_sha256(victim)
    file_ids = [file_id for _, file_id in tracks]
    crash_second_batch_write(first, file_ids, victim, monkeypatch)

    second = reopen_write_service(first, tmp_path)

    [pending] = second.list_interrupted_operations()
    assert pending.file_id == file_ids[1]
    [completed] = second.repo.list_change_records(file_ids[0])
    assert completed.operation_status == OperationStatus.COMPLETED
    assert completed.batch_operation_id is not None
    assert completed.batch_operation_id == pending.batch_operation_id
    second.restore_interrupted(pending.operation_id)
    assert compute_sha256(victim) == victim_hash
    assert compute_sha256(tracks[0][0]) == completed.post_write_hash
    assert_recovery_persisted(second, tmp_path, pending.operation_id)


def test_restart_restores_transcode(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A transcode whose journal update failed restores the removed FLAC after reopening."""
    root = tmp_path.resolve()
    setup = build_file_backed_transcode(root)
    fail_completed_journal_write(monkeypatch, setup.repo)
    with pytest.raises(sqlite3.OperationalError, match=JOURNAL_FAULT_MESSAGE):
        transcode_in_place_to_wav(setup)
    assert not setup.source.exists()

    second = reopen_write_service(setup.writer, root)

    [pending] = second.list_interrupted_operations()
    assert Path(pending.previous_path) == setup.source
    second.restore_interrupted(pending.operation_id)
    assert compute_sha256(setup.source) == setup.original_hash
    assert_recovery_persisted(second, root, pending.operation_id)
