"""Dialogs for the collection pane: a folder move picker."""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.playlist_export_names import sanitize_export_name

PICKER_TITLE: Final[str] = "Move to Folder"
ROOT_ITEM_LABEL: Final[str] = "Library root"
ITEM_ROLE_ID: Final[int] = int(Qt.ItemDataRole.UserRole) + 1
ITEM_ROLE_IS_ROOT: Final[int] = int(Qt.ItemDataRole.UserRole) + 2


class FolderPickerDialog(QDialog):
    """Let the user pick a destination folder from the collection tree."""

    def __init__(
        self, repository: Repository, exclude_folder_id: str, parent: QWidget | None = None
    ) -> None:
        """Build the picker with every folder except the moved one and its descendants."""
        super().__init__(parent)
        self.setWindowTitle(PICKER_TITLE)
        self._repository = repository
        layout = QVBoxLayout(self)
        self.tree = QTreeWidget(self)
        self.tree.setHeaderHidden(True)
        layout.addWidget(self.tree)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        root_item = QTreeWidgetItem(self.tree, [ROOT_ITEM_LABEL])
        root_item.setData(0, ITEM_ROLE_IS_ROOT, True)
        excluded = self._excluded_folder_ids(exclude_folder_id)
        for folder in self._repository.collections.list_folders(None):
            if folder.id not in excluded:
                self._add_folder(root_item, folder, excluded)
        self.tree.expandAll()

    def _excluded_folder_ids(self, exclude_folder_id: str) -> set[str]:
        """Return the moved folder and every folder under it."""
        excluded = {exclude_folder_id}
        for level in self._repository.collections.descendant_folder_levels(exclude_folder_id):
            excluded.update(folder.id for folder in level)
        return excluded

    def _add_folder(self, parent_item: QTreeWidgetItem, folder: object, excluded: set[str]) -> None:
        """Add one folder and its child folders under the given item."""
        item = QTreeWidgetItem(parent_item, [sanitize_export_name(str(folder.name))])
        item.setData(0, ITEM_ROLE_ID, folder.id)
        for child in self._repository.collections.list_folders(folder.id):
            if child.id not in excluded:
                self._add_folder(item, child, excluded)

    def selected_folder_id(self) -> str | None:
        """Return the chosen folder identifier, or None for the library root."""
        item = self.tree.currentItem()
        if item is None:
            return None
        if item.data(0, ITEM_ROLE_IS_ROOT):
            return None
        value = item.data(0, ITEM_ROLE_ID)
        return value if isinstance(value, str) else None
