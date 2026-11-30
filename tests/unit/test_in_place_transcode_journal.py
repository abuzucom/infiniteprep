"""Tests for the in-place transcode journal record."""

from __future__ import annotations

from pathlib import Path

import soundfile as sf

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import (
    MetadataTagAdapter,
)
from infiniteprep.adapters.transcoder.safe_transcoder import (
    SafeTranscoderAdapter,
    TranscodeMode,
    TranscodePreset,
)
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import OperationStatus
from infiniteprep.domain.models import ChangeRecord, utc_now_iso
from infiniteprep.hashing import compute_sha256
from infiniteprep.services.import_service import ImportService
from tests.fixtures.audio_factory import create_wav_fixture


IN_PROGRESS_OPERATION_ID = "in-place-pending"


def test_in_progress_status_round_trips(tmp_path: Path) -> None:
    """The journal status written before an in-place replacement persists and reads back."""
    repo = Repository(DatabaseManager(":memory:"))
    source = create_wav_fixture(tmp_path / "crate" / "pending.wav", duration_sec=1.0)
    asset = ImportService(repo, MetadataTagAdapter()).import_paths([source]).imported_files[0]
    repo.upsert_change_record(
        ChangeRecord(
            operation_id=IN_PROGRESS_OPERATION_ID,
            file_id=asset.id,
            previous_path=str(source),
            new_path=str(source),
            previous_tags={},
            written_tags={},
            backup_reference=str(tmp_path / "backups" / "pending.wav"),
            operation_status=OperationStatus.IN_PROGRESS,
            timestamp=utc_now_iso(),
        )
    )

    stored = repo.get_change_record(IN_PROGRESS_OPERATION_ID)
    pending = repo.list_change_records_with_status(OperationStatus.IN_PROGRESS)
    completed = repo.list_change_records_with_status(OperationStatus.COMPLETED)

    assert stored is not None
    assert stored.operation_status is OperationStatus.IN_PROGRESS
    assert [record.operation_id for record in pending] == [IN_PROGRESS_OPERATION_ID]
    assert completed == []


def test_in_place_transcode_completes_journal(
    tmp_path: Path,
) -> None:
    """An in-place transcode writes a verified backup, replaces the source, and completes."""
    repo = Repository(DatabaseManager(":memory:"))
    source = create_wav_fixture(
        tmp_path / "crate" / "96k.wav", duration_sec=1.0, sample_rate=96000, subtype="FLOAT"
    )
    original_hash = compute_sha256(source)
    asset = ImportService(repo, MetadataTagAdapter()).import_paths([source]).imported_files[0]
    transcoder = SafeTranscoderAdapter(repo, backup_dir=tmp_path / "backups")

    result = transcoder.transcode_file(
        asset.id,
        preset=TranscodePreset.XDJ_LOSSLESS_AUTO,
        mode=TranscodeMode.IN_PLACE_BACKED_UP,
    )

    assert result.output_path == source.resolve()
    assert sf.info(str(source)).samplerate == 48000
    assert result.change_record_id is not None
    record = repo.get_change_record(result.change_record_id)
    assert record is not None
    assert record.operation_status == OperationStatus.COMPLETED
    assert record.pre_write_hash == original_hash
    assert record.post_write_hash == compute_sha256(source)
    backup = Path(record.backup_reference)
    assert backup.is_relative_to(tmp_path / "backups")
    assert compute_sha256(backup) == original_hash
