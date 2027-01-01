"""Tests for the rekordbox XML library reader (IMPORT-2)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from infiniteprep.domain.cue_colors import CueColor, HotCueColor
from infiniteprep.domain.enums import CueKind
from infiniteprep.services.library_import import LibraryReadError, production_registry
from infiniteprep.services.library_import.models import ImportedTrack, SourceLibrary, TempoMarker
from infiniteprep.services.library_import.rekordbox_xml_reader import (
    MAX_XML_DEPTH,
    RekordboxXmlImporter,
)

FIXTURE = Path(__file__).parents[1] / "fixtures" / "rekordbox_xml" / "library.xml"
FIRST_PATH = "/Volumes/Music/First & Last.mp3"
SECOND_PATH = "C:/Music/Caf\u00e9.wav"


def read_fixture() -> SourceLibrary:
    """Return the fixture library."""
    return RekordboxXmlImporter().read_library(FIXTURE)


def read_text(folder: Path, text: str) -> SourceLibrary:
    """Return the library held in the given XML text."""
    path = folder / "export.xml"
    path.write_text(text, encoding="utf-8")
    return RekordboxXmlImporter().read_library(path)


def read_track(folder: Path, attributes: str = "", children: str = "") -> ImportedTrack:
    """Return the one track of a library with the given attributes and child elements."""
    library = read_text(
        folder,
        '<DJ_PLAYLISTS Version="1.0.0"><COLLECTION><TRACK TrackID="1" '
        f'Location="file://localhost/Music/a.mp3" {attributes}>{children}</TRACK>'
        "</COLLECTION></DJ_PLAYLISTS>",
    )
    return library.tracks[0]


def pending_payloads(track: ImportedTrack) -> dict[str, dict[str, Any]]:
    """Return the payload of every pending value by field name."""
    return {item.field_name: item.payload for item in track.pending}


def test_reader_serves_rekordbox_format() -> None:
    """The app reads the rekordbox format through this reader."""
    assert isinstance(production_registry().get("rekordbox"), RekordboxXmlImporter)


def test_reader_maps_track_fields() -> None:
    """Every stored field of a track reaches the neutral model."""
    library = read_fixture()

    assert library.source_format == "rekordbox"
    assert library.version == "7.0.4"
    assert [track.source_path for track in library.tracks] == [FIRST_PATH, SECOND_PATH]
    assert {item.field_name: item.value for item in library.tracks[0].values} == {
        "title": "First & Last",
        "artist": "Ana Example",
        "mix_name": "Extended Mix",
        "remixer": "Bo Example",
        "release_title": "Night EP",
        "label": "Example Records",
        "genre": "House",
        "track_number": "3",
        "disc_number": "1",
        "year": "2019",
        "bpm": "128.0",
        "key": "Am",
    }


def test_unset_numbers_stay_out() -> None:
    """A zero means that rekordbox holds no number, so no field carries it."""
    track = read_fixture().tracks[1]

    assert {item.field_name for item in track.values} == {"title", "artist"}
    assert track.pending == ()


def test_reader_keeps_cues() -> None:
    """Hot cues and memory cues keep their position, slot, name, and exact color."""
    cues = read_fixture().tracks[0].cues

    assert [(cue.position_seconds, cue.kind, cue.slot, cue.name, cue.color) for cue in cues] == [
        (60.025, CueKind.HOT, 0, "Drop", HotCueColor(22)),
        (15.025, CueKind.MEMORY, None, None, None),
        (90.025, CueKind.MEMORY, None, "Break", CueColor.RED),
        (95.5, CueKind.HOT, 1, "Odd", None),
    ]


def test_reader_keeps_grid_markers() -> None:
    """Every tempo marker keeps its start, tempo, meter, and beat number."""
    assert read_fixture().tracks[0].tempo_markers == (
        TempoMarker(0.025, 128.0, 4, 1),
        TempoMarker(120.025, 127.5, 4, 3),
    )


def test_reader_reports_unsupported_fields() -> None:
    """Every value the app cannot hold appears in the pending values with its track."""
    payloads = pending_payloads(read_fixture().tracks[0])

    assert set(payloads) == {
        "cue_color",
        "loop",
        "fade_in",
        "my_tags",
        "composer",
        "grouping",
        "date_added",
        "comments",
        "play_count",
        "rating",
        "track_color",
    }
    assert payloads["my_tags"]["tags"] == ["Vocal", "Opener"]
    assert payloads["loop"]["marks"][0]["End"] == "101.9"
    assert all(payload["source_path"] == FIRST_PATH for payload in payloads.values())


def test_reader_reports_unknown_attribute(tmp_path: Path) -> None:
    """An attribute outside the vendor list is reported under its own name."""
    payloads = pending_payloads(read_track(tmp_path, 'HotCueAutoLoad="on"'))

    assert payloads["HotCueAutoLoad"]["value"] == "on"


def test_reader_reports_unknown_key(tmp_path: Path) -> None:
    """A key the app cannot read stays out of the stored fields."""
    track = read_track(tmp_path, 'Tonality="weird"')

    assert track.values == ()
    assert pending_payloads(track)["key"]["value"] == "weird"


@pytest.mark.parametrize(
    "mark",
    [
        '<POSITION_MARK Type="0" Start="nan" Num="0"/>',
        '<POSITION_MARK Type="0" Start="-1" Num="0"/>',
        '<POSITION_MARK Type="0" Start="1_0" Num="0"/>',
        '<POSITION_MARK Type="0" Num="0"/>',
        '<POSITION_MARK Type="0" Start="1" Num="-2"/>',
        f'<POSITION_MARK Type="0" Start="1" Num="{"9" * 5000}"/>',
        '<POSITION_MARK Type="9" Start="1" Num="0"/>',
    ],
)
def test_damaged_cue_is_reported(tmp_path: Path, mark: str) -> None:
    """A cue no player can hold is reported and the track still arrives."""
    payloads = pending_payloads(read_track(tmp_path, children=mark))

    assert set(payloads) == {"unreadable_cue"}


def test_repeated_hot_cue_is_reported(tmp_path: Path) -> None:
    """The first hot cue keeps its slot and the second one is reported."""
    marks = '<POSITION_MARK Type="0" Start="1" Num="0"/><POSITION_MARK Type="0" Start="2" Num="0"/>'
    track = read_track(tmp_path, children=marks)

    assert [cue.position_seconds for cue in track.cues] == [1.0]
    assert set(pending_payloads(track)) == {"unreadable_cue"}


@pytest.mark.parametrize(
    "marker",
    [
        '<TEMPO Inizio="0" Bpm="0" Metro="4/4" Battito="1"/>',
        '<TEMPO Inizio="0" Bpm="66700" Metro="4/4" Battito="1"/>',
        '<TEMPO Inizio="0" Bpm="inf" Metro="4/4" Battito="1"/>',
        '<TEMPO Inizio="0" Bpm="120" Metro="0/4" Battito="1"/>',
        '<TEMPO Inizio="0" Bpm="120" Metro="4/4" Battito="5"/>',
        '<TEMPO Bpm="120" Metro="4/4" Battito="1"/>',
    ],
)
def test_damaged_grid_marker_is_reported(tmp_path: Path, marker: str) -> None:
    """A tempo marker that no grid can use is reported."""
    payloads = pending_payloads(read_track(tmp_path, children=marker))

    assert set(payloads) == {"unreadable_beat_marker"}


def test_reader_keeps_playlist_tree() -> None:
    """Folders, track order, and repeated tracks survive. The ROOT node stays out."""
    library = read_fixture()

    assert [(item.folder_path, item.name) for item in library.playlists] == [
        (("Clubs",), "Friday"),
        ((), "By path"),
    ]
    assert library.playlists[0].track_paths == (SECOND_PATH, FIRST_PATH, SECOND_PATH)
    assert library.playlists[1].track_paths == (SECOND_PATH,)
    assert library.folders == (("Clubs",), ("Clubs", "Empty"))


def test_reader_names_skipped_entries() -> None:
    """A share, a missing location, and a dangling playlist entry are all named."""
    skipped = read_fixture().skipped_entries

    assert len(skipped) == 3
    assert skipped[0].startswith("Shared: ")
    assert "network" in skipped[0]
    assert skipped[1].startswith("Nowhere: ")
    assert skipped[2].startswith("Playlist Friday: 1 ")


@pytest.mark.parametrize(
    "location",
    [
        "file://localhost/Music/a%00.mp3",
        "file://localhost/Music/a%0A.mp3",
        "file://localhost/Music/a%FF.mp3",
        "file://localhost/",
        "file://server/share/a.mp3",
        "https://example.com/a.mp3",
        "a.mp3",
    ],
)
def test_unsafe_location_is_skipped(tmp_path: Path, location: str) -> None:
    """A location that names no local file never becomes a track path."""
    library = read_text(
        tmp_path,
        f'<DJ_PLAYLISTS><COLLECTION><TRACK Name="X" Location="{location}"/></COLLECTION>'
        "</DJ_PLAYLISTS>",
    )

    assert library.tracks == ()
    assert len(library.skipped_entries) == 1


def test_wide_space_stays_in_path(tmp_path: Path) -> None:
    """A Japanese file name with a wide space stays a usable path."""
    library = read_text(
        tmp_path,
        '<DJ_PLAYLISTS><COLLECTION><TRACK Location="file://localhost/M/a%E3%80%80b.mp3"/>'
        "</COLLECTION></DJ_PLAYLISTS>",
    )

    assert library.tracks[0].source_path == "/M/a\u3000b.mp3"


def test_reader_refuses_external_entity(tmp_path: Path) -> None:
    """A file with an external entity is refused and the named file stays unread."""
    secret = tmp_path / "secret.txt"
    secret.write_text("private words", encoding="utf-8")
    text = (
        f'<!DOCTYPE DJ_PLAYLISTS [<!ENTITY leak SYSTEM "{secret.as_uri()}">]>'
        '<DJ_PLAYLISTS><PRODUCT Name="rekordbox"/>&leak;</DJ_PLAYLISTS>'
    )

    with pytest.raises(LibraryReadError, match="DOCTYPE") as raised:
        read_text(tmp_path, text)

    assert "private words" not in str(raised.value)


@pytest.mark.parametrize(
    "doctype",
    [
        '<!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;&a;">]>',
        '<!DOCTYPE x [<!ENTITY % p SYSTEM "http://127.0.0.1/p.dtd"> %p;]>',
        '<!DOCTYPE x SYSTEM "http://127.0.0.1/x.dtd">',
    ],
)
def test_reader_refuses_document_type(tmp_path: Path, doctype: str) -> None:
    """Entity expansion, a parameter entity, and an external DTD are all refused."""
    with pytest.raises(LibraryReadError, match="DOCTYPE"):
        read_text(tmp_path, f"{doctype}<DJ_PLAYLISTS/>")


@pytest.mark.parametrize("text", ["", "<DJ_PLAYLISTS>", "<NML/>", "SQLite format 3", "<a>&b;</a>"])
def test_reader_refuses_other_files(tmp_path: Path, text: str) -> None:
    """A damaged file and a file of another format raise the documented error."""
    with pytest.raises(LibraryReadError):
        read_text(tmp_path, text)


def test_database_error_names_export(tmp_path: Path) -> None:
    """The rekordbox database leads to the XML export step."""
    path = tmp_path / "master.db"
    path.write_bytes(b"\x01\x02 encrypted")

    with pytest.raises(LibraryReadError, match="Export Collection in xml format"):
        RekordboxXmlImporter().read_library(path)


def test_reader_bounds_depth(tmp_path: Path) -> None:
    """A file nested past the limit is refused."""
    levels = MAX_XML_DEPTH + 1
    text = "<DJ_PLAYLISTS>" + "<NODE>" * levels + "</NODE>" * levels + "</DJ_PLAYLISTS>"

    with pytest.raises(LibraryReadError, match="nested"):
        read_text(tmp_path, text)


def test_reader_bounds_file_size(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file over the size limit is refused before the parser sees it."""
    module = "infiniteprep.services.library_import.rekordbox_xml_reader"
    monkeypatch.setattr(f"{module}.MAX_XML_BYTES", 1024 * 1024)

    with pytest.raises(LibraryReadError, match="larger than 1 MB"):
        read_text(tmp_path, "<DJ_PLAYLISTS>" + " " * 1024 * 1024 + "</DJ_PLAYLISTS>")


def test_reader_bounds_element_count(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A file with too many elements is refused."""
    module = "infiniteprep.services.library_import.rekordbox_xml_reader"
    monkeypatch.setattr(f"{module}.MAX_XML_ELEMENTS", 2)

    with pytest.raises(LibraryReadError, match="elements"):
        read_text(tmp_path, "<DJ_PLAYLISTS><COLLECTION/><PLAYLISTS/></DJ_PLAYLISTS>")


def test_reader_refuses_missing_file(tmp_path: Path) -> None:
    """A missing file and a folder raise the documented error."""
    for path in (tmp_path / "gone.xml", tmp_path):
        with pytest.raises(LibraryReadError):
            RekordboxXmlImporter().read_library(path)


def test_reader_refuses_link(tmp_path: Path) -> None:
    """A link is refused, because the DJ chose another file."""
    link = tmp_path / "rekordbox.xml"
    try:
        link.symlink_to(FIXTURE)
    except OSError:
        pytest.skip("This account cannot create a symbolic link.")

    with pytest.raises(LibraryReadError):
        RekordboxXmlImporter().read_library(link)
