"""Tests that collections, queues, and dialogs report what really happened."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QLabel, QWidget

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, KeyDisplayNotation
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.job_orchestrator import BatchKind
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.usb.recovery import UsbRecoveryJournalStore
from infiniteprep.services.usb.targets import TargetCandidate
from infiniteprep.services.write_service import WriteService
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui import theme
from infiniteprep.ui.batch_queue import BatchQueueController, count_finished_files
from infiniteprep.ui.collection_pane import CollectionPane
from infiniteprep.ui.folder_import import FolderImportController
from infiniteprep.ui.history_model import BACKUP_MISSING_TEXT, BACKUP_READY_TEXT
from infiniteprep.ui.journal_dialog import JournalDialog
from infiniteprep.ui.library_import_dialog import LibraryImportDialog
from infiniteprep.ui.library_import_model import EMPTY_LIST_TEXT, UNREADABLE_FILE_TEXT
from infiniteprep.ui.main_window import CLOSE_CANCEL, MainWindow
from infiniteprep.ui.recovery_dialog import MARK_FINISHED_QUESTION
from infiniteprep.ui.stuck_file_watcher import StuckFileWatcher, StuckPrompt
from infiniteprep.ui.usb_recovery_dialog import UsbRecoveryDialog
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.batch_jobs import GatedJobs
from tests.fixtures.memory_repository import build_memory_repository
from tests.fixtures.memory_settings import MemorySettingsManager
from tests.unit.test_collection_pane import add_track
from tests.unit.test_library_import_readable_formats import build_library
from tests.unit.test_usb_recovery_dialog import _build_match
from tests.unit.usb_manifest_support import build_manifest
from tests.unit.usb_preflight_support import build_inspection, build_partition

SIGNAL_TIMEOUT_MS = 10_000
SHORT_LIMIT_MS = 20


@pytest.fixture
def pane(qtbot: Any) -> CollectionPane:
    """Return a pane over a library with three tracks."""
    repo = build_memory_repository()
    for name in ("one", "two", "three"):
        add_track(repo, name)
    widget = CollectionPane(repo)
    qtbot.addWidget(widget)
    return widget


def open_collection(pane: CollectionPane, item_id: str) -> None:
    """Show one collection in the pane."""
    pane.refresh()
    pane.select_item(item_id)


def test_remove_takes_only_selected_rows(pane: CollectionPane) -> None:
    """Removing one copy of a repeated track keeps the other copy."""
    collections = pane._repository.collections
    playlist = collections.create_playlist("Loop", allow_repeats=True)
    collections.set_playlist_tracks(playlist.id, ["one", "two", "one"])
    open_collection(pane, playlist.id)
    pane.tracks.item(2).setSelected(True)
    pane.remove_selected_tracks()
    assert collections.playlist_tracks(playlist.id) == ["one", "two"]
    assert pane.status_label.text() == "Removed 1 track(s)."


def test_crate_offers_no_moves(pane: CollectionPane) -> None:
    """A crate has no order, so neither the buttons, a drag, nor a shortcut moves a track."""
    collections = pane._repository.collections
    crate = collections.create_crate("Favourites")
    collections.set_crate_tracks(crate.id, {"one", "two"})
    open_collection(pane, crate.id)
    before = pane._listed_track_ids()
    assert not pane.move_up_button.isEnabled()
    assert pane.remove_button.isEnabled()
    assert pane.tracks.dragDropMode() == QAbstractItemView.DragDropMode.NoDragDrop
    pane.tracks.item(1).setSelected(True)
    pane.move_selected_track(-1)
    assert pane._listed_track_ids() == before
    assert pane.status_label.text() == ""


def test_manual_playlist_offers_moves(pane: CollectionPane) -> None:
    """A manual playlist keeps its move buttons and its drag reorder."""
    playlist = pane._repository.collections.create_playlist("Warmup")
    open_collection(pane, playlist.id)
    assert pane.move_up_button.isEnabled()
    assert pane.tracks.dragDropMode() == QAbstractItemView.DragDropMode.InternalMove


def test_saved_search_offers_no_moves(pane: CollectionPane) -> None:
    """A playlist that follows a saved search takes its order from the search."""
    playlist = pane._repository.collections.create_playlist("Smart")
    pane._repository.db.connect().execute(
        "UPDATE collections SET search_query = 'one', search_notation = ? WHERE id = ?",
        (KeyDisplayNotation.CAMELOT.value, playlist.id),
    )
    open_collection(pane, playlist.id)
    assert not pane.move_down_button.isEnabled()


def test_failed_move_keeps_warning_status(
    pane: CollectionPane, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A move that the library refuses never reports success."""
    collections = pane._repository.collections
    playlist = collections.create_playlist("Warmup")
    collections.set_playlist_tracks(playlist.id, ["one", "two"])
    open_collection(pane, playlist.id)

    def refuse(*_args: object) -> None:
        raise ValueError("refused")

    monkeypatch.setattr(collections, "set_playlist_tracks", refuse)
    monkeypatch.setattr(pane, "_show_warning", pane.set_status)
    pane.tracks.item(1).setSelected(True)
    pane.move_selected_track(-1)
    assert pane.status_label.text() == "refused"


def test_job_progress_counts_finished_files() -> None:
    """A report before file N counts N minus one finished files."""
    reports: list[tuple[int, int, str]] = []
    progress = count_finished_files(lambda *report: reports.append(report))
    progress(1, 3, "a")
    progress(3, 3, "c")
    assert reports == [(0, 3, "a"), (2, 3, "c")]


def test_import_progress_counts_finished_files(qtbot: Any, tmp_path: Path) -> None:
    """A queued import shows the finished files too."""
    parent = QWidget()
    qtbot.addWidget(parent)
    repository = Repository(DatabaseManager(tmp_path / "queue.sqlite3"))
    importer = FolderImportController(ImportService(repository), parent, show_progress_dialog=False)
    controller = BatchQueueController(importer, repository.db.close, parent)
    controller.queue.enqueue(BatchKind.IMPORT, "Import")
    batch = controller.queue.start_next()
    assert batch is not None
    controller._on_import_progress(1, 4, "/music/a.wav")
    assert batch.progress_done == 0
    repository.db.close()


def test_partial_stuck_prompts_keep_defaults(qtbot: Any, tmp_path: Path) -> None:
    """A replaced prompt of one batch kind leaves the other kinds with their defaults."""
    parent = QWidget()
    repository = Repository(DatabaseManager(tmp_path / "queue.sqlite3"))
    importer = FolderImportController(ImportService(repository), parent, show_progress_dialog=False)
    prompts = {BatchKind.ANALYZE: StuckPrompt("Analysis", "text", 60_000)}
    controller = BatchQueueController(importer, repository.db.close, parent, stuck_prompts=prompts)
    jobs = GatedJobs()
    jobs.gate.set()
    with qtbot.waitSignal(controller.idle, timeout=SIGNAL_TIMEOUT_MS):
        controller.enqueue_job(BatchKind.TRANSCODE, "transcode", jobs.make("transcode"))
    assert jobs.log == ["transcode"]
    parent.deleteLater()


def test_closed_stuck_prompt_returns(qtbot: Any) -> None:
    """Closing the prompt by its title bar waits another limit, as Keep waiting does."""
    parent = QWidget()
    qtbot.addWidget(parent)
    watcher = StuckFileWatcher(
        parent, StuckPrompt("Title", "text", SHORT_LIMIT_MS), lambda: True, exit_code=1
    )
    watcher.start()
    qtbot.waitUntil(lambda: watcher.stuck_box is not None, timeout=SIGNAL_TIMEOUT_MS)
    first = watcher.stuck_box
    first.close()
    qtbot.waitUntil(
        lambda: watcher.stuck_box is not None and watcher.stuck_box is not first,
        timeout=SIGNAL_TIMEOUT_MS,
    )
    watcher.stop()


def test_quit_after_queue_drains_closes(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Quit now closes the window when the last batch ends behind the prompt."""
    monkeypatch.setattr(main_window_module, "SettingsManager", MemorySettingsManager)
    repository = Repository(DatabaseManager(tmp_path / "library.sqlite3"))
    window = MainWindow(repository, ImportService(repository), ReviewService(repository))
    qtbot.addWidget(window)
    jobs = GatedJobs()

    def quit_after_drain() -> str:
        jobs.gate.set()
        qtbot.waitUntil(lambda: not window.batch_queue.is_busy(), timeout=SIGNAL_TIMEOUT_MS)
        return CLOSE_CANCEL

    monkeypatch.setattr(window, "ask_close_during_import", quit_after_drain)
    window.show()
    window.queue_batch(BatchKind.ANALYZE, "first", jobs.make("first"))
    window.close()
    assert not window.isVisible()


def test_unreadable_choice_gives_reason(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A chosen file that no reader supports never selects another library."""
    listed = build_library("/music/collection.nml", "traktor")
    dialog = LibraryImportDialog([listed], readable_formats=["traktor"])
    qtbot.addWidget(dialog)
    notes = tmp_path / "notes.txt"
    notes.write_text("notes", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(notes), ""))
    dialog._choose_file()
    assert dialog._chosen is None
    assert dialog.found_list.count() == 1
    assert dialog.found_details.text() == UNREADABLE_FILE_TEXT


def test_unreadable_choice_keeps_empty_text(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The empty list keeps its explanation after an unreadable choice."""
    dialog = LibraryImportDialog([])
    qtbot.addWidget(dialog)
    notes = tmp_path / "notes.txt"
    notes.write_text("notes", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_k: (str(notes), ""))
    dialog._choose_file()
    assert dialog.found_list.item(0).text() == EMPTY_LIST_TEXT


def test_missing_backup_disables_restore(qtbot: Any, tmp_path: Path) -> None:
    """History offers Restore only while the backup file exists."""
    repo = build_memory_repository()
    track = create_wav_fixture(tmp_path / "a.wav", duration_sec=0.5)
    file_id = ImportService(repo).import_paths([track]).imported_files[0].id
    ReviewService(repo).set_manual_field_value(file_id, FieldName.ARTIST.value, "Sasha")
    service = WriteService(repo, backup_dir=tmp_path / "backups")
    record = service.apply_single_plan(service.build_batch_preview([file_id])[0])
    dialog = JournalDialog(repo, service)
    qtbot.addWidget(dialog)
    assert dialog.backup_label.text() == BACKUP_READY_TEXT
    Path(record.backup_reference).unlink()
    dialog.refresh_journal()
    assert dialog.backup_label.text() == BACKUP_MISSING_TEXT
    assert not dialog.restore_btn.isEnabled()


def test_keep_question_names_history() -> None:
    """The question says that History can still restore the file."""
    assert "no longer" not in MARK_FINISHED_QUESTION
    assert "History" in MARK_FINISHED_QUESTION


def test_usb_dialog_describes_matched_partition(qtbot: Any, tmp_path: Path) -> None:
    """A drive matched by serial and marker shows the partition that holds the marker."""
    base = _build_match(requires_confirmation=False)
    drive = base.entry.drive_identity
    other = build_partition(label="OTHER", uuid="AAAA", mount_points=("/media/other",))
    matched = build_partition(label="MATCHED", uuid=None, mount_points=(str(tmp_path),))
    inspection = build_inspection(drive=drive, partitions=(other, matched))
    entry = replace(base.entry, volume_uuid="OLD", mount_point="/media/old")
    store = UsbRecoveryJournalStore(tmp_path / "journal.json", allowed_root=tmp_path)
    marker = build_manifest(export_id=entry.export_id, state="in_progress", completed_at_utc=None)
    store.start_export(entry, tmp_path, marker)
    match = store.match_reconnected_target(TargetCandidate(drive.name, inspection, None))
    assert match is not None
    dialog = UsbRecoveryDialog(match)
    qtbot.addWidget(dialog)
    texts = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    assert "MATCHED" in texts
    assert "OTHER" not in texts


def test_completed_export_is_not_offered(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A finished export whose journal update failed is not offered as interrupted."""
    base = _build_match(requires_confirmation=False)
    partition = build_partition(uuid=base.entry.volume_uuid, mount_points=(str(tmp_path),))
    inspection = build_inspection(drive=base.entry.drive_identity, partitions=(partition,))
    entry = replace(base.entry, mount_point=str(tmp_path))
    store = UsbRecoveryJournalStore(tmp_path / "journal.json", allowed_root=tmp_path)
    store.save_entries([entry])

    def refuse(*_args: object) -> None:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(store, "save_entries", refuse)
        with pytest.raises(OSError, match="disk full"):
            store.complete_export(
                entry.export_id, tmp_path, build_manifest(export_id=entry.export_id)
            )
    candidate = TargetCandidate(inspection.drive.name, inspection, None)
    assert store.match_reconnected_target(candidate) is None


def test_unread_theme_reports_failure(qapp: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A theme file that qt-material cannot read never counts as applied."""
    previous = qapp.styleSheet()

    class SilentMaterial:
        """Return without a style sheet, as qt-material does for an unreadable file."""

        @staticmethod
        def apply_stylesheet(*_args: object, **_kwargs: object) -> None:
            """Leave the application as it is."""

    monkeypatch.setattr(theme, "_load_qt_material", lambda: SilentMaterial)
    monkeypatch.setattr(theme, "_theme_failure_reason", lambda _resolved: "")
    try:
        qapp.setStyleSheet(f"QLabel {{ color: red; }}\n{theme.APP_SHEET_MARKER}")
        assert not theme.apply_application_theme(qapp, theme.DEFAULT_DARK_THEME).applied
    finally:
        qapp.setStyleSheet(previous)
