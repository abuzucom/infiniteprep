"""The library flags unsure beat grids and finds them by search."""

from __future__ import annotations

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import (
    AudioFormat,
    BeatGridSource,
    BeatGridState,
    KeyDisplayNotation,
)
from infiniteprep.domain.library_query import parse_library_query
from infiniteprep.domain.models import BeatGrid, BeatMarker, FileAsset
from infiniteprep.ui.library_rows import (
    UNSURE_GRID_WARNING,
    LibraryRows,
    load_library_snapshot,
    search_playlist,
)
from tests.fixtures.memory_repository import build_memory_repository

UNSURE_ID = "unsure"
SURE_ID = "sure"
ESTIMATED_ID = "estimated"
NO_GRID_ID = "none"
BEATS = (BeatMarker(0.5, is_downbeat=True), BeatMarker(1.0))


def store_track(repo: Repository, file_id: str) -> None:
    """Store one file whose name holds no search term of these tests."""
    path = f"/music/track-{len(repo.list_files())}.wav"
    repo.upsert_file_asset(
        FileAsset(
            id=file_id,
            current_path=path,
            original_path=path,
            file_size=1,
            content_hash=file_id,
            format=AudioFormat.WAV,
            duration=3.0,
            original_tags={},
            import_batch_id="batch",
            source_group_id=None,
        )
    )


def store_grid(repo: Repository, file_id: str, source: BeatGridSource, unsure: bool) -> None:
    """Store one saved grid for a file."""
    repo.upsert_beat_grid(BeatGrid(file_id, BeatGridState.SAVED, source, BEATS, unsure=unsure))


@pytest.fixture
def repo() -> Repository:
    """Return a library with an unsure, a sure, an estimated, and a missing grid."""
    repository = build_memory_repository()
    for file_id in (UNSURE_ID, SURE_ID, ESTIMATED_ID, NO_GRID_ID):
        store_track(repository, file_id)
    store_grid(repository, UNSURE_ID, BeatGridSource.ANALYZED, True)
    store_grid(repository, SURE_ID, BeatGridSource.ANALYZED, False)
    store_grid(repository, ESTIMATED_ID, BeatGridSource.ESTIMATED, True)
    return repository


def search(repo: Repository, text: str) -> set[str]:
    """Return the file IDs that a library search finds."""
    return set(search_playlist(repo, parse_library_query(text), KeyDisplayNotation.CAMELOT))


@pytest.mark.parametrize("text", ["grid:unsure", "grid=unsure", "Grid is unsure"])
def test_search_finds_unsure_grids(repo: Repository, text: str) -> None:
    """Each form of the grid search finds the unsure grids only."""
    assert search(repo, text) == {UNSURE_ID, ESTIMATED_ID}


def test_search_excludes_unsure_grids(repo: Repository) -> None:
    """A negated search leaves the sure grid and the track without a grid."""
    assert search(repo, "NOT grid:unsure") == {SURE_ID, NO_GRID_ID}


def test_unsure_grid_shows_an_issue(repo: Repository) -> None:
    """An unsure grid counts as an issue. An estimated grid carries no issue."""
    snapshot = load_library_snapshot(repo)
    builder = LibraryRows()

    details = {
        asset.id: builder._build_library_row(asset, snapshot).warning_details
        for asset in repo.list_files()
    }

    assert details == {
        UNSURE_ID: UNSURE_GRID_WARNING,
        SURE_ID: "",
        ESTIMATED_ID: "",
        NO_GRID_ID: "",
    }
