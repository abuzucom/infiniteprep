"""Preview or run the export of a preparation model through one adapter."""

from __future__ import annotations

import logging
import os
from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import Final

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.export_mappings import ValueMapping
from infiniteprep.services.export.adapter import (
    ApprovedTrack,
    ExportAdapter,
    TrackOutcome,
    TrackResult,
)
from infiniteprep.services.export.preparation import (
    GRID_FIELD,
    Omission,
    OmissionReason,
    PreparationModel,
    PreparedTrack,
    describe_grid,
)
from infiniteprep.services.export.report import DestinationReport, ExportStatus, TrackReport

logger = logging.getLogger(__name__)

NO_OUTCOME_TEXT: Final[str] = (
    "The export ended without a result for this track, so it may be incomplete in the "
    "destination. Check it there, then export it again."
)
REVIEW_ERROR_TEXT: Final[str] = (
    "Couldn't check this track for the destination, so it wasn't exported. Check that the "
    "destination is connected, then export again."
)
REVIEW_DEFECT_TEXT: Final[str] = (
    "Couldn't check this track because of an unexpected error, so it wasn't exported. Export "
    "again. Report the problem if it happens a second time."
)
UNKNOWN_FILE_ERROR_TEXT: Final[str] = "The destination could not be written"
ADAPTER_ERROR_TEXT: Final[str] = (
    "The export stopped because of an unexpected error. Export again. Report the problem if it "
    "happens a second time."
)


@dataclass(frozen=True)
class _PlannedTrack:
    """One track as the adapter gets it, with its report before the write."""

    # None after a failed review or a skip. The track then stays out of the write.
    approved: ApprovedTrack | None
    report: TrackReport


def preview_export(
    repository: Repository, model: PreparationModel, adapter: ExportAdapter
) -> DestinationReport:
    """Report what an export would leave out. This call writes nothing."""
    plan = _plan_tracks(repository, model, adapter)
    return _build_report(adapter, [item.report for item in plan])


def run_export(
    repository: Repository, model: PreparationModel, adapter: ExportAdapter
) -> DestinationReport:
    """Write the model through the adapter and report every track."""
    plan = _plan_tracks(repository, model, adapter)
    outcomes, failure_text = _collect_outcomes(
        adapter, [item.approved for item in plan if item.approved is not None]
    )
    return _build_report(
        adapter,
        [
            item.report
            if item.approved is None
            else _finish_report(item.report, outcomes.get(item.report.file_id), failure_text)
            for item in plan
        ],
    )


def _plan_tracks(
    repository: Repository, model: PreparationModel, adapter: ExportAdapter
) -> list[_PlannedTrack]:
    """Split the approximate values of each track by the stored approvals.

    The approvals load once. An approval during the export applies to the next one.
    """
    approved = repository.export_mappings.list_approved(adapter.key)
    return [_plan_track(track, adapter, approved) for track in model.tracks]


def _plan_track(
    track: PreparedTrack, adapter: ExportAdapter, approved: frozenset[ValueMapping]
) -> _PlannedTrack:
    """Review one track for the destination."""
    try:
        review = adapter.review_track(track)
    except Exception as error:  # One unreadable track must not stop the others.
        _log_review_failure(error)
        failed = TrackReport(
            track.file_id,
            track.path,
            ExportStatus.FAILED,
            omissions=track.held_back,
            message=REVIEW_ERROR_TEXT if isinstance(error, OSError) else REVIEW_DEFECT_TEXT,
        )
        return _PlannedTrack(None, failed)
    if review.skip_reason:
        skipped = TrackReport(
            track.file_id,
            track.path,
            ExportStatus.SKIPPED,
            omissions=track.held_back,
            message=review.skip_reason,
        )
        return _PlannedTrack(None, skipped)
    # Two cues can share a color. The report names each value once.
    mappings = tuple(dict.fromkeys(review.approximations))
    usable = tuple(mapping for mapping in mappings if mapping in approved)
    waiting = tuple(mapping for mapping in mappings if mapping not in approved)
    omissions = (
        *track.held_back,
        *review.omissions,
        *(
            Omission(item.field_name, OmissionReason.NEEDS_APPROVAL, item.source_value)
            for item in waiting
        ),
    )
    unsure_grid = ""
    if track.grid is not None and track.grid.unsure:
        unsure_grid = describe_grid(track.grid)
    # Another source value names a part of the grid. The rest still reaches the destination.
    if any((item.field_name, item.source_value) == (GRID_FIELD, unsure_grid) for item in omissions):
        unsure_grid = ""
    report = TrackReport(
        file_id=track.file_id,
        path=track.path,
        status=ExportStatus.PLANNED,
        omissions=omissions,
        approximations=usable,
        unapproved=waiting,
        unsure_grid=unsure_grid,
    )
    return _PlannedTrack(ApprovedTrack(track, frozenset(usable)), report)


def _log_review_failure(error: Exception) -> None:
    """Log a defect with its traceback, and a file error by its type only."""
    if isinstance(error, OSError):
        # The error can hold a private path.
        logger.warning("The export review of a track failed: %s", type(error).__name__)
        return
    logger.error("The export review of a track failed.", exc_info=error)


def _collect_outcomes(
    adapter: ExportAdapter, tracks: Sequence[ApprovedTrack]
) -> tuple[dict[str, TrackOutcome], str]:
    """Return the outcome of each finished track and the text for the others."""
    outcomes: dict[str, TrackOutcome] = {}
    try:
        for outcome in adapter.write(tracks):
            outcomes[outcome.file_id] = outcome
    except OSError as error:
        # The error can hold a private path. The log names the type only.
        logger.warning("The export stopped partway: %s", type(error).__name__)
        # Every text on the error can hold the path. The text for its number cannot.
        reason = UNKNOWN_FILE_ERROR_TEXT if error.errno is None else os.strerror(error.errno)
        return outcomes, f"The export stopped: {reason}. Fix the cause, then export again."
    except Exception:  # An adapter defect must not lose the record of finished tracks.
        logger.exception("The export adapter failed unexpectedly.")
        return outcomes, ADAPTER_ERROR_TEXT
    return outcomes, NO_OUTCOME_TEXT


def _finish_report(
    planned: TrackReport, outcome: TrackOutcome | None, failure_text: str
) -> TrackReport:
    """Return the report of one track after the write."""
    if outcome is None:
        return replace(planned, status=ExportStatus.FAILED, message=failure_text)
    status = ExportStatus(outcome.result.value)
    if outcome.result is TrackResult.EXPORTED and planned.omissions:
        status = ExportStatus.EXPORTED_WITH_OMISSIONS
    return replace(
        planned, status=status, audio_exported=outcome.audio_exported, message=outcome.message
    )


def _build_report(adapter: ExportAdapter, tracks: Sequence[TrackReport]) -> DestinationReport:
    """Return the destination report of the finished tracks."""
    return DestinationReport(adapter.key, adapter.display_name, tuple(tracks))
