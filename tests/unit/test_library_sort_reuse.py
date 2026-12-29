"""A sort reorders the loaded rows and reloads only a changed library."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import ReviewStatus
from infiniteprep.domain.models import FileAsset
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui.main_window import MainWindow
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_settings import MemorySettingsManager

FILENAME_COLUMN = 0
REVIEW_STATUS_COLUMN = 9
TRACK_NAMES = ("a.wav", "b.wav", "c.wav")


@pytest.fixture
def library_path(tmp_path: Path) -> Path:
    """Return the path of a library file, so that two connections can share it."""
    return tmp_path / "library" / "library.db"


@pytest.fixture
def window(
    qtbot: Any, tmp_path: Path, library_path: Path, monkeypatch: pytest.MonkeyPatch
) -> MainWindow:
    """Open a window over three imported tracks, with its settings in memory."""
    manager = MemorySettingsManager()
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: manager)
    repository = Repository(DatabaseManager(library_path))
    importer = ImportService(repository, MetadataTagAdapter())
    importer.import_paths([create_wav_fixture(tmp_path / "crate" / name) for name in TRACK_NAMES])
    main_window = MainWindow(
        repository=repository,
        import_service=importer,
        review_service=ReviewService(repository),
    )
    qtbot.addWidget(main_window)
    return main_window


def click_header(window: MainWindow, column: int) -> None:
    """Click one table header section the way a user does."""
    window.file_table.horizontalHeader().sectionClicked.emit(column)


def list_visible_names(window: MainWindow) -> list[str]:
    """Return the file name of each visible row."""
    table = window.file_table
    return [table.item(row, FILENAME_COLUMN).text() for row in range(table.rowCount())]


def find_file_id(window: MainWindow, name: str) -> str:
    """Return the file ID of the visible row with the given name."""
    return window.visible_file_ids[list_visible_names(window).index(name)]


def test_sort_click_skips_reload(window: MainWindow, monkeypatch: pytest.MonkeyPatch) -> None:
    """Header clicks and the direction button reorder the rows without a library read."""
    reads: list[bool] = []
    read_files = window.repo.list_files

    def record_read(*args: Any, **kwargs: Any) -> list[FileAsset]:
        """Count one read of the whole library."""
        reads.append(True)
        return read_files(*args, **kwargs)

    monkeypatch.setattr(window.repo, "list_files", record_read)

    click_header(window, FILENAME_COLUMN)
    assert list_visible_names(window) == ["c.wav", "b.wav", "a.wav"]
    window.sort_direction_btn.click()
    assert list_visible_names(window) == ["a.wav", "b.wav", "c.wav"]

    assert reads == []


def test_sort_shows_own_change(window: MainWindow) -> None:
    """A sort shows a change that this connection stored after the last refresh."""
    window.repo.update_file_status(
        find_file_id(window, "a.wav"), review_status=ReviewStatus.WRITTEN
    )

    click_header(window, REVIEW_STATUS_COLUMN)

    assert list_visible_names(window) == ["b.wav", "c.wav", "a.wav"]


def test_sort_shows_foreign_change(window: MainWindow, library_path: Path) -> None:
    """A sort shows a change that another connection stored after the last refresh."""
    other_manager = DatabaseManager(library_path)
    Repository(other_manager).update_file_status(
        find_file_id(window, "a.wav"), review_status=ReviewStatus.WRITTEN
    )
    other_manager.close()

    click_header(window, REVIEW_STATUS_COLUMN)

    assert list_visible_names(window) == ["b.wav", "c.wav", "a.wav"]


def test_sort_applies_pending_search(window: MainWindow) -> None:
    """A sort during the typing pause applies the typed search first."""
    window.search_input.setText("b.wav")

    click_header(window, FILENAME_COLUMN)

    assert list_visible_names(window) == ["b.wav"]


def test_sort_keeps_search_highlight(window: MainWindow) -> None:
    """The bold search matches stay after the rows change their order."""
    window.search_input.setText("wav")
    window.refresh_file_table()

    click_header(window, FILENAME_COLUMN)

    assert list_visible_names(window) == ["c.wav", "b.wav", "a.wav"]
    assert window.file_table.item(0, FILENAME_COLUMN).font().bold()
