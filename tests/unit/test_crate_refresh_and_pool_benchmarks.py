"""Benchmarks of a multi-hundred-track crate refresh and multi-worker analysis throughput.

The budgets sit well above the measured cost on a CI runner. A regression that makes
the refresh or the pool scale badly crosses them. Each budget names its own unit.
"""

from __future__ import annotations

import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, FieldName
from infiniteprep.domain.models import FileAsset
from infiniteprep.services.analysis_pool import AnalysisPool
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui.main_window import MainWindow
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_repository import build_memory_repository

CRATE_TRACK_COUNT = 300
REFRESH_TIME_BUDGET_SEC = 20.0
REFRESH_PEAK_MEMORY_BUDGET_BYTES = 128 * 1024 * 1024
ANALYSIS_TRACK_COUNT = 8
ANALYSIS_TRACK_SECONDS = 1.0
ANALYSIS_WORKER_COUNT = 2
# Worker start-up under the spawn method dominates the cost of short tracks.
ANALYSIS_TIME_BUDGET_SEC = 180.0
ANALYSIS_PEAK_MEMORY_BUDGET_BYTES = 64 * 1024 * 1024
TRACK_FILE_SIZE_BYTES = 4096
HASH_HEX_LENGTH = 64
# The crate repeats a small set of artists, as a real crate does.
DISTINCT_ARTIST_COUNT = 10

ResultT = TypeVar("ResultT")


def measure(action: Callable[[], ResultT]) -> tuple[ResultT, float, int]:
    """Run action once and return its result, wall seconds, and peak traced bytes."""
    tracemalloc.start()
    try:
        started = time.perf_counter()
        result = action()
        elapsed = time.perf_counter() - started
        _current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return result, elapsed, peak


def build_crate(repository: Repository, crate: Path) -> list[str]:
    """Store CRATE_TRACK_COUNT library rows, each with one approved artist value."""
    review = ReviewService(repository)
    file_ids: list[str] = []
    for index in range(CRATE_TRACK_COUNT):
        file_id = f"crate-{index:04d}"
        track_path = str(crate / f"track_{index:04d}.wav")
        repository.upsert_file_asset(
            FileAsset(
                id=file_id,
                current_path=track_path,
                original_path=track_path,
                file_size=TRACK_FILE_SIZE_BYTES,
                content_hash=f"{index:0{HASH_HEX_LENGTH}x}",
                format=AudioFormat.WAV,
                duration=ANALYSIS_TRACK_SECONDS,
                original_tags={"standard_tags": {"title": f"Track {index}"}},
                import_batch_id="batch-benchmark",
                source_group_id=None,
            )
        )
        artist = f"Artist {index % DISTINCT_ARTIST_COUNT}"
        review.set_manual_field_value(file_id, FieldName.ARTIST.value, artist)
        file_ids.append(file_id)
    return file_ids


def test_crate_refresh_within_budgets(qtbot: Any, tmp_path: Path) -> None:
    """A refresh of a multi-hundred-track crate fills every row inside both budgets."""
    repository = build_memory_repository()
    build_crate(repository, tmp_path / "crate")
    window = MainWindow(
        repository=repository,
        import_service=ImportService(repository),
        review_service=ReviewService(repository),
    )
    qtbot.addWidget(window)

    _result, elapsed, peak = measure(window.refresh_file_table)

    assert window.file_table.rowCount() == CRATE_TRACK_COUNT
    assert elapsed <= REFRESH_TIME_BUDGET_SEC
    assert peak <= REFRESH_PEAK_MEMORY_BUDGET_BYTES


def analyze_all(paths: list[Path]) -> list[bool]:
    """Analyze paths on a multi-worker pool and return whether each produced a result."""
    with AnalysisPool(worker_count=ANALYSIS_WORKER_COUNT) as pool:
        for index, path in enumerate(paths):
            pool.submit(path, f"bench-{index}")
        return [not pool.next_outcome().failed for _ in paths]


def test_pool_throughput_within_budgets(tmp_path: Path) -> None:
    """A multi-worker pool analyzes every track of a crate inside both budgets."""
    paths = [
        create_wav_fixture(
            tmp_path / "bench" / f"track_{index}.wav", duration_sec=ANALYSIS_TRACK_SECONDS
        )
        for index in range(ANALYSIS_TRACK_COUNT)
    ]

    succeeded, elapsed, peak = measure(lambda: analyze_all(paths))

    assert succeeded == [True] * ANALYSIS_TRACK_COUNT
    assert elapsed <= ANALYSIS_TIME_BUDGET_SEC
    assert peak <= ANALYSIS_PEAK_MEMORY_BUDGET_BYTES
