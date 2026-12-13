"""Tests that date parsing reads ASCII digits only.

Python int() accepts every Unicode decimal digit. A date pattern that does the same lets
those characters reach v2.3 date frames and stored release years.
"""

from __future__ import annotations

from typing import Any

from infiniteprep.adapters.catalog.itunes import ItunesSearchAdapter, RequestLimiter
from infiniteprep.adapters.metadata_io.id3v2 import v23_date_text
from infiniteprep.domain.ports import MetadataSearchQuery
from tests.fixtures.id3v2_render import render_v24_timestamp
from tests.fixtures.memory_repository import build_memory_repository

# Code point of ARABIC-INDIC DIGIT ZERO. The nine digits after it follow in order.
ARABIC_INDIC_ZERO = 0x0660


def _arabic_indic(text: str) -> str:
    """Return text with every ASCII digit replaced by its Arabic-Indic digit."""
    return "".join(chr(ARABIC_INDIC_ZERO + int(char)) if char.isdigit() else char for char in text)


ARABIC_INDIC_DATE = _arabic_indic("2021-05-14")
# Only the year uses Arabic-Indic digits.
ARABIC_INDIC_RELEASE = _arabic_indic("1998") + "-06-01T07:00:00Z"
QUERY = MetadataSearchQuery(artist="Deep Dish", title="The Dream")


def _itunes_year(release_date: str) -> str | None:
    """Return the year the iTunes adapter reads from one row with release_date."""
    payload: dict[str, Any] = {
        "resultCount": 1,
        "results": [
            {
                "trackId": 123456789,
                "artistName": "Deep Dish",
                "trackName": "The Dream",
                "releaseDate": release_date,
            }
        ],
    }
    adapter = ItunesSearchAdapter(
        build_memory_repository(),
        http_get_json=lambda _url, _params: payload,
        limiter=RequestLimiter(0.0),
    )
    return adapter.search(QUERY, file_id="file-one")[0].release_details.year


def test_tdrc_rejects_other_digits() -> None:
    """A timestamp in other digits matches no date form, so the TDRC frame stays."""
    assert render_v24_timestamp(ARABIC_INDIC_DATE) == {"TDRC": [ARABIC_INDIC_DATE]}


def test_v23_text_keeps_other_digits() -> None:
    """Text in other digits is no v2.4 timestamp and returns unchanged."""
    assert v23_date_text(ARABIC_INDIC_DATE) == ARABIC_INDIC_DATE


def test_itunes_year_rejects_other_digits() -> None:
    """A release date in other digits yields no year."""
    assert _itunes_year(ARABIC_INDIC_RELEASE) is None


def test_itunes_year_reads_ascii_digits() -> None:
    """A release date in ASCII digits still yields its year."""
    assert _itunes_year("1998-06-01T07:00:00Z") == "1998"
