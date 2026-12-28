"""Write a folder tree of playlists as .m3u8 files that mirror the tree."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.models import CollectionFolder, CollectionKind, TrackCollection
from infiniteprep.domain.playlist_export_names import (
    MAX_NAME_LENGTH,
    sanitize_export_name,
    truncate_to_byte_limit,
)
from infiniteprep.services.playlist_exporter import PlaylistExporter

PLAYLIST_SUFFIX: Final[str] = ".m3u8"
# A crate holds no order, so the tree export leaves it out and names it in the report.
CRATE_REASON: Final[str] = "a crate has no order to export"
# The export never writes through a link, so it leaves the playlist out.
LINK_REASON: Final[str] = "a link in the export folder has the same name"
# The suffix that separates two names that would otherwise collide.
COLLISION_SUFFIX: Final[str] = " ({index})"
# The bytes a suffix takes from the name it follows.
SUFFIX_BYTES: Final[int] = len(COLLISION_SUFFIX.format(index="00").encode("utf-8"))


@dataclass(frozen=True)
class TreeExportItem:
    """Hold one playlist the tree export wrote."""

    playlist_id: str
    playlist_name: str
    written_name: str
    path: Path
    renamed: bool
    written_count: int
    skipped_file_ids: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TreeExportResult:
    """Hold the playlists the tree export wrote and the ones it left out."""

    items: list[TreeExportItem] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)
    renamed_folders: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class _FolderNode:
    """Hold one folder of the export tree with its playlists and its child folders."""

    path: Path
    playlists: list[TrackCollection] = field(default_factory=list)
    children: list[_FolderNode] = field(default_factory=list)


def _name_key(name: str) -> str:
    """Return the key two names share when a file system can treat them as one name.

    Windows and the usual macOS and USB volumes ignore case. macOS also ignores the Unicode
    composition of a name.
    """
    return unicodedata.normalize("NFC", name).casefold()


class _NameTaker:
    """Give every name in one folder a name that no sibling took."""

    def __init__(self, reserved_bytes: int = 0) -> None:
        """Start with no name taken and room for the given number of extra bytes."""
        self._taken: set[str] = set()
        self._reserved_bytes = reserved_bytes

    def take(self, name: str) -> tuple[str, bool]:
        """Return the name to write and whether it differs from the first choice."""
        if _name_key(name) not in self._taken:
            self._taken.add(_name_key(name))
            return name, False
        index = 2
        while True:
            suffix = COLLISION_SUFFIX.format(index=index)
            base = truncate_to_byte_limit(
                name, MAX_NAME_LENGTH - SUFFIX_BYTES - self._reserved_bytes
            )
            candidate = f"{base}{suffix}"
            if _name_key(candidate) not in self._taken:
                self._taken.add(_name_key(candidate))
                return candidate, True
            index += 1


class PlaylistTreeExporter:
    """Write the playlists of a folder tree as .m3u8 files under one destination."""

    def __init__(self, repository: Repository) -> None:
        """Initialize the exporter with a Repository."""
        self._repository = repository
        self._playlist_exporter = PlaylistExporter(repository)
        self._skipped: list[tuple[str, str]] = []
        self._renamed_folders: list[tuple[str, str]] = []

    def export_tree(
        self, destination: Path, *, root_folder_id: str | None = None
    ) -> TreeExportResult:
        """Write every playlist of the tree under the destination folder."""
        destination.mkdir(parents=True, exist_ok=True)
        root = destination.resolve()
        self._skipped = []
        self._renamed_folders = []
        node = self._build_tree(root_folder_id, Path())
        items = self._export_node(node, root)
        return TreeExportResult(
            items=items, skipped=self._skipped, renamed_folders=self._renamed_folders
        )

    def _build_tree(self, parent_id: str | None, parent_path: Path) -> _FolderNode:
        """Return the folder node of one folder with its playlists and its child folders."""
        collections = self._repository.collections
        node = _FolderNode(parent_path)
        taker = _NameTaker()
        for collection in collections.list_collections(parent_id):
            if collection.kind == CollectionKind.PLAYLIST:
                node.playlists.append(collection)
            else:
                self._skipped.append((collection.name, CRATE_REASON))
        for folder in collections.list_folders(parent_id):
            node.children.append(self._build_child(folder, parent_path, taker))
        return node

    def _build_child(
        self, folder: CollectionFolder, parent_path: Path, taker: _NameTaker
    ) -> _FolderNode:
        """Return the node of one child folder and the name it takes on disk."""
        written_name = taker.take(sanitize_export_name(folder.name))[0]
        if written_name != folder.name:
            self._renamed_folders.append((folder.name, written_name))
        return self._build_tree(folder.id, parent_path / written_name)

    def _export_node(self, node: _FolderNode, root: Path) -> list[TreeExportItem]:
        """Write the playlists of one folder node and of every folder under it."""
        items: list[TreeExportItem] = []
        taker = _NameTaker(len(PLAYLIST_SUFFIX))
        for playlist in node.playlists:
            item = self._write_playlist(root, node.path, playlist, taker)
            if item is not None:
                items.append(item)
        for child in node.children:
            items.extend(self._export_node(child, root))
        return items

    def _write_playlist(
        self, root: Path, folder_path: Path, playlist: TrackCollection, taker: _NameTaker
    ) -> TreeExportItem | None:
        """Write one playlist into the mirrored folder and report what it wrote."""
        # The suffix belongs inside the byte budget of the file name.
        base = truncate_to_byte_limit(
            sanitize_export_name(playlist.name), MAX_NAME_LENGTH - len(PLAYLIST_SUFFIX)
        )
        base, renamed = taker.take(base)
        written_name = f"{base}{PLAYLIST_SUFFIX}"
        # Only the folder resolves here. Resolving the file name would follow a link at that
        # name before the link check can see it.
        folder = (root / folder_path).resolve()
        target = folder / written_name
        if not folder.is_relative_to(root) or target.is_symlink():
            self._skipped.append((playlist.name, LINK_REASON))
            return None
        file_ids = self._repository.collections.playlist_tracks(playlist.id)
        written = self._playlist_exporter.export_m3u8_report(file_ids, target, relative_paths=True)
        return TreeExportItem(
            playlist_id=playlist.id,
            playlist_name=playlist.name,
            written_name=written_name,
            path=target,
            renamed=renamed or base != playlist.name,
            written_count=written.written_count,
            skipped_file_ids=list(written.skipped_file_ids),
        )
