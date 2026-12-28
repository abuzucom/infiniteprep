"""Tests that a repeated analysis leaves proposals and review statuses consistent."""

from __future__ import annotations

from pathlib import Path

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import (
    FieldName,
    KeyMode,
    PitchClass,
    ProposalReviewStatus,
    ReviewStatus,
    TaskStatus,
)
from infiniteprep.domain.metadata_values import top_proposal_values
from infiniteprep.domain.models import AnalysisResult
from infiniteprep.services.analysis_pool import AnalysisOutcome, AnalysisPool
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.job_orchestrator import JobOrchestrator
from infiniteprep.services.reconciliation import ReconciliationService
from infiniteprep.services.review_service import ReviewService
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_repository import build_memory_repository

KEY = FieldName.KEY.value


def build_result(file_id: str, tonic: PitchClass | None) -> AnalysisResult:
    """Return a result of the one analyzer row that every key mode shares."""
    return AnalysisResult(
        id=f"local-{file_id}",
        file_id=file_id,
        analyzer_name="local_dsp",
        analyzer_version="0.1.0",
        configuration={},
        bpm=128.0,
        key_tonic=tonic,
        key_mode=KeyMode.MINOR if tonic else None,
        analysis_strength=0.9,
    )


@pytest.fixture
def library(tmp_path: Path) -> tuple[Repository, list[str]]:
    """Import two untagged WAV files."""
    repo = build_memory_repository()
    paths = [create_wav_fixture(tmp_path / name, duration_sec=0.5) for name in ("a.wav", "b.wav")]
    report = ImportService(repo).import_paths(list(paths))
    return repo, [asset.id for asset in report.imported_files]


def analyze(repo: Repository, file_id: str, tonic: PitchClass | None) -> dict[str, str]:
    """Store one analysis, reconcile the file, and return the active proposals."""
    repo.upsert_analysis_result(build_result(file_id, tonic))
    return top_proposal_values(ReconciliationService(repo).reconcile_file(file_id))


def test_returning_key_is_active_again(library: tuple[Repository, list[str]]) -> None:
    """A key that a later run states again becomes the active suggestion again."""
    repo, [file_id, _other] = library
    first = analyze(repo, file_id, PitchClass.A)[KEY]
    assert analyze(repo, file_id, PitchClass.C)[KEY] != first
    assert analyze(repo, file_id, PitchClass.A)[KEY] == first


def test_rejected_key_stays_rejected(library: tuple[Repository, list[str]]) -> None:
    """A rejected suggestion does not return when the same analysis runs again."""
    repo, [file_id, _other] = library
    analyze(repo, file_id, PitchClass.A)
    [proposal] = repo.list_field_proposals(file_id, KEY)
    ReviewService(repo).reject_proposal(proposal.id)
    assert KEY not in analyze(repo, file_id, PitchClass.A)
    [stored] = repo.list_field_proposals(file_id, KEY)
    assert stored.review_status == ProposalReviewStatus.REJECTED


def test_lost_key_is_superseded(library: tuple[Repository, list[str]]) -> None:
    """A run that finds no key removes the key suggestion of the earlier run."""
    repo, [file_id, _other] = library
    analyze(repo, file_id, PitchClass.A)
    assert KEY not in analyze(repo, file_id, None)


class ScriptedPool(AnalysisPool):
    """A pool that returns fixed outcomes and records a cancel."""

    def __init__(self, *, cancelled: bool = False) -> None:
        """Hold the kind of outcome to return."""
        super().__init__(worker_count=1)
        self._outcome_cancelled = cancelled
        self._queued: list[tuple[Path, str]] = []
        self.was_cancelled = False

    def submit(self, path: Path, file_id: str) -> None:
        """Queue the file without a worker process."""
        self._queued.append((path, file_id))

    def next_outcome(self, should_cancel: object = None) -> AnalysisOutcome:
        """Return the outcome of the oldest queued file."""
        path, file_id = self._queued.pop(0)
        if self._outcome_cancelled:
            return AnalysisOutcome(file_id, path, error="cancelled", cancelled=True)
        return AnalysisOutcome(file_id, path, result=build_result(file_id, PitchClass.A))

    def cancel(self) -> None:
        """Record the cancel."""
        self.was_cancelled = True


def run_batch(repo: Repository, file_ids: list[str], pool: ScriptedPool, **options: bool) -> None:
    """Analyze the files through the queued batch and reconcile each one."""
    JobOrchestrator(repository=repo).process_files_continuing(
        file_ids,
        post_process=ReconciliationService(repo).reconcile_file,
        analysis_pool=pool,
        **options,
    )


def read_status(repo: Repository, file_id: str) -> ReviewStatus:
    """Return the stored review status of a file."""
    asset = repo.get_file_by_id(file_id)
    assert asset is not None
    return ReviewStatus(asset.review_status)


@pytest.mark.parametrize("status", [ReviewStatus.WRITTEN, ReviewStatus.PARTIALLY_APPROVED])
def test_reanalysis_keeps_approved_status(
    library: tuple[Repository, list[str]], status: ReviewStatus
) -> None:
    """A file with approved values keeps its workflow stage through a new analysis."""
    repo, [file_id, _other] = library
    ReviewService(repo).set_manual_field_value(file_id, FieldName.GENRE.value, "House")
    repo.update_file_status(file_id, review_status=status)
    run_batch(repo, [file_id], ScriptedPool())
    assert read_status(repo, file_id) == status


def test_reanalysis_clears_error_status(library: tuple[Repository, list[str]]) -> None:
    """A failed file with approved values leaves the failed status after a good analysis."""
    repo, [file_id, _other] = library
    ReviewService(repo).set_manual_field_value(file_id, FieldName.GENRE.value, "House")
    repo.update_file_status(file_id, review_status=ReviewStatus.ERROR)
    run_batch(repo, [file_id], ScriptedPool())
    assert read_status(repo, file_id) == ReviewStatus.PARTIALLY_APPROVED


def test_cancelled_file_is_not_processing(library: tuple[Repository, list[str]]) -> None:
    """A cancel during the analysis leaves no file marked as processing."""
    repo, [file_id, _other] = library
    run_batch(repo, [file_id], ScriptedPool(cancelled=True))
    asset = repo.get_file_by_id(file_id)
    assert asset is not None
    assert asset.task_status == TaskStatus.IDLE


def test_missing_file_stop_cancels_pool(library: tuple[Repository, list[str]]) -> None:
    """A stop on a missing file also stops the analyses that run ahead."""
    repo, [file_id, other] = library
    pool = ScriptedPool()
    run_batch(repo, [file_id, "missing-id", other], pool, stop_on_failure=True)
    assert pool.was_cancelled


@pytest.mark.parametrize(
    ("value", "expected"),
    [("Techno", ReviewStatus.PARTIALLY_APPROVED), ("House", ReviewStatus.WRITTEN)],
    ids=["changed", "same"],
)
def test_edit_after_save_updates_status(
    library: tuple[Repository, list[str]], value: str, expected: ReviewStatus
) -> None:
    """Only an edit that changes a value moves a saved file back to an unsaved status."""
    repo, [file_id, _other] = library
    review = ReviewService(repo)
    review.set_manual_field_value(file_id, FieldName.GENRE.value, "House")
    repo.update_file_status(file_id, review_status=ReviewStatus.WRITTEN)
    review.set_manual_field_value(file_id, FieldName.GENRE.value, value)
    assert read_status(repo, file_id) == expected


def test_reject_keeps_saved_status(library: tuple[Repository, list[str]]) -> None:
    """A rejected suggestion changes no value, so a saved file stays saved."""
    repo, [file_id, _other] = library
    analyze(repo, file_id, PitchClass.A)
    review = ReviewService(repo)
    review.set_manual_field_value(file_id, FieldName.GENRE.value, "House")
    repo.update_file_status(file_id, review_status=ReviewStatus.WRITTEN)
    review.reject_proposal(repo.list_field_proposals(file_id, KEY)[0].id)
    assert read_status(repo, file_id) == ReviewStatus.WRITTEN
