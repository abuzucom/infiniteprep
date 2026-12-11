"""Tests for last-modified times the import dialog cannot show as a date."""

from __future__ import annotations

import pytest

from infiniteprep.ui.library_import_model import VERSION_UNKNOWN_TEXT, format_timestamp

FAR_FUTURE_SECONDS = 1e20
FAR_PAST_SECONDS = -1e20


@pytest.mark.parametrize(
    "timestamp", [FAR_FUTURE_SECONDS, FAR_PAST_SECONDS, float("inf"), float("nan")]
)
def test_format_timestamp_out_of_range(timestamp: float) -> None:
    """A file time outside the calendar range shows the unknown text and raises nothing."""
    assert format_timestamp(timestamp) == VERSION_UNKNOWN_TEXT


def test_format_timestamp_keeps_valid_time() -> None:
    """A file time inside the range still shows a date."""
    assert format_timestamp(0.0) != VERSION_UNKNOWN_TEXT
