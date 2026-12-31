"""Edge cases that the review of the export model named (#148)."""

from __future__ import annotations

from collections.abc import Iterator, Sequence

import pytest

from infiniteprep.domain.enums import ApprovalOrigin, FieldName
from infiniteprep.domain.models import ApprovedField
from infiniteprep.services.export.adapter import (
    ApprovedTrack,
    TrackOutcome,
    TrackResult,
    TrackReview,
)
from infiniteprep.services.export.preparation import PreparedTrack, build_preparation_model
from infiniteprep.services.export.report import ExportStatus
from infiniteprep.services.export.runner import REVIEW_ERROR_TEXT, preview_export, run_export
from tests.fixtures.fake_edit_feature import FILE_ID, OTHER_FILE_ID, add_track
from tests.fixtures.fake_export_adapter import FakeExportAdapter
from tests.fixtures.memory_repository import build_memory_repository


class TextResultAdapter(FakeExportAdapter):
    """Name one result with plain text and one with an unknown word."""

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterator[TrackOutcome]:
        """Yield one outcome per track."""
        for track, result in zip(tracks, ("exported", "teleported"), strict=True):
            yield TrackOutcome(track.track.file_id, result, audio_exported=True)


class FullDriveAdapter(FakeExportAdapter):
    """Fail as a full drive does."""

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterator[TrackOutcome]:
        """Raise the error that the operating system raises."""
        raise OSError(28, "No space left on device", "/private/path")


def test_unknown_result_keeps_report() -> None:
    """Plain text works as a result. An unknown word fails its track and keeps the report."""
    repository = build_memory_repository()
    for file_id in (FILE_ID, OTHER_FILE_ID):
        add_track(repository, file_id)
    model = build_preparation_model(repository, [FILE_ID, OTHER_FILE_ID])

    first, second = run_export(repository, model, TextResultAdapter()).tracks

    assert first.status is ExportStatus.EXPORTED
    assert second.status is ExportStatus.FAILED


def test_result_text_becomes_enum() -> None:
    """An outcome holds a known result or refuses to exist."""
    assert TrackOutcome("1", "skipped", audio_exported=False).result is TrackResult.SKIPPED
    with pytest.raises(ValueError, match="teleported"):
        TrackOutcome("1", "teleported", audio_exported=False)


def test_drive_error_reads_cleanly() -> None:
    """The reason of the operating system ends as a sentence and shows no path."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    model = build_preparation_model(repository, [FILE_ID])

    (track,) = run_export(repository, model, FullDriveAdapter()).tracks

    assert track.message == (
        "The export stopped: No space left on device. Fix the cause, then export again."
    )


def test_cleared_field_is_named() -> None:
    """An adapter can tell a field that the DJ cleared from a field without a value."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    repository.upsert_approved_field(
        ApprovedField(FILE_ID, FieldName.GENRE.value, "", ApprovalOrigin.MANUAL_EDIT, "")
    )

    (track,) = build_preparation_model(repository, [FILE_ID]).tracks

    assert track.cleared_fields == {FieldName.GENRE}
    assert FieldName.GENRE not in track.fields


class BlindAdapter(FakeExportAdapter):
    """Fail the review of the first track."""

    def review_track(self, track: PreparedTrack) -> TrackReview:
        """Raise for one track and review the other."""
        if track.file_id == FILE_ID:
            raise OSError(5, "Input/output error", "/private/path")
        return super().review_track(track)


def test_failed_review_fails_track() -> None:
    """A track without a review never reaches the write. The other tracks still export."""
    repository = build_memory_repository()
    for file_id in (FILE_ID, OTHER_FILE_ID):
        add_track(repository, file_id)
    model = build_preparation_model(repository, [FILE_ID, OTHER_FILE_ID])
    adapter = BlindAdapter()

    preview = preview_export(repository, model, adapter)
    first, second = run_export(repository, model, adapter).tracks

    assert [track.status for track in preview.tracks] == [
        ExportStatus.FAILED,
        ExportStatus.PLANNED,
    ]
    assert first.status is ExportStatus.FAILED
    assert first.message == REVIEW_ERROR_TEXT
    assert second.status is ExportStatus.EXPORTED
    assert [approved.track.file_id for approved in adapter.written] == [OTHER_FILE_ID]
