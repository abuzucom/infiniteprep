"""The preview says what Export does, and the replace question names the final file."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QFileDialog
from pytestqt.qtbot import QtBot

from infiniteprep.services.export.rekordbox_xml import RekordboxXmlAdapter
from infiniteprep.services.export.report import DestinationReport
from infiniteprep.ui import library_export
from infiniteprep.ui.export_report_dialog import ExportReportDialog
from infiniteprep.ui.export_report_model import summary_text

EMPTY_REPORT = DestinationReport(RekordboxXmlAdapter.key, "rekordbox", ())


def test_preview_speaks_export_effect(qtbot: QtBot) -> None:
    """A screen reader hears that only Export writes the file."""
    preview = ExportReportDialog(EMPTY_REPORT, lambda _key, _items: None, confirm_label="Export")
    qtbot.addWidget(preview)

    expected = "Press Export to write the file. Cancel writes nothing."
    assert preview.confirm_btn.accessibleDescription() == expected
    assert preview.accessibleDescription() == f"{summary_text(EMPTY_REPORT)} {expected}"


def test_report_speaks_summary_only(qtbot: QtBot) -> None:
    """A finished report promises no write."""
    report = ExportReportDialog(EMPTY_REPORT, lambda _key, _items: None)
    qtbot.addWidget(report)

    assert report.accessibleDescription() == summary_text(EMPTY_REPORT)
    assert report.confirm_btn.accessibleDescription() == ""


def test_replace_question_explains_suffix(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """The question names the chosen name and the name with .xml."""
    (tmp_path / "set.xml").write_bytes(b"old")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(tmp_path / "set"), ""))
    asked: list[str] = []
    monkeypatch.setattr(
        library_export, "ask_plain_question", lambda *args: bool(asked.append(args[2]))
    )

    assert library_export._ask_destination(None, []) is None
    assert asked == ["set will be saved as set.xml. That file already exists. Replace it?"]
