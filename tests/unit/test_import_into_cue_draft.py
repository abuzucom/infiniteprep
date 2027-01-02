"""A library import adds its cues to an unsaved cue draft as suggestions."""

from __future__ import annotations

from dataclasses import replace

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import CueKind, CueSource
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.services.cue_edits import CueFeature, decode_cues, encode_cues
from infiniteprep.services.edit_lifecycle import EditLifecycle
from infiniteprep.services.library_import.performance_data import (
    TrackPerformanceData,
    store_track_data,
)
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository

SAVED = CuePoint(id="saved", position_seconds=1.0)
EDITED = CuePoint(id="edited", position_seconds=3.0, name="Mine")
IMPORTED = CuePoint(id="source", position_seconds=5.0, kind=CueKind.HOT, slot=0, name="Drop")


@pytest.fixture
def repository() -> Repository:
    """Return a library with one track and one saved cue."""
    library = build_memory_repository()
    add_track(library, FILE_ID)
    library.replace_cues(FILE_ID, CueSet((SAVED,)))
    return library


@pytest.fixture
def edits(repository: Repository) -> EditLifecycle:
    """Return the cue edits of the library."""
    return EditLifecycle(repository, CueFeature(repository))


def store_import(repository: Repository, *cues: CuePoint) -> None:
    """Store imported cues the way the import commit does."""
    with repository.batch(immediate=True):
        store_track_data(repository, TrackPerformanceData(FILE_ID, cues))


def read_draft(edits: EditLifecycle) -> CueSet:
    """Return the cues that the editor shows."""
    return decode_cues(edits.read(FILE_ID).payload)


def describe(cues: tuple[CuePoint, ...]) -> list[tuple[float, str | None, CueSource]]:
    """Return the parts of each cue that an import must keep."""
    return [(cue.position_seconds, cue.name, cue.source) for cue in cues]


SUGGESTED = [(5.0, "Drop", CueSource.IMPORTED)]


def test_import_joins_draft(repository: Repository, edits: EditLifecycle) -> None:
    """The edits of the draft stay, and the imported cue waits for a review."""
    edits.apply(FILE_ID, encode_cues(CueSet((SAVED, EDITED))))
    store_import(repository, IMPORTED)
    assert edits.read(FILE_ID).has_draft
    assert read_draft(edits).saved == (SAVED, EDITED)
    assert describe(read_draft(edits).candidates) == SUGGESTED


def test_save_keeps_imported_cues(repository: Repository, edits: EditLifecycle) -> None:
    """A save stores the edits and the suggestion together."""
    edits.apply(FILE_ID, encode_cues(CueSet((SAVED, EDITED))))
    store_import(repository, IMPORTED)
    edits.save(FILE_ID)
    cues = repository.get_cues(FILE_ID)
    assert cues.saved == (SAVED, EDITED)
    assert describe(cues.candidates) == SUGGESTED


def test_undo_removes_only_import(repository: Repository, edits: EditLifecycle) -> None:
    """One undo returns the draft as it was before the import. One redo returns the cue."""
    draft = CueSet((SAVED, EDITED))
    edits.apply(FILE_ID, encode_cues(draft))
    store_import(repository, IMPORTED, replace(IMPORTED, id="other", position_seconds=7.0))
    edits.undo(FILE_ID)
    assert read_draft(edits) == draft
    edits.redo(FILE_ID)
    assert len(read_draft(edits).candidates) == 2


def test_discard_keeps_imported_cues(repository: Repository, edits: EditLifecycle) -> None:
    """A discard drops the edits. The suggestion belongs to the saved state too."""
    edits.apply(FILE_ID, encode_cues(CueSet((SAVED, EDITED))))
    store_import(repository, IMPORTED)
    edits.discard(FILE_ID)
    assert read_draft(edits).saved == (SAVED,)
    assert describe(read_draft(edits).candidates) == SUGGESTED


def test_draft_without_cues_suggests(repository: Repository, edits: EditLifecycle) -> None:
    """An import into a draft that deleted every cue saves no cue by itself."""
    edits.apply(FILE_ID, None)
    store_import(repository, IMPORTED)
    assert read_draft(edits).saved == ()
    assert describe(read_draft(edits).candidates) == SUGGESTED


def test_repeated_import_adds_no_step(repository: Repository, edits: EditLifecycle) -> None:
    """A second import of the same cue leaves the draft and its history alone."""
    draft = CueSet((SAVED, EDITED))
    edits.apply(FILE_ID, encode_cues(draft))
    store_import(repository, IMPORTED)
    store_import(repository, IMPORTED)
    assert len(read_draft(edits).candidates) == 1
    edits.undo(FILE_ID)
    assert read_draft(edits) == draft


def test_saved_track_starts_no_draft(repository: Repository, edits: EditLifecycle) -> None:
    """Without unsaved changes, the import writes the library only."""
    edits.apply(FILE_ID, encode_cues(CueSet((SAVED, EDITED))))
    edits.save(FILE_ID)
    store_import(repository, IMPORTED)
    assert not edits.read(FILE_ID).has_draft
    assert describe(read_draft(edits).candidates) == SUGGESTED


def test_damaged_draft_stays_untouched(repository: Repository, edits: EditLifecycle) -> None:
    """A draft that the app cannot read never stops the import of a library."""
    edits.apply(FILE_ID, {"saved": []})
    store_import(repository, IMPORTED)
    assert edits.read(FILE_ID).payload == {"saved": []}
    assert describe(repository.get_cues(FILE_ID).candidates) == SUGGESTED


def test_failed_import_keeps_draft(repository: Repository, edits: EditLifecycle) -> None:
    """A failure later in the commit takes the suggestion out of the draft again."""
    draft = CueSet((SAVED, EDITED))
    edits.apply(FILE_ID, encode_cues(draft))
    with pytest.raises(OSError, match="disk full"), repository.batch(immediate=True):
        store_track_data(repository, TrackPerformanceData(FILE_ID, (IMPORTED,)))
        raise OSError("disk full")
    assert read_draft(edits) == draft
    assert repository.get_cues(FILE_ID) == CueSet((SAVED,))


def test_draft_change_needs_batch(edits: EditLifecycle) -> None:
    """The change belongs to the transaction of the caller."""
    edits.apply(FILE_ID, encode_cues(CueSet((SAVED, EDITED))))
    with pytest.raises(RuntimeError, match="open batch"):
        edits.change_draft(FILE_ID, lambda payload: payload)
