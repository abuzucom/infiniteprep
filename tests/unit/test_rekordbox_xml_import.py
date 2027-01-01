"""Tests for a rekordbox XML import through the import service and the dialog lines."""

from __future__ import annotations

import wave
from pathlib import Path

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import HotCueColor
from infiniteprep.services.library_import import (
    LibraryImportRequest,
    LibraryImportService,
    PathMapping,
)
from infiniteprep.ui.library_import_model import format_conflict, list_pending_values

FIXTURE = Path(__file__).parents[1] / "fixtures" / "rekordbox_xml" / "library.xml"


def write_silence(path: Path, seconds: int) -> None:
    """Write a silent mono WAV file."""
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8_000)
        audio.writeframes(bytes(2 * 8_000 * seconds))


def test_fixture_library_imports(tmp_path: Path) -> None:
    """The mapped track gets its fields, and the source file keeps every byte."""
    music = tmp_path / "Music"
    music.mkdir()
    write_silence(music / "Caf\u00e9.wav", seconds=1)
    source_bytes = FIXTURE.read_bytes()
    repository = Repository(DatabaseManager(":memory:"))
    service = LibraryImportService(repository)

    result = service.build_plan(
        LibraryImportRequest(
            source_path=FIXTURE,
            format_id="rekordbox",
            root=music,
            mappings=(PathMapping("C:/Music", str(music)),),
        )
    )
    service.commit(result)

    (asset,) = repository.list_files()
    fields = repository.get_approved_fields_map(asset.id)
    assert fields["title"].approved_value == "Second"
    assert FIXTURE.read_bytes() == source_bytes
    assert result.unresolved_paths == ["/Volumes/Music/First & Last.mp3"]
    assert result.skipped_entries[0].startswith("Shared: ")
    assert "my_tags" in result.pending_fields


def test_xml_cues_reach_library(tmp_path: Path) -> None:
    """A cue and a grid travel from the XML text to the stored rows."""
    write_silence(tmp_path / "song.wav", seconds=3)
    source = tmp_path / "export.xml"
    source.write_text(
        '<DJ_PLAYLISTS><COLLECTION><TRACK Location="file://localhost/M/song.wav">'
        '<TEMPO Inizio="0.5" Bpm="60" Metro="4/4" Battito="1"/>'
        '<POSITION_MARK Name="Drop" Type="0" Start="1.5" Num="2" Red="40" Green="226" Blue="20"/>'
        "</TRACK></COLLECTION></DJ_PLAYLISTS>",
        encoding="utf-8",
    )
    repository = Repository(DatabaseManager(":memory:"))
    service = LibraryImportService(repository)
    mappings = (PathMapping("/M", str(tmp_path)),)

    service.commit(
        service.build_plan(LibraryImportRequest(source, "rekordbox", tmp_path, mappings))
    )

    (asset,) = repository.list_files()
    (cue,) = repository.get_cues(asset.id).saved
    assert (cue.position_seconds, cue.slot, cue.name) == (1.5, 2, "Drop")
    assert cue.color == HotCueColor(22)
    grid = repository.get_beat_grid(asset.id)
    assert grid is not None
    assert [beat.position_seconds for beat in grid.beats] == [0.5, 1.5, 2.5]


def test_pending_lines_group_fields() -> None:
    """One line names each field and counts its tracks."""
    lines = list_pending_values(["comments", "my_tags", "comments", "HotCueAutoLoad"])

    assert lines == ["Comments: 2 tracks", "My Tags: 1 track", "HotCueAutoLoad: 1 track"]


def test_number_fields_have_names() -> None:
    """A number the app could not read shows a plain name."""
    lines = list_pending_values(["bpm", "year", "track_number", "disc_number"])

    assert lines == [
        "BPM: 1 track",
        "Year: 1 track",
        "Track number: 1 track",
        "Disc number: 1 track",
    ]


def test_conflicts_name_data_plainly() -> None:
    """A conflict over cues or a grid shows a plain name."""
    assert format_conflict("beat_grid", "9", "8") == "Beat grid: library has 9, app has 8"
    assert format_conflict("cues", "9", "8") == "Cues: library has 9, app has 8"
