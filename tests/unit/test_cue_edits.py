"""Cue edits keep drafts, undo, and redo through the shared edit lifecycle (D351)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cue_colors import CueColor, HotCueColor
from infiniteprep.domain.enums import CueKind
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.services.cue_edits import CueFeature, decode_cues, encode_cues
from infiniteprep.services.edit_lifecycle import EditLifecycle, EditMode
from tests.fixtures.fake_edit_feature import FILE_ID, add_track

SAVED = CuePoint(id="saved", position_seconds=8, name="Intro", color=CueColor.GREEN)
CANDIDATE = CuePoint(
    id="candidate", position_seconds=4.5, kind=CueKind.HOT, slot=1, color=HotCueColor(42)
)
BEFORE = CueSet(saved=(SAVED,), candidates=(CANDIDATE,))
AFTER = BEFORE.accept_candidate(CANDIDATE.id)


def open_edits(repository: Repository, mode: EditMode = EditMode.DRAFT) -> EditLifecycle:
    """Return the cue edits of a library."""
    return EditLifecycle(repository, CueFeature(repository), mode=mode)


def test_cue_payload_round_trips() -> None:
    """A payload returns the same cues. No cues give no payload."""
    assert decode_cues(encode_cues(BEFORE)) == BEFORE
    assert encode_cues(CueSet()) is None
    assert decode_cues(None) == CueSet()


@pytest.mark.parametrize("cue_list", ["saved", "candidates"])
@pytest.mark.parametrize("color", ["red", 0, 63, 2.5, True])
def test_payload_rejects_unknown_color(cue_list: str, color: object) -> None:
    """A stored payload with a color outside the palette never becomes a cue."""
    payload = encode_cues(BEFORE)
    assert payload is not None
    payload[cue_list][0]["color"] = color

    with pytest.raises(ValueError, match="color"):
        decode_cues(payload)


@pytest.mark.parametrize("mode", list(EditMode))
def test_undo_redo_survive_restart(tmp_path: Path, mode: EditMode) -> None:
    """A reopened library still steps back and forward through cue edits."""
    library = tmp_path / "library.sqlite3"
    with DatabaseManager(library) as db:
        repository = Repository(db)
        add_track(repository, FILE_ID)
        edits = open_edits(repository, mode)
        edits.apply(FILE_ID, encode_cues(BEFORE))
        edits.save(FILE_ID)
        edits.apply(FILE_ID, encode_cues(AFTER))

    with DatabaseManager(library) as db:
        edits = open_edits(Repository(db), mode)
        assert decode_cues(edits.read(FILE_ID).payload) == AFTER
        assert decode_cues(edits.undo(FILE_ID).payload) == BEFORE

    with DatabaseManager(library) as db:
        edits = open_edits(Repository(db), mode)
        assert decode_cues(edits.redo(FILE_ID).payload) == AFTER
        edits.save(FILE_ID)
        assert Repository(db).get_cues(FILE_ID) == AFTER


def test_draft_keeps_saved_cues(tmp_path: Path) -> None:
    """An unsaved edit leaves the stored cues alone until a save."""
    with DatabaseManager(tmp_path / "library.sqlite3") as db:
        repository = Repository(db)
        add_track(repository, FILE_ID)
        repository.replace_cues(FILE_ID, BEFORE)
        edits = open_edits(repository)
        renamed = CueSet((replace(SAVED, name="Start", color=None),), BEFORE.candidates)

        edits.apply(FILE_ID, encode_cues(renamed))
        assert repository.get_cues(FILE_ID) == BEFORE

        edits.save(FILE_ID)
        assert repository.get_cues(FILE_ID) == renamed


def test_removed_cues_save_empty(tmp_path: Path) -> None:
    """An edit that removes every cue saves, and one undo returns the cues."""
    with DatabaseManager(tmp_path / "library.sqlite3") as db:
        repository = Repository(db)
        add_track(repository, FILE_ID)
        edits = open_edits(repository, EditMode.IMMEDIATE)
        edits.apply(FILE_ID, encode_cues(BEFORE))

        edits.apply(FILE_ID, encode_cues(CueSet()))
        assert repository.get_cues(FILE_ID) == CueSet()

        edits.undo(FILE_ID)
        assert repository.get_cues(FILE_ID) == BEFORE
