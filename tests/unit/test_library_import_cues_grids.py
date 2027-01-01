"""Tests for the cues and the beat grids that a library import stores."""

from __future__ import annotations

import wave
from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import BeatGridSource, BeatGridState, CueKind, CueSource
from infiniteprep.domain.models import BeatGrid, BeatMarker, CuePoint, CueSet
from infiniteprep.services.library_import import (
    FieldConflict,
    ImportedTrack,
    ImporterRegistry,
    LibraryImportRequest,
    LibraryImportResult,
    LibraryImportService,
    SourceLibrary,
    TempoMarker,
)
from infiniteprep.services.library_import.performance_data import (
    MAX_GRID_BEATS,
    expand_tempo_markers,
)

TRACK_SECONDS = 4
HOT_CUE = CuePoint(id="a", position_seconds=1.0, kind=CueKind.HOT, slot=0, name="Drop")
MEMORY_CUE = CuePoint(id="b", position_seconds=2.0)
MARKERS = (TempoMarker(0.5, 120.0, 4, 1),)


class TrackImporter:
    """Return one library that holds the given tracks."""

    format_id = "rekordbox"

    def __init__(self, *tracks: ImportedTrack) -> None:
        """Keep the tracks."""
        self.tracks = tracks

    def read_library(self, source_path: Path) -> SourceLibrary:
        """Return the library."""
        return SourceLibrary("rekordbox", str(source_path), tracks=self.tracks)


@pytest.fixture
def song(tmp_path: Path) -> Path:
    """Return a silent four-second WAV file."""
    path = tmp_path / "song.wav"
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8_000)
        audio.writeframes(bytes(2 * 8_000 * TRACK_SECONDS))
    return path


@pytest.fixture
def repository() -> Repository:
    """Return an empty library."""
    return Repository(DatabaseManager(":memory:"))


def plan_import(
    repository: Repository, song: Path, *tracks: ImportedTrack
) -> tuple[LibraryImportService, LibraryImportResult]:
    """Build the plan of an import, without a commit."""
    registry = ImporterRegistry()
    registry.register(TrackImporter(*tracks))
    service = LibraryImportService(repository, registry)
    request = LibraryImportRequest(song.parent / "library.xml", "rekordbox", song.parent)
    return service, service.build_plan(request)


def run_import(
    repository: Repository, song: Path, *cues: CuePoint, markers: tuple[TempoMarker, ...] = ()
) -> LibraryImportResult:
    """Import one track with the given cues and tempo markers."""
    track = ImportedTrack(str(song), cues=cues, tempo_markers=markers)
    service, result = plan_import(repository, song, track)
    service.commit(result)
    return result


def file_id(repository: Repository) -> str:
    """Return the ID of the only track."""
    (asset,) = repository.list_files()
    return asset.id


def describe(cues: tuple[CuePoint, ...]) -> list[tuple[float, int | None, str | None, CueSource]]:
    """Return the parts of each cue that an import must keep."""
    return [(cue.position_seconds, cue.slot, cue.name, cue.source) for cue in cues]


def test_import_saves_new_cues(repository: Repository, song: Path) -> None:
    """A track without cues gets the imported cues as saved cues."""
    result = run_import(repository, song, HOT_CUE, MEMORY_CUE)

    cues = repository.get_cues(file_id(repository))
    assert describe(cues.saved) == [
        (1.0, 0, "Drop", CueSource.IMPORTED),
        (2.0, None, None, CueSource.IMPORTED),
    ]
    assert cues.candidates == ()
    assert result.conflicts == []


def test_plan_stores_no_cue(repository: Repository, song: Path) -> None:
    """Nothing reaches the library before the commit."""
    plan_import(repository, song, ImportedTrack(str(song), cues=(HOT_CUE,)))

    assert repository.list_files() == []


def test_own_cues_survive_import(repository: Repository, song: Path) -> None:
    """A track with cues keeps them, and the imported cues wait as candidates."""
    run_import(repository, song)
    own = CuePoint(id="own", position_seconds=3.0, kind=CueKind.HOT, slot=0)
    repository.replace_cues(file_id(repository), CueSet(saved=(own,)))

    result = run_import(repository, song, HOT_CUE)

    cues = repository.get_cues(file_id(repository))
    assert cues.saved == (own,)
    assert describe(cues.candidates) == [(1.0, 0, "Drop", CueSource.IMPORTED)]
    assert result.conflicts == [FieldConflict("cues", "1 cue", "1 cue")]


def test_repeated_import_adds_nothing(repository: Repository, song: Path) -> None:
    """A second import of the same library changes no cue and no grid."""
    run_import(repository, song, HOT_CUE, MEMORY_CUE, markers=MARKERS)
    before = repository.get_cues(file_id(repository))

    result = run_import(repository, song, HOT_CUE, MEMORY_CUE, markers=MARKERS)

    assert repository.get_cues(file_id(repository)) == before
    assert result.conflicts == []


def test_waiting_cue_is_not_repeated(repository: Repository, song: Path) -> None:
    """A candidate from an earlier import stays single."""
    run_import(repository, song, MEMORY_CUE)
    run_import(repository, song, HOT_CUE)
    run_import(repository, song, HOT_CUE)

    assert len(repository.get_cues(file_id(repository)).candidates) == 1


def test_cue_added_during_review_survives(repository: Repository, song: Path) -> None:
    """A cue saved between the plan and the commit stays in place."""
    run_import(repository, song)
    service, result = plan_import(repository, song, ImportedTrack(str(song), cues=(HOT_CUE,)))
    own = CuePoint(id="own", position_seconds=3.0)
    repository.replace_cues(file_id(repository), CueSet(saved=(own,)))

    service.commit(result)

    cues = repository.get_cues(file_id(repository))
    assert cues.saved == (own,)
    assert len(cues.candidates) == 1


def test_import_saves_grid(repository: Repository, song: Path) -> None:
    """Tempo markers become single beats up to the end of the track."""
    run_import(repository, song, markers=MARKERS)

    grid = repository.get_beat_grid(file_id(repository))
    assert grid is not None
    assert grid.source is BeatGridSource.IMPORTED
    assert [beat.position_seconds for beat in grid.beats] == [0.5 + n * 0.5 for n in range(7)]
    assert [beat.is_downbeat for beat in grid.beats] == [
        *(True, False, False, False),
        *(True, False, False),
    ]
    assert not grid.unsure


@pytest.mark.parametrize(
    ("source", "is_replaced"),
    [
        (BeatGridSource.ESTIMATED, True),
        (BeatGridSource.ANALYZED, False),
        (BeatGridSource.MANUAL, False),
    ],
)
def test_own_grid_survives_import(
    repository: Repository, song: Path, source: BeatGridSource, is_replaced: bool
) -> None:
    """Only an estimated stand-in gives way. Any other grid stays, and the plan names it."""
    run_import(repository, song)
    own = BeatGrid(file_id(repository), BeatGridState.SAVED, source, (BeatMarker(0.1, True),))
    repository.upsert_beat_grid(own)

    result = run_import(repository, song, markers=MARKERS)

    grid = repository.get_beat_grid(file_id(repository))
    assert grid is not None
    assert (grid.source is BeatGridSource.IMPORTED) is is_replaced
    assert [item.field_name for item in result.conflicts] == ([] if is_replaced else ["beat_grid"])
    assert repository.get_beat_grid(file_id(repository), BeatGridState.DRAFT) is None


def test_failed_commit_stores_nothing(
    repository: Repository, song: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A failure at the grid rolls back the track and its cues."""
    track = ImportedTrack(str(song), cues=(HOT_CUE,), tempo_markers=MARKERS)
    service, result = plan_import(repository, song, track)

    def fail(_grid: BeatGrid) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(repository, "upsert_beat_grid", fail)
    with pytest.raises(RuntimeError, match="disk full"):
        service.commit(result)

    assert repository.list_files() == []


def test_two_entries_share_file(repository: Repository, song: Path) -> None:
    """Two source paths of one file store the cues of the first entry."""
    alias = f"{song.parent}/./song.wav"
    service, result = plan_import(
        repository,
        song,
        ImportedTrack(str(song), cues=(HOT_CUE,)),
        ImportedTrack(alias, cues=(MEMORY_CUE,)),
    )
    service.commit(result)

    assert len(repository.get_cues(file_id(repository)).saved) == 1


def test_grid_out_of_reach_waits(repository: Repository, song: Path) -> None:
    """A grid that starts after the audio ends stays out and appears in the plan."""
    result = run_import(repository, song, markers=(TempoMarker(60.0, 120.0, 4, 1),))

    assert repository.get_beat_grid(file_id(repository)) is None
    assert result.pending_fields == ["beat_grid"]


def expand(*markers: TempoMarker, duration: float = 4.0) -> list[tuple[float, bool]]:
    """Return the rounded beats of the markers."""
    grid = expand_tempo_markers("file", markers, duration)
    assert grid is not None
    return [(round(beat.position_seconds, 3), beat.is_downbeat) for beat in grid.beats]


def test_tempo_change_starts_new_beats() -> None:
    """The second marker takes over, in any source order, with its own beat number."""
    beats = expand(TempoMarker(2.0, 60.0, 4, 4), TempoMarker(0.0, 120.0, 4, 1))

    assert beats == [
        (0.0, True),
        (0.5, False),
        (1.0, False),
        (1.5, False),
        (2.0, False),
        (3.0, True),
    ]


def test_marker_per_beat_repeats_nothing() -> None:
    """A dynamic grid with one marker per beat keeps one beat per marker."""
    markers = [TempoMarker(n * 0.501, 120.0, 4, n % 4 + 1) for n in range(8)]

    assert [beat[0] for beat in expand(*markers)] == [round(n * 0.501, 3) for n in range(8)]


def test_uncertain_grids_are_unsure() -> None:
    """A meter change and a grid without a downbeat both need a check."""
    mixed = (TempoMarker(0.0, 120.0, 4, 1), TempoMarker(2.0, 120.0, 3, 1))
    short = (TempoMarker(3.8, 120.0, 4, 2),)

    for markers in (mixed, short):
        grid = expand_tempo_markers("file", markers, 4.0)
        assert grid is not None
        assert grid.unsure


def test_grid_beats_are_bounded() -> None:
    """A tempo that would fill the memory gives no grid."""
    fast = TempoMarker(0.0, 1e12, 4, 1)

    assert expand_tempo_markers("file", (fast,), 4.0) is None
    assert MAX_GRID_BEATS < 1_000_000


def test_plan_holds_no_expanded_grid(repository: Repository, song: Path) -> None:
    """The plan keeps the short markers, so a large library fits in memory."""
    _service, result = plan_import(
        repository, song, ImportedTrack(str(song), tempo_markers=MARKERS)
    )

    (data,) = result.plan.performance_data
    assert data.tempo_markers == MARKERS
    assert not any(isinstance(value, BeatGrid) for value in vars(data).values())
