"""An adapter error never loses the report of the tracks that already arrived (D101)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from infiniteprep.db.repositories import Repository
from infiniteprep.services.export.adapter import (
    ApprovedTrack,
    TrackOutcome,
    TrackResult,
    TrackReview,
)
from infiniteprep.services.export.preparation import PreparedTrack, build_preparation_model
from infiniteprep.services.export.report import ExportStatus
from infiniteprep.services.export.runner import ADAPTER_ERROR_TEXT, run_export
from tests.fixtures.fake_edit_feature import FILE_ID, OTHER_FILE_ID, add_track
from tests.fixtures.fake_export_adapter import FakeExportAdapter
from tests.fixtures.memory_repository import build_memory_repository


class BrokenAdapter(FakeExportAdapter):
    """Export one track, then fail with an error that no adapter should let out."""

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterator[TrackOutcome]:
        """Yield the first outcome and raise."""
        yield TrackOutcome(tracks[0].track.file_id, TrackResult.EXPORTED, audio_exported=True)
        raise KeyError("/private/path")


def build_repository() -> Repository:
    """Return a repository that holds two tracks."""
    repository = build_memory_repository()
    for file_id in (FILE_ID, OTHER_FILE_ID):
        add_track(repository, file_id)
    return repository


def test_unexpected_error_keeps_report() -> None:
    """The finished track stays exported, and the other track fails without private text."""
    repository = build_repository()
    model = build_preparation_model(repository, [FILE_ID, OTHER_FILE_ID])

    first, second = run_export(repository, model, BrokenAdapter()).tracks

    assert first.status is ExportStatus.EXPORTED
    assert first.audio_exported
    assert second.status is ExportStatus.FAILED
    assert second.message == ADAPTER_ERROR_TEXT


def test_every_result_has_status() -> None:
    """Each adapter result names a report status."""
    assert {result.value for result in TrackResult} <= {status.value for status in ExportStatus}


class DefectiveReviewAdapter(FakeExportAdapter):
    """Raise a code defect in the review."""

    def review_track(self, track: PreparedTrack) -> TrackReview:
        """Raise the error of a wrong key."""
        raise KeyError("missing")


def test_review_defect_blames_no_connection() -> None:
    """A code defect in the review never sends the DJ to check the destination."""
    repository = build_repository()
    model = build_preparation_model(repository, [FILE_ID])

    (track,) = run_export(repository, model, DefectiveReviewAdapter()).tracks

    assert track.status is ExportStatus.FAILED
    assert "connected" not in track.message
    assert "unexpected error" in track.message
