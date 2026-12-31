"""The preparation model holds saved and approved data only, and no open draft (D124)."""

from __future__ import annotations

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import CueColor, HotCueColor
from infiniteprep.domain.enums import (
    ApprovalOrigin,
    BeatGridSource,
    BeatGridState,
    CueKind,
    FieldName,
)
from infiniteprep.domain.models import (
    ApprovedField,
    BeatGrid,
    BeatMarker,
    CuePoint,
    CueSet,
    FieldProposal,
)
from infiniteprep.services.cue_edits import CueFeature, encode_cues
from infiniteprep.services.edit_lifecycle import EditLifecycle
from infiniteprep.services.export.preparation import (
    OmissionReason,
    OpenDraftsError,
    UnknownTracksError,
    build_preparation_model,
    describe_cue,
    list_open_drafts,
)
from tests.fixtures.fake_edit_feature import FILE_ID, OTHER_FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository

HOT_CUE = CuePoint("hot", 64.25, kind=CueKind.HOT, slot=1, name="Drop", color=HotCueColor(9))
MEMORY_CUE = CuePoint("memory", 1.5, color=CueColor.PINK)
CANDIDATE = CuePoint("candidate", 3661.0, name="Break")
BEATS = (BeatMarker(0.5, is_downbeat=True), BeatMarker(1.0), BeatMarker(1.6))


@pytest.fixture
def repo() -> Repository:
    """Return a repository that holds two tracks without prepared data."""
    repository = build_memory_repository()
    for file_id in (FILE_ID, OTHER_FILE_ID):
        add_track(repository, file_id)
    return repository


def make_grid(
    *,
    state: BeatGridState = BeatGridState.SAVED,
    source: BeatGridSource = BeatGridSource.MANUAL,
    unsure: bool = False,
) -> BeatGrid:
    """Return a variable-tempo grid of the first track."""
    return BeatGrid(FILE_ID, state, source, BEATS, unsure=unsure)


def approve(repo: Repository, field_name: FieldName, value: str) -> None:
    """Approve one field value of the first track."""
    repo.upsert_approved_field(
        ApprovedField(FILE_ID, field_name.value, value, ApprovalOrigin.MANUAL_EDIT, "")
    )


def test_model_holds_saved_data(repo: Repository) -> None:
    """Saved cues and the saved grid reach the model without a change."""
    repo.replace_cues(FILE_ID, CueSet(saved=(HOT_CUE, MEMORY_CUE)))
    stored_grid = repo.upsert_beat_grid(make_grid())

    model = build_preparation_model(repo, [FILE_ID])

    (track,) = model.tracks
    assert track.path == f"/music/{FILE_ID}.wav"
    assert track.cues == (MEMORY_CUE, HOT_CUE)
    assert track.grid == stored_grid
    assert track.held_back == ()


def test_model_keeps_requested_order(repo: Repository) -> None:
    """The model follows the order of the caller and drops a repeat."""
    model = build_preparation_model(repo, [OTHER_FILE_ID, FILE_ID, OTHER_FILE_ID])

    assert [track.file_id for track in model.tracks] == [OTHER_FILE_ID, FILE_ID]


def test_approved_field_beats_tag(repo: Repository) -> None:
    """An approved value wins over the tag. A blank approval clears the field."""
    asset = repo.get_file_by_id(FILE_ID)
    assert asset is not None
    asset.original_tags = {
        "standard_tags": {"title": "Old title", "artist": "Tag artist", "genre": "House", "x": "y"}
    }
    repo.upsert_file_asset(asset)
    approve(repo, FieldName.TITLE, "New title")
    approve(repo, FieldName.GENRE, " ")

    (track,) = build_preparation_model(repo, [FILE_ID]).tracks

    assert dict(track.fields) == {FieldName.TITLE: "New title", FieldName.ARTIST: "Tag artist"}


def test_pending_proposal_stays_out(repo: Repository) -> None:
    """A proposal that waits for a review never reaches an export."""
    repo.upsert_field_proposal(FieldProposal("p", FILE_ID, "title", "Guess", "test", "1"))

    (track,) = build_preparation_model(repo, [FILE_ID]).tracks

    assert dict(track.fields) == {}


def test_candidate_cue_is_held_back(repo: Repository) -> None:
    """A candidate stays out of the cues, and the report names it."""
    repo.replace_cues(FILE_ID, CueSet(saved=(HOT_CUE,), candidates=(CANDIDATE,)))

    (track,) = build_preparation_model(repo, [FILE_ID]).tracks

    assert track.cues == (HOT_CUE,)
    (omission,) = track.held_back
    assert omission.reason is OmissionReason.NOT_REVIEWED
    assert omission.source_value == "Memory cue at 1:01:01.000, Break"


def test_unsure_grid_is_marked(repo: Repository) -> None:
    """An unsure grid stays in the model with its flag."""
    stored = repo.upsert_beat_grid(make_grid(unsure=True))

    (track,) = build_preparation_model(repo, [FILE_ID]).tracks

    assert track.grid == stored
    assert track.has_unsure_grid
    assert track.held_back == ()


@pytest.mark.parametrize("unsure", [True, False])
def test_estimated_grid_is_held_back(repo: Repository, unsure: bool) -> None:
    """A stand-in grid never leaves the app, and the report names it."""
    repo.upsert_beat_grid(make_grid(source=BeatGridSource.ESTIMATED, unsure=unsure))

    (track,) = build_preparation_model(repo, [FILE_ID]).tracks

    assert track.grid is None
    assert not track.has_unsure_grid
    (omission,) = track.held_back
    assert omission.reason is OmissionReason.ESTIMATED_GRID
    assert omission.source_value == "3 beats, 4 per bar"


def test_open_cue_draft_blocks(repo: Repository) -> None:
    """An unsaved cue edit blocks the model until a save or a discard."""
    edits = EditLifecycle(repo, CueFeature(repo))
    edits.apply(FILE_ID, encode_cues(CueSet(saved=(HOT_CUE,))))

    with pytest.raises(OpenDraftsError) as caught:
        build_preparation_model(repo, [OTHER_FILE_ID, FILE_ID])
    assert [(draft.file_id, draft.feature) for draft in caught.value.drafts] == [(FILE_ID, "cues")]

    edits.save(FILE_ID)
    (track,) = build_preparation_model(repo, [FILE_ID]).tracks
    assert track.cues == (HOT_CUE,)


def test_discarded_draft_unblocks(repo: Repository) -> None:
    """A discard ends the block and leaves the saved cues."""
    repo.replace_cues(FILE_ID, CueSet(saved=(MEMORY_CUE,)))
    edits = EditLifecycle(repo, CueFeature(repo))
    edits.apply(FILE_ID, None)
    assert list_open_drafts(repo, [FILE_ID])

    edits.discard(FILE_ID)

    (track,) = build_preparation_model(repo, [FILE_ID]).tracks
    assert track.cues == (MEMORY_CUE,)


def test_draft_grid_blocks(repo: Repository) -> None:
    """A draft row in the grid table blocks the model too."""
    repo.upsert_beat_grid(make_grid(state=BeatGridState.DRAFT))

    with pytest.raises(OpenDraftsError):
        build_preparation_model(repo, [FILE_ID])


def test_other_track_draft_allowed(repo: Repository) -> None:
    """A draft of a track outside the export blocks nothing."""
    EditLifecycle(repo, CueFeature(repo)).apply(
        OTHER_FILE_ID, encode_cues(CueSet(saved=(HOT_CUE,)))
    )

    assert len(build_preparation_model(repo, [FILE_ID]).tracks) == 1


def test_unknown_track_is_refused(repo: Repository) -> None:
    """A track that left the library stops the build in place of a silent gap."""
    with pytest.raises(UnknownTracksError) as caught:
        build_preparation_model(repo, [FILE_ID, "gone"])

    assert caught.value.file_ids == ("gone",)


@pytest.mark.parametrize(
    ("cue", "text"),
    [
        (HOT_CUE, "Hot cue B at 1:04.250, Drop"),
        (MEMORY_CUE, "Memory cue at 0:01.500"),
        (CuePoint("h", 59.9996, kind=CueKind.HOT, slot=26), "Hot cue 27 at 1:00.000"),
    ],
)
def test_cue_text_names_position(cue: CuePoint, text: str) -> None:
    """The report text holds the kind, the slot, the time, and the name."""
    assert describe_cue(cue) == text
