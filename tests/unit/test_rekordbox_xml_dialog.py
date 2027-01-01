"""Tests for a rekordbox XML file in the library import dialog."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QMessageBox

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.services.library_import import (
    FormatId,
    LibraryImportRequest,
    LibraryImportResult,
    LibraryImportService,
    LocatedLibrary,
)
from infiniteprep.ui import library_import_dialog as dialog_module
from infiniteprep.ui.library_import_dialog import STEP_MAP, STEP_REVIEW, LibraryImportDialog

FIXTURE = Path(__file__).parents[1] / "fixtures" / "rekordbox_xml" / "library.xml"


def open_review(qtbot: Any, source: Path, music: Path) -> LibraryImportDialog:
    """Press Next on both steps of a dialog that holds one rekordbox library."""
    service = LibraryImportService(Repository(DatabaseManager(":memory:")))

    def build_plan(library: LocatedLibrary, _mappings: Any, root: str) -> LibraryImportResult:
        return service.build_plan(
            LibraryImportRequest(library.file_path, library.format_id, Path(root))
        )

    library = LocatedLibrary(
        format_id=FormatId.REKORDBOX,
        file_path=source,
        folder_path=source.parent,
        version=None,
        modified_at=None,
        observed=False,
        citation_url="",
        citation_note="",
    )
    dialog = LibraryImportDialog([library], plan_builder=build_plan)
    qtbot.addWidget(dialog)
    dialog.found_list.setCurrentRow(0)
    dialog.next_btn.click()
    dialog.root_edit.setText(str(music))
    dialog.next_btn.click()
    return dialog


def test_dialog_lists_waiting_fields(qtbot: Any, tmp_path: Path) -> None:
    """The Review step names each waiting field once."""
    dialog = open_review(qtbot, FIXTURE, tmp_path)
    lines = [dialog.pending_list.item(row).text() for row in range(dialog.pending_list.count())]

    assert dialog.steps.currentIndex() == STEP_REVIEW
    assert "My Tags: 1 track" in lines
    assert dialog.skipped_group.isHidden() is False
    assert dialog.skipped_list.item(0).text().startswith("Shared: ")
    assert dialog.skipped_list.accessibleName() == "Left out of the import"


def test_dialog_warns_about_unsafe_file(
    qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused file shows its reason and keeps the dialog on the Map step."""
    shown: list[str] = []

    def record_warning(_parent: Any, _icon: QMessageBox.Icon, _title: str, text: str) -> None:
        shown.append(text)

    monkeypatch.setattr(dialog_module, "show_plain_message", record_warning)
    source = tmp_path / "rekordbox.xml"
    source.write_text('<!DOCTYPE x [<!ENTITY a "b">]><DJ_PLAYLISTS/>', encoding="utf-8")

    dialog = open_review(qtbot, source, tmp_path)

    assert dialog.steps.currentIndex() == STEP_MAP
    assert dialog.pending_result() is None
    assert len(shown) == 1
    assert "DOCTYPE" in shown[0]
