"""Tests for pool recovery, playlist tree export, imports, waveform cache, and rollback."""

from __future__ import annotations

import os
import time
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, OperationStatus
from infiniteprep.services import analysis_pool, waveform_analysis
from infiniteprep.services.analysis_pool import AnalysisPool
from infiniteprep.services.import_service import ImportService, discover_files_bounded
from infiniteprep.services.playlist_tree_exporter import LINK_REASON, PlaylistTreeExporter
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.usb import _shared
from infiniteprep.services.write_service import WriteService
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_repository import build_memory_repository
from tests.fixtures.worker_analyzers import CrashingAnalyzer, SlowAnalyzer

OUTSIDE_EDIT = b"saved by another program during the write"
WORKER_EXIT_WAIT_SECONDS = 5.0


def wait_for_broken_pool(pool: AnalysisPool) -> None:
    """Stop the idle workers and wait until the executor notices."""
    executor = pool._executor
    assert executor is not None
    for process in pool._worker_processes(executor):
        process.terminate()
    deadline = time.monotonic() + WORKER_EXIT_WAIT_SECONDS
    while not executor._broken and time.monotonic() < deadline:
        time.sleep(0.05)
    assert executor._broken


def test_idle_worker_death_is_recovered(tmp_path: Path) -> None:
    """A worker that dies between two files costs no file."""
    track = create_wav_fixture(tmp_path / "track.wav", duration_sec=0.5)
    with AnalysisPool(analyzer_factory=CrashingAnalyzer, worker_count=1) as pool:
        pool.submit(track, "first")
        assert pool.next_outcome().result is not None
        wait_for_broken_pool(pool)
        pool.submit(track, "second")
        assert pool.next_outcome().result is not None


def test_old_pool_break_keeps_new_pool(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A task of a replaced pool runs in the new pool, which stays up."""
    monkeypatch.setattr(analysis_pool, "ANALYSIS_TIMEOUT_SECONDS", 1.0)
    monkeypatch.setattr(analysis_pool, "resolve_worker_count", lambda _count=None: 2)
    track = create_wav_fixture(tmp_path / "track.wav", duration_sec=0.5)
    started = time.monotonic()
    with AnalysisPool(analyzer_factory=SlowAnalyzer, worker_count=2) as pool:
        pool.submit(track, "a")
        pool.submit(track, "b")
        assert pool.next_outcome().failed
        pool.submit(track, "c")
        replacement = pool._executor
        polls = 0

        def cancel_soon() -> bool:
            nonlocal polls
            polls += 1
            assert pool._executor is replacement
            return polls > 1

        assert pool.next_outcome(cancel_soon).cancelled
    assert time.monotonic() - started < 15.0


def add_playlist(repo: Repository, name: str) -> None:
    """Create one empty playlist."""
    repo.collections.create_playlist(name)


def test_export_skips_linked_playlist(tmp_path: Path) -> None:
    """A link at a playlist name is reported, and its target keeps its content."""
    repo = build_memory_repository()
    add_playlist(repo, "House")
    target = tmp_path / "Master.m3u8"
    target.write_text("master", encoding="utf-8")
    (tmp_path / "House.m3u8").symlink_to(target)
    result = PlaylistTreeExporter(repo).export_tree(tmp_path)
    assert target.read_text(encoding="utf-8") == "master"
    assert result.items == []
    assert result.skipped == [("House", LINK_REASON)]


def test_export_skips_folder_link_outside(tmp_path: Path) -> None:
    """A folder link that leaves the export folder is reported instead of dropped."""
    repo = build_memory_repository()
    folder = repo.collections.create_folder("Sets")
    repo.collections.create_playlist("Inside", folder.id)
    outside = tmp_path / "outside"
    outside.mkdir()
    root = tmp_path / "tree"
    root.mkdir()
    (root / "Sets").symlink_to(outside, target_is_directory=True)
    result = PlaylistTreeExporter(repo).export_tree(root)
    assert result.skipped == [("Inside", LINK_REASON)]
    assert list(outside.iterdir()) == []


def test_case_variants_get_two_files(tmp_path: Path) -> None:
    """Names that differ only in case take two names that every file system keeps apart."""
    repo = build_memory_repository()
    add_playlist(repo, "Set:1")
    add_playlist(repo, "set-1")
    result = PlaylistTreeExporter(repo).export_tree(tmp_path)
    names = [item.written_name.casefold() for item in result.items]
    assert len(set(names)) == 2


def test_duplicate_selection_uses_no_cap(tmp_path: Path) -> None:
    """A file named twice counts once toward the file cap."""
    paths = [tmp_path / name for name in ("a.wav", "b.wav")]
    for path in paths:
        path.touch()
    found = discover_files_bounded([paths[0], tmp_path], max_files=2)
    assert sorted(found) == sorted(paths)


def test_exact_column_count_hits_cache(tmp_path: Path) -> None:
    """A length whose column count is a whole number loads from the cache."""
    source = tmp_path / "exact.wav"
    sf.write(str(source), np.full(53_214, 0.25), 44_100)
    cache = tmp_path / "cache"
    waveform_analysis.analyze_waveform(source, cache)
    [entry] = cache.glob("spectrum-*.npz")
    assert waveform_analysis._load_cache(entry) is not None


def test_damaged_cache_stream_is_miss(tmp_path: Path) -> None:
    """A cache file with a damaged compressed stream counts as a miss."""
    source = tmp_path / "tone.wav"
    sf.write(str(source), np.random.default_rng(1).uniform(-0.5, 0.5, 44_100), 44_100)
    cache = tmp_path / "cache"
    waveform_analysis.analyze_waveform(source, cache)
    [entry] = cache.glob("spectrum-*.npz")
    data = bytearray(entry.read_bytes())
    # The first archive member starts with a 30-byte header, its name, and its extra field.
    name_length, extra_length = data[26] | data[27] << 8, data[28] | data[29] << 8
    stream = 30 + name_length + extra_length
    data[stream] = 0xFF
    entry.write_bytes(bytes(data))
    assert waveform_analysis._load_cache(entry) is None


@pytest.mark.skipif(os.name == "nt", reason="Windows has no directory descriptors.")
def test_descriptor_walk_is_supported() -> None:
    """A POSIX host with rename and stat descriptors uses the descriptor-based walk."""
    expected = {os.open, os.rename, os.stat, os.unlink} <= os.supports_dir_fd
    assert _shared.supports_dir_fd_nofollow() is expected


def test_failed_check_keeps_outside_edit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A rollback first copies a version another program saved into the backup folder."""
    repo = build_memory_repository()
    adapter = MetadataTagAdapter()
    source = create_wav_fixture(tmp_path / "crate" / "track.wav", duration_sec=0.5)
    asset = ImportService(repo, adapter).import_paths([source]).imported_files[0]
    ReviewService(repo).set_manual_field_value(asset.id, FieldName.ARTIST.value, "Sasha")
    service = WriteService(repo, adapter, backup_dir=tmp_path / "backups")

    def save_then_fail(*_args: object) -> None:
        source.write_bytes(OUTSIDE_EDIT)
        raise OSError("Written copy failed verification")

    monkeypatch.setattr(adapter, "_verify_written_copy", save_then_fail)
    with pytest.raises(OSError, match="failed verification"):
        service.apply_single_plan(service.build_batch_preview([asset.id])[0])
    saved = [path.read_bytes() for path in (tmp_path / "backups").iterdir()]
    assert OUTSIDE_EDIT in saved
    [record] = repo.list_change_records(asset.id)
    assert record.operation_status == OperationStatus.ROLLED_BACK
    assert "backup folder" in (record.error_message or "")


def test_relocated_file_can_be_restored(tmp_path: Path) -> None:
    """A file that an import relocated to another folder still restores."""
    repo = build_memory_repository()
    adapter = MetadataTagAdapter()
    first = create_wav_fixture(tmp_path / "old" / "track.wav", duration_sec=0.5)
    asset = ImportService(repo, adapter).import_paths([first]).imported_files[0]
    moved = tmp_path / "new" / "track.wav"
    moved.parent.mkdir()
    first.rename(moved)
    asset.current_path = str(moved)
    repo.upsert_file_asset(asset)
    before = moved.read_bytes()
    ReviewService(repo).set_manual_field_value(asset.id, FieldName.ARTIST.value, "Sasha")
    service = WriteService(repo, adapter, backup_dir=tmp_path / "backups")
    record = service.apply_single_plan(service.build_batch_preview([asset.id])[0])
    service.restore_operation(record.operation_id)
    assert moved.read_bytes() == before
