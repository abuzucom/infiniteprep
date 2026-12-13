"""Desktop launch through the real open_storage on a library saved by another app version.

An older library must reach the current schema with its rows and a verified backup, and a
newer library must go through the Restore prompt before the window opens.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import keyring
import pytest
from PySide6.QtWidgets import QApplication, QWidget

from infiniteprep import main as main_module
from infiniteprep import storage_paths
from infiniteprep.config.settings import AppSettings, SettingsManager
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.migrations import LATEST_VERSION, MIGRATIONS
from infiniteprep.db.migrations.backup import backup_path_for, read_backup_version
from infiniteprep.db.migrations.runner import migrate_database
from infiniteprep.startup_storage import DATABASE_FILE_NAME, QUIT_EXIT_CODE
from infiniteprep.storage_paths import StorageLocations, StorageRegistry
from infiniteprep.ui import detail_panel as detail_panel_module
from infiniteprep.ui.main_window import MainWindow
from infiniteprep.ui.theme import NATIVE_THEME
from tests.e2e.test_desktop_launch_workflow import (
    EXEC_EXIT_CODE,
    capture_window_exec,
    preview_without_device,
)
from tests.fixtures.memory_keyring import MemoryKeyring
from tests.fixtures.sqlite_version import read_user_version
from tests.fixtures.storage_fallback import redirect_user_dirs

# The later migration steps stay pending for the launch to run.
OLDER_VERSION = 3
NEWER_VERSION = LATEST_VERSION + 1
NEWER_ONLY_TABLE = "newer_only"
SOURCE_GROUP_ROW = ("group-1", "Crate", "folder", "/music/crate")
INSERT_SOURCE_GROUP_SQL = (
    "INSERT INTO source_groups (id, user_label, grouping_basis, original_folder) "
    "VALUES (?, ?, ?, ?)"
)
SELECT_SOURCE_GROUPS_SQL = "SELECT id, user_label FROM source_groups"
HAS_TABLE_SQL = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
CREATE_NEWER_TABLE_SQL = "CREATE TABLE newer_only (id INTEGER PRIMARY KEY)"
KEPT_COPY_PATTERN = f"{DATABASE_FILE_NAME}.newer-*"


@dataclass
class LaunchRecord:
    """The windows, prompts, errors, and notices one launch produced."""

    windows: list[MainWindow] = field(default_factory=list)
    prompts: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    restore_answer: bool = False


def prepare_per_user_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StorageLocations:
    """Point platformdirs below tmp_path, install an empty registry, and return the folders.

    open_storage resolves the per-user folders itself and configures the registry once. The
    registry from conftest is already configured, so the launch needs an empty one.
    """
    redirect_user_dirs(tmp_path, monkeypatch)
    monkeypatch.setattr(storage_paths, "STORAGE_REGISTRY", StorageRegistry())
    # The native theme keeps qt-material out of the launch.
    SettingsManager().save(AppSettings(theme=NATIVE_THEME))
    return storage_paths.per_user_locations()


def install_launch_stand_ins(monkeypatch: pytest.MonkeyPatch) -> LaunchRecord:
    """Replace the modal prompts and the Qt event loop with recorders and return the record."""
    record = LaunchRecord()

    def confirm_restore(message: str) -> bool:
        record.prompts.append(message)
        return record.restore_answer

    def record_notice(_parent: QWidget | None, title: str, _body: str) -> None:
        record.notices.append(title)

    monkeypatch.setattr(main_module, "confirm_library_restore", confirm_restore)
    monkeypatch.setattr(main_module, "show_storage_error", record.errors.append)
    monkeypatch.setattr(main_module, "_show_usb_recovery_notice", record_notice)
    monkeypatch.setattr(detail_panel_module, "AudioPreviewWidget", preview_without_device)
    monkeypatch.setattr(QApplication, "exec", capture_window_exec(record.windows))
    return record


def run_launch_record(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[LaunchRecord]:
    """Set up storage and stand-ins, yield the record, then close each launched window."""
    keyring.set_keyring(MemoryKeyring())
    prepare_per_user_storage(tmp_path, monkeypatch)
    record = install_launch_stand_ins(monkeypatch)
    yield record
    for window in record.windows:
        window.close()
        window.repo.db.close()


@pytest.fixture
def launch_record(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, restore_keyring: None
) -> Iterator[LaunchRecord]:
    """Yield the launch record for a launch on per-user storage under tmp_path."""
    yield from run_launch_record(tmp_path, monkeypatch)


def library_path() -> Path:
    """Return the library file that open_storage opens for a source run."""
    return storage_paths.per_user_locations().data_dir / DATABASE_FILE_NAME


def create_older_library(db_path: Path) -> None:
    """Build a library at OLDER_VERSION with the real runner and add one source group."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(db_path)) as connection:
        # No path means no backup. The launch under test must take the backup itself.
        migrate_database(connection, None, migrations=MIGRATIONS[:OLDER_VERSION])
        connection.execute(INSERT_SOURCE_GROUP_SQL, SOURCE_GROUP_ROW)
        connection.commit()


def create_newer_library(db_path: Path) -> None:
    """Migrate an older library with a backup, then mark it as saved by a newer app."""
    create_older_library(db_path)
    DatabaseManager(db_path).close()
    with closing(sqlite3.connect(db_path)) as connection, connection:
        connection.execute(CREATE_NEWER_TABLE_SQL)
        connection.execute(f"PRAGMA user_version = {NEWER_VERSION}")


def read_source_groups(db_path: Path) -> list[tuple[Any, ...]]:
    """Return the id and label of each source group in the database at db_path."""
    with closing(sqlite3.connect(db_path)) as connection:
        return [tuple(row) for row in connection.execute(SELECT_SOURCE_GROUPS_SQL).fetchall()]


def has_table(db_path: Path, table: str) -> bool:
    """Return whether the database at db_path holds a table named table."""
    with closing(sqlite3.connect(db_path)) as connection:
        row = connection.execute(HAS_TABLE_SQL, (table,)).fetchone()
    return row is not None


def take_launched_window(qtbot: Any, record: LaunchRecord) -> MainWindow:
    """Return the one window the launch showed and register it with qtbot."""
    [window] = record.windows
    qtbot.addWidget(window)
    return window


def test_launch_migrates_older_library(qtbot: Any, launch_record: LaunchRecord) -> None:
    """Launch migrates an older library, keeps its rows, and leaves a verified backup."""
    db_path = library_path()
    create_older_library(db_path)
    assert read_user_version(db_path) == OLDER_VERSION
    assert not backup_path_for(db_path).exists()

    assert main_module.launch_desktop_app() == EXEC_EXIT_CODE

    window = take_launched_window(qtbot, launch_record)
    expected_rows = [SOURCE_GROUP_ROW[:2]]
    assert window.repo.db.db_path == db_path.resolve()
    assert read_user_version(db_path) == LATEST_VERSION
    assert read_source_groups(db_path) == expected_rows
    assert backup_path_for(db_path).is_file()
    assert read_backup_version(db_path) == OLDER_VERSION
    assert read_source_groups(backup_path_for(db_path)) == expected_rows
    assert launch_record.prompts == []
    assert launch_record.errors == []


def test_launch_restore_confirmed_opens_backup(qtbot: Any, launch_record: LaunchRecord) -> None:
    """Confirming Restore installs the backup, keeps the newer copy, and opens the window."""
    db_path = library_path()
    create_newer_library(db_path)
    launch_record.restore_answer = True

    assert main_module.launch_desktop_app() == EXEC_EXIT_CODE

    take_launched_window(qtbot, launch_record)
    [message] = launch_record.prompts
    assert str(backup_path_for(db_path)) in message
    assert launch_record.errors == []
    assert read_user_version(db_path) == LATEST_VERSION
    assert read_source_groups(db_path) == [SOURCE_GROUP_ROW[:2]]
    assert not has_table(db_path, NEWER_ONLY_TABLE)
    [kept] = db_path.parent.glob(KEPT_COPY_PATTERN)
    assert kept.name in message
    assert read_user_version(kept) == NEWER_VERSION
    assert has_table(kept, NEWER_ONLY_TABLE)


def test_launch_restore_declined_quits_untouched(launch_record: LaunchRecord) -> None:
    """Declining Restore quits before any window opens and leaves every library file alone."""
    db_path = library_path()
    create_newer_library(db_path)
    launch_record.restore_answer = False

    assert main_module.launch_desktop_app() == QUIT_EXIT_CODE

    assert launch_record.windows == []
    assert len(launch_record.prompts) == 1
    assert launch_record.errors == []
    assert read_user_version(db_path) == NEWER_VERSION
    assert has_table(db_path, NEWER_ONLY_TABLE)
    assert backup_path_for(db_path).is_file()
    assert list(db_path.parent.glob(KEPT_COPY_PATTERN)) == []
