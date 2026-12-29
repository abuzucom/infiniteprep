"""A save or a discard without a draft leaves the edit history alone (D351)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.unit.test_edit_lifecycle import Library

FIRST_EDIT = {"markers": [1]}
UNDONE_EDIT = {"markers": [2]}
OUTSIDE_STATE = {"markers": [3]}


@pytest.fixture
def library(tmp_path: Path) -> Iterator[Library]:
    """Open a library with one saved edit, no draft, and one edit that redo can bring back."""
    opened = Library(tmp_path / "library.sqlite3")
    add_track(opened.repository, FILE_ID)
    opened.edits.apply(FILE_ID, FIRST_EDIT)
    opened.edits.save(FILE_ID)
    opened.edits.apply(FILE_ID, UNDONE_EDIT)
    opened.edits.undo(FILE_ID)
    yield opened
    opened.repository.db.close()


def replace_saved_state(library: Library, payload: dict) -> None:
    """Write the saved state past the lifecycle, as an analysis does."""
    library.feature.write_saved(FILE_ID, payload)
    library.repository.db.connect().commit()


@pytest.mark.parametrize("action", ["save", "discard"])
def test_idle_action_keeps_redo_step(library: Library, action: str) -> None:
    """The step that redo holds outlasts an outside change and a save or discard."""
    replace_saved_state(library, OUTSIDE_STATE)

    getattr(library.edits, action)(FILE_ID)

    replace_saved_state(library, FIRST_EDIT)
    assert library.edits.redo(FILE_ID).payload == UNDONE_EDIT


@pytest.mark.parametrize("action", ["save", "discard"])
def test_idle_action_shows_outside_state(library: Library, action: str) -> None:
    """A save or discard without a draft keeps and shows the state another writer saved."""
    replace_saved_state(library, OUTSIDE_STATE)

    state = getattr(library.edits, action)(FILE_ID)

    assert state.payload == OUTSIDE_STATE
    assert not state.has_draft
    assert library.saved() == OUTSIDE_STATE
