"""The report and the log say enough after a defect or a partial result (#148)."""

from __future__ import annotations

import logging
from collections.abc import Iterator, Sequence

import pytest

from infiniteprep.domain.enums import BeatGridSource, BeatGridState
from infiniteprep.domain.export_mappings import ExporterKey
from infiniteprep.domain.models import BeatGrid, BeatMarker
from infiniteprep.services.export.adapter import ApprovedTrack, TrackOutcome, TrackReview
from infiniteprep.services.export.preparation import (
    GRID_FIELD,
    Omission,
    OmissionReason,
    PreparedTrack,
    build_preparation_model,
)
from infiniteprep.services.export.report import DestinationReport, ExportStatus, TrackReport
from infiniteprep.services.export.runner import NO_OUTCOME_TEXT, run_export
from infiniteprep.ui.export_report_model import NO_REASON_TEXT, track_message
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.fake_export_adapter import FakeExportAdapter
from tests.fixtures.memory_repository import build_memory_repository

UNSURE_GRID = BeatGrid(
    FILE_ID,
    BeatGridState.SAVED,
    BeatGridSource.ANALYZED,
    (BeatMarker(0.5), BeatMarker(1.0)),
    unsure=True,
)


class DefectiveAdapter(FakeExportAdapter):
    """Hold a programming error in the write."""

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterator[TrackOutcome]:
        """Read a missing key."""
        raise KeyError("no such field")


class SilentAdapter(FakeExportAdapter):
    """Write without any outcome."""

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterator[TrackOutcome]:
        """Yield nothing."""
        return iter(())


class SteadyGridAdapter(FakeExportAdapter):
    """Export the grid and leave out its tempo changes."""

    def review_track(self, track: PreparedTrack) -> TrackReview:
        """Report a part of the grid."""
        part = Omission(GRID_FIELD, OmissionReason.UNSUPPORTED, "1 tempo change")
        return TrackReview(omissions=(part,))


def export_one_track(adapter: FakeExportAdapter) -> DestinationReport:
    """Export one track with an unsure grid."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    repository.upsert_beat_grid(UNSURE_GRID)
    return run_export(repository, build_preparation_model(repository, [FILE_ID]), adapter)


def test_adapter_defect_logs_traceback(caplog: pytest.LogCaptureFixture) -> None:
    """The log names the line of a defect, so a maintainer can find it."""
    with caplog.at_level(logging.ERROR):
        export_one_track(DefectiveAdapter())

    (record,) = caplog.records
    assert record.exc_info is not None
    assert record.exc_info[0] is KeyError


def test_missing_outcome_warns_dj() -> None:
    """The report does not claim that nothing arrived, and it asks for a check."""
    (track,) = export_one_track(SilentAdapter()).tracks

    assert track.status is ExportStatus.FAILED
    assert track.message == NO_OUTCOME_TEXT
    assert "may be incomplete" in NO_OUTCOME_TEXT


def test_partial_grid_keeps_mark() -> None:
    """An unsure grid that arrives in part keeps its mark."""
    (track,) = export_one_track(SteadyGridAdapter()).tracks

    assert track.unsure_grid == "2 beats, 4 per bar"
    assert [item.source_value for item in track.omissions] == ["1 tempo change"]


@pytest.mark.parametrize("status", [ExportStatus.SKIPPED, ExportStatus.FAILED])
def test_missing_reason_is_stated(status: ExportStatus) -> None:
    """A skipped or failed track never shows an empty line."""
    report = DestinationReport(
        ExporterKey("fake", "1.0", "fake"), "Fake DJ", (TrackReport("1", "/a.wav", status),)
    )

    assert track_message(report.tracks[0]) == NO_REASON_TEXT
