"""The export shows a busy cursor, and its final report speaks the next step."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
from pytestqt.qtbot import QtBot

from infiniteprep.services.export.rekordbox_xml import RekordboxXmlAdapter
from infiniteprep.services.export.report import DestinationReport
from infiniteprep.ui import export_report_dialog, library_export
from infiniteprep.ui.export_report_dialog import ExportReportDialog
from infiniteprep.ui.export_report_model import summary_text
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository

EMPTY_REPORT = DestinationReport(RekordboxXmlAdapter.key, "rekordbox", ())
NOTE = "Saved to out.xml."


def is_busy() -> bool:
    """Return True while the busy cursor shows."""
    cursor = QApplication.overrideCursor()
    return cursor is not None and cursor.shape() is Qt.CursorShape.WaitCursor


def test_report_speaks_next_step(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    """A screen reader hears the note once, and the dialog keeps it in its description."""
    spoken: list[str] = []
    monkeypatch.setattr(export_report_dialog, "announce", lambda _widget, text: spoken.append(text))
    report = ExportReportDialog(EMPTY_REPORT, lambda _key, _items: None, note=NOTE)
    qtbot.addWidget(report)

    report.show()
    report.hide()
    report.show()

    assert spoken == [NOTE]
    assert report.accessibleDescription() == f"{summary_text(EMPTY_REPORT)} {NOTE}"


def test_busy_cursor_covers_work(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Each long step shows the busy cursor. No dialog shows it."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    seen: list[tuple[str, bool]] = []
    for name in ("build_preparation_model", "preview_export", "run_export"):
        step = getattr(library_export, name)

        def watch(*args: object, name: str = name, step: Callable[..., object] = step) -> object:
            seen.append((name, is_busy()))
            return step(*args)

        monkeypatch.setattr(library_export, name, watch)

    def accept(_dialog: ExportReportDialog) -> QDialog.DialogCode:
        seen.append(("dialog", is_busy()))
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ExportReportDialog, "exec", accept)
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args: (str(tmp_path / "out.xml"), "")
    )

    library_export.export_rekordbox_library(None, repository, [FILE_ID], [])

    assert seen == [
        ("build_preparation_model", True),
        ("preview_export", True),
        ("dialog", False),
        ("run_export", True),
        ("dialog", False),
    ]


def test_failed_read_ends_busy(qtbot: QtBot, monkeypatch: pytest.MonkeyPatch) -> None:
    """The message about a failed read shows without the busy cursor."""
    seen: list[bool] = []
    monkeypatch.setattr(library_export, "show_plain_message", lambda *_args: seen.append(is_busy()))

    repository = build_memory_repository()
    assert library_export.export_rekordbox_library(None, repository, ["gone"], []) is None
    assert seen == [False]
