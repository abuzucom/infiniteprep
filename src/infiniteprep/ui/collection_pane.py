"""Show the folder tree of playlists and crates with the actions that change them."""

from __future__ import annotations

import logging
from collections.abc import Callable
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QDropEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox,
    QDockWidget,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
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
from infiniteprep.domain.models import CollectionKind, FileAsset
from infiniteprep.domain.playlist_export_names import sanitize_export_name
from infiniteprep.services.playlist_exporter import PlaylistExporter, PlaylistExportResult
from infiniteprep.services.playlist_tree_exporter import PlaylistTreeExporter, TreeExportResult
from infiniteprep.ui.collection_dialogs import FolderPickerDialog

logger = logging.getLogger(__name__)

PANE_TITLE: Final[str] = "Playlists and crates"
TREE_ACCESSIBLE_NAME: Final[str] = "Playlist and crate tree"
TRACKS_ACCESSIBLE_NAME: Final[str] = "Tracks in the selected collection"
STATUS_ACCESSIBLE_NAME: Final[str] = "Collection status"
ROOT_ITEM_LABEL: Final[str] = "Library root"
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
MOVE_UP_LABEL: Final[str] = "Move Up"
MOVE_DOWN_LABEL: Final[str] = "Move Down"
REPEAT_LABEL: Final[str] = "Allow repeats"
FOLDER_NODE: Final[str] = "folder"
PLAYLIST_NODE: Final[str] = "playlist"
CRATE_NODE: Final[str] = "crate"
ROOT_NODE: Final[str] = "root"
ITEM_ROLE_KIND: Final[int] = int(Qt.ItemDataRole.UserRole) + 1
ITEM_ROLE_ID: Final[int] = int(Qt.ItemDataRole.UserRole) + 2
ITEM_ROLE_NAME: Final[int] = int(Qt.ItemDataRole.UserRole) + 3
ITEM_ROLE_TRACK_ID: Final[int] = int(Qt.ItemDataRole.UserRole) + 4
# The confirmation names the folder and the counts that the delete removes.
DELETE_FOLDER_TEXT: Final[str] = (
    "Delete '{name}' and everything in it?\n\n"
    "{folders} folder(s), {playlists} playlist(s), {crates} crate(s), {tracks} track(s) go.\n"
    "This cannot be undone."
)
DELETE_COLLECTION_TEXT: Final[str] = (
    "Delete '{name}'?\n\n{tracks} track(s) go.\nThis cannot be undone."
)
# The export writes one file per playlist inside the chosen directory.
PLAYLIST_SUFFIX: Final[str] = ".m3u8"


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
        layout.addLayout(self._build_create_row(body))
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
        layout.addLayout(self._build_track_row(body))
        self.status_label = QLabel("", body)
        self.status_label.setAccessibleName(STATUS_ACCESSIBLE_NAME)
        self.status_label.setWordWrap(True)
        layout.addWidget(self.status_label)
        self._build_shortcuts()
        self.setWidget(body)
        self.refresh()

    def _build_create_row(self, parent: QWidget) -> QHBoxLayout:
        """Build the row of buttons that create a folder, a playlist, or a crate."""
        row = QHBoxLayout()
        self.new_folder_button = QPushButton(NEW_FOLDER_LABEL, parent)
        self.new_folder_button.clicked.connect(lambda: self.create_folder(self._target_folder()))
        row.addWidget(self.new_folder_button)
        self.new_playlist_button = QPushButton(NEW_PLAYLIST_LABEL, parent)
        self.new_playlist_button.clicked.connect(
            lambda: self.create_playlist(self._target_folder())
        )
        row.addWidget(self.new_playlist_button)
        self.new_crate_button = QPushButton(NEW_CRATE_LABEL, parent)
        self.new_crate_button.clicked.connect(lambda: self.create_crate(self._target_folder()))
        row.addWidget(self.new_crate_button)
        return row

    def _build_track_row(self, parent: QWidget) -> QHBoxLayout:
        """Build the row of track buttons and the repeat setting."""
        row = QHBoxLayout()
        self.add_button = QPushButton(ADD_TRACKS_LABEL, parent)
        self.add_button.clicked.connect(self.add_selected_tracks)
        row.addWidget(self.add_button)
        self.remove_button = QPushButton(REMOVE_TRACKS_LABEL, parent)
        self.remove_button.clicked.connect(self.remove_selected_tracks)
        row.addWidget(self.remove_button)
        self.move_up_button = QPushButton(MOVE_UP_LABEL, parent)
        self.move_up_button.clicked.connect(lambda: self.move_selected_track(-1))
        row.addWidget(self.move_up_button)
        self.move_down_button = QPushButton(MOVE_DOWN_LABEL, parent)
        self.move_down_button.clicked.connect(lambda: self.move_selected_track(1))
        row.addWidget(self.move_down_button)
        self.repeat_checkbox = QCheckBox(REPEAT_LABEL, parent)
        self.repeat_checkbox.toggled.connect(self._on_repeat_toggled)
        row.addWidget(self.repeat_checkbox)
        return row

    def _build_shortcuts(self) -> None:
        """Bind the keyboard shortcuts that move a track in the list."""
        self._move_up_shortcut = QShortcut(QKeySequence("Alt+Up"), self.tracks)
        self._move_up_shortcut.activated.connect(lambda: self.move_selected_track(-1))
        self._move_down_shortcut = QShortcut(QKeySequence("Alt+Down"), self.tracks)
        self._move_down_shortcut.activated.connect(lambda: self.move_selected_track(1))

    def set_selection_provider(self, provider: Callable[[], list[str]]) -> None:
        """Set the callback that names the library tracks the pane may add."""
        self._selection_provider = provider

    def set_status(self, text: str) -> None:
        """Show the outcome of the last action in the status line."""
        self.status_label.setText(text)

    def _target_folder(self) -> str | None:
        """Return the folder that a new item belongs under."""
        if self.selected_kind() == FOLDER_NODE:
            return self.selected_id()
        return None

    def refresh(self) -> None:
        """Rebuild the tree and the track list from the stored collections."""
        selected_id = self.selected_id()
        self.tree.clear()
        root = QTreeWidgetItem(self.tree, [ROOT_ITEM_LABEL])
        root.setData(0, ITEM_ROLE_KIND, ROOT_NODE)
        self._add_collections(root, None)
        self._add_folders(root, None)
        self.tree.expandToDepth(0)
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

    def select_root(self) -> None:
        """Select the library root item."""
        self.tree.setCurrentItem(self.tree.topLevelItem(0))

    def _on_tree_selection_changed(self, *_args: object) -> None:
        """Load the tracks of the newly selected collection."""
        self._load_tracks()

    def _load_tracks(self) -> None:
        """Fill the track list with the tracks of the selected collection."""
        self.tracks.clear()
        item_id = self.selected_id()
        kind = self.selected_kind()
        if item_id is None or kind not in (PLAYLIST_NODE, CRATE_NODE):
            self._set_repeat_state(False, False)
            self._set_track_buttons_enabled(False, movable=False)
            return
        collections = self._repository.collections
        file_ids = (
            collections.playlist_tracks(item_id)
            if kind == PLAYLIST_NODE
            else sorted(collections.crate_tracks(item_id))
        )
        assets = self._repository.files_by_id(file_ids)
        for file_id in file_ids:
            item = QListWidgetItem(self._track_label(file_id, assets.get(file_id)))
            item.setData(ITEM_ROLE_TRACK_ID, file_id)
            self.tracks.addItem(item)
        self._set_repeat_state(self._allow_repeats(item_id), kind == PLAYLIST_NODE)
        self._set_track_buttons_enabled(True, movable=self._has_manual_order(item_id, kind))

    def _has_manual_order(self, item_id: str, kind: str) -> bool:
        """Return whether a person sets the track order of the collection.

        A crate has no order. A playlist that follows a saved search takes its order from
        the search.
        """
        if kind != PLAYLIST_NODE:
            return False
        entries = self._repository.collections.saved_search_entries()
        return all(entry.id != item_id for entry in entries)

    def _set_track_buttons_enabled(self, enabled: bool, *, movable: bool) -> None:
        """Enable the add and remove buttons, and offer moves only for a manual order."""
        self.add_button.setEnabled(enabled)
        self.remove_button.setEnabled(enabled)
        self.move_up_button.setEnabled(movable)
        self.move_down_button.setEnabled(movable)
        modes = QListWidget.DragDropMode
        self.tracks.setDragDropMode(modes.InternalMove if movable else modes.NoDragDrop)

    @staticmethod
    def _track_label(file_id: str, asset: FileAsset | None) -> str:
        """Return the label of one track in the track list."""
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
            return
        self.set_status(f"Repeats {'on' if checked else 'off'}.")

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
        self.set_status(f"Added {len(file_ids)} track(s).")

    def remove_selected_tracks(self) -> None:
        """Remove the selected rows from the selected collection.

        A playlist can repeat a track, so an unselected copy of a removed track stays.
        """
        item_id = self.selected_id()
        kind = self.selected_kind()
        if item_id is None or kind not in (PLAYLIST_NODE, CRATE_NODE):
            return
        removed = {index.row() for index in self.tracks.selectedIndexes()}
        if not removed:
            return
        remaining = [
            file_id for row, file_id in enumerate(self._listed_track_ids()) if row not in removed
        ]
        collections = self._repository.collections
        try:
            if kind == PLAYLIST_NODE:
                collections.set_playlist_tracks(item_id, remaining)
            else:
                collections.set_crate_tracks(item_id, set(remaining))
        except ValueError as error:
            self._show_warning(str(error))
            return
        self._load_tracks()
        self.set_status(f"Removed {len(removed)} track(s).")

    def move_selected_track(self, offset: int) -> None:
        """Move the selected track up or down in the list and save the order.

        The keyboard shortcuts call this too, so a collection without a manual order
        ignores the move here.
        """
        rows = self.tracks.selectedIndexes()
        if not rows or not self.move_up_button.isEnabled():
            return
        row = rows[0].row()
        target = row + offset
        if target < 0 or target >= self.tracks.count():
            return
        item = self.tracks.takeItem(row)
        self.tracks.insertItem(target, item)
        item.setSelected(True)
        self.tracks.setCurrentItem(item)
        saved = self._save_track_order()
        if saved:
            self.set_status(f"Moved a track to position {target + 1}.")

    def _save_track_order(self) -> bool:
        """Save the order of the track list, and return whether the library took it."""
        item_id = self.selected_id()
        if item_id is None or self.selected_kind() != PLAYLIST_NODE:
            return False
        file_ids = self._listed_track_ids()
        try:
            self._repository.collections.set_playlist_tracks(item_id, file_ids)
        except ValueError as error:
            self._show_warning(str(error))
            self._load_tracks()
            return False
        self.set_status("Saved the new order.")
        return True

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
        self.set_status(f"Created the folder {name}.")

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
        self.set_status(f"Created the playlist {name}.")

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
        self.set_status(f"Created the crate {name}.")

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
        self.set_status(f"Renamed to {name}.")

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
        self.set_status("Moved the item.")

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
        text = self._delete_text(kind, item_id)
        if not self._confirm(text):
            return
        collections = self._repository.collections
        try:
            if kind == FOLDER_NODE:
                collections.delete_folder(item_id)
            else:
                collections.delete_collection(item_id)
        except ValueError as error:
            self._show_warning(str(error))
            return
        self.refresh()
        self.set_status("Deleted the item.")

    def _delete_text(self, kind: str, item_id: str) -> str:
        """Return the confirmation text of the selected item."""
        collections = self._repository.collections
        name = self.selected_name()
        if kind == FOLDER_NODE:
            counts = collections.folder_delete_counts(item_id)
            return DELETE_FOLDER_TEXT.format(
                name=name,
                folders=counts.folders,
                playlists=counts.playlists,
                crates=counts.crates,
                tracks=counts.tracks,
            )
        tracks = self._collection_track_count(kind, item_id)
        return DELETE_COLLECTION_TEXT.format(name=name, tracks=tracks)

    def _collection_track_count(self, kind: str, item_id: str) -> int:
        """Return the number of tracks the selected collection holds."""
        collections = self._repository.collections
        if kind == PLAYLIST_NODE:
            return len(collections.playlist_tracks(item_id))
        return len(collections.crate_tracks(item_id))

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
        self.set_status("Ordered the playlist.")

    def undo_selected_order(self) -> None:
        """Restore the order the selected playlist had before the last order action."""
        item_id = self.selected_id()
        if item_id is None or self.selected_kind() != PLAYLIST_NODE:
            return
        if not self._repository.collections.undo_playlist_sort(item_id):
            self._show_warning("The playlist has no order to restore.")
            return
        self._load_tracks()
        self.set_status("Restored the earlier order.")

    def export_selected_playlist(self, directory: Path) -> Path | None:
        """Write the selected playlist as one .m3u8 file inside the chosen directory."""
        item_id = self.selected_id()
        if item_id is None or self.selected_kind() != PLAYLIST_NODE:
            return None
        target = self._playlist_target(directory)
        if target is None:
            return None
        file_ids = self._repository.collections.playlist_tracks(item_id)
        exporter = PlaylistExporter(self._repository)
        result = exporter.export_m3u8_report(file_ids, target, relative_paths=True)
        self._report_playlist_export(result)
        return result.path

    def _playlist_target(self, directory: Path) -> Path | None:
        """Return the file the playlist export writes, or None when it escapes the folder.

        The playlist name comes from the library, so it can hold a path separator or a
        parent reference. The name is sanitized and the final path must stay inside the
        chosen directory.
        """
        root = directory.resolve()
        file_name = f"{sanitize_export_name(self.selected_name())}{PLAYLIST_SUFFIX}"
        target = (root / file_name).resolve()
        if not target.is_relative_to(root):
            self._show_warning("The playlist name points outside the chosen folder.")
            return None
        return target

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
        if kind == ROOT_NODE:
            self._add_new_entries(menu, None)
            menu.addAction(EXPORT_TREE_LABEL).triggered.connect(self._export_whole_tree)
            return
        if kind == FOLDER_NODE:
            self._add_new_entries(menu, self.selected_id())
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

    def _add_new_entries(self, menu: QMenu, folder_id: str | None) -> None:
        """Add the entries that create a folder, a playlist, or a crate."""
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
        """Ask for a destination folder and write the selected playlist."""
        directory = self._ask_destination()
        if directory is None:
            return
        self.export_selected_playlist(directory)

    def _export_selected_folder(self) -> None:
        """Ask for a destination folder and write the tree of the selected folder."""
        directory = self._ask_destination()
        if directory is None:
            return
        result = self.export_tree(directory, root_folder_id=self.selected_id())
        self._report_tree_export(result)

    def _export_whole_tree(self) -> None:
        """Ask for a destination folder and write the whole tree."""
        directory = self._ask_destination()
        if directory is None:
            return
        result = self.export_tree(directory)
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
        self.set_status(f"Exported {len(result.items)} playlist(s).")

    def _report_playlist_export(self, result: PlaylistExportResult) -> None:
        """Show what the playlist export wrote and what it left out."""
        lines = [f"Exported {result.written_count} track(s) to {result.path}."]
        if result.skipped_file_ids:
            lines.append(f"Left out {len(result.skipped_file_ids)} track(s) with an unsafe path.")
        QMessageBox.information(self, EXPORT_PLAYLIST_LABEL, "\n".join(lines))
        self.set_status(f"Exported {result.written_count} track(s).")

    def _ask_destination(self) -> Path | None:
        """Ask for the folder that an export writes into."""
        chosen = QFileDialog.getExistingDirectory(self, EXPORT_TREE_LABEL)
        if not chosen:
            return None
        return Path(chosen)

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
        self.set_status(text)
