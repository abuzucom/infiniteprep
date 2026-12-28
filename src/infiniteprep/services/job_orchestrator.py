"""Durable SQLite-backed job orchestrator for fingerprinting, catalog lookup, and analysis."""

from __future__ import annotations

import logging
import sqlite3
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Final

from infiniteprep.adapters.analyzers.mock_analyzer import MockAudioAnalyzerAdapter
from infiniteprep.adapters.catalog.mock_catalog import MockCatalogProviderAdapter
from infiniteprep.adapters.fingerprint.mock_fp import MockFingerprintAdapter
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import EntityType, ReviewStatus, TaskStatus
from infiniteprep.domain.models import AnalysisResult, CandidateMatch, FileAsset, ReleaseDetails
from infiniteprep.domain.ports import (
    AudioAnalyzer,
    FingerprintProvider,
    MetadataProvider,
    MetadataSearchQuery,
)
from infiniteprep.services.analysis_pool import AnalysisOutcome, AnalysisPool
from infiniteprep.services.review_service import approved_review_status

logger = logging.getLogger(__name__)

EXPECTED_JOB_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    ValueError,
    RuntimeError,
    TimeoutError,
    LookupError,
)


JOB_FINGERPRINT = "fingerprint"
JOB_CATALOG_LOOKUP = "catalog_lookup"
JOB_AUDIO_ANALYSIS = "audio_analysis"
JOB_STATE_PROCESSING = "processing"
JOB_STATE_COMPLETED = "completed"
JOB_STATE_FAILED = "failed"

CancelCheck = Callable[[], bool]
ProgressCallback = Callable[[int, int, str], None]
# The message a requested file gets when the library holds no record of it.
MISSING_FILE_MESSAGE: Final[str] = "The file is no longer in the library."
# A file in one of these statuses has no review stage that an analysis could keep.
STATUSES_WITHOUT_STAGE: Final[frozenset[ReviewStatus]] = frozenset(
    {ReviewStatus.UNPROCESSED, ReviewStatus.ERROR}
)


@dataclass
class BatchJobSummary:
    """Summary of a batch identification and analysis run."""

    completed_files: int = 0
    failed_files: int = 0
    errors: dict[str, str] = field(default_factory=dict)
    # True when a cancel request or the stop-on-failure rule ended the batch early.
    stopped_early: bool = False


class BatchKind(StrEnum):
    """The library-changing operations that share the batch queue."""

    ANALYZE = "analyze"
    IMPORT = "import"
    WRITE = "write"
    TRANSCODE = "transcode"


class BatchState(StrEnum):
    """Where a batch stands in the queue."""

    WAITING = "waiting"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


FINISHED_STATES: frozenset[BatchState] = frozenset(
    {BatchState.COMPLETED, BatchState.FAILED, BatchState.CANCELLED}
)


@dataclass
class QueuedBatch:
    """One batch in the queue. payload holds whatever the runner needs to start it."""

    id: str
    kind: BatchKind
    label: str
    payload: object = None
    state: BatchState = BatchState.WAITING
    progress_text: str = ""
    result: object = None
    cancel_requested: bool = False
    # The latest progress report: files done, files in the batch, and the current file.
    progress_done: int = 0
    progress_total: int = 0
    progress_path: str = ""


class BatchQueue:
    """In-memory FIFO of library-changing batches. At most one batch runs at a time.

    The queue holds state only. A caller starts the batch that start_next returns and
    reports its end through finish_running. Waiting batches vanish at exit.
    """

    def __init__(self) -> None:
        """Start with no running, waiting, or finished batch."""
        self._waiting: list[QueuedBatch] = []
        self._running: QueuedBatch | None = None
        self._finished: list[QueuedBatch] = []

    @property
    def running(self) -> QueuedBatch | None:
        """Return the running batch, or None while the queue is idle."""
        return self._running

    def waiting(self) -> list[QueuedBatch]:
        """Return the waiting batches in start order."""
        return list(self._waiting)

    def finished(self) -> list[QueuedBatch]:
        """Return the finished batches, oldest first."""
        return list(self._finished)

    def batches(self) -> list[QueuedBatch]:
        """Return every batch for display: running, then waiting, then finished."""
        head = [self._running] if self._running is not None else []
        return head + self._waiting + self._finished

    def is_busy(self) -> bool:
        """Return True while a batch runs or waits."""
        return self._running is not None or bool(self._waiting)

    def enqueue(self, kind: BatchKind, label: str, payload: object = None) -> QueuedBatch:
        """Add a batch at the end of the waiting line and return it."""
        batch = QueuedBatch(id=str(uuid.uuid4()), kind=kind, label=label, payload=payload)
        self._waiting.append(batch)
        return batch

    def start_next(self) -> QueuedBatch | None:
        """Mark the first waiting batch as running. Return None when one runs or none waits."""
        if self._running is not None or not self._waiting:
            return None
        batch = self._waiting.pop(0)
        batch.state = BatchState.RUNNING
        self._running = batch
        return batch

    def finish_running(self, state: BatchState, result: object = None) -> QueuedBatch:
        """Move the running batch to the finished list with its end state and result."""
        batch = self._running
        if batch is None:
            raise RuntimeError("No batch is running; call start_next before finish_running.")
        if state not in FINISHED_STATES:
            raise ValueError(f"{state} is not an end state; pass completed, failed, or cancelled.")
        batch.state = state
        batch.result = result
        self._running = None
        self._finished.append(batch)
        return batch

    def _waiting_index(self, batch_id: str) -> int:
        """Return the waiting position of batch_id, or -1 when it does not wait."""
        for index, batch in enumerate(self._waiting):
            if batch.id == batch_id:
                return index
        return -1

    def move(self, batch_id: str, offset: int) -> bool:
        """Shift a waiting batch by offset places. Return False when it cannot move there."""
        index = self._waiting_index(batch_id)
        target = index + offset
        if index < 0 or not 0 <= target < len(self._waiting):
            return False
        self._waiting.insert(target, self._waiting.pop(index))
        return True

    def reorder_waiting(self, batch_ids: list[str]) -> bool:
        """Put the waiting batches in the given order. Return False on any mismatch."""
        by_id = {batch.id: batch for batch in self._waiting}
        if len(batch_ids) != len(by_id) or set(batch_ids) != set(by_id):
            return False
        self._waiting = [by_id[batch_id] for batch_id in batch_ids]
        return True

    def cancel_waiting(self, batch_id: str) -> QueuedBatch | None:
        """Remove a waiting batch and record it as cancelled. Return None when absent."""
        index = self._waiting_index(batch_id)
        if index < 0:
            return None
        batch = self._waiting.pop(index)
        batch.state = BatchState.CANCELLED
        self._finished.append(batch)
        return batch

    def cancel_all_waiting(self) -> list[QueuedBatch]:
        """Cancel every waiting batch and return them."""
        return [
            batch
            for batch in (self.cancel_waiting(waiting.id) for waiting in self.waiting())
            if batch is not None
        ]

    def clear_finished(self) -> None:
        """Forget every finished batch."""
        self._finished.clear()


class JobOrchestrator:
    """Coordinates identification, catalog enrichment, and local audio analysis jobs.

    A queued batch can pass an analysis pool. The pool then runs the local audio
    analysis on worker processes, and the orchestrator keeps the per-file rules. The
    pool carries its own analyzer, so the analyzer of the orchestrator stays unused
    while a pool runs the analysis.
    """

    def __init__(
        self,
        repository: Repository,
        fingerprint_provider: FingerprintProvider | None = None,
        catalog_providers: list[MetadataProvider] | None = None,
        audio_analyzer: AudioAnalyzer | None = None,
    ) -> None:
        """Initialize JobOrchestrator with Repository and configured providers."""
        self.repo = repository
        self.fp_provider: FingerprintProvider = fingerprint_provider or MockFingerprintAdapter()
        self.catalog_providers: list[MetadataProvider] = catalog_providers or [
            MockCatalogProviderAdapter()
        ]
        self.audio_analyzer: AudioAnalyzer = audio_analyzer or MockAudioAnalyzerAdapter()

    def process_files(
        self, file_ids: list[str], *, raise_on_failure: bool = False
    ) -> BatchJobSummary:
        """Execute identification, catalog search, and audio analysis for each file_id.

        raise_on_failure raises RuntimeError after the first file that fails with an
        expected job error, once that failure is recorded.
        """
        summary = BatchJobSummary()
        for file_id in file_ids:
            asset = self.repo.get_file_by_id(file_id)
            if asset is None:
                continue
            try:
                self._process_single_asset(asset)
                summary.completed_files += 1
            except EXPECTED_JOB_ERRORS as exc:
                logger.error("Job processing failed for file %s: %r", file_id, exc, exc_info=True)
                message = (
                    f"Processing failed ({exc.__class__.__name__}: {exc}); "
                    "retry or check provider settings."
                )
                self.repo.update_file_status(
                    file_id,
                    task_status=TaskStatus.FAILED,
                    review_status=ReviewStatus.ERROR,
                    error_message=message,
                )
                summary.failed_files += 1
                summary.errors[file_id] = message
                if raise_on_failure:
                    raise RuntimeError(message) from exc
        return summary

    def process_files_continuing(
        self,
        file_ids: list[str],
        *,
        post_process: Callable[[str], object] | None = None,
        should_cancel: CancelCheck | None = None,
        stop_on_failure: bool = False,
        progress: ProgressCallback | None = None,
        analysis_pool: AnalysisPool | None = None,
    ) -> BatchJobSummary:
        """Process each file for a queued batch, treating any error as one failed file.

        post_process runs after each processed file, inside the same failure boundary.
        A true should_cancel stops before the next file and keeps the finished files.
        stop_on_failure ends the batch after the first failed file. progress receives
        (file number, total, path) before each file.

        An analysis pool runs the audio analysis on worker processes. The files ahead of
        the current one are submitted before it, so the workers stay busy. The per-file
        rules stay the same.
        """
        if analysis_pool is not None:
            return self._process_files_with_pool(
                file_ids,
                analysis_pool,
                post_process=post_process,
                should_cancel=should_cancel,
                stop_on_failure=stop_on_failure,
                progress=progress,
            )
        summary = BatchJobSummary()
        total = len(file_ids)
        for index, file_id in enumerate(file_ids):
            if should_cancel is not None and should_cancel():
                summary.stopped_early = True
                return summary
            asset = self.repo.get_file_by_id(file_id)
            if asset is None:
                self._record_missing_file(file_id, summary)
                if stop_on_failure:
                    summary.stopped_early = True
                    return summary
                continue
            if progress is not None:
                progress(index + 1, total, asset.current_path)
            succeeded = self._process_asset_recording_failure(asset, post_process, summary)
            if not succeeded and stop_on_failure:
                summary.stopped_early = True
                return summary
        return summary

    def _process_files_with_pool(
        self,
        file_ids: list[str],
        pool: AnalysisPool,
        *,
        post_process: Callable[[str], object] | None,
        should_cancel: CancelCheck | None,
        stop_on_failure: bool,
        progress: ProgressCallback | None,
    ) -> BatchJobSummary:
        """Process each file, running the audio analysis in the worker pool."""
        summary = BatchJobSummary()
        entries = self._entries_in_order(file_ids)
        runnable = [entry for entry in entries if entry[2] is not None]
        total = len(file_ids)
        submitted = 0
        position = 0
        for number, file_id, asset in entries:
            if should_cancel is not None and should_cancel():
                pool.cancel()
                summary.stopped_early = True
                return summary
            if asset is None:
                self._record_missing_file(file_id, summary)
                if stop_on_failure:
                    pool.cancel()
                    summary.stopped_early = True
                    return summary
                continue
            submitted = self._submit_ahead(pool, runnable, submitted, position)
            position += 1
            if progress is not None:
                progress(number + 1, total, asset.current_path)
            error = self._identify_asset(asset)
            outcome = pool.next_outcome(should_cancel)
            if outcome.cancelled:
                self.repo.update_file_status(asset.id, task_status=TaskStatus.IDLE)
                summary.stopped_early = True
                return summary
            if error is None:
                error = outcome.error
            if error is not None:
                self._record_asset_failure(asset, error, summary)
            else:
                self._finish_pooled_asset(asset, outcome, post_process, summary)
            if stop_on_failure and summary.failed_files:
                # The workers hold the analyses of the files ahead. They stop now, so the
                # batch ends at once.
                pool.cancel()
                summary.stopped_early = True
                return summary
        return summary

    def _entries_in_order(self, file_ids: list[str]) -> list[tuple[int, str, FileAsset | None]]:
        """Return the number, the ID, and the stored asset of every requested file."""
        entries: list[tuple[int, str, FileAsset | None]] = []
        for number, file_id in enumerate(file_ids):
            entries.append((number, file_id, self.repo.get_file_by_id(file_id)))
        return entries

    def _submit_ahead(
        self,
        pool: AnalysisPool,
        runnable: list[tuple[int, str, FileAsset | None]],
        submitted: int,
        position: int,
    ) -> int:
        """Submit the analysis of the files ahead of the current one.

        The window covers the current file and the files ahead of it. Its size never
        passes the worker count of the pool. Every worker starts at once, and the window
        stays full as the results arrive.
        """
        window_end = position + pool.max_workers
        limit = min(len(runnable), window_end)
        while submitted < limit:
            _number, _file_id, asset = runnable[submitted]
            if asset is not None:
                pool.submit(Path(asset.current_path), asset.id)
            submitted += 1
        return submitted

    def _identify_asset(self, asset: FileAsset) -> str | None:
        """Run the identification steps of one file. Return the error message on failure."""
        try:
            self.repo.update_file_status(asset.id, task_status=TaskStatus.PROCESSING)
            audio_path = Path(asset.current_path)
            self._run_job(
                asset, JOB_FINGERPRINT, lambda: self._run_fingerprint_step(asset, audio_path)
            )
            self._run_job(asset, JOB_CATALOG_LOOKUP, lambda: self._run_catalog_step(asset))
        except Exception as exc:
            logger.error("Queued job failed for file %s: %r", asset.id, exc, exc_info=True)
            return self._failure_message(exc)
        return None

    def _finish_pooled_asset(
        self,
        asset: FileAsset,
        outcome: AnalysisOutcome,
        post_process: Callable[[str], object] | None,
        summary: BatchJobSummary,
    ) -> None:
        """Store the analysis result of one file and record its outcome."""
        if outcome.result is None:
            self._record_asset_failure(
                asset, outcome.error or "The analysis produced no result.", summary
            )
            return
        try:
            self._store_pooled_analysis(asset, outcome.result)
            if post_process is not None:
                post_process(asset.id)
        except Exception as exc:
            logger.error("Queued job failed for file %s: %r", asset.id, exc, exc_info=True)
            self._record_asset_failure(asset, self._failure_message(exc), summary)
            return
        summary.completed_files += 1

    def _store_pooled_analysis(self, asset: FileAsset, result: AnalysisResult) -> None:
        """Store the analysis result that a worker process returned."""
        result.file_id = asset.id
        self._run_job(asset, JOB_AUDIO_ANALYSIS, lambda: self.repo.upsert_analysis_result(result))
        self._mark_analyzed(asset.id)

    def _mark_analyzed(self, file_id: str) -> None:
        """Store the status of a file whose analysis ended.

        An analysis changes no approved value. A file with approved values then keeps its
        stage. A failed or new file with approved values takes the stage they give.
        """
        review_status: ReviewStatus | None = ReviewStatus.PROPOSED
        approved = self.repo.get_approved_fields_map(file_id)
        if approved:
            stored = self.repo.get_file_by_id(file_id)
            needs_stage = stored is not None and stored.review_status in STATUSES_WITHOUT_STAGE
            review_status = approved_review_status(approved) if needs_stage else None
        self.repo.update_file_status(
            file_id,
            task_status=TaskStatus.COMPLETED,
            review_status=review_status,
            clear_error=True,
        )

    @staticmethod
    def _failure_message(error: Exception) -> str:
        """Return the message that a failed file carries."""
        return (
            f"Processing failed ({error.__class__.__name__}: {error}); "
            "retry or check provider settings."
        )

    def _record_asset_failure(
        self, asset: FileAsset, message: str, summary: BatchJobSummary
    ) -> None:
        """Mark one file as failed and count it in the summary."""
        self.repo.update_file_status(
            asset.id,
            task_status=TaskStatus.FAILED,
            review_status=ReviewStatus.ERROR,
            error_message=message,
        )
        summary.failed_files += 1
        summary.errors[asset.id] = message

    @staticmethod
    def _record_missing_file(file_id: str, summary: BatchJobSummary) -> None:
        """Count a requested file that no longer exists as one failed file."""
        summary.failed_files += 1
        summary.errors[file_id] = MISSING_FILE_MESSAGE

    def _process_asset_recording_failure(
        self,
        asset: FileAsset,
        post_process: Callable[[str], object] | None,
        summary: BatchJobSummary,
    ) -> bool:
        """Process one asset. Record any error on the file and in summary. Return success."""
        try:
            self._process_single_asset(asset)
            if post_process is not None:
                post_process(asset.id)
        # A provider or analyzer reading an untrusted file can raise any error type. One
        # bad file must not end a queued batch. The traceback goes to the log.
        except Exception as exc:
            logger.error("Queued job failed for file %s: %r", asset.id, exc, exc_info=True)
            self._record_asset_failure(asset, self._failure_message(exc), summary)
            return False
        summary.completed_files += 1
        return True

    def _process_single_asset(self, asset: FileAsset) -> None:
        """Run fingerprint, catalog lookup, and audio analysis steps for one FileAsset."""
        self.repo.update_file_status(asset.id, task_status=TaskStatus.PROCESSING)
        audio_path = Path(asset.current_path)

        self._run_job(asset, JOB_FINGERPRINT, lambda: self._run_fingerprint_step(asset, audio_path))
        self._run_job(asset, JOB_CATALOG_LOOKUP, lambda: self._run_catalog_step(asset))
        self._run_job(asset, JOB_AUDIO_ANALYSIS, lambda: self._run_analysis_step(asset, audio_path))
        self._mark_analyzed(asset.id)

    def _run_job(self, asset: FileAsset, job_type: str, step: Callable[[], object]) -> None:
        """Run one job step and record processing, then completed or failed, in the jobs table.

        A failed step keeps its error text on the job row and re-raises. The row no longer
        stays queued after a failure.
        """
        self.repo.enqueue_job(str(uuid.uuid4()), asset.id, job_type)
        self.repo.update_job_state(asset.id, job_type, JOB_STATE_PROCESSING)
        try:
            step()
        except BaseException as exc:
            self._record_job_failure(asset.id, job_type, exc)
            raise
        self.repo.update_job_state(asset.id, job_type, JOB_STATE_COMPLETED)

    def _record_job_failure(self, file_id: str, job_type: str, error: BaseException) -> None:
        """Mark the job failed. A database error here is logged, so the step error still rises.

        The row then stays processing, which list_pending_jobs reports, so the job is
        not lost from view.
        """
        try:
            self.repo.update_job_state(
                file_id, job_type, JOB_STATE_FAILED, f"{type(error).__name__}: {error}"
            )
        except sqlite3.Error as record_error:
            logger.error(
                "Could not record the failed %s job of file %s after %s.",
                job_type,
                file_id,
                type(record_error).__name__,
            )

    def _run_analysis_step(self, asset: FileAsset, audio_path: Path) -> None:
        """Analyze the audio locally and store the result on the file."""
        analysis_result = self.audio_analyzer.analyze(audio_path, asset.id)
        analysis_result.file_id = asset.id
        self.repo.upsert_analysis_result(analysis_result)

    def _run_fingerprint_step(self, asset: FileAsset, audio_path: Path) -> None:
        """Run fingerprint provider if available and persist recording CandidateMatches."""
        ready, _ = self.fp_provider.is_available()
        if not ready:
            return
        fingerprint_result = self.fp_provider.identify(audio_path, file_id=asset.id)
        for index, item in enumerate(fingerprint_result.matches):
            recording_id = item.recording_ids[0] if item.recording_ids else f"fp-{index}"
            candidate = CandidateMatch(
                id=f"cand-{asset.id}-{recording_id}",
                file_id=asset.id,
                provider=fingerprint_result.provider,
                provider_entity_id=recording_id,
                entity_type=EntityType.RECORDING,
                artist=item.artist,
                title=item.title,
                mix_name=item.mix_name,
                duration=item.duration,
                release_details=ReleaseDetails(),
                match_evidence=item.raw_evidence,
                match_score=item.confidence,
            )
            self.repo.upsert_candidate_match(candidate)

    def _run_catalog_step(self, asset: FileAsset) -> None:
        """Query all available catalog providers using existing tags and persist matches."""
        standard_tags = asset.original_tags.get("standard_tags", {})
        query = MetadataSearchQuery(
            artist=standard_tags.get("artist"),
            title=standard_tags.get("title"),
            mix_name=standard_tags.get("mix_name"),
            release_title=standard_tags.get("release_title"),
            label=standard_tags.get("label"),
            catalog_number=standard_tags.get("catalog_number"),
            duration=asset.duration,
        )
        for provider in self.catalog_providers:
            ready, _ = provider.is_available()
            if not ready:
                continue
            for candidate in provider.search(query, file_id=asset.id):
                candidate.file_id = asset.id
                self.repo.upsert_candidate_match(candidate)
