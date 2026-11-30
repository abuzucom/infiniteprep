"""Write a folder tree of playlists as .m3u8 files that mirror the tree."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.models import CollectionFolder, TrackCollection
from infiniteprep.domain.playlist_export_names import sanitize_export_name
from infiniteprep.services.playlist_exporter import PlaylistExporter

PLAYLIST_SUFFIX: Final[str] = ".m3u8"
# The reason a playlist stays out of the export.
SAME_NAME_REASON: Final[str] = "another playlist already uses that name on disk"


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


class PlaylistTreeExporter:
    """Write the playlists of a folder tree as .m3u8 files under one destination."""

    def __init__(self, repository: Repository) -> None:
        """Initialize the exporter with a Repository."""
        self._repository = repository
        self._playlist_exporter = PlaylistExporter(repository)

    def export_tree(
        self, destination: Path, *, root_folder_id: str | None = None
    ) -> TreeExportResult:
        """Write every playlist of the tree under the destination folder."""
        destination.mkdir(parents=True, exist_ok=True)
        root = destination.resolve()
        items: list[TreeExportItem] = []
        skipped: list[tuple[str, str]] = []
        written_paths: set[Path] = set()
        for folder_path, collection in self._tree_entries(root_folder_id):
            item = self._write_collection(root, folder_path, collection, written_paths)
            if item is None:
                skipped.append((collection.name, SAME_NAME_REASON))
                continue
            items.append(item)
        return TreeExportResult(items=items, skipped=skipped)

    def _tree_entries(self, root_folder_id: str | None) -> list[tuple[Path, TrackCollection]]:
        """Return the relative folder path and the playlist of every playlist in the tree."""
        collections = self._repository.collections
        entries: list[tuple[Path, TrackCollection]] = []
        if root_folder_id is None:
            for collection in collections.list_collections(None):
                entries.append((Path(), collection))
            for folder in collections.list_folders(None):
                entries.extend(self._folder_entries(self._folder_path(Path(), folder), folder))
            return entries
        folder = self._require_folder(root_folder_id)
        for collection in collections.list_collections(folder.id):
            entries.append((Path(), collection))
        for child in collections.list_folders(folder.id):
            entries.extend(self._folder_entries(self._folder_path(Path(), child), child))
        return entries

    def _folder_path(self, parent_path: Path, folder: CollectionFolder) -> Path:
        """Return the path of one folder under its parent."""
        return parent_path / sanitize_export_name(folder.name)

    def _folder_entries(
        self, folder_path: Path, folder: CollectionFolder
    ) -> list[tuple[Path, TrackCollection]]:
        """Return the entries of one folder and of every folder under it."""
        collections = self._repository.collections
        entries = [
            (folder_path, collection) for collection in collections.list_collections(folder.id)
        ]
        for child in collections.list_folders(folder.id):
            entries.extend(self._folder_entries(self._folder_path(folder_path, child), child))
        return entries

    def _require_folder(self, folder_id: str) -> CollectionFolder:
        """Return the folder with that identifier."""
        return self._repository.collections.get_folder(folder_id)

    def _write_collection(
        self,
        root: Path,
        folder_path: Path,
        collection: TrackCollection,
        written_paths: set[Path],
    ) -> TreeExportItem | None:
        """Write one playlist into the mirrored folder and report what it wrote."""
        written_name = f"{sanitize_export_name(collection.name)}{PLAYLIST_SUFFIX}"
        target = (root / folder_path / written_name).resolve()
        if not target.is_relative_to(root) or target in written_paths:
            return None
        file_ids = self._repository.collections.playlist_tracks(collection.id)
        written = self._playlist_exporter.export_m3u8_report(file_ids, target, relative_paths=True)
        written_paths.add(target)
        return TreeExportItem(
            playlist_id=collection.id,
            playlist_name=collection.name,
            written_name=written_name,
            path=target,
            renamed=written_name != f"{collection.name}{PLAYLIST_SUFFIX}",
            written_count=written.written_count,
            skipped_file_ids=list(written.skipped_file_ids),
        )
