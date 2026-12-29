"""The library shows a restore as soon as History closes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName
from infiniteprep.domain.models import FileAsset
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.write_service import WriteService
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui.main_window import MainWindow
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_settings import MemorySettingsManager

FILENAME_COLUMN = 0
ORIGINAL_NAME = "track.wav"
RENAMED_NAME = "Sasha.wav"


@pytest.fixture
def library(tmp_path: Path) -> tuple[Repository, ImportService, WriteService, str]:
    """Write a new artist and file name to one track, and return its operation ID."""
    repository = Repository(DatabaseManager(":memory:"))
    tag_adapter = MetadataTagAdapter()
    importer = ImportService(repository, tag_adapter)
    track = create_wav_fixture(tmp_path / "crate" / ORIGINAL_NAME, tags={"artist": "Old"})
    [asset] = importer.import_paths([track]).imported_files
    ReviewService(repository).set_manual_field_value(asset.id, FieldName.ARTIST.value, "Sasha")
    writer = WriteService(repository, tag_adapter, backup_dir=tmp_path / "backups")
    [plan] = writer.build_batch_preview([asset.id], rename_template="{artist}", enable_rename=True)
    return repository, importer, writer, writer.apply_single_plan(plan).operation_id


def open_window(
    qtbot: Any,
    monkeypatch: pytest.MonkeyPatch,
    repository: Repository,
    importer: ImportService,
    use_history: Any,
) -> MainWindow:
    """Open a window that runs use_history in place of the modal History dialog."""
    manager = MemorySettingsManager()
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: manager)
    window = MainWindow(
        repository=repository,
        import_service=importer,
        review_service=ReviewService(repository),
        on_open_journal_dialog=use_history,
    )
    qtbot.addWidget(window)
    return window


def test_history_restore_updates_library(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, library: Any
) -> None:
    """The table and the detail panel show the restored file name after History closes."""
    repository, importer, writer, operation_id = library
    window = open_window(
        qtbot, monkeypatch, repository, importer, lambda: writer.restore_operation(operation_id)
    )
    window.file_table.selectRow(0)
    assert window.file_table.item(0, FILENAME_COLUMN).text() == RENAMED_NAME

    window.workflow_bar.history_requested.emit()

    assert window.file_table.item(0, FILENAME_COLUMN).text() == ORIGINAL_NAME
    assert ORIGINAL_NAME in window.detail_panel.header_label.text()


def test_history_visit_skips_reload(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, library: Any
) -> None:
    """A visit to History without a restore reads no library."""
    repository, importer, _writer, _operation_id = library
    window = open_window(qtbot, monkeypatch, repository, importer, lambda: None)
    reads: list[bool] = []
    read_files = repository.list_files

    def record_read(*args: Any, **kwargs: Any) -> list[FileAsset]:
        """Count one read of the whole library."""
        reads.append(True)
        return read_files(*args, **kwargs)

    monkeypatch.setattr(repository, "list_files", record_read)

    window.workflow_bar.history_requested.emit()

    assert reads == []
