"""The rekordbox XML export writes reviewed data and reports the rest (EXPORT-2, D125, D205)."""

from __future__ import annotations

import os
import stat
from itertools import pairwise
from pathlib import Path
from xml.etree import ElementTree
from xml.parsers import expat

import pytest

from infiniteprep import __version__
from infiniteprep.domain.enums import FieldName
from infiniteprep.services.export.adapter import ApprovedTrack
from infiniteprep.services.export.preparation import (
    Omission,
    OmissionReason,
    PreparationModel,
    PreparedTrack,
)
from infiniteprep.services.export.rekordbox_track import (
    NO_DURATION_TEXT,
    UNSUPPORTED_FORMAT_TEXT,
    UNUSABLE_PATH_TEXT,
    build_location,
    convert_track,
)
from infiniteprep.services.export.rekordbox_xml import RekordboxXmlAdapter, render_collection
from infiniteprep.services.export.report import ExportStatus
from infiniteprep.services.export.runner import preview_export, run_export
from tests.fixtures.memory_repository import build_memory_repository
from tests.fixtures.rekordbox_tracks import (
    EXPORTED_TRACKS,
    FULL_TRACK,
    SKIPPED_TRACKS,
    make_grid,
    make_track,
)

MAX_BEAT_ERROR_SECONDS = 0.0011
GRID_TRACKS = [track for track in EXPORTED_TRACKS if track.grid and len(track.grid.beats) > 1]


def parse_xml(content: bytes) -> ElementTree.Element:
    """Return the root element of a file."""
    builder = ElementTree.TreeBuilder()
    parser = expat.ParserCreate()
    parser.StartElementHandler = builder.start
    parser.EndElementHandler = builder.end
    parser.Parse(content, True)
    return builder.close()


def read_tracks(content: bytes) -> dict[str, ElementTree.Element]:
    """Return the TRACK elements of a file by location."""
    collection = parse_xml(content).find("COLLECTION")
    assert collection is not None
    return {element.attrib["Location"]: element for element in collection}


def read_one(track: PreparedTrack) -> ElementTree.Element:
    """Return the TRACK element of one exported track."""
    (element,) = read_tracks(render_collection([track])).values()
    return element


def list_unsupported(track: PreparedTrack) -> list[tuple[str, str]]:
    """Return the field and the source value of each value that stays out."""
    omissions = convert_track(track).omissions
    assert all(item.reason is OmissionReason.UNSUPPORTED for item in omissions)
    return [(item.field_name, item.source_value) for item in omissions]


def place_beats(element: ElementTree.Element, last: float) -> list[tuple[float, int]]:
    """Return the time and bar place of each beat that the TEMPO elements describe."""
    rows = [
        (float(row.attrib["Inizio"]), float(row.attrib["Bpm"]), int(row.attrib["Battito"]))
        for row in element.iter("TEMPO")
    ]
    meter = int(next(element.iter("TEMPO")).attrib["Metro"].split("/")[0])
    beats = []
    for (start, bpm, place), (end, _bpm, _place) in pairwise([*rows, (last + 0.01, 0, 0)]):
        # A player fills the stretch up to the next entry, half a beat short of it.
        count = round((end - start) * bpm / 60) or 1
        beats.extend(
            (start + number * 60 / bpm, (place - 1 + number) % meter + 1) for number in range(count)
        )
    if beats and last - beats[-1][0] > MAX_BEAT_ERROR_SECONDS:
        start, bpm, place = rows[-1]
        number = round((last - start) * bpm / 60)
        beats.append((start + number * 60 / bpm, (place - 1 + number) % meter + 1))
    return beats


def test_full_track_fields_match() -> None:
    """Every field with a place in the format arrives under its attribute."""
    attributes = dict(read_one(FULL_TRACK).attrib)

    assert attributes == {
        "TrackID": "1",
        "Name": FULL_TRACK.fields[FieldName.TITLE],
        "Artist": FULL_TRACK.fields[FieldName.ARTIST],
        "Mix": "Extended Mix",
        "Remixer": "Bo Example",
        "Album": "Night EP",
        "Label": "Example Records",
        "Genre": "House",
        "TrackNumber": "3",
        "DiscNumber": "1",
        "Year": "2024",
        "AverageBpm": "128.00",
        "Tonality": "Am",
        "Kind": "MP3 File",
        "TotalTime": "300",
        "Location": "file://localhost/music/Bj%C3%B6rk/100%25%20%231%20%26%20co%3F.mp3",
    }


def test_full_track_omissions_listed() -> None:
    """The report names every value of the full track without a place."""
    assert list_unsupported(FULL_TRACK) == [
        ("catalog_number", "EX001"),
        ("track_number", "3/12 (rekordbox gets 3)"),
        ("vinyl_position", "A1"),
        ("style", "Deep House"),
        ("year", "2024-05-01 (rekordbox gets 2024)"),
        ("acoustid_id", "acoustid"),
        ("mb_recording_id", "recording"),
        ("mb_release_id", "release"),
        ("discogs_release_id", "discogs"),
        ("cue_color", "Memory cue at 0:01.500 (pink)"),
    ]


def test_cues_keep_slot_color() -> None:
    """A hot cue keeps its slot and shade. A memory cue has neither."""
    marks = [dict(mark.attrib) for mark in read_one(FULL_TRACK).iter("POSITION_MARK")]

    assert marks == [
        {"Name": "Intro", "Type": "0", "Start": "0.500", "Num": "-1"},
        {"Name": "", "Type": "0", "Start": "1.500", "Num": "-1"},
        {
            "Name": "Start",
            "Type": "0",
            "Start": "0.500",
            "Num": "0",
            "Red": "0",
            "Green": "224",
            "Blue": "255",
        },
        {"Name": "", "Type": "0", "Start": "32.000", "Num": "1"},
        {
            "Name": "Drop",
            "Type": "0",
            "Start": "64.250",
            "Num": "7",
            "Red": "100",
            "Green": "115",
            "Blue": "255",
        },
    ]


@pytest.mark.parametrize("track", GRID_TRACKS, ids=lambda track: track.file_id)
def test_grid_places_every_beat(track: PreparedTrack) -> None:
    """Each beat lands within a millisecond, and no beat appears or disappears."""
    assert track.grid is not None
    beats = track.grid.beats
    placed = place_beats(read_one(track), beats[-1].position_seconds)

    assert len(placed) == len(beats)
    for beat, (seconds, place) in zip(beats, placed, strict=True):
        assert seconds == pytest.approx(beat.position_seconds, abs=MAX_BEAT_ERROR_SECONDS)
        if beat.is_downbeat:
            assert place == 1


def test_steady_grid_needs_one() -> None:
    """A steady tempo with two decimals takes one entry."""
    (tempo,) = read_one(FULL_TRACK).iter("TEMPO")

    assert tempo.attrib == {"Inizio": "0.500", "Bpm": "128.00", "Metro": "4/4", "Battito": "1"}


def test_tempo_change_starts_entry() -> None:
    """The second tempo starts at the beat where it changes."""
    track = make_track("change", grid=make_grid([(0.1, 120, 64), (32.1, 90, 64)]))
    rows = [(row.attrib["Inizio"], row.attrib["Bpm"]) for row in read_one(track).iter("TEMPO")]

    assert rows == [("0.100", "120.00"), ("32.100", "90.00")]


def test_single_beat_uses_bpm() -> None:
    """One beat takes the approved tempo. Without one the grid stays out."""
    grid = make_grid([(0.2, 100, 1)])
    with_tempo = make_track("one", fields={FieldName.BPM: "124.5"}, grid=grid)
    without = make_track("one", grid=grid)

    (tempo,) = read_one(with_tempo).iter("TEMPO")
    assert tempo.attrib["Bpm"] == "124.50"
    assert not list(read_one(without).iter("TEMPO"))
    assert list_unsupported(without) == [("beat_grid", "1 beat, 4 per bar")]


@pytest.mark.parametrize(
    ("path", "location"),
    [
        ("/Volumes/Music/a b.mp3", "file://localhost/Volumes/Music/a%20b.mp3"),
        ("C:\\Music\\a+b.mp3", "file://localhost/C:/Music/a%2Bb.mp3"),
        ("\\\\server\\music\\a.mp3", "file://localhost//server/music/a.mp3"),
        ("/music/a\\b:c.mp3", "file://localhost/music/a%5Cb%3Ac.mp3"),
    ],
)
def test_location_encodes_path(path: str, location: str) -> None:
    """Mac, Windows, share, and odd paths each get one address."""
    assert build_location(path) == location


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "far-slots",
            [("cue", "Hot cue I at 0:01.000, Ninth"), ("cue", "Hot cue 100 at 0:02.000")],
        ),
        (
            "control-characters",
            [("title", "2 unreadable characters"), ("cue_name", "1 unreadable character")],
        ),
        (
            "odd-numbers",
            [("track_number", "A1"), ("disc_number", "0"), ("year", "late 90s"), ("bpm", "fast")],
        ),
        ("no-fields", []),
    ],
)
def test_unusable_values_are_reported(name: str, expected: list[tuple[str, str]]) -> None:
    """A value that rekordbox cannot hold reaches the report."""
    track = next(track for track in EXPORTED_TRACKS if track.file_id == name)

    assert list_unsupported(track) == expected


def test_text_survives_escape() -> None:
    """A line break and an unknown key arrive unchanged. Unreadable characters go."""
    tracks = {track.file_id: track for track in EXPORTED_TRACKS}

    control = read_one(tracks["control-characters"]).attrib
    assert (control["Name"], control["Artist"]) == ("badname", "line\nbreak")
    assert read_one(tracks["odd-numbers"]).attrib["Tonality"] == "atonal"


@pytest.mark.parametrize(
    ("text", "expected"), [("128", "128.00"), ("127.996", "127.996"), ("099.5", "99.50")]
)
def test_bpm_keeps_decimals(text: str, expected: str) -> None:
    """A tempo keeps every approved decimal."""
    track = make_track("bpm", fields={FieldName.BPM: text})

    assert read_one(track).attrib["AverageBpm"] == expected


def test_file_names_the_app() -> None:
    """The header names the app, and the required playlist part is present."""
    content = render_collection(EXPORTED_TRACKS)
    root = parse_xml(content)

    assert content.startswith(b"<?xml version='1.0' encoding='UTF-8'?>")
    product, collection, playlists = root
    assert product.attrib == {"Name": "InfinitePrep", "Version": __version__, "Company": ""}
    assert collection.attrib == {"Entries": str(len(EXPORTED_TRACKS))}
    assert [element.attrib["TrackID"] for element in collection] == [
        str(number) for number in range(1, len(EXPORTED_TRACKS) + 1)
    ]
    assert [node.attrib for node in playlists] == [{"Type": "0", "Name": "ROOT", "Count": "0"}]


def test_report_lists_every_omission(tmp_path: Path) -> None:
    """The preview and the final report carry the same omissions, held back values included."""
    repository = build_memory_repository()
    model = PreparationModel((*EXPORTED_TRACKS, *SKIPPED_TRACKS))
    adapter = RekordboxXmlAdapter(tmp_path / "out.xml")

    preview = preview_export(repository, model, adapter)
    assert not (tmp_path / "out.xml").exists()
    report = run_export(repository, model, adapter)

    assert [item.omissions for item in report.tracks] == [item.omissions for item in preview.tracks]
    for track, item in zip(EXPORTED_TRACKS, report.tracks, strict=False):
        expected: tuple[Omission, ...] = (*track.held_back, *convert_track(track).omissions)
        assert item.omissions == expected
        status = ExportStatus.EXPORTED_WITH_OMISSIONS if expected else ExportStatus.EXPORTED
        assert item.status is status
    assert len(read_tracks((tmp_path / "out.xml").read_bytes())) == len(EXPORTED_TRACKS)


def test_unusable_tracks_are_skipped(tmp_path: Path) -> None:
    """The preview already gives each reason. The old file stays without a usable track."""
    destination = tmp_path / "out.xml"
    destination.write_bytes(b"old")
    repository = build_memory_repository()
    model = PreparationModel(SKIPPED_TRACKS)
    adapter = RekordboxXmlAdapter(destination)

    for report in (
        preview_export(repository, model, adapter),
        run_export(repository, model, adapter),
    ):
        assert {track.status for track in report.tracks} == {ExportStatus.SKIPPED}
        assert [track.message for track in report.tracks] == [
            NO_DURATION_TEXT,
            UNUSABLE_PATH_TEXT,
            UNUSABLE_PATH_TEXT,
            UNSUPPORTED_FORMAT_TEXT,
        ]
    assert destination.read_bytes() == b"old"


def test_failed_write_keeps_old(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A write that fails partway leaves the earlier file and no part file."""
    destination = tmp_path / "out.xml"
    destination.write_bytes(b"old")

    def fail(_descriptor: int) -> None:
        raise OSError("disk")

    monkeypatch.setattr(os, "fsync", fail)
    report = run_export(
        build_memory_repository(),
        PreparationModel((FULL_TRACK,)),
        RekordboxXmlAdapter(destination),
    )

    assert report.tracks[0].status is ExportStatus.FAILED
    assert destination.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [destination]


@pytest.mark.skipif(os.name == "nt", reason="Windows needs a privilege for a link")
def test_link_destination_is_refused(tmp_path: Path) -> None:
    """A link never leads the export to another file."""
    target = tmp_path / "library.xml"
    target.write_bytes(b"library")
    link = tmp_path / "out.xml"
    link.symlink_to(target)

    with pytest.raises(OSError, match="symbolic link"):
        list(RekordboxXmlAdapter(link).write([ApprovedTrack(FULL_TRACK, frozenset())]))
    assert target.read_bytes() == b"library"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no mode bits")
def test_file_stays_private(tmp_path: Path) -> None:
    """The file holds private paths, so only its owner reads it."""
    destination = tmp_path / "out.xml"
    list(RekordboxXmlAdapter(destination).write([ApprovedTrack(FULL_TRACK, frozenset())]))

    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
