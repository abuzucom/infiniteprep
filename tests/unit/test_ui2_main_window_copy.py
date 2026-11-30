"""Tests for the plain copy of the main window, its table, and its sidebar (#342 item 12)."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QLabel, QMessageBox

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.job_orchestrator import BatchKind, BatchState, QueuedBatch
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui.library_sidebar import FILTER_LABELS
from infiniteprep.ui.main_window import (
    CLOSE_STAY,
    TABLE_COLUMNS,
    MainWindow,
    format_analyze_label,
    format_approved_count,
    format_warning_summary,
)
from infiniteprep.ui.workflow import LibraryFilter, WorkflowStage
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.call_recorder import CallRecorder
from tests.fixtures.memory_settings import MemorySettingsManager
from tests.fixtures.qt_dialogs import MESSAGE_TEXT_INDEX, MESSAGE_TITLE_INDEX

EMPTY_LIBRARY = 0
ONE_TRACK = 1
TRACK_SECONDS = 0.5
# Positional argument index of the caption in both QFileDialog calls, after the parent.
DIALOG_CAPTION_INDEX = 1
# Positional argument index of QFileDialog.getSaveFileName(parent, caption, directory, filter).
SAVE_FILTER_INDEX = 3
NO_VISIBLE_FILES_COPY = "Nothing here yet. Add a folder or clear your filters."
CLOSE_PROMPT_COPY = (
    "You still have work running. If you quit now, it stops after the current file "
    "and anything waiting is dropped. A cancelled import saves nothing."
)
# Qt ignores QMessageBox window titles on macOS, as the macOS guidelines require.
MESSAGE_BOX_DROPS_TITLE = sys.platform == "darwin"


def expected_box_title(title: str) -> str:
    """Return the window title a QMessageBox reports on this platform."""
    return "" if MESSAGE_BOX_DROPS_TITLE else title


def test_column_headers_are_plain() -> None:
    """The library columns use short names. Label / Cat# keeps both parts."""
    assert TABLE_COLUMNS == (
        "Filename",
        "Format",
        "Duration",
        "Artist",
        "Title",
        "Mix",
        "Label / Cat#",
        "BPM",
        "Key",
        "Status",
        "Issues",
    )


def test_issue_cell_counts_issues() -> None:
    """The Issues cell counts issues, with the noun that fits the count."""
    assert format_warning_summary([]) == ""
    assert format_warning_summary(["clipping"]) == "1 issue"
    assert format_warning_summary(["a", "b", "c"]) == "3 issues"


def test_sidebar_filters_are_plain() -> None:
    """The sidebar names its filters in plain words."""
    assert FILTER_LABELS == {
        LibraryFilter.ALL: "All tracks",
        LibraryFilter.NEEDS_REVIEW: "Needs review",
        LibraryFilter.HAS_WARNINGS: "With issues",
        LibraryFilter.READY_TO_WRITE: "Ready to save",
    }


def build_window(qtbot: Any, tmp_path: Path, track_count: int, **callbacks: Any) -> MainWindow:
    """Build a main window over a library of track_count imported WAV files."""
    repository = Repository(DatabaseManager(tmp_path / "copy.sqlite3"))
    import_service = ImportService(repository, MetadataTagAdapter())
    paths = [
        create_wav_fixture(tmp_path / "crate" / f"track{index}.wav", duration_sec=TRACK_SECONDS)
        for index in range(track_count)
    ]
    if paths:
        import_service.import_paths(paths)
    window = MainWindow(repository, import_service, ReviewService(repository), **callbacks)
    qtbot.addWidget(window)
    return window


@pytest.fixture
def memory_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the window settings in memory."""
    monkeypatch.setattr(main_window_module, "SettingsManager", MemorySettingsManager)


def test_action_titles_messages_are_plain(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_settings: None
) -> None:
    """Each toolbar action on an empty view shows its plain title and the empty message."""
    write_calls = CallRecorder()
    transcode_calls = CallRecorder()
    export_calls = CallRecorder()
    window = build_window(
        qtbot,
        tmp_path,
        EMPTY_LIBRARY,
        on_open_write_dialog=write_calls,
        on_transcode_batch=transcode_calls,
        on_export_playlist=export_calls,
    )
    shown = CallRecorder(MESSAGE_TITLE_INDEX, MESSAGE_TEXT_INDEX)
    monkeypatch.setattr(main_window_module, "show_plain_message", shown)
    stage_buttons = window.workflow_bar.stage_buttons

    for stage in (
        WorkflowStage.ANALYZE,
        WorkflowStage.REVIEW,
        WorkflowStage.APPLY,
        WorkflowStage.EXPORT,
    ):
        stage_buttons[stage].click()
    window.transcode_btn.click()

    assert shown == [
        ("Analyze", NO_VISIBLE_FILES_COPY),
        ("Approve all matches", NO_VISIBLE_FILES_COPY),
        ("Review changes", NO_VISIBLE_FILES_COPY),
        ("Export playlist", NO_VISIBLE_FILES_COPY),
        ("Transcode", NO_VISIBLE_FILES_COPY),
    ]
    assert write_calls == []
    assert transcode_calls == []
    assert export_calls == []


def test_file_dialogs_use_plain_titles(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, memory_settings: None
) -> None:
    """The folder picker and the playlist save dialog show plain titles and filters."""
    export_calls = CallRecorder()
    window = build_window(qtbot, tmp_path, ONE_TRACK, on_export_playlist=export_calls)
    folder_dialogs = CallRecorder(DIALOG_CAPTION_INDEX, reply="")
    save_dialogs = CallRecorder(DIALOG_CAPTION_INDEX, SAVE_FILTER_INDEX, reply=("", ""))
    monkeypatch.setattr(main_window_module.QFileDialog, "getExistingDirectory", folder_dialogs)
    monkeypatch.setattr(main_window_module.QFileDialog, "getSaveFileName", save_dialogs)

    window.workflow_bar.stage_buttons[WorkflowStage.IMPORT].click()
    window.export_playlist_btn.click()

    assert folder_dialogs == ["Choose a music folder"]
    assert save_dialogs == [("Export playlist", "Playlist (*.m3u8)")]
    assert export_calls == []


def test_batch_boxes_use_plain_titles(qtbot: Any, tmp_path: Path, memory_settings: None) -> None:
    """The batch result box and the failed import box show plain titles."""
    window = build_window(qtbot, tmp_path, EMPTY_LIBRARY)

    window.show_batch_result(
        QueuedBatch(
            id="analyze-batch",
            kind=BatchKind.ANALYZE,
            label="Analyze 1 file",
            state=BatchState.COMPLETED,
        )
    )
    window.show_batch_result(
        QueuedBatch(
            id="import-batch",
            kind=BatchKind.IMPORT,
            label="Import",
            state=BatchState.FAILED,
        )
    )

    result_box = window.batch_result_box
    failure_box = window.import_failure_box
    assert result_box is not None
    assert failure_box is not None
    assert result_box.windowTitle() == expected_box_title("Results")
    assert failure_box.windowTitle() == expected_box_title("Import failed")
    result_box.close()
    failure_box.close()


def test_close_prompt_uses_plain_copy(qtbot: Any, tmp_path: Path, memory_settings: None) -> None:
    """The close prompt shows its plain title, text, and two plain choices."""
    window = build_window(qtbot, tmp_path, EMPTY_LIBRARY)
    seen: list[tuple[str, str, list[str]]] = []

    def read_and_dismiss() -> None:
        box = window.findChildren(QMessageBox)[0]
        button_texts = sorted(button.text().replace("&", "") for button in box.buttons())
        seen.append((box.windowTitle(), box.text(), button_texts))
        box.reject()

    QTimer.singleShot(0, read_and_dismiss)

    assert window.ask_close_during_import() == CLOSE_STAY
    assert seen == [
        (expected_box_title("Still working"), CLOSE_PROMPT_COPY, ["Keep working", "Quit now"])
    ]


def test_key_format_label_names_picker(qtbot: Any, tmp_path: Path, memory_settings: None) -> None:
    """The key notation picker carries the plain Key format label as its buddy."""
    window = build_window(qtbot, tmp_path, EMPTY_LIBRARY)

    buddy_texts = [
        label.text()
        for label in window.findChildren(QLabel)
        if label.buddy() is window.key_notation_combo
    ]

    assert buddy_texts == ["&Key format:"]


def test_counts_use_right_noun() -> None:
    """The approve result and the Analyze batch name fit their counts."""
    assert format_approved_count(1) == "Approved 1 field."
    assert format_approved_count(3) == "Approved 3 fields."
    assert format_analyze_label(1) == "Analyze 1 file"
    assert format_analyze_label(3) == "Analyze 3 files"


def test_window_title_is_app_name(qtbot: Any, tmp_path: Path) -> None:
    """The main window title is the app name alone."""
    repository = Repository(DatabaseManager(tmp_path / "copy.sqlite3"))
    window = MainWindow(
        repository, ImportService(repository, MetadataTagAdapter()), ReviewService(repository)
    )
    qtbot.addWidget(window)

    assert window.windowTitle() == "InfinitePrep"
