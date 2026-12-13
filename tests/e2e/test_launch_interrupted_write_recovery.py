"""Desktop launch through the real open_storage resolves a write that a crash left IN_PROGRESS.

The real RecoveryDialog must list the write, and its Restore button must put back the original
track bytes before the window starts its event loop.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton, QWidget

from infiniteprep import main as main_module
from infiniteprep import storage_paths
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, OperationStatus
from infiniteprep.hashing import compute_sha256
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.write_service import WriteService
from infiniteprep.startup_storage import DATABASE_FILE_NAME
from infiniteprep.ui import recovery_dialog as recovery_dialog_module
from infiniteprep.ui.main_window import MainWindow
from infiniteprep.ui.recovery_dialog import COLUMN_RESTORE, RECOVERY_COLUMNS, RecoveryDialog
from tests.e2e.test_desktop_launch_workflow import EXEC_EXIT_CODE
from tests.e2e.test_launch_storage_migration import LaunchRecord, run_launch_record
from tests.fixtures.audio_factory import create_wav_fixture
from tests.unit.test_interrupted_write_recovery import CORRUPT_HASH, crash_mid_write

TRACK_NAME = "B2_interrupted.wav"
TRACK_SECONDS = 1.0
TRACK_TAGS = {"artist": "Old", "title": "Interrupted"}
NEW_ARTIST = "Sasha"
RESTORE_BUTTON_LABEL = "Restore from backup"
FILE_COLUMN: Final[int] = RECOVERY_COLUMNS.index("File")


@dataclass(frozen=True)
class SeededWrite:
    """The file and journal record of the write a crash interrupted before launch."""

    file_id: str
    operation_id: str


@dataclass
class RecoveryDriver:
    """Press Restore in the real RecoveryDialog in place of its modal event loop.

    The launch calls exec on the dialog. The stand-in exec runs no nested Qt event loop. It
    clicks the real row button and returns the result. The dialog stand-ins in
    test_desktop_launch_workflow.py follow the same pattern.
    """

    listed_files: list[str] = field(default_factory=list)
    pressed_labels: list[str] = field(default_factory=list)

    def install(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Replace RecoveryDialog.exec with the stand-in for this test."""

        # A plain function on the class receives the dialog as its first argument. A bound
        # method of the driver would not receive the dialog.
        def exec_stand_in(dialog: RecoveryDialog) -> int:
            return self.press_restore(dialog)

        monkeypatch.setattr(RecoveryDialog, "exec", exec_stand_in)

    def press_restore(self, dialog: RecoveryDialog) -> int:
        """Record the listed files, click the Restore button of the first row, and return."""
        table = dialog.table
        self.listed_files = [table.item(row, FILE_COLUMN).text() for row in range(table.rowCount())]
        button = table.cellWidget(0, COLUMN_RESTORE)
        if isinstance(button, QPushButton):
            self.pressed_labels.append(button.text())
            button.click()
        # A failed restore keeps the dialog open. Closing it lets the assertions report why.
        if dialog.result() != QDialog.DialogCode.Accepted:
            dialog.reject()
        return dialog.result()


@pytest.fixture
def launch_record(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_keyring: None
) -> Iterator[LaunchRecord]:
    """Yield the launch record for a launch on per-user storage under tmp_path."""
    yield from run_launch_record(tmp_path, monkeypatch)


def record_recovery_messages(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replace the modal failure message of the recovery dialog with a recorder."""
    messages: list[str] = []

    def record_message(
        _parent: QWidget | None, _icon: QMessageBox.Icon, _title: str, text: str
    ) -> None:
        messages.append(text)

    monkeypatch.setattr(recovery_dialog_module, "show_plain_message", record_message)
    return messages


def seed_interrupted_write(track: Path, monkeypatch: pytest.MonkeyPatch) -> SeededWrite:
    """Import track into the per-user library and crash a real write of a new artist."""
    locations = storage_paths.per_user_locations()
    repo = Repository(DatabaseManager(locations.data_dir / DATABASE_FILE_NAME))
    try:
        tag_adapter = MetadataTagAdapter()
        [asset] = ImportService(repo, tag_adapter).import_paths([track]).imported_files
        ReviewService(repo).set_manual_field_value(asset.id, FieldName.ARTIST.value, NEW_ARTIST)
        # The backup folder matches the one the launch passes to its own WriteService.
        writer = WriteService(repo, tag_adapter, backup_dir=locations.backup_dir)
        operation_id = crash_mid_write(writer, asset.id, track, monkeypatch)
    finally:
        repo.db.close()
    return SeededWrite(asset.id, operation_id)


def launch_with_driver(
    qtbot: Any, record: LaunchRecord, driver: RecoveryDriver, monkeypatch: pytest.MonkeyPatch
) -> MainWindow:
    """Run launch_desktop_app while the driver answers the recovery dialog."""
    driver.install(monkeypatch)
    assert main_module.launch_desktop_app() == EXEC_EXIT_CODE
    [window] = record.windows
    qtbot.addWidget(window)
    return window


def test_launch_recovery_restores_interrupted_write(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launch_record: LaunchRecord
) -> None:
    """The launch recovery dialog restores the original bytes and closes the journal record."""
    track = create_wav_fixture(
        tmp_path / "crate" / TRACK_NAME, duration_sec=TRACK_SECONDS, tags=TRACK_TAGS
    )
    original_hash = compute_sha256(track)
    seeded = seed_interrupted_write(track, monkeypatch)
    assert compute_sha256(track) == CORRUPT_HASH
    messages = record_recovery_messages(monkeypatch)
    driver = RecoveryDriver()

    window = launch_with_driver(qtbot, launch_record, driver, monkeypatch)

    assert driver.listed_files == [TRACK_NAME]
    assert driver.pressed_labels == [RESTORE_BUTTON_LABEL]
    assert messages == []
    assert compute_sha256(track) == original_hash
    stored = window.repo.get_change_record(seeded.operation_id)
    assert stored is not None
    assert stored.operation_status == OperationStatus.ROLLED_BACK
    assert window.repo.list_change_records_with_status(OperationStatus.IN_PROGRESS) == []
    asset = window.repo.get_file_by_id(seeded.file_id)
    assert asset is not None
    assert asset.content_hash == original_hash
