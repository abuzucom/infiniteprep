"""No path from an adapter error reaches the report. A path error leaves it out of the log too."""

from __future__ import annotations

import errno
import logging
import os
from collections.abc import Iterator, Sequence

import pytest

from infiniteprep.services.export.adapter import ApprovedTrack, TrackOutcome, TrackReview
from infiniteprep.services.export.preparation import PreparedTrack, build_preparation_model
from infiniteprep.services.export.runner import run_export
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.fake_export_adapter import FakeExportAdapter
from tests.fixtures.memory_repository import build_memory_repository

PRIVATE_PATH = "/private/path"


class FailingAdapter(FakeExportAdapter):
    """Raise one error in the review or in the write."""

    def __init__(self, error: OSError, *, in_review: bool) -> None:
        """Keep the error and its place."""
        super().__init__()
        self._error = error
        self._in_review = in_review

    def review_track(self, track: PreparedTrack) -> TrackReview:
        """Raise in the review when asked."""
        if self._in_review:
            raise self._error
        return super().review_track(track)

    def write(self, tracks: Sequence[ApprovedTrack]) -> Iterator[TrackOutcome]:
        """Raise in the write."""
        raise self._error


@pytest.mark.parametrize("in_review", [True, False])
@pytest.mark.parametrize(
    "error",
    [OSError(f"cannot write {PRIVATE_PATH}"), OSError(5, "Input/output error", PRIVATE_PATH)],
)
def test_error_path_stays_private(
    caplog: pytest.LogCaptureFixture, error: OSError, in_review: bool
) -> None:
    """Neither the report nor the log shows the path of a file error."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    model = build_preparation_model(repository, [FILE_ID])

    with caplog.at_level(logging.WARNING):
        (track,) = run_export(repository, model, FailingAdapter(error, in_review=in_review)).tracks

    assert track.message
    assert PRIVATE_PATH not in track.message
    assert "OSError" in caplog.text
    assert PRIVATE_PATH not in caplog.text


def test_empty_reason_reads_cleanly() -> None:
    """An error without any text still gives a full sentence."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    model = build_preparation_model(repository, [FILE_ID])

    (track,) = run_export(repository, model, FailingAdapter(OSError(), in_review=False)).tracks

    assert "stopped: ." not in track.message


def test_numbered_error_hides_text() -> None:
    """The text of a numbered error can hold a path. The report uses the number."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    model = build_preparation_model(repository, [FILE_ID])
    error = OSError(errno.EIO, f"cannot write {PRIVATE_PATH}")

    (track,) = run_export(repository, model, FailingAdapter(error, in_review=False)).tracks

    assert PRIVATE_PATH not in track.message
    assert os.strerror(errno.EIO) in track.message
