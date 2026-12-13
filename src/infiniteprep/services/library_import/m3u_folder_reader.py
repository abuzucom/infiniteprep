"""Reader for a folder tree of M3U and M3U8 playlists (IMPORT-7, D333).

The DJ picks one folder. Every playlist file inside it becomes a playlist,
and every subfolder above a playlist becomes a LIST-1 playlist folder. The
walk stays inside the chosen folder. It follows no link, stops at the folder
depth LIST-1 can store, and refuses a tree with too many playlist files.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from infiniteprep.db.collections import MAX_FOLDER_DEPTH
from infiniteprep.services.library_import.filesystem import (
    is_link_or_junction,
    real_children,
    resolve_inside_root,
)
from infiniteprep.services.library_import.m3u_reader import (
    PLAYLIST_SUFFIXES,
    PlaylistReadError,
    read_m3u_file,
)
from infiniteprep.services.library_import.models import (
    ImportedPlaylist,
    ImportedTrack,
    SourceLibrary,
)

logger = logging.getLogger(__name__)

M3U_FOLDER_FORMAT_ID: Final[str] = "m3u_folder"
# A DJ library rarely holds more than a few hundred playlists. The limit keeps
# a folder picked by mistake, such as a whole drive, from a long import.
MAX_PLAYLIST_FILES: Final[int] = 1_000
MAX_SCANNED_FOLDERS: Final[int] = 10_000


class PlaylistFolderError(ValueError):
    """Raised when a chosen folder cannot hold a playlist import."""


@dataclass(frozen=True)
class SkippedPlaylistFile:
    """One playlist file the walk found and could not read, with the reason."""

    path: str
    reason: str


@dataclass(frozen=True)
class PlaylistFolder:
    """The playlists and the playlist folders read from one folder tree.

    folders holds every folder path above a playlist, outermost first, in
    walk order. skipped_folders holds two kinds of folder. One kind sits one
    level below the depth limit. The other kind resolves outside the chosen
    folder. The walk never enters either kind, so their subfolders cost no
    scan. skipped_streams
    and skipped_shares hold the entries every playlist file left out.
    """

    playlists: tuple[ImportedPlaylist, ...] = ()
    folders: tuple[tuple[str, ...], ...] = ()
    skipped_files: tuple[SkippedPlaylistFile, ...] = ()
    skipped_folders: tuple[str, ...] = ()
    skipped_streams: tuple[str, ...] = ()
    skipped_shares: tuple[str, ...] = ()


@dataclass
class _Walk:
    """Hold what the walk found so far."""

    root: Path
    playlists: list[ImportedPlaylist] = field(default_factory=list)
    skipped_files: list[SkippedPlaylistFile] = field(default_factory=list)
    skipped_folders: list[str] = field(default_factory=list)
    skipped_streams: list[str] = field(default_factory=list)
    skipped_shares: list[str] = field(default_factory=list)
    file_count: int = 0
    folder_count: int = 0


def read_playlist_folder(folder: Path) -> PlaylistFolder:
    """Return every playlist in the folder tree, in a stable walk order.

    Raises PlaylistFolderError for a folder that is a link, that is missing,
    or that holds more playlist files or folders than the limits allow.
    """
    root = _checked_root(folder)
    walk = _Walk(root=root)
    # A stack replaces recursion, so a deep tree cannot exhaust the call stack.
    pending: list[tuple[Path, tuple[str, ...]]] = [(root, ())]
    while pending:
        current, folder_path = pending.pop()
        _count_folder(walk)
        _read_files(walk, current, folder_path)
        children = _contained_children(walk, current)
        # The guard holds for any path length, so a lower limit still stops the walk.
        if len(folder_path) >= MAX_FOLDER_DEPTH:
            for child in children:
                _skip_folder(walk, child)
            continue
        # The stack pops the last entry first, so the reversed push keeps name order.
        pending.extend((child, (*folder_path, child.name)) for child in reversed(children))
    return PlaylistFolder(
        playlists=tuple(walk.playlists),
        folders=_folders_above(walk.playlists),
        skipped_files=tuple(walk.skipped_files),
        skipped_folders=tuple(walk.skipped_folders),
        skipped_streams=tuple(walk.skipped_streams),
        skipped_shares=tuple(walk.skipped_shares),
    )


class M3uFolderImporter:
    """Read a folder tree of M3U and M3U8 playlists into the neutral model."""

    format_id: str = M3U_FOLDER_FORMAT_ID

    def read_library(self, source_path: Path) -> SourceLibrary:
        """Return a library that holds every playlist, every folder, and each track once."""
        result = read_playlist_folder(source_path)
        skipped_counts = (
            len(result.skipped_files),
            len(result.skipped_folders),
            len(result.skipped_streams),
            len(result.skipped_shares),
        )
        if any(skipped_counts):
            logger.info(
                "Playlist folder import skipped %d files, %d folders, %d stream entries, "
                "and %d network share entries.",
                *skipped_counts,
            )
        unique_paths: dict[str, None] = {}
        for playlist in result.playlists:
            unique_paths.update(dict.fromkeys(playlist.track_paths))
        return SourceLibrary(
            source_format=M3U_FOLDER_FORMAT_ID,
            source_path=str(source_path),
            tracks=tuple(ImportedTrack(source_path=path) for path in unique_paths),
            playlists=result.playlists,
            folders=result.folders,
        )


def _checked_root(folder: Path) -> Path:
    """Return the chosen folder as an absolute path, or raise when it cannot hold an import."""
    root = folder.absolute()
    if is_link_or_junction(root):
        raise PlaylistFolderError(
            f"The folder {root.name} is a link. Choose the folder the link points at."
        )
    if not root.is_dir():
        raise PlaylistFolderError(f"The folder {root.name} does not exist. Choose another folder.")
    return root


def _count_folder(walk: _Walk) -> None:
    """Count one walked folder, or raise when the tree holds too many folders."""
    walk.folder_count += 1
    if walk.folder_count > MAX_SCANNED_FOLDERS:
        raise PlaylistFolderError(
            f"The folder {walk.root.name} holds more than {MAX_SCANNED_FOLDERS} folders. "
            "Choose the folder that holds the playlists."
        )


def _skip_folder(walk: _Walk, folder: Path) -> None:
    """Report one folder the walk leaves out and count it toward the folder limit.

    The count keeps skipped_folders as bounded as the walk itself.
    """
    _count_folder(walk)
    walk.skipped_folders.append(str(folder))


def _contained_children(walk: _Walk, current: Path) -> list[Path]:
    """Return the real subfolders of one folder that resolve inside the root.

    real_children already leaves links and junctions out. The resolved check
    adds a second layer for a reparse point that the link check misses. A
    subfolder that resolves outside the root lands in skipped_folders.
    """
    contained: list[Path] = []
    for child in real_children(current):
        if resolve_inside_root(child, walk.root) is None:
            _skip_folder(walk, child)
            continue
        contained.append(child)
    return contained


def _read_files(walk: _Walk, current: Path, folder_path: tuple[str, ...]) -> None:
    """Read every playlist file directly inside one folder, in name order."""
    for candidate in _playlist_files(current):
        walk.file_count += 1
        if walk.file_count > MAX_PLAYLIST_FILES:
            raise PlaylistFolderError(
                f"The folder {walk.root.name} holds more than {MAX_PLAYLIST_FILES} "
                "playlist files. Choose a smaller folder."
            )
        try:
            result = read_m3u_file(candidate, root=walk.root, folder_path=folder_path)
        except PlaylistReadError as error:
            walk.skipped_files.append(SkippedPlaylistFile(path=str(candidate), reason=str(error)))
            continue
        walk.playlists.append(result.playlist)
        walk.skipped_streams.extend(result.skipped_streams)
        walk.skipped_shares.extend(result.skipped_shares)


def _playlist_files(current: Path) -> list[Path]:
    """Return the files with a playlist suffix directly inside one folder."""
    try:
        entries = sorted(current.iterdir())
    except OSError:
        logger.warning("Playlist folder import skipped one unreadable folder.")
        return []
    return [
        entry
        for entry in entries
        if entry.suffix.casefold() in PLAYLIST_SUFFIXES and not entry.is_dir()
    ]


def _folders_above(playlists: list[ImportedPlaylist]) -> tuple[tuple[str, ...], ...]:
    """Return every folder path above a playlist, each once, in walk order."""
    folders: dict[tuple[str, ...], None] = {}
    for playlist in playlists:
        for depth in range(1, len(playlist.folder_path) + 1):
            folders[playlist.folder_path[:depth]] = None
    return tuple(folders)
