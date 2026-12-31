"""Destination reports list each omission, its source value, and the audio state (D100 to D102)."""

from __future__ import annotations

import errno
import os
from dataclasses import replace

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import HotCueColor
from infiniteprep.domain.enums import BeatGridSource, BeatGridState, CueKind
from infiniteprep.domain.models import BeatGrid, BeatMarker, CuePoint, CueSet
from infiniteprep.services.export.adapter import TrackResult
from infiniteprep.services.export.preparation import (
    OmissionReason,
    PreparationModel,
    build_preparation_model,
)
from infiniteprep.services.export.report import ExportStatus, list_unapproved_mappings
from infiniteprep.services.export.runner import preview_export, run_export
from tests.fixtures.fake_edit_feature import FILE_ID, OTHER_FILE_ID, add_track
from tests.fixtures.fake_export_adapter import (
    COLOR_FIELD,
    CUE_FIELD,
    FAKE_KEY,
    FAKE_NAME,
    FakeExportAdapter,
    map_color,
)
from tests.fixtures.memory_repository import build_memory_repository

SHADE = HotCueColor(9)
COLORED_CUE = CuePoint("hot", 8.0, kind=CueKind.HOT, slot=0, color=SHADE)
PLAIN_CUE = CuePoint("plain", 8.0, kind=CueKind.HOT, slot=0)
MEMORY_CUE = CuePoint("memory", 1.5, name="Intro")


@pytest.fixture
def repo() -> Repository:
    """Return two tracks. The first has a colored hot cue and a memory cue."""
    repository = build_memory_repository()
    for file_id in (FILE_ID, OTHER_FILE_ID):
        add_track(repository, file_id)
    repository.replace_cues(FILE_ID, CueSet(saved=(COLORED_CUE, MEMORY_CUE)))
    repository.replace_cues(OTHER_FILE_ID, CueSet(saved=(PLAIN_CUE,)))
    return repository


@pytest.fixture
def model(repo: Repository) -> PreparationModel:
    """Return the preparation model of both tracks."""
    return build_preparation_model(repo, [FILE_ID, OTHER_FILE_ID])


def test_report_lists_every_omission(repo: Repository, model: PreparationModel) -> None:
    """Each omission holds its field, reason, and source value beside the destination."""
    report = run_export(repo, model, FakeExportAdapter())

    assert report.destination_name == FAKE_NAME
    assert report.key == FAKE_KEY
    first, second = report.tracks
    assert [(item.field_name, item.reason, item.source_value) for item in first.omissions] == [
        (CUE_FIELD, OmissionReason.UNSUPPORTED, "Memory cue at 0:01.500, Intro"),
        (COLOR_FIELD, OmissionReason.NEEDS_APPROVAL, "Color 9"),
    ]
    assert first.status is ExportStatus.EXPORTED_WITH_OMISSIONS
    assert first.audio_exported
    assert second.status is ExportStatus.EXPORTED
    assert second.omissions == ()


def test_unapproved_mapping_stays_out(repo: Repository, model: PreparationModel) -> None:
    """The adapter gets no mapping that waits for an approval."""
    adapter = FakeExportAdapter()

    report = run_export(repo, model, adapter)

    assert [approved.mappings for approved in adapter.written] == [frozenset(), frozenset()]
    assert list_unapproved_mappings(report) == {map_color(SHADE): 1}


def test_approved_mapping_is_applied(repo: Repository, model: PreparationModel) -> None:
    """An approved mapping reaches the adapter, and the report still names it."""
    repo.export_mappings.approve(FAKE_KEY, [map_color(SHADE)])
    adapter = FakeExportAdapter()

    report = run_export(repo, model, adapter)

    assert adapter.written[0].mappings == {map_color(SHADE)}
    first = report.tracks[0]
    assert first.approximations == (map_color(SHADE),)
    assert [item.field_name for item in first.omissions] == [CUE_FIELD]
    assert list_unapproved_mappings(report) == {}


def test_new_version_asks_again(repo: Repository, model: PreparationModel) -> None:
    """An approval of an earlier exporter version does not carry over (D170)."""
    repo.export_mappings.approve(FAKE_KEY, [map_color(SHADE)])
    adapter = FakeExportAdapter(key=replace(FAKE_KEY, exporter_version="2.0"))

    report = run_export(repo, model, adapter)

    assert list_unapproved_mappings(report) == {map_color(SHADE): 1}


def test_changed_target_asks_again(repo: Repository, model: PreparationModel) -> None:
    """An approval covers one source value and one target value."""
    repo.export_mappings.approve(FAKE_KEY, [replace(map_color(SHADE), target_value="Blue")])
    adapter = FakeExportAdapter()

    run_export(repo, model, adapter)

    assert adapter.written[0].mappings == frozenset()


def test_preview_writes_nothing(repo: Repository, model: PreparationModel) -> None:
    """A preview reports the omissions before the adapter writes."""
    adapter = FakeExportAdapter()

    preview = preview_export(repo, model, adapter)

    assert adapter.written == []
    assert [track.status for track in preview.tracks] == [ExportStatus.PLANNED] * 2
    assert len(preview.tracks[0].omissions) == 2
    assert not preview.tracks[0].audio_exported


@pytest.mark.parametrize(
    ("result", "status"),
    [(TrackResult.SKIPPED, ExportStatus.SKIPPED), (TrackResult.FAILED, ExportStatus.FAILED)],
)
def test_adapter_result_sets_status(
    repo: Repository, model: PreparationModel, result: TrackResult, status: ExportStatus
) -> None:
    """A skipped or failed track keeps that status and its omissions."""
    adapter = FakeExportAdapter()
    adapter.results[FILE_ID] = result

    first = run_export(repo, model, adapter).tracks[0]

    assert first.status is status
    assert not first.audio_exported
    assert len(first.omissions) == 2


def test_write_error_fails_rest(repo: Repository, model: PreparationModel) -> None:
    """An error partway keeps the finished tracks and fails the others."""
    report = run_export(repo, model, FakeExportAdapter(fail_after=1))

    first, second = report.tracks
    assert first.status is ExportStatus.EXPORTED_WITH_OMISSIONS
    assert second.status is ExportStatus.FAILED
    assert os.strerror(errno.ENOSPC) in second.message


def test_silent_adapter_fails_track(repo: Repository, model: PreparationModel) -> None:
    """A track without an outcome never counts as exported."""

    class SilentAdapter(FakeExportAdapter):
        """Report nothing."""

        def write(self, tracks: object) -> object:
            """Return no outcome."""
            return iter(())

    report = run_export(repo, model, SilentAdapter())

    assert [track.status for track in report.tracks] == [ExportStatus.FAILED] * 2
    assert all(track.message for track in report.tracks)


def test_held_back_cue_is_reported(repo: Repository) -> None:
    """A candidate appears in the report of every destination."""
    repo.replace_cues(OTHER_FILE_ID, CueSet(saved=(PLAIN_CUE,), candidates=(MEMORY_CUE,)))
    model = build_preparation_model(repo, [OTHER_FILE_ID])

    (track,) = run_export(repo, model, FakeExportAdapter()).tracks

    assert [item.reason for item in track.omissions] == [OmissionReason.NOT_REVIEWED]
    assert track.status is ExportStatus.EXPORTED_WITH_OMISSIONS


@pytest.mark.parametrize("holds_grids", [True, False])
def test_unsure_grid_is_marked(repo: Repository, holds_grids: bool) -> None:
    """The report marks an exported unsure grid. A destination without grids omits it."""
    repo.upsert_beat_grid(
        BeatGrid(
            OTHER_FILE_ID,
            BeatGridState.SAVED,
            BeatGridSource.ANALYZED,
            (BeatMarker(0.5),),
            unsure=True,
        )
    )
    model = build_preparation_model(repo, [OTHER_FILE_ID])

    (track,) = run_export(repo, model, FakeExportAdapter(holds_grids=holds_grids)).tracks

    assert track.unsure_grid == ("1 beat, 4 per bar" if holds_grids else "")
    assert [item.source_value for item in track.omissions] == (
        [] if holds_grids else ["1 beat, 4 per bar"]
    )
