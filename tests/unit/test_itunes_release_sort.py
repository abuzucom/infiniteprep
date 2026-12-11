"""Tests for how the iTunes adapter picks among rows with equal scores.

The earliest release instant wins. A row without a readable date ranks last.
"""

from __future__ import annotations

from typing import Any

from infiniteprep.adapters.catalog.itunes import ItunesSearchAdapter, RequestLimiter
from infiniteprep.domain.ports import MetadataSearchQuery
from tests.fixtures.memory_repository import build_memory_repository

QUERY = MetadataSearchQuery(artist="Deep Dish", title="The Dream")
# As text this sorts first. As an instant it falls on 1994-06-14 at 04:00 UTC.
WESTERN_OFFSET_DATE = "1994-06-13T23:00:00-05:00"
EARLIER_UTC_DATE = "1994-06-14T02:00:00Z"


def _row(track_id: int, release_date: str) -> dict[str, Any]:
    """Build one iTunes row that matches QUERY exactly."""
    return {
        "trackId": track_id,
        "artistName": "Deep Dish",
        "trackName": "The Dream",
        "releaseDate": release_date,
    }


def _picked_track(rows: list[dict[str, Any]]) -> str:
    """Return the track id the adapter selects from rows."""
    payload = {"resultCount": len(rows), "results": rows}
    adapter = ItunesSearchAdapter(
        build_memory_repository(),
        http_get_json=lambda _url, _params: payload,
        limiter=RequestLimiter(0.0),
    )
    return adapter.search(QUERY, file_id="file-one")[0].provider_entity_id


def test_itunes_pick_earliest_instant() -> None:
    """Rows with different offsets compare by instant, not by text."""
    rows = [_row(1, WESTERN_OFFSET_DATE), _row(2, EARLIER_UTC_DATE)]

    assert _picked_track(rows) == "2"


def test_itunes_unreadable_date_ranks_last() -> None:
    """A date that does not parse loses to a readable date, whatever its text."""
    rows = [_row(1, "0000-bad"), _row(2, EARLIER_UTC_DATE)]

    assert _picked_track(rows) == "2"


def test_itunes_undated_rows_fall_back() -> None:
    """Without any readable date the lowest track id wins."""
    rows = [_row(2, ""), _row(1, "")]

    assert _picked_track(rows) == "1"
