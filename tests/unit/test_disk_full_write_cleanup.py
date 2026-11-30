"""A full disk during a tag write or a transcode surfaces ENOSPC and leaves no staging copy.

Each test lets the real copy or encode write a few bytes and then raises
OSError(errno.ENOSPC), as a full volume does. The fault sits at the shutil copy or the
soundfile write call. The write service, the tag adapter, and the transcoder run unchanged.
"""

from __future__ import annotations

import errno
import os
import shutil
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any

import pytest
import soundfile as sf

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.adapters.transcoder.safe_transcoder import TranscodePreset
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, OperationStatus
from infiniteprep.domain.ports import FileWritePlan
from infiniteprep.hashing import compute_sha256
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.write_service import WriteService
from tests.fixtures.audio_factory import create_wav_fixture
from tests.unit.transcode_restore_support import (
    FormatChangeSetup,
    build_format_change_setup,
    temporary_outputs,
    transcode_in_place_to_wav,
    visible_crate_files,
)

IN_MEMORY_DATABASE = ":memory:"
WAV_NAME = "track.wav"
APPROVED_ARTIST = "Deep Dish"
PARTIAL_BYTES = b"partial"
# The tag adapter names its staged copy with this marker.
STAGED_COPY_GLOB = ".*.staged*"
# The write service names its rollback staging copy with this marker.
RESTORE_STAGING_GLOB = ".*.restore_*"


@dataclass
class TagWriteSetup:
    """One imported WAV file with an approved artist and its write plan."""

    repo: Repository
    writer: WriteService
    source: Path
    original_hash: str
    backup_dir: Path
    plan: FileWritePlan


@pytest.fixture
def tag_write(tmp_path: Path) -> Iterator[TagWriteSetup]:
    """Yield a WAV write plan that is safe to apply, and close the database afterward."""
    root = tmp_path.resolve()
    database = DatabaseManager(IN_MEMORY_DATABASE)
    repo = Repository(database)
    adapter = MetadataTagAdapter()
    source = create_wav_fixture(root / "crate" / WAV_NAME, tags={"artist": "Old Artist"})
    file_id = ImportService(repo, adapter).import_paths([source]).imported_files[0].id
    ReviewService(repo).set_manual_field_value(file_id, FieldName.ARTIST.value, APPROVED_ARTIST)
    backup_dir = root / "backups"
    writer = WriteService(repo, adapter, backup_dir=backup_dir)
    [plan] = writer.build_batch_preview([file_id])
    assert plan.is_safe_to_apply
    yield TagWriteSetup(repo, writer, source, compute_sha256(source), backup_dir, plan)
    database.close()


@pytest.fixture
def transcode(tmp_path: Path) -> Iterator[FormatChangeSetup]:
    """Yield one imported FLAC source with its transcoder and write service."""
    yield from build_format_change_setup(tmp_path)


def disk_full_error(path: object) -> OSError:
    """Return the OSError a write to a full volume raises."""
    return OSError(errno.ENOSPC, os.strerror(errno.ENOSPC), str(path))


def fill_disk_on_staged_copy(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make each staged-copy shutil.copy2 call write a partial file and then hit ENOSPC."""
    original_copy2 = shutil.copy2

    def copy_unless_staged(source: Any, destination: Any, *args: Any, **kwargs: Any) -> Any:
        target = Path(destination)
        if ".staged" in target.name:
            target.write_bytes(PARTIAL_BYTES)
            raise disk_full_error(target)
        return original_copy2(source, destination, *args, **kwargs)

    monkeypatch.setattr(shutil, "copy2", copy_unless_staged)


def fill_disk_on_backup_copy(monkeypatch: pytest.MonkeyPatch, backup_dir: Path) -> None:
    """Make each copy into backup_dir write a partial file and then hit ENOSPC."""
    original_copyfileobj = shutil.copyfileobj
    backup_root = backup_dir.resolve()

    def copy_unless_backup(source: IO[bytes], destination: IO[bytes], *args: Any) -> None:
        name = getattr(destination, "name", None)
        in_backup = isinstance(name, str | os.PathLike) and Path(name).parent == backup_root
        if in_backup:
            destination.write(PARTIAL_BYTES)
            raise disk_full_error(name)
        original_copyfileobj(source, destination, *args)

    monkeypatch.setattr(shutil, "copyfileobj", copy_unless_backup)


def fill_disk_during_encode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make each soundfile write store its block and then hit ENOSPC."""
    original_write = sf.SoundFile.write

    def write_then_fill(sound_file: sf.SoundFile, data: Any) -> None:
        original_write(sound_file, data)
        raise disk_full_error(sound_file.name)

    monkeypatch.setattr(sf.SoundFile, "write", write_then_fill)


def files_below(folder: Path) -> list[Path]:
    """Return every file below folder, or an empty list when folder is absent."""
    if not folder.exists():
        return []
    return [path for path in folder.rglob("*") if path.is_file()]


def test_staged_copy_enospc_rolls_back(
    tag_write: TagWriteSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENOSPC on the staged copy surfaces, removes the copy, and rolls the record back."""
    fill_disk_on_staged_copy(monkeypatch)

    with pytest.raises(OSError) as caught:
        tag_write.writer.apply_single_plan(tag_write.plan)

    assert caught.value.errno == errno.ENOSPC
    assert compute_sha256(tag_write.source) == tag_write.original_hash
    assert list(tag_write.source.parent.glob(STAGED_COPY_GLOB)) == []
    assert list(tag_write.source.parent.glob(RESTORE_STAGING_GLOB)) == []
    [record] = tag_write.repo.list_change_records()
    assert record.operation_status == OperationStatus.ROLLED_BACK
    assert tag_write.writer.list_interrupted_operations() == []


def test_backup_enospc_leaves_no_backup(
    tag_write: TagWriteSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENOSPC on the backup copy surfaces, removes the partial backup, and fails the record."""
    fill_disk_on_backup_copy(monkeypatch, tag_write.backup_dir)

    with pytest.raises(OSError) as caught:
        tag_write.writer.apply_single_plan(tag_write.plan)

    assert caught.value.errno == errno.ENOSPC
    assert compute_sha256(tag_write.source) == tag_write.original_hash
    assert files_below(tag_write.backup_dir) == []
    assert list(tag_write.source.parent.glob(STAGED_COPY_GLOB)) == []
    [record] = tag_write.repo.list_change_records()
    assert record.operation_status == OperationStatus.FAILED
    assert tag_write.writer.list_interrupted_operations() == []


def test_transcode_backup_enospc_journals_nothing(
    transcode: FormatChangeSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENOSPC on the in-place backup surfaces before any journal record or encode."""
    fill_disk_on_backup_copy(monkeypatch, transcode.backup_dir)

    with pytest.raises(OSError) as caught:
        transcode_in_place_to_wav(transcode)

    assert caught.value.errno == errno.ENOSPC
    assert compute_sha256(transcode.source) == transcode.original_hash
    assert files_below(transcode.backup_dir) == []
    assert temporary_outputs(transcode) == []
    assert visible_crate_files(transcode) == [transcode.source.name]
    assert transcode.repo.list_change_records() == []


def test_transcode_encode_enospc_fails_record(
    transcode: FormatChangeSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENOSPC during the in-place encode removes the partial output and fails the record."""
    fill_disk_during_encode(monkeypatch)

    with pytest.raises(OSError) as caught:
        transcode_in_place_to_wav(transcode)

    assert caught.value.errno == errno.ENOSPC
    assert compute_sha256(transcode.source) == transcode.original_hash
    assert temporary_outputs(transcode) == []
    assert visible_crate_files(transcode) == [transcode.source.name]
    [record] = transcode.repo.list_change_records()
    assert record.operation_status == OperationStatus.FAILED
    assert compute_sha256(Path(record.backup_reference)) == transcode.original_hash


def test_sibling_encode_enospc_cleans_up(
    transcode: FormatChangeSetup, monkeypatch: pytest.MonkeyPatch
) -> None:
    """ENOSPC during a sibling export encode removes the partial output and journals nothing."""
    fill_disk_during_encode(monkeypatch)

    with pytest.raises(OSError) as caught:
        transcode.transcoder.transcode_file(
            transcode.file_id, preset=TranscodePreset.FORCE_WAV_44K_16B
        )

    assert caught.value.errno == errno.ENOSPC
    assert compute_sha256(transcode.source) == transcode.original_hash
    assert temporary_outputs(transcode) == []
    assert visible_crate_files(transcode) == [transcode.source.name]
    assert transcode.repo.list_change_records() == []
