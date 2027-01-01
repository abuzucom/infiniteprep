"""Tests for the reports about damaged parts of a rekordbox XML library."""

from __future__ import annotations

from pathlib import Path

import pytest

from infiniteprep.services.library_import.models import SourceLibrary
from infiniteprep.services.library_import.rekordbox_xml_reader import RekordboxXmlImporter

LAST_PAD = 25


def read_text(folder: Path, body: str) -> SourceLibrary:
    """Return the library that holds the given elements."""
    path = folder / "export.xml"
    path.write_text(f"<DJ_PLAYLISTS>{body}</DJ_PLAYLISTS>", encoding="utf-8")
    return RekordboxXmlImporter().read_library(path)


@pytest.mark.parametrize(("number", "is_kept"), [(LAST_PAD, True), (LAST_PAD + 1, False)])
def test_hot_cue_number_is_bounded(tmp_path: Path, number: int, is_kept: bool) -> None:
    """A hot cue past the last pad letter is reported and not stored."""
    library = read_text(
        tmp_path,
        '<COLLECTION><TRACK Location="file://localhost/M/a.mp3">'
        f'<POSITION_MARK Type="0" Start="1" Num="{number}"/></TRACK></COLLECTION>',
    )

    (track,) = library.tracks
    assert bool(track.cues) is is_kept
    assert [item.field_name for item in track.pending] == ([] if is_kept else ["unreadable_cue"])


@pytest.mark.parametrize(
    "body",
    [
        '<OTHER><TRACK Name="Lost" Location="file://localhost/M/a.mp3"/></OTHER>',
        '<TRACK Name="Lost"/>',
        '<PLAYLISTS><NODE Type="0" Name="ROOT"><TRACK Name="Lost"/></NODE></PLAYLISTS>',
    ],
)
def test_misplaced_track_is_named(tmp_path: Path, body: str) -> None:
    """A track outside the collection and outside a playlist is named."""
    library = read_text(tmp_path, body)

    assert library.tracks == ()
    assert len(library.skipped_entries) == 1
    assert library.skipped_entries[0].startswith("Lost: ")
