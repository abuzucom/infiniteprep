"""Reader for a rekordbox XML library (IMPORT-2, D333, D444).

The file is untrusted input. The reader opens it once and never writes to it. Every
DOCTYPE is refused, because rekordbox writes none and every entity needs one. So no
external entity loads and no entity expands. File size, element count, and nesting depth
are bounded. Track paths are text only. The import service checks each path against the
root the DJ chose before it opens an audio file.
"""

from __future__ import annotations

import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from xml.parsers import expat

from infiniteprep.services.library_import.filesystem import OpenedFile, open_inside_root
from infiniteprep.services.library_import.models import (
    ImportedPlaylist,
    ImportedTrack,
    LibraryReadError,
    SourceLibrary,
)
from infiniteprep.services.library_import.rekordbox_xml_tracks import (
    LocationError,
    OpenTrack,
    build_track,
    read_location,
)

REKORDBOX_FORMAT_ID: Final[str] = "rekordbox"
ROOT_ELEMENT: Final[str] = "DJ_PLAYLISTS"
# A library of 100,000 tracks with cues and grids stays below this size.
BYTES_PER_MB: Final[int] = 1024 * 1024
MAX_XML_BYTES: Final[int] = 512 * BYTES_PER_MB
MAX_XML_ELEMENTS: Final[int] = 5_000_000
# The app stores eight folder levels. The limit leaves room for a deeper source tree.
MAX_XML_DEPTH: Final[int] = 64
FOLDER_NODE: Final[str] = "0"
PLAYLIST_NODE: Final[str] = "1"
LOCATION_KEY_TYPE: Final[str] = "1"
# The nodes sit below DJ_PLAYLISTS and PLAYLISTS. The first one is the ROOT folder.
ROOT_NODE_DEPTH: Final[int] = 3
UNTITLED_NAME: Final[str] = "Untitled"
MAX_LABEL_LENGTH: Final[int] = 120
EXPORT_HINT: Final[str] = (
    "In rekordbox, choose File > Export Collection in xml format, then pick that file."
)


@dataclass
class _OpenPlaylist:
    """Hold one playlist until the whole collection is known."""

    name: str
    folder_path: tuple[str, ...]
    by_location: bool
    keys: list[str] = field(default_factory=list)


class _LibraryHandler:
    """Collect the tracks, the playlists, and the folders of one XML stream."""

    def __init__(self) -> None:
        """Start with an empty library."""
        self.version: str | None = None
        self.tracks: dict[str, ImportedTrack] = {}
        self.playlists: list[_OpenPlaylist] = []
        self.folders: dict[tuple[str, ...], None] = {}
        self.skipped: list[str] = []
        self._paths_by_id: dict[str, str] = {}
        self._elements: list[str] = []
        self._element_count = 0
        self._folder_path: list[str] = []
        self._track: OpenTrack | None = None
        # One entry per open NODE element. None stands for a folder or an unknown node.
        self._nodes: list[_OpenPlaylist | None] = []
        self._folder_marks: list[bool] = []

    def refuse_doctype(self, *_declaration: object) -> None:
        """Refuse a document type, which is the only place that declares an entity."""
        raise LibraryReadError(
            "This XML file holds a DOCTYPE. rekordbox writes none, so the file is unsafe to "
            f"read. {EXPORT_HINT}"
        )

    def start_element(self, name: str, attributes: dict[str, str]) -> None:
        """Take one opening tag."""
        parent = self._elements[-1] if self._elements else ""
        self._elements.append(name)
        self._check_limits()
        if name == "PRODUCT":
            self.version = attributes.get("Version", "").strip() or None
        if name == "NODE":
            self._start_node(attributes)
        if name == "TRACK":
            self._start_track(parent, attributes)
        if parent == "TRACK" and self._track is not None:
            self._add_track_child(self._track, name, attributes)

    def _check_limits(self) -> None:
        """Refuse a file of another format and a file past the size limits."""
        self._element_count += 1
        if self._elements[0] != ROOT_ELEMENT:
            raise LibraryReadError(f"This XML file is no rekordbox library. {EXPORT_HINT}")
        if self._element_count > MAX_XML_ELEMENTS:
            raise LibraryReadError(
                f"This XML file holds more than {MAX_XML_ELEMENTS:,} elements. "
                "Export a smaller part of the library."
            )
        if len(self._elements) > MAX_XML_DEPTH:
            raise LibraryReadError(
                f"This XML file is nested more than {MAX_XML_DEPTH} levels deep. {EXPORT_HINT}"
            )

    def _start_track(self, parent: str, attributes: dict[str, str]) -> None:
        """Open a track of the collection, or add an entry to the open playlist."""
        if parent == "COLLECTION":
            self._track = OpenTrack(attributes)
            return
        playlist = self._nodes[-1] if self._nodes else None
        if playlist is not None:
            playlist.keys.append(attributes.get("Key", ""))
            return
        label = _plain_label(attributes.get("Name", "") or attributes.get("Key", ""))
        self.skipped.append(f"{label or UNTITLED_NAME}: the track sits outside the collection")

    def end_element(self, name: str) -> None:
        """Take one closing tag."""
        self._elements.pop()
        if name == "NODE":
            self._nodes.pop()
            if self._folder_marks.pop():
                self._folder_path.pop()
        elif name == "TRACK" and self._track is not None:
            self._finish_track(self._track)
            self._track = None

    def build_playlists(self) -> tuple[ImportedPlaylist, ...]:
        """Return every playlist with its tracks, and name each playlist with a lost track."""
        return tuple(self._build_playlist(item) for item in self.playlists)

    def _start_node(self, attributes: dict[str, str]) -> None:
        """Open one folder or playlist node."""
        name = attributes.get("Name", "").strip() or UNTITLED_NAME
        node_type = attributes.get("Type", "")
        is_root = len(self._elements) == ROOT_NODE_DEPTH and name == "ROOT"
        is_folder = node_type == FOLDER_NODE and not is_root
        if is_folder:
            self._folder_path.append(name)
            self.folders[tuple(self._folder_path)] = None
        self._folder_marks.append(is_folder)
        playlist = None
        if node_type == PLAYLIST_NODE:
            by_location = attributes.get("KeyType", "") == LOCATION_KEY_TYPE
            playlist = _OpenPlaylist(name, tuple(self._folder_path), by_location)
            self.playlists.append(playlist)
        self._nodes.append(playlist)

    @staticmethod
    def _add_track_child(track: OpenTrack, name: str, attributes: dict[str, str]) -> None:
        """Keep one tempo marker or position mark of the open track."""
        if name == "TEMPO":
            track.tempos.append(attributes)
        elif name == "POSITION_MARK":
            track.marks.append(attributes)

    def _finish_track(self, track: OpenTrack) -> None:
        """Add one complete track, or name it when it has no usable location."""
        track_id = track.attributes.get("TrackID", "")
        try:
            path = read_location(track.attributes.get("Location", ""))
        except LocationError as error:
            label = track.attributes.get("Name", "") or track_id or UNTITLED_NAME
            self.skipped.append(f"{_plain_label(label)}: {error}")
            return
        if track_id:
            self._paths_by_id.setdefault(track_id, path)
        if path not in self.tracks:
            self.tracks[path] = build_track(path, track)

    def _build_playlist(self, playlist: _OpenPlaylist) -> ImportedPlaylist:
        """Return one playlist, and name it when an entry matches no track."""
        paths = [self._path_of_key(key, playlist.by_location) for key in playlist.keys]
        found = tuple(path for path in paths if path is not None)
        lost = len(paths) - len(found)
        if lost:
            noun = "entry names" if lost == 1 else "entries name"
            self.skipped.append(
                f"Playlist {_plain_label(playlist.name)}: {lost} {noun} no track in this library"
            )
        return ImportedPlaylist(
            name=playlist.name, track_paths=found, folder_path=playlist.folder_path
        )

    def _path_of_key(self, key: str, by_location: bool) -> str | None:
        """Return the path of the track that a playlist entry names, or None."""
        if not by_location:
            return self._paths_by_id.get(key)
        try:
            path = read_location(key)
        except LocationError:
            return None
        return path if path in self.tracks else None


class RekordboxXmlImporter:
    """Read one rekordbox XML library into the neutral model."""

    format_id: str = REKORDBOX_FORMAT_ID

    def read_library(self, source_path: Path) -> SourceLibrary:
        """Return the library held in the file.

        Raises LibraryReadError for a link, an unreadable or oversized file, a file with a
        DOCTYPE, and a file that holds no rekordbox XML.
        """
        handler = _LibraryHandler()
        with _open_library(source_path.absolute()) as opened:
            _parse(opened, handler)
        playlists = handler.build_playlists()
        return SourceLibrary(
            source_format=REKORDBOX_FORMAT_ID,
            source_path=str(source_path),
            version=handler.version,
            tracks=tuple(handler.tracks.values()),
            playlists=playlists,
            folders=tuple(handler.folders),
            skipped_entries=tuple(handler.skipped),
        )


def _open_library(path: Path) -> OpenedFile:
    """Open a regular file below the size limit. The folder of the file bounds the open."""
    try:
        mode = os.lstat(path).st_mode
    except OSError as exc:
        raise LibraryReadError(
            f"The file {path.name} cannot be read. Check that the file exists."
        ) from exc
    # A pipe would block, and a link names a file the DJ did not choose.
    if not stat.S_ISREG(mode):
        raise LibraryReadError(
            f"{path.name} is a link or not a regular file. Choose the file itself."
        )
    opened = open_inside_root(path, path.parent)
    if opened is None:
        raise LibraryReadError(
            f"The file {path.name} cannot be opened. Check the file permissions."
        )
    if os.fstat(opened.handle.fileno()).st_size > MAX_XML_BYTES:
        opened.handle.close()
        raise LibraryReadError(
            f"The file {path.name} is larger than {MAX_XML_BYTES // BYTES_PER_MB} MB. "
            "Export a smaller part of the library."
        )
    return opened


def _parse(opened: OpenedFile, handler: _LibraryHandler) -> None:
    """Run the parser over the open file."""
    parser = expat.ParserCreate()
    parser.StartDoctypeDeclHandler = handler.refuse_doctype
    parser.StartElementHandler = handler.start_element
    parser.EndElementHandler = handler.end_element
    try:
        parser.ParseFile(opened.handle)
    # An encoding that Python does not know raises LookupError.
    except (expat.ExpatError, LookupError, UnicodeError) as exc:
        raise LibraryReadError(
            f"The file {opened.path.name} is no complete rekordbox XML file. {EXPORT_HINT}"
        ) from exc


def _plain_label(text: str) -> str:
    """Return untrusted text as one short line."""
    return " ".join(text.split())[:MAX_LABEL_LENGTH]
