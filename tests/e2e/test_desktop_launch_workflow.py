"""End-to-end desktop workflow through launch_desktop_app and the window it builds.

The launch runs as in the packaged app up to the Qt event loop. QApplication.exec
returns at once and hands back the shown MainWindow. The tests drive these steps:

- a folder import into storage under tmp_path
- Identify and Analyze on the real AnalysisPool with one worker
- one approved BPM proposal
- a queued write from WritePlanDialog
- a restore from JournalDialog
- the Settings, Transcode, and playlist export actions

Modal dialogs cannot run inside a test. Each dialog class keeps its real setup. Its
exec runs the button action of the dialog.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import keyring
import pytest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QWidget

from infiniteprep import main as main_module
from infiniteprep import storage_paths as storage_paths_module
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.config.settings import AppSettings, SettingsManager
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, OperationStatus
from infiniteprep.services.job_orchestrator import BatchKind, BatchState, QueuedBatch
from infiniteprep.startup_storage import DATABASE_FILE_NAME, OpenedStorage
from infiniteprep.ui import detail_panel as detail_panel_module
from infiniteprep.ui import journal_dialog as journal_dialog_module
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui.audio_player import AudioPreviewWidget
from infiniteprep.ui.journal_dialog import JournalDialog
from infiniteprep.ui.main_window import MainWindow
from infiniteprep.ui.settings_dialog import SettingsDialog
from infiniteprep.ui.theme import NATIVE_THEME
from infiniteprep.ui.write_plan_dialog import WritePlanDialog
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_keyring import MemoryKeyring
from tests.fixtures.qt_dialogs import DialogRecorder

EXEC_EXIT_CODE = 0
# Worker start-up under the spawn method takes seconds on a slow runner.
BATCH_TIMEOUT_MS = 180_000
ANALYSIS_WORKERS = 1
TRACK_SECONDS = 4.0
TRACK_BPM = 125.0
TRACK_TAGS = {"artist": "Deep Dish", "title": "The Dream"}
TRACK_NAME = "A1_the_dream.wav"
PLAYLIST_NAME = "set.m3u8"
# The written BPM tag holds the approved value at the configured decimal places.
BPM_ROUNDING_TOLERANCE = 0.5


@dataclass
class LaunchedApp:
    """The window launch_desktop_app showed, its repository, and the recorded prompts."""

    window: MainWindow
    repository: Repository
    dialogs: DialogRecorder
    opened_dialogs: list[str] = field(default_factory=list)


def preview_without_device(
    parent: QWidget | None = None,
    enable_multimedia_backend: bool = False,
    *,
    settings_manager: Any,
) -> AudioPreviewWidget:
    """Build the real preview widget without a media player.

    A CI runner has no audio device. The desktop launch passes True for the backend.
    This stand-in drops the flag.
    """
    _ = enable_multimedia_backend
    return AudioPreviewWidget(parent, settings_manager=settings_manager)


def capture_window_exec(captured: list[MainWindow]) -> Callable[..., int]:
    """Return a QApplication.exec stand-in that keeps the shown MainWindow and returns."""

    def capture(*_args: object) -> int:
        captured.extend(
            widget
            for widget in QApplication.topLevelWidgets()
            if isinstance(widget, MainWindow) and widget.isVisible()
        )
        return EXEC_EXIT_CODE

    return capture


def install_dialog_actions(monkeypatch: pytest.MonkeyPatch, opened: list[str]) -> None:
    """Make each modal dialog press its action button instead of waiting for input."""

    def apply_preview(dialog: WritePlanDialog) -> int:
        opened.append("write")
        dialog.execute_safe_writes()
        return dialog.result()

    def restore_newest(dialog: JournalDialog) -> int:
        opened.append("journal")
        dialog._restore_selected()
        dialog.accept()
        return dialog.result()

    def close_settings(dialog: SettingsDialog) -> int:
        opened.append("settings")
        dialog.reject()
        return dialog.result()

    def record_message(_parent: QWidget | None, _icon: object, title: str, _text: str) -> None:
        opened.append(f"message: {title}")

    monkeypatch.setattr(WritePlanDialog, "exec", apply_preview)
    monkeypatch.setattr(JournalDialog, "exec", restore_newest)
    monkeypatch.setattr(SettingsDialog, "exec", close_settings)
    monkeypatch.setattr(journal_dialog_module, "ask_plain_question", lambda *_args: True)
    # The window and the journal import the message helper by name. Each copy is patched.
    monkeypatch.setattr(journal_dialog_module, "show_plain_message", record_message)
    monkeypatch.setattr(main_window_module, "show_plain_message", record_message)


@pytest.fixture
def launched_app(
    qtbot: Any, monkeypatch: pytest.MonkeyPatch, restore_keyring: None
) -> Iterator[LaunchedApp]:
    """Run launch_desktop_app on storage under tmp_path and yield the shown window."""
    keyring.set_keyring(MemoryKeyring())
    locations = storage_paths_module.current()
    locations.data_dir.mkdir(parents=True, exist_ok=True)
    SettingsManager().save(AppSettings(theme=NATIVE_THEME, analysis_workers=ANALYSIS_WORKERS))
    repository = Repository(DatabaseManager(locations.data_dir / DATABASE_FILE_NAME))
    notices: list[str] = []
    captured: list[MainWindow] = []
    opened_dialogs: list[str] = []

    def record_notice(_parent: QWidget | None, title: str, _body: str) -> None:
        notices.append(title)

    monkeypatch.setattr(
        main_module, "open_storage", lambda *_a, **_k: OpenedStorage(locations, repository)
    )
    monkeypatch.setattr(main_module, "_show_usb_recovery_notice", record_notice)
    monkeypatch.setattr(detail_panel_module, "AudioPreviewWidget", preview_without_device)
    monkeypatch.setattr(QApplication, "exec", capture_window_exec(captured))
    dialogs = DialogRecorder(QMessageBox.StandardButton.Yes)
    dialogs.install(monkeypatch)
    install_dialog_actions(monkeypatch, opened_dialogs)

    assert main_module.launch_desktop_app() == EXEC_EXIT_CODE
    [window] = captured
    qtbot.addWidget(window)
    assert notices == []
    yield LaunchedApp(window, repository, dialogs, opened_dialogs)
    window.close()
    repository.db.close()


def wait_for_batch(qtbot: Any, window: MainWindow, kind: BatchKind) -> QueuedBatch:
    """Wait until the queue is idle and return the batch that finished last."""
    qtbot.waitUntil(lambda: not window.batch_queue.is_busy(), timeout=BATCH_TIMEOUT_MS)
    batch = window.batch_queue.queue.finished()[-1]
    assert batch.kind is kind
    assert batch.state is BatchState.COMPLETED
    return batch


def import_and_analyze(qtbot: Any, app: LaunchedApp, crate: Path) -> str:
    """Import the crate, run Identify and Analyze, and return the one file id."""
    app.window.start_folder_import(crate)
    wait_for_batch(qtbot, app.window, BatchKind.IMPORT)
    [file_id] = app.window.visible_file_ids

    app.window._trigger_analyze_all()
    wait_for_batch(qtbot, app.window, BatchKind.ANALYZE)

    assert app.repository.list_analysis_results(file_id)
    return file_id


def approve_bpm_proposal(app: LaunchedApp, file_id: str) -> float:
    """Approve the analyzer BPM proposal of file_id and return its value."""
    bpm_proposals = [
        proposal
        for proposal in app.repository.list_field_proposals(file_id)
        if proposal.field_name == FieldName.BPM.value
    ]
    assert bpm_proposals
    proposal = bpm_proposals[0]
    assert app.window.review_service.accept_proposal(proposal.id) is True
    app.window.refresh_file_table()
    return float(proposal.proposed_value)


def write_and_restore(qtbot: Any, app: LaunchedApp, track: Path, approved_bpm: float) -> None:
    """Write the approved tag through WritePlanDialog, then restore it through JournalDialog."""
    original_bytes = track.read_bytes()

    app.window._trigger_open_write_dialog()
    wait_for_batch(qtbot, app.window, BatchKind.WRITE)

    written_tags = MetadataTagAdapter().read_metadata(track).standard_tags
    assert float(written_tags[FieldName.BPM.value]) == pytest.approx(
        approved_bpm, abs=BPM_ROUNDING_TOLERANCE
    )
    assert track.read_bytes() != original_bytes

    app.window._trigger_open_journal()

    assert track.read_bytes() == original_bytes
    statuses = [record.operation_status for record in app.repository.list_change_records()]
    assert OperationStatus.RESTORED in statuses


def test_launch_workflow_writes_and_restores(
    qtbot: Any, tmp_path: Path, launched_app: LaunchedApp
) -> None:
    """The launched window imports, analyzes, writes an approved tag, and restores it."""
    crate = tmp_path / "crate"
    track = create_wav_fixture(
        crate / TRACK_NAME, duration_sec=TRACK_SECONDS, bpm=TRACK_BPM, tags=TRACK_TAGS
    )

    file_id = import_and_analyze(qtbot, launched_app, crate)
    approved_bpm = approve_bpm_proposal(launched_app, file_id)
    write_and_restore(qtbot, launched_app, track, approved_bpm)

    assert launched_app.opened_dialogs == ["write", "journal"]


def test_launch_wires_remaining_actions(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, launched_app: LaunchedApp
) -> None:
    """Settings, Transcode, and playlist export run through the launch wiring."""
    crate = tmp_path / "crate"
    create_wav_fixture(crate / TRACK_NAME, duration_sec=TRACK_SECONDS, tags=TRACK_TAGS)
    window = launched_app.window
    window.start_folder_import(crate)
    wait_for_batch(qtbot, window, BatchKind.IMPORT)
    destination = tmp_path / PLAYLIST_NAME
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_a, **_k: (str(destination), ""))

    window._trigger_open_settings()
    window._trigger_transcode_batch()
    wait_for_batch(qtbot, window, BatchKind.TRANSCODE)
    window._trigger_export_playlist()

    assert launched_app.opened_dialogs == ["settings"]
    assert window.isVisible()
    assert len(launched_app.dialogs.texts("question")) == 1
    assert TRACK_NAME in destination.read_text(encoding="utf-8")
    assert any("Exported" in text for text in launched_app.dialogs.texts("information"))
