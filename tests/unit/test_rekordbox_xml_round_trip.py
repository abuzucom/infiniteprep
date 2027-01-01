"""The rekordbox import reads back what the rekordbox export wrote (EXPORT-2, IMPORT-2)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from infiniteprep.domain.enums import CueKind, CueSource
from infiniteprep.domain.models import CuePoint
from infiniteprep.services.export.adapter import ApprovedTrack
from infiniteprep.services.export.rekordbox_xml import RekordboxXmlAdapter
from infiniteprep.services.library_import.rekordbox_xml_reader import RekordboxXmlImporter
from tests.fixtures.rekordbox_tracks import EXPORTED_TRACKS, FULL_TRACK


def describe_mark(cue: CuePoint) -> tuple[object, ...]:
    """Return the parts of a cue that the file carries."""
    color = cue.color if cue.kind is CueKind.HOT else None
    return round(cue.position_seconds, 3), cue.kind, cue.slot, cue.name, color


def test_import_reads_exported_tracks(tmp_path: Path) -> None:
    """Paths, fields, cues, and tempo markers of the full track come back."""
    destination = tmp_path / "out.xml"
    # The import refuses a network share, because a lookup can reach another computer.
    tracks = [track for track in EXPORTED_TRACKS if track.file_id != "share"]
    list(
        RekordboxXmlAdapter(destination).write(
            [ApprovedTrack(track, frozenset()) for track in tracks]
        )
    )

    library = RekordboxXmlImporter().read_library(destination)

    assert library.skipped_entries == ()
    assert [track.source_path for track in library.tracks] == [
        track.path.replace("\\", "/") for track in tracks
    ]
    full = library.tracks[0]
    assert {value.field_name: value.value for value in full.values} == {
        "title": FULL_TRACK.fields["title"],
        "artist": FULL_TRACK.fields["artist"],
        "mix_name": "Extended Mix",
        "remixer": "Bo Example",
        "release_title": "Night EP",
        "label": "Example Records",
        "genre": "House",
        "track_number": "3",
        "disc_number": "1",
        "year": "2024",
        "bpm": "128.0",
        "key": "Am",
    }
    assert sorted(map(describe_mark, full.cues), key=str) == sorted(
        map(describe_mark, FULL_TRACK.cues), key=str
    )
    (marker,) = full.tempo_markers
    assert (marker.bpm, marker.beats_per_bar) == (128.0, 4)
    assert all(replace(cue, source=CueSource.IMPORTED) == cue for cue in full.cues)
