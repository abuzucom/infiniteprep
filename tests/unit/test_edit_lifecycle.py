"""Behavioral tests for the shared edit lifecycle with a fake feature (D351)."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.services import edit_lifecycle
from infiniteprep.services.edit_lifecycle import EditLifecycle, EditMode
from tests.fixtures.fake_edit_feature import (
    CRASH_EXIT_CODE,
    FILE_ID,
    OTHER_FILE_ID,
    FakeMarkerFeature,
    add_track,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
CHILD_TIMEOUT_SECONDS = 60
A, B, C, D = ({"markers": [index]} for index in range(4))


class Library:
    """One open library that a test can close and open again."""

    def __init__(self, db_path: Path) -> None:
        """Open the library file."""
        self.db_path = db_path
        self.open()

    def open(self) -> None:
        """Connect and build the lifecycle, as an app start does."""
        self.repository = Repository(DatabaseManager(self.db_path))
        self.feature = FakeMarkerFeature(self.repository)
        self.edits = EditLifecycle(self.repository, self.feature)

    def restart(self) -> None:
        """Close the connection and open the library file again."""
        self.repository.db.close()
        self.open()

    def saved(self, file_id: str = FILE_ID) -> dict | None:
        """Return what the feature holds as saved."""
        return self.feature.read_saved(file_id)


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Library]:
    """Open a file library that holds two tracks."""
    opened = Library(tmp_path / "library.sqlite3")
    add_track(opened.repository, FILE_ID)
    add_track(opened.repository, OTHER_FILE_ID)
    yield opened
    opened.repository.db.close()


def test_new_track_has_no_edit(library: Library) -> None:
    """A track without edits shows no payload, no draft, and no history."""
    state = library.edits.read(FILE_ID)

    assert state.payload is None
    assert not (state.has_draft or state.can_undo or state.can_redo)


def test_draft_mode_is_the_default(library: Library) -> None:
    """An edit stays a draft until a save."""
    state = library.edits.apply(FILE_ID, A)

    assert state.payload == A
    assert state.has_draft
    assert library.saved() is None


def test_immediate_mode_saves_each_edit(library: Library) -> None:
    """Immediate-save mode writes each edit, undo, and redo to the feature."""
    edits = EditLifecycle(library.repository, library.feature, mode=EditMode.IMMEDIATE)
    edits.apply(FILE_ID, A)
    state = edits.apply(FILE_ID, B)
    assert library.saved() == B
    assert not state.has_draft

    assert not edits.undo(FILE_ID).has_draft
    assert library.saved() == A
    edits.redo(FILE_ID)
    assert library.saved() == B


def test_drafts_survive_a_restart(library: Library) -> None:
    """Each track keeps its own draft across a restart."""
    library.edits.apply(FILE_ID, A)
    library.edits.apply(OTHER_FILE_ID, B)

    library.restart()

    assert library.edits.read(FILE_ID).payload == A
    assert library.edits.read(OTHER_FILE_ID).payload == B
    assert library.edits.list_draft_file_ids() == [FILE_ID, OTHER_FILE_ID]
    assert library.saved() is None


def test_undo_and_redo_survive_restart(library: Library) -> None:
    """A restart between steps keeps the history and the position in it."""
    for payload in (A, B, C):
        library.edits.apply(FILE_ID, payload)
    library.restart()
    assert library.edits.undo(FILE_ID).payload == B
    assert library.edits.undo(FILE_ID).payload == A

    library.restart()

    assert library.edits.redo(FILE_ID).payload == B
    state = library.edits.redo(FILE_ID)
    assert state.payload == C
    assert not state.can_redo


def test_undo_reaches_first_saved_state(library: Library) -> None:
    """Undo ends at the state from before the first edit."""
    library.feature.write_saved(FILE_ID, D)
    library.repository.db.connect().commit()
    library.edits.apply(FILE_ID, A)

    state = library.edits.undo(FILE_ID)

    assert state.payload == D
    assert not state.has_draft
    assert not state.can_undo


def test_history_ends_raise_an_error(library: Library) -> None:
    """Undo and redo past the ends name the problem and change nothing."""
    with pytest.raises(edit_lifecycle.NothingToUndoError):
        library.edits.undo(FILE_ID)
    with pytest.raises(edit_lifecycle.NothingToRedoError):
        library.edits.redo(FILE_ID)

    assert library.edits.read(FILE_ID).payload is None


def test_new_edit_drops_redo_steps(library: Library) -> None:
    """An edit after an undo replaces the steps that redo held."""
    library.edits.apply(FILE_ID, A)
    library.edits.apply(FILE_ID, B)
    library.edits.undo(FILE_ID)

    state = library.edits.apply(FILE_ID, C)

    assert not state.can_redo
    assert library.edits.undo(FILE_ID).payload == A


def test_unchanged_edit_adds_no_step(library: Library) -> None:
    """An edit that equals the current payload leaves the history alone."""
    library.edits.apply(FILE_ID, A)
    library.edits.apply(FILE_ID, dict(A))

    assert library.edits.undo(FILE_ID).payload is None


def test_save_stores_the_draft(library: Library) -> None:
    """A save writes the draft to the feature, ends the draft, and keeps the history."""
    library.edits.apply(FILE_ID, A)
    library.edits.apply(FILE_ID, B)

    state = library.edits.save(FILE_ID)

    assert library.saved() == B
    assert not state.has_draft
    assert library.edits.list_draft_file_ids() == []
    library.restart()
    undone = library.edits.undo(FILE_ID)
    assert undone.payload == A
    assert undone.has_draft
    assert library.saved() == B


def test_discard_returns_to_saved_state(library: Library) -> None:
    """A discard drops the draft. One undo brings it back."""
    library.edits.apply(FILE_ID, A)
    library.edits.save(FILE_ID)
    library.edits.apply(FILE_ID, B)

    state = library.edits.discard(FILE_ID)

    assert state.payload == A
    assert not state.has_draft
    assert library.saved() == A
    library.restart()
    assert library.edits.undo(FILE_ID).payload == B


def test_discard_works_after_history_branches(library: Library) -> None:
    """A discard finds the saved state after an edit replaced its history step."""
    for payload in (A, B):
        library.edits.apply(FILE_ID, payload)
    library.edits.save(FILE_ID)
    library.edits.undo(FILE_ID)
    library.edits.apply(FILE_ID, C)

    state = library.edits.discard(FILE_ID)

    assert state.payload == B
    assert not state.has_draft


def test_save_without_draft_writes_nothing(library: Library) -> None:
    """Save and discard without a draft leave the feature and the history alone."""
    library.feature.fail_next_save = True

    assert not library.edits.save(FILE_ID).can_undo
    assert not library.edits.discard(FILE_ID).can_undo


def test_failed_save_rolls_back(library: Library) -> None:
    """A feature error rolls back its own write and keeps the draft."""
    library.edits.apply(FILE_ID, A)
    library.edits.save(FILE_ID)
    library.edits.apply(FILE_ID, B)
    library.feature.fail_next_save = True

    with pytest.raises(OSError, match="fake save failed"):
        library.edits.save(FILE_ID)

    assert library.saved() == A
    assert library.edits.read(FILE_ID).payload == B
    assert library.edits.read(FILE_ID).has_draft


def test_crash_mid_save_loses_nothing(library: Library) -> None:
    """A process that dies inside a save leaves the last saved state and the draft."""
    library.edits.apply(FILE_ID, A)
    library.edits.save(FILE_ID)
    library.edits.apply(FILE_ID, B)
    library.repository.db.close()

    child = subprocess.run(
        [sys.executable, "-m", "tests.fixtures.fake_edit_feature", str(library.db_path)],
        cwd=REPO_ROOT,
        env={**os.environ, "PYTHONPATH": str(REPO_ROOT / "src")},
        timeout=CHILD_TIMEOUT_SECONDS,
        check=False,
    )
    library.open()

    assert child.returncode == CRASH_EXIT_CODE
    assert library.saved() == A
    assert library.edits.read(FILE_ID).payload == B
    assert library.edits.save(FILE_ID).payload == B
    assert library.saved() == B


def test_preview_reports_without_writing(library: Library) -> None:
    """The dry run names both states and leaves the draft unsaved."""
    library.edits.apply(FILE_ID, A)
    library.edits.save(FILE_ID)
    library.edits.apply(FILE_ID, B)

    change = library.edits.preview_save(FILE_ID)

    assert (change.before, change.after) == (A, B)
    assert change.changed
    assert library.saved() == A
    assert library.edits.read(FILE_ID).has_draft


def test_outside_change_joins_the_history(library: Library) -> None:
    """A saved state that another writer replaced shows up, and undo can pass it."""
    library.edits.apply(FILE_ID, A)
    library.edits.save(FILE_ID)
    library.feature.write_saved(FILE_ID, D)
    library.repository.db.connect().commit()
    assert library.edits.read(FILE_ID).payload == D

    library.edits.apply(FILE_ID, B)

    assert library.edits.undo(FILE_ID).payload == D
    assert library.edits.undo(FILE_ID).payload == A


def test_draft_survives_an_outside_change(library: Library) -> None:
    """An outside write keeps the draft. A discard then shows the new saved state."""
    library.edits.apply(FILE_ID, A)
    library.feature.write_saved(FILE_ID, D)
    library.repository.db.connect().commit()

    assert library.edits.read(FILE_ID).payload == A
    assert library.edits.discard(FILE_ID).payload == D


def test_draft_hook_follows_the_draft(library: Library) -> None:
    """The feature receives each draft, then None when the draft ends."""
    library.edits.apply(FILE_ID, A)
    library.edits.apply(FILE_ID, B)
    library.edits.save(FILE_ID)

    assert library.feature.drafts == [(FILE_ID, A), (FILE_ID, B), (FILE_ID, None)]


def test_features_keep_separate_histories(library: Library) -> None:
    """Two features on one track do not see each other's edits."""
    other = FakeMarkerFeature(library.repository)
    other.name = "other_markers"
    library.edits.apply(FILE_ID, A)

    state = EditLifecycle(library.repository, other).read(FILE_ID)

    assert not state.has_draft


def test_history_length_stays_bounded(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """The oldest steps leave the history at the limit. Save and discard still work."""
    monkeypatch.setattr(edit_lifecycle, "MAX_HISTORY_STEPS", 3)
    for payload in (A, B, C, D):
        library.edits.apply(FILE_ID, payload)

    assert library.edits.undo(FILE_ID).payload == C
    state = library.edits.undo(FILE_ID)
    assert state.payload == B
    assert not state.can_undo
    assert library.edits.discard(FILE_ID).payload is None


@pytest.mark.parametrize("payload", [{"bad": float("nan")}, {"bad": object()}, {1: "key"}])
def test_unstorable_payload_is_refused(library: Library, payload: dict) -> None:
    """A payload that JSON cannot return unchanged is refused before any write."""
    with pytest.raises(ValueError, match="payload"):
        library.edits.apply(FILE_ID, payload)

    assert not library.edits.read(FILE_ID).can_undo


def test_unknown_track_is_refused(library: Library) -> None:
    """An edit of a track outside the library names the problem."""
    with pytest.raises(ValueError, match="library"):
        library.edits.apply("missing", A)


def test_track_removal_deletes_its_edits(library: Library) -> None:
    """A removed track takes its draft and history along."""
    library.edits.apply(FILE_ID, A)
    conn = library.repository.db.connect()
    conn.execute("DELETE FROM file_assets WHERE id = ?", (FILE_ID,))
    conn.commit()

    assert library.edits.list_draft_file_ids() == []
    assert conn.execute("SELECT COUNT(*) FROM edit_history").fetchone()[0] == 0


def test_lossy_feature_cannot_save(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A feature that stores something else fails the save and keeps the saved state."""
    library.edits.apply(FILE_ID, A)
    write_saved = library.feature.write_saved
    monkeypatch.setattr(library.feature, "write_saved", lambda key, _payload: write_saved(key, D))

    with pytest.raises(ValueError, match="unchanged"):
        library.edits.save(FILE_ID)

    assert library.saved() is None
    assert library.edits.read(FILE_ID).payload == A


def test_restored_saved_state_ends_draft(library: Library) -> None:
    """An edit that restores the saved state leaves nothing to save."""
    library.edits.apply(FILE_ID, A)
    library.edits.save(FILE_ID)
    library.edits.apply(FILE_ID, B)

    assert not library.edits.apply(FILE_ID, A).has_draft
    assert library.feature.drafts[-1] == (FILE_ID, None)


def test_draft_outlives_its_saved_step(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A draft stays listed after its saved step leaves the history. One save ends it."""
    monkeypatch.setattr(edit_lifecycle, "MAX_HISTORY_STEPS", 3)
    library.edits.apply(FILE_ID, A)
    library.edits.save(FILE_ID)
    for payload in (B, C, D):
        library.edits.apply(FILE_ID, payload)

    position = library.repository.edits.get_position(FILE_ID, library.feature.name)
    assert position is not None
    assert position.saved is None
    assert library.edits.list_draft_file_ids() == [FILE_ID]

    assert not library.edits.save(FILE_ID).has_draft
    assert library.edits.list_draft_file_ids() == []
    assert library.saved() == D


def test_early_commit_is_refused(library: Library, monkeypatch: pytest.MonkeyPatch) -> None:
    """A feature that commits inside a save raises an error that names the feature."""
    library.edits.apply(FILE_ID, A)
    write_saved = library.feature.write_saved

    def write_and_commit(file_id: str, payload: dict | None) -> None:
        write_saved(file_id, payload)
        library.repository.db.connect().commit()

    monkeypatch.setattr(library.feature, "write_saved", write_and_commit)

    with pytest.raises(RuntimeError, match="fake_markers feature committed"):
        library.edits.save(FILE_ID)
