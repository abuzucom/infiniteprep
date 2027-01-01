"""The preview names its file, and a rekordbox library file is refused at once."""

from __future__ import annotations

from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog
from pytestqt.qtbot import QtBot

from infiniteprep.services.library_import import LocatedLibrary
from infiniteprep.services.library_import.locations import FormatId
from infiniteprep.ui import library_export
from infiniteprep.ui.export_report_dialog import ExportReportDialog
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository


@pytest.mark.parametrize(("is_present", "verb"), [(False, "writes"), (True, "replaces")])
def test_preview_names_target(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, is_present: bool, verb: str
) -> None:
    """The preview shows and speaks the path, and says when a file gets replaced."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    target = tmp_path / "out.xml"
    if is_present:
        target.write_bytes(b"old")
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_args: (str(target), ""))
    opened: list[ExportReportDialog] = []

    def reject(dialog: ExportReportDialog) -> QDialog.DialogCode:
        opened.append(dialog)
        return QDialog.DialogCode.Rejected

    monkeypatch.setattr(ExportReportDialog, "exec", reject)

    assert library_export.export_rekordbox_library(None, repository, [FILE_ID], []) is None

    (preview,) = opened
    note = f"Export {verb} {target}."
    assert preview.note_label.text() == note
    assert not preview.note_label.isHidden()
    spoken = preview.accessibleDescription()
    assert note in spoken
    assert spoken.endswith(preview.confirm_btn.accessibleDescription())


def test_library_refused_before_question(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A library name without .xml gets the refusal and no replace question."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    path = tmp_path / "rekordbox.xml"
    path.write_bytes(b"library")
    library = LocatedLibrary(FormatId.REKORDBOX, path, tmp_path, None, None, False, "", "")
    shown: list[str] = []
    monkeypatch.setattr(QInputDialog, "getItem", lambda *_args: (str(tmp_path), True))
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *_args: (str(tmp_path / "rekordbox"), "")
    )
    monkeypatch.setattr(library_export, "show_plain_message", lambda *args: shown.append(args[3]))
    monkeypatch.setattr(
        library_export, "ask_plain_question", lambda *_args: pytest.fail("asked to replace")
    )

    assert library_export.export_rekordbox_library(None, repository, [FILE_ID], [library]) is None
    assert shown == [library_export.LIBRARY_FILE_TEXT]
    assert path.read_bytes() == b"library"
