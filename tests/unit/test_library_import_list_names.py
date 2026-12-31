"""The DJ library import names its lists and its table for screen readers."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QListWidget

from infiniteprep.ui.library_import_dialog import LibraryImportDialog


def open_dialog(qtbot: Any) -> LibraryImportDialog:
    """Return the import dialog without a library."""
    dialog = LibraryImportDialog([])
    qtbot.addWidget(dialog)
    return dialog


def test_lists_carry_visible_titles(qtbot: Any) -> None:
    """A screen reader hears the title that stands above each list."""
    dialog = open_dialog(qtbot)

    assert dialog.found_list.accessibleName() == "Installed DJ libraries"
    assert dialog.conflicts_list.accessibleName() == "Conflicts"
    assert dialog.pending_list.accessibleName() == "Values waiting for storage"
    assert dialog.unresolved_list.accessibleName() == "Files not found"


def test_mapping_table_carries_title(qtbot: Any) -> None:
    """A screen reader hears the purpose of the table with the path mappings."""
    dialog = open_dialog(qtbot)

    assert dialog.mappings_table.accessibleName() == "Map the library paths onto this computer"


def test_dialog_has_no_unnamed_list(qtbot: Any) -> None:
    """Every list that the dialog holds has a name."""
    dialog = open_dialog(qtbot)

    names = [widget.accessibleName() for widget in dialog.findChildren(QListWidget)]

    assert names
    assert all(names)
