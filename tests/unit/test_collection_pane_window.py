"""Cover the collection pane inside the main window."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui.main_window import MainWindow
from tests.fixtures.audio_factory import create_wav_fixture


@pytest.fixture
def window(qtbot: Any, tmp_path: Path) -> MainWindow:
    """Return a main window over a library with one imported track."""
    repository = Repository(DatabaseManager(":memory:"))
    importer = ImportService(repository, MetadataTagAdapter())
    path = create_wav_fixture(tmp_path / "crate" / "one.wav", duration_sec=1.0)
    importer.import_paths([path])
    window = MainWindow(
        repository=repository,
        import_service=importer,
        review_service=ReviewService(repository),
    )
    qtbot.addWidget(window)
    return window


def test_window_holds_a_collection_pane(window: MainWindow) -> None:
    """The window holds the collection pane and keeps it closed at first."""
    assert window.collection_pane is not None
    assert window.collection_pane.isVisible() is False


def test_workflow_button_opens_pane(window: MainWindow) -> None:
    """The workflow bar button shows the collection pane."""
    window.show()
    window.workflow_bar.collections_btn.setChecked(True)

    assert window.collection_pane.isVisible() is True


def test_pane_lists_library_playlists(window: MainWindow) -> None:
    """The pane shows the playlists that the library holds."""
    playlist = window.repo.collections.create_playlist("Warmup")

    window.collection_pane.refresh()

    assert window.collection_pane.selected_id() is None
    window.collection_pane.select_item(playlist.id)
    assert window.collection_pane.selected_name() == "Warmup"


def test_selection_feeds_the_pane(window: MainWindow) -> None:
    """The pane takes the library rows that are selected."""
    window.show()
    window.file_table.selectRow(0)

    assert window._selected_file_ids() == window.visible_file_ids[:1]
