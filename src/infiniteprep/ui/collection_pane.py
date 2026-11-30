"""Show the folder tree of playlists and crates with the actions that change them."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.models import CollectionKind
from infiniteprep.services.playlist_exporter import PlaylistExporter, PlaylistExportResult
from infiniteprep.services.playlist_tree_exporter import PlaylistTreeExporter, TreeExportResult
from infiniteprep.ui.collection_dialogs import FolderPickerDialog

logger = logging.getLogger(__name__)

PANE_TITLE: Final[str] = "Playlists and crates"
TREE_ACCESSIBLE_NAME: Final[str] = "Playlist and crate tree"
TRACKS_ACCESSIBLE_NAME: Final[str] = "Tracks in the selected collection"
NEW_FOLDER_LABEL: Final[str] = "New Folder"
NEW_PLAYLIST_LABEL: Final[str] = "New Playlist"
NEW_CRATE_LABEL: Final[str] = "New Crate"
RENAME_LABEL: Final[str] = "Rename"
MOVE_LABEL: Final[str] = "Move"
DELETE_LABEL: Final[str] = "Delete"
ORDER_KEY_FIRST_LABEL: Final[str] = "Order by Key, then BPM"
ORDER_BPM_FIRST_LABEL: Final[str] = "Order by BPM, then Key"
UNDO_ORDER_LABEL: Final[str] = "Undo Order"
EXPORT_PLAYLIST_LABEL: Final[str] = "Export Playlist (.m3u8)"
EXPORT_TREE_LABEL: Final[str] = "Export Tree as .m3u8 Files"
EXPORT_FOLDER_LABEL: Final[str] = "Export Folder as .m3u8 Files"
ADD_TRACKS_LABEL: Final[str] = "Add Selected Tracks"
REMOVE_TRACKS_LABEL: Final[str] = "Remove Selected Tracks"
REPEAT_LABEL: Final[str] = "Allow repeats"
FOLDER_NODE: Final[str] = "folder"
PLAYLIST_NODE: Final[str] = "playlist"
CRATE_NODE: Final[str] = "crate"
ITEM_ROLE_KIND: Final[int] = int(Qt.ItemDataRole.UserRole) + 1
ITEM_ROLE_ID: Final[int] = int(Qt.ItemDataRole.UserRole) + 2
ITEM_ROLE_NAME: Final[int] = int(Qt.ItemDataRole.UserRole) + 3
ITEM_ROLE_TRACK_ID: Final[int] = int(Qt.ItemDataRole.UserRole) + 4
# The confirmation names the counts that the delete removes.
DELETE_FOLDER_TEXT: Final[str] = (
    "Delete this folder and everything in it?\n\n"
    "{folders} folder(s), {playlists} playlist(s), {crates} crate(s), {tracks} track(s) go."
)
DELETE_COLLECTION_TEXT: Final[str] = "Delete {name}?"


class TrackListWidget(QListWidget):
    """List the tracks of one collection and report a drag reorder."""

    order_changed = Signal()

    def dropEvent(self, event: QDropEvent) -> None:
        """Apply the drop and report the new order."""
        super().dropEvent(event)
        self.order_changed.emit()


class CollectionPane(QDockWidget):
    """Show the collection tree and the actions that create, order, and export collections."""

    def __init__(self, repository: Repository, parent: QWidget | None = None) -> None:
        """Build the pane with an empty tree and an empty track list."""
        super().__init__(PANE_TITLE, parent)
        self._repository = repository
        self._selection_provider: Callable[[], list[str]] = list
        self.setObjectName("collectionPane")
        body = QWidget(self)
        layout = QVBoxLayout(body)
        self.tree = QTreeWidget(body)
        self.tree.setHeaderHidden(True)
        self.tree.setAccessibleName(TREE_ACCESSIBLE_NAME)
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_tree_menu)
        self.tree.currentItemChanged.connect(self._on_tree_selection_changed)
        layout.addWidget(self.tree)
        self.tracks = TrackListWidget(body)
        self.tracks.setAccessibleName(TRACKS_ACCESSIBLE_NAME)
        self.tracks.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.tracks.order_changed.connect(self._save_track_order)
        layout.addWidget(self.tracks)
        layout.addLayout(self._build_buttons(body))
        self.setWidget(body)
        self.refresh()

    def _build_buttons(self, parent: QWidget) -> QHBoxLayout:
        """Build the row of track buttons and the repeat setting."""
        row = QHBoxLayout()
        self.add_button = QPushButton(ADD_TRACKS_LABEL, parent)
        self.add_button.clicked.connect(self.add_selected_tracks)
        row.addWidget(self.add_button)
        self.remove_button = QPushButton(REMOVE_TRACKS_LABEL, parent)
        self.remove_button.clicked.connect(self.remove_selected_tracks)
        row.addWidget(self.remove_button)
        self.repeat_checkbox = QCheckBox(REPEAT_LABEL, parent)
        self.repeat_checkbox.toggled.connect(self._on_repeat_toggled)
        row.addWidget(self.repeat_checkbox)
        return row

    def set_selection_provider(self, provider: Callable[[], list[str]]) -> None:
        """Set the callback that names the library tracks the pane may add."""
        self._selection_provider = provider

    def refresh(self) -> None:
        """Rebuild the tree and the track list from the stored collections."""
        selected_id = self.selected_id()
        self.tree.clear()
        self._add_collections(self.tree.invisibleRootItem(), None)
        self._add_folders(self.tree.invisibleRootItem(), None)
        self._select_item(selected_id)
        self._load_tracks()

    def _add_collections(self, parent_item: QTreeWidgetItem, folder_id: str | None) -> None:
        """Add the playlists and crates of one folder under the given item."""
        for collection in self._repository.collections.list_collections(folder_id):
            node = PLAYLIST_NODE if collection.kind == CollectionKind.PLAYLIST else CRATE_NODE
            item = QTreeWidgetItem(parent_item, [collection.name])
            self._set_item_data(item, node, collection.id, collection.name)

    def _add_folders(self, parent_item: QTreeWidgetItem, parent_id: str | None) -> None:
        """Add the child folders of one folder under the given item."""
        for folder in self._repository.collections.list_folders(parent_id):
            item = QTreeWidgetItem(parent_item, [folder.name])
            self._set_item_data(item, FOLDER_NODE, folder.id, folder.name)
            self._add_collections(item, folder.id)
            self._add_folders(item, folder.id)

    def _set_item_data(self, item: QTreeWidgetItem, node: str, item_id: str, name: str) -> None:
        """Store the kind, the identifier, and the name on one tree item."""
        item.setData(0, ITEM_ROLE_KIND, node)
        item.setData(0, ITEM_ROLE_ID, item_id)
        item.setData(0, ITEM_ROLE_NAME, name)

    def _select_item(self, item_id: str | None) -> None:
        """Select the tree item with that identifier."""
        if item_id is None:
            return
        item = self._find_item(item_id)
        if item is not None:
            self.tree.setCurrentItem(item)

    def _find_item(self, item_id: str) -> QTreeWidgetItem | None:
        """Return the tree item with that identifier."""
        stack = [self.tree.topLevelItem(index) for index in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            if item.data(0, ITEM_ROLE_ID) == item_id:
                return item
            stack.extend(item.child(index) for index in range(item.childCount()))
        return None

    def selected_id(self) -> str | None:
        """Return the identifier of the selected tree item."""
        item = self.tree.currentItem()
        if item is None:
            return None
        value = item.data(0, ITEM_ROLE_ID)
        return value if isinstance(value, str) else None

    def selected_kind(self) -> str | None:
        """Return the kind of the selected tree item."""
        item = self.tree.currentItem()
        if item is None:
            return None
        value = item.data(0, ITEM_ROLE_KIND)
        return value if isinstance(value, str) else None

    def selected_name(self) -> str:
        """Return the name of the selected tree item."""
        item = self.tree.currentItem()
        if item is None:
            return ""
        value = item.data(0, ITEM_ROLE_NAME)
        return value if isinstance(value, str) else ""

    def select_item(self, item_id: str) -> None:
        """Select the tree item with that identifier."""
        self._select_item(item_id)

    def _on_tree_selection_changed(self, *_args: object) -> None:
        """Load the tracks of the newly selected collection."""
        self._load_tracks()

    def _load_tracks(self) -> None:
        """Fill the track list with the tracks of the selected collection."""
        self.tracks.clear()
        item_id = self.selected_id()
        kind = self.selected_kind()
        if item_id is None or kind == FOLDER_NODE:
            self._set_repeat_state(False, False)
            return
        collections = self._repository.collections
        file_ids = (
            collections.playlist_tracks(item_id)
            if kind == PLAYLIST_NODE
            else sorted(collections.crate_tracks(item_id))
        )
        for file_id in file_ids:
            item = QListWidgetItem(self._track_label(file_id))
            item.setData(ITEM_ROLE_TRACK_ID, file_id)
            self.tracks.addItem(item)
        repeats = self._allow_repeats(item_id)
        self._set_repeat_state(repeats, kind == PLAYLIST_NODE)

    def _track_label(self, file_id: str) -> str:
        """Return the label of one track in the track list."""
        asset = self._repository.get_file_by_id(file_id)
        if asset is None:
            return file_id
        tags = asset.original_tags.get("standard_tags", {})
        artist = str(tags.get("artist", "")).strip()
        title = str(tags.get("title", "")).strip()
        if artist and title:
            return f"{artist} - {title}"
        return title or artist or file_id

    def _allow_repeats(self, item_id: str) -> bool:
        """Return whether the selected playlist allows repeated tracks."""
        for collection in self._repository.collections.list_collections():
            if collection.id == item_id:
                return collection.allow_repeats
        return False

    def _set_repeat_state(self, checked: bool, enabled: bool) -> None:
        """Show the repeat setting and keep it from firing a change."""
        self.repeat_checkbox.blockSignals(True)
        self.repeat_checkbox.setChecked(checked)
        self.repeat_checkbox.setEnabled(enabled)
        self.repeat_checkbox.blockSignals(False)

    def _on_repeat_toggled(self, checked: bool) -> None:
        """Save the repeat setting of the selected playlist."""
        item_id = self.selected_id()
        if item_id is None or self.selected_kind() != PLAYLIST_NODE:
            return
        try:
            self._repository.collections.set_playlist_repeats(item_id, checked)
        except ValueError as error:
            self._show_warning(str(error))
            self._set_repeat_state(not checked, True)

    def add_selected_tracks(self) -> None:
        """Add the library tracks the provider names to the selected collection."""
        item_id = self.selected_id()
        kind = self.selected_kind()
        file_ids = self._selection_provider()
        if item_id is None or kind not in (PLAYLIST_NODE, CRATE_NODE) or not file_ids:
            return
        collections = self._repository.collections
        try:
            if kind == PLAYLIST_NODE:
                current = collections.playlist_tracks(item_id)
                collections.set_playlist_tracks(item_id, [*current, *file_ids])
            else:
                current = collections.crate_tracks(item_id)
                collections.set_crate_tracks(item_id, {*current, *file_ids})
        except ValueError as error:
            self._show_warning(str(error))
            return
        self._load_tracks()

    def remove_selected_tracks(self) -> None:
        """Remove the selected tracks from the selected collection."""
        item_id = self.selected_id()
        kind = self.selected_kind()
        if item_id is None or kind not in (PLAYLIST_NODE, CRATE_NODE):
            return
        removed = self._selected_track_ids()
        if not removed:
            return
        collections = self._repository.collections
        try:
            if kind == PLAYLIST_NODE:
                remaining = [
                    file_id
                    for file_id in collections.playlist_tracks(item_id)
                    if file_id not in removed
                ]
                collections.set_playlist_tracks(item_id, remaining)
            else:
                remaining = collections.crate_tracks(item_id) - removed
                collections.set_crate_tracks(item_id, remaining)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self._load_tracks()

    def _selected_track_ids(self) -> set[str]:
        """Return the identifiers of the selected tracks."""
        removed: set[str] = set()
        for index in self.tracks.selectedIndexes():
            item = self.tracks.item(index.row())
            value = item.data(ITEM_ROLE_TRACK_ID)
            if isinstance(value, str):
                removed.add(value)
        return removed

    def _save_track_order(self) -> None:
        """Save the order of the track list for the selected playlist."""
        item_id = self.selected_id()
        if item_id is None or self.selected_kind() != PLAYLIST_NODE:
            return
        file_ids = self._listed_track_ids()
        try:
            self._repository.collections.set_playlist_tracks(item_id, file_ids)
        except ValueError as error:
            self._show_warning(str(error))
            self._load_tracks()

    def _listed_track_ids(self) -> list[str]:
        """Return the identifiers of the tracks in the list, in the list order."""
        file_ids: list[str] = []
        for row in range(self.tracks.count()):
            value = self.tracks.item(row).data(ITEM_ROLE_TRACK_ID)
            if isinstance(value, str):
                file_ids.append(value)
        return file_ids

    def create_folder(self, parent_id: str | None = None) -> None:
        """Create a folder under the chosen parent."""
        name = self._ask_name(NEW_FOLDER_LABEL)
        if not name:
            return
        try:
            self._repository.collections.create_folder(name, parent_id)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self.refresh()

    def create_playlist(self, folder_id: str | None = None) -> None:
        """Create a playlist under the chosen folder."""
        name = self._ask_name(NEW_PLAYLIST_LABEL)
        if not name:
            return
        try:
            self._repository.collections.create_playlist(name, folder_id)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self.refresh()

    def create_crate(self, folder_id: str | None = None) -> None:
        """Create a crate under the chosen folder."""
        name = self._ask_name(NEW_CRATE_LABEL)
        if not name:
            return
        try:
            self._repository.collections.create_crate(name, folder_id)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self.refresh()

    def rename_selected(self) -> None:
        """Rename the selected folder, playlist, or crate."""
        item_id = self.selected_id()
        kind = self.selected_kind()
        if item_id is None or kind is None:
            return
        name = self._ask_name(RENAME_LABEL, self.selected_name())
        if not name:
            return
        collections = self._repository.collections
        try:
            if kind == FOLDER_NODE:
                collections.rename_folder(item_id, name)
            else:
                collections.rename_collection(item_id, name)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self.refresh()

    def move_selected(self) -> None:
        """Move the selected folder, playlist, or crate to another folder."""
        item_id = self.selected_id()
        kind = self.selected_kind()
        if item_id is None or kind is None:
            return
        dialog = FolderPickerDialog(self._repository, self._excluded_folders(kind, item_id), self)
        if not dialog.exec():
            return
        target = dialog.selected_folder_id()
        collections = self._repository.collections
        try:
            if kind == FOLDER_NODE:
                collections.move_folder(item_id, target)
            else:
                collections.move_collection(item_id, target)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self.refresh()

    def _excluded_folders(self, kind: str, item_id: str) -> frozenset[str]:
        """Return the folders the picker leaves out.

        A folder cannot move into itself, so the folder and its descendants stay out of the
        list. A playlist or a crate holds no folder, so every folder stays in the list.
        """
        if kind != FOLDER_NODE:
            return frozenset()
        return self._repository.collections.folder_subtree_ids(item_id)

    def delete_selected(self) -> None:
        """Delete the selected folder, playlist, or crate after a confirmation."""
        item_id = self.selected_id()
        kind = self.selected_kind()
        if item_id is None or kind is None:
            return
        collections = self._repository.collections
        if kind == FOLDER_NODE:
            counts = collections.folder_delete_counts(item_id)
            text = DELETE_FOLDER_TEXT.format(
                folders=counts.folders,
                playlists=counts.playlists,
                crates=counts.crates,
                tracks=counts.tracks,
            )
        else:
            text = DELETE_COLLECTION_TEXT.format(name=self.selected_name())
        if not self._confirm(text):
            return
        try:
            if kind == FOLDER_NODE:
                collections.delete_folder(item_id)
            else:
                collections.delete_collection(item_id)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self.refresh()

    def order_selected(self, bpm_first: bool) -> None:
        """Order the selected playlist by key then BPM, or by BPM then key."""
        item_id = self.selected_id()
        if item_id is None or self.selected_kind() != PLAYLIST_NODE:
            return
        try:
            self._repository.collections.sort_playlist(item_id, bpm_first=bpm_first)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self._load_tracks()

    def undo_selected_order(self) -> None:
        """Restore the order the selected playlist had before the last order action."""
        item_id = self.selected_id()
        if item_id is None or self.selected_kind() != PLAYLIST_NODE:
            return
        if not self._repository.collections.undo_playlist_sort(item_id):
            self._show_warning("The playlist has no order to restore.")
            return
        self._load_tracks()

    def export_selected_playlist(self, destination: Path) -> Path | None:
        """Write the selected playlist as one .m3u8 file."""
        item_id = self.selected_id()
        if item_id is None or self.selected_kind() != PLAYLIST_NODE:
            return None
        file_ids = self._repository.collections.playlist_tracks(item_id)
        exporter = PlaylistExporter(self._repository)
        result = exporter.export_m3u8_report(file_ids, destination, relative_paths=True)
        self._report_playlist_export(result)
        return result.path

    def _report_playlist_export(self, result: PlaylistExportResult) -> None:
        """Show what the playlist export wrote and what it left out."""
        lines = [f"Exported {result.written_count} track(s) to {result.path}."]
        if result.skipped_file_ids:
            lines.append(f"Left out {len(result.skipped_file_ids)} track(s) with an unsafe path.")
        QMessageBox.information(self, EXPORT_PLAYLIST_LABEL, "\n".join(lines))

    def export_tree(
        self, destination: Path, *, root_folder_id: str | None = None
    ) -> TreeExportResult:
        """Write the tree of playlists as .m3u8 files under the destination."""
        exporter = PlaylistTreeExporter(self._repository)
        return exporter.export_tree(destination, root_folder_id=root_folder_id)

    def _show_tree_menu(self, position: object) -> None:
        """Show the context menu of the tree item under the pointer."""
        item = self.tree.itemAt(position)
        if item is None:
            return
        self.tree.setCurrentItem(item)
        menu = QMenu(self.tree)
        kind = self.selected_kind()
        if kind is None:
            return
        self._add_tree_menu_entries(menu, kind)
        menu.exec(self.tree.viewport().mapToGlobal(position))

    def _add_tree_menu_entries(self, menu: QMenu, kind: str) -> None:
        """Add the menu entries that fit the selected item."""
        if kind == FOLDER_NODE:
            self._add_new_entries(menu)
            self._add_edit_entries(menu)
            menu.addAction(EXPORT_FOLDER_LABEL).triggered.connect(self._export_selected_folder)
            return
        if kind == PLAYLIST_NODE:
            self._add_edit_entries(menu)
            menu.addAction(ORDER_KEY_FIRST_LABEL).triggered.connect(
                lambda: self.order_selected(False)
            )
            menu.addAction(ORDER_BPM_FIRST_LABEL).triggered.connect(
                lambda: self.order_selected(True)
            )
            undo = menu.addAction(UNDO_ORDER_LABEL)
            undo.setEnabled(self._undo_available())
            undo.triggered.connect(self.undo_selected_order)
            menu.addAction(EXPORT_PLAYLIST_LABEL).triggered.connect(self._export_selected_playlist)
            return
        self._add_edit_entries(menu)

    def _add_new_entries(self, menu: QMenu) -> None:
        """Add the entries that create a folder, a playlist, or a crate."""
        folder_id = self.selected_id() if self.selected_kind() == FOLDER_NODE else None
        menu.addAction(NEW_FOLDER_LABEL).triggered.connect(lambda: self.create_folder(folder_id))
        menu.addAction(NEW_PLAYLIST_LABEL).triggered.connect(
            lambda: self.create_playlist(folder_id)
        )
        menu.addAction(NEW_CRATE_LABEL).triggered.connect(lambda: self.create_crate(folder_id))

    def _add_edit_entries(self, menu: QMenu) -> None:
        """Add the entries that rename, move, or delete the selected item."""
        menu.addAction(RENAME_LABEL).triggered.connect(self.rename_selected)
        menu.addAction(MOVE_LABEL).triggered.connect(self.move_selected)
        menu.addAction(DELETE_LABEL).triggered.connect(self.delete_selected)

    def _undo_available(self) -> bool:
        """Return whether the selected playlist holds a stored undo snapshot."""
        item_id = self.selected_id()
        if item_id is None:
            return False
        return self._repository.collections.has_sort_undo(item_id)

    def _export_selected_playlist(self) -> None:
        """Ask for a destination and write the selected playlist."""
        destination = self._ask_destination(f"{self.selected_name()}.m3u8")
        if destination is None:
            return
        self.export_selected_playlist(destination)

    def _export_selected_folder(self) -> None:
        """Ask for a destination and write the tree of the selected folder."""
        destination = self._ask_destination("")
        if destination is None:
            return
        result = self.export_tree(destination, root_folder_id=self.selected_id())
        self._report_tree_export(result)

    def _report_tree_export(self, result: TreeExportResult) -> None:
        """Show what the tree export wrote, renamed, and left out."""
        lines = [f"Exported {len(result.items)} playlist(s)."]
        for source, written in result.renamed_folders:
            lines.append(f"Folder {source} became {written}.")
        renamed = [item.written_name for item in result.items if item.renamed]
        if renamed:
            lines.append(f"Renamed playlist file(s): {', '.join(renamed)}.")
        for name, reason in result.skipped:
            lines.append(f"Left out {name}: {reason}.")
        QMessageBox.information(self, EXPORT_TREE_LABEL, "\n".join(lines))

    def _ask_destination(self, file_name: str) -> Path | None:
        """Ask for a destination path for an export."""
        chosen = QFileDialog.getExistingDirectory(self, EXPORT_TREE_LABEL)
        if not chosen:
            return None
        destination = Path(chosen)
        if file_name:
            destination = destination / file_name
        return destination

    def _ask_name(self, title: str, current: str = "") -> str:
        """Ask for a name and return it, or an empty string when the dialog closes."""
        text, accepted = QInputDialog.getText(self, title, title, text=current)
        return text.strip() if accepted else ""

    def _confirm(self, text: str) -> bool:
        """Ask for a confirmation and return the answer."""
        answer = QMessageBox.question(
            self, DELETE_LABEL, text, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        return answer == QMessageBox.StandardButton.Yes

    def _show_warning(self, text: str) -> None:
        """Show a warning to the person who asked for the change."""
        logger.warning("Collection pane action failed: %s", text)
        QMessageBox.warning(self, PANE_TITLE, text)
