"""Reader for one M3U or M3U8 playlist file (IMPORT-7, D333).

A playlist file is untrusted input. The reader opens the file once, reads a
bounded number of bytes, and uses each entry only as path text. No entry is
opened here. The import service checks every path against the root the DJ
chose before it reads an audio file.
"""

from __future__ import annotations

import logging
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final
from urllib.parse import unquote

from infiniteprep.services.library_import.filesystem import open_inside_root
from infiniteprep.services.library_import.models import (
    ImportedPlaylist,
    ImportedTrack,
    SourceLibrary,
)
from infiniteprep.services.library_import.path_mapping import PathStyle, detect_path_style

logger = logging.getLogger(__name__)

M3U_FORMAT_ID: Final[str] = "m3u"
# The suffix that promises UTF-8. The plain suffix carries no promise.
M3U8_SUFFIX: Final[str] = ".m3u8"
PLAYLIST_SUFFIXES: Final[frozenset[str]] = frozenset({".m3u", M3U8_SUFFIX})
# A playlist of 100,000 long paths stays far below this size.
MAX_PLAYLIST_BYTES: Final[int] = 8 * 1024 * 1024
UTF8_BYTE_ORDER_MARK: Final[bytes] = b"\xef\xbb\xbf"
# Players on Windows wrote plain .m3u files in the Western code page.
M3U_FALLBACK_ENCODING: Final[str] = "cp1252"
DIRECTIVE_PREFIX: Final[str] = "#"
ENTRY_PADDING: Final[str] = " \t\r"
FILE_URL_PREFIX: Final[str] = "file://"
# A file URL may name the local machine as its host.
LOCAL_HOST_PREFIX: Final[str] = "localhost/"
UNC_PREFIX: Final[str] = "//"
UNC_PREFIX_LENGTH: Final[int] = len(UNC_PREFIX)
PATH_SEPARATORS: Final[str] = "/\\"
SCHEME_SEPARATOR: Final[str] = "://"
SCHEME_PUNCTUATION: Final[frozenset[str]] = frozenset("+-.")
DELETE_CODE_POINT: Final[int] = 0x7F
# The C1 block ends below the first Latin-1 printable character.
C1_BLOCK_END: Final[int] = 0xA0
LINE_SEPARATOR_CODE_POINT: Final[int] = 0x2028
PARAGRAPH_SEPARATOR_CODE_POINT: Final[int] = 0x2029
# C0, DEL, C1, and the two Unicode separators. A parser that splits on every
# Unicode line boundary would break an entry at the last three kinds.
CONTROL_CHARACTERS: Final[frozenset[str]] = frozenset(
    [chr(code) for code in range(ord(" "))]
    + [chr(code) for code in range(DELETE_CODE_POINT, C1_BLOCK_END)]
    + [chr(LINE_SEPARATOR_CODE_POINT), chr(PARAGRAPH_SEPARATOR_CODE_POINT)]
)


class PlaylistReadError(ValueError):
    """Raised when a playlist file is unreadable, oversized, or malformed."""


@dataclass(frozen=True)
class PlaylistFile:
    """One playlist read from a file, with the entries the reader left out.

    skipped_streams holds the stream URLs. skipped_shares holds the entries
    that name a network share.
    """

    playlist: ImportedPlaylist
    skipped_streams: tuple[str, ...] = ()
    skipped_shares: tuple[str, ...] = ()


@dataclass
class _ParsedEntries:
    """Hold the entries of one playlist sorted by what the reader does with them."""

    track_paths: list[str] = field(default_factory=list)
    streams: list[str] = field(default_factory=list)
    shares: list[str] = field(default_factory=list)


def read_m3u_file(
    playlist_path: Path, root: Path | None = None, folder_path: tuple[str, ...] = ()
) -> PlaylistFile:
    """Return the playlist held in one .m3u or .m3u8 file.

    root bounds the playlist file alone. The open refuses a playlist path
    that leaves root through a link or a parent segment. The folder of the
    file serves when no root is given. folder_path names the playlist folders
    above the playlist, outermost first.

    The track paths are path text only and carry no containment guarantee.
    A relative entry can climb above root. A caller that opens a track path
    checks it against the root the DJ chose. LibraryImportService does so.

    Raises PlaylistReadError for a link, an unreadable file, a file over the
    size limit, and a file that is not text.
    """
    absolute_path = playlist_path.absolute()
    if absolute_path.suffix.casefold() not in PLAYLIST_SUFFIXES:
        raise PlaylistReadError(
            f"The file {absolute_path.name} is not an .m3u or .m3u8 playlist. "
            "Choose a playlist file."
        )
    data = _read_bounded(absolute_path, absolute_path.parent if root is None else root)
    text = _decode(data, absolute_path)
    parsed = _parse_entries(text, absolute_path)
    playlist = ImportedPlaylist(
        name=absolute_path.stem, track_paths=tuple(parsed.track_paths), folder_path=folder_path
    )
    return PlaylistFile(
        playlist=playlist,
        skipped_streams=tuple(parsed.streams),
        skipped_shares=tuple(parsed.shares),
    )


class M3uImporter:
    """Read one M3U or M3U8 playlist file into the neutral model."""

    format_id: str = M3U_FORMAT_ID

    def read_library(self, source_path: Path) -> SourceLibrary:
        """Return a library that holds the playlist and each track it names once.

        The LibraryImporter interface carries no root, so the folder of the
        playlist bounds the playlist file. The service checks every track
        path against the request root before it opens a file.
        """
        result = read_m3u_file(source_path)
        if result.skipped_streams:
            logger.info("Playlist import skipped %d stream entries.", len(result.skipped_streams))
        if result.skipped_shares:
            logger.info(
                "Playlist import skipped %d network share entries.", len(result.skipped_shares)
            )
        unique_paths = dict.fromkeys(result.playlist.track_paths)
        return SourceLibrary(
            source_format=M3U_FORMAT_ID,
            source_path=str(source_path),
            tracks=tuple(ImportedTrack(source_path=path) for path in unique_paths),
            playlists=(result.playlist,),
        )


def _read_bounded(playlist_path: Path, root: Path) -> bytes:
    """Return the bytes of a regular file inside the root, up to the size limit."""
    name = playlist_path.name
    try:
        mode = os.lstat(playlist_path).st_mode
    except OSError as exc:
        raise PlaylistReadError(
            f"The playlist {name} cannot be read. Check that the file exists."
        ) from exc
    # A pipe or a device would block or never end, so only a regular file opens.
    if not stat.S_ISREG(mode):
        raise PlaylistReadError(
            f"The playlist {name} is a link or not a regular file. Choose the file itself."
        )
    opened = open_inside_root(playlist_path, root)
    if opened is None:
        raise PlaylistReadError(
            f"The playlist {name} cannot be opened inside the chosen folder. "
            "Check the file permissions."
        )
    with opened:
        # The path can change between the first check and the open, so the
        # open file itself must be a regular file too.
        opened_mode = os.fstat(opened.handle.fileno()).st_mode
        if not stat.S_ISREG(opened_mode):
            raise PlaylistReadError(
                f"The playlist {name} changed while it opened. Choose the file again."
            )
        data = opened.handle.read(MAX_PLAYLIST_BYTES + 1)
    if len(data) > MAX_PLAYLIST_BYTES:
        raise PlaylistReadError(
            f"The playlist {name} is larger than {MAX_PLAYLIST_BYTES} bytes. "
            "Split the playlist into smaller files."
        )
    return data


def _decode(data: bytes, playlist_path: Path) -> str:
    """Return the text of the file.

    An .m3u8 file must hold UTF-8. An .m3u file reads as UTF-8 when the bytes
    allow it and as Windows-1252 otherwise. Bytes that fit neither encoding
    mark the file malformed.
    """
    name = playlist_path.name
    if b"\x00" in data:
        raise PlaylistReadError(
            f"The playlist {name} holds binary data. Save the playlist as UTF-8 text."
        )
    body = data.removeprefix(UTF8_BYTE_ORDER_MARK)
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as exc:
        if playlist_path.suffix.casefold() == M3U8_SUFFIX:
            raise PlaylistReadError(
                f"The playlist {name} is not UTF-8. Save the playlist as UTF-8 text."
            ) from exc
    try:
        return body.decode(M3U_FALLBACK_ENCODING)
    except UnicodeDecodeError as exc:
        # A replacement character would turn the entry into a path nobody wrote.
        raise PlaylistReadError(
            f"The playlist {name} is neither UTF-8 nor Windows-1252. "
            "Save the playlist as UTF-8 text."
        ) from exc


def _parse_entries(text: str, playlist_path: Path) -> _ParsedEntries:
    """Return the track paths, the stream entries, and the share entries of the text.

    Tags of the audio file hold the track metadata, so an #EXTINF line adds
    nothing and is passed over with every other directive.
    """
    parsed = _ParsedEntries()
    for raw_line in text.split("\n"):
        # Only the line end and plain blanks are trimmed, so any other
        # control character at the edge of an entry still reaches the check.
        entry = raw_line.strip(ENTRY_PADDING)
        if not entry or entry.startswith(DIRECTIVE_PREFIX):
            continue
        if not CONTROL_CHARACTERS.isdisjoint(entry):
            raise PlaylistReadError(
                f"The playlist {playlist_path.name} holds a control character in an entry. "
                "Save the playlist again from the program that wrote it."
            )
        _sort_entry(entry, playlist_path, parsed)
    return parsed


def _sort_entry(entry: str, playlist_path: Path, parsed: _ParsedEntries) -> None:
    """Add one entry to the track paths, the streams, or the network shares."""
    if _is_stream(entry):
        parsed.streams.append(entry)
        return
    if detect_path_style(entry) is PathStyle.FILE_URL:
        named_path = _file_url_path(entry, playlist_path.name)
        track_path = named_path
    else:
        named_path = entry
        track_path = _entry_path(entry, str(playlist_path.parent))
    # Only the text the entry names counts. A relative entry inside a
    # playlist that sits on a share joins a share path the DJ chose.
    if _is_network_share(named_path):
        parsed.shares.append(entry)
        return
    parsed.track_paths.append(track_path)


def _is_network_share(path_text: str) -> bool:
    """Return True when the path opens with two separators and names a network share.

    Resolving such a path on Windows opens a connection to the named host,
    which can send the credentials of the user to it. The import service
    resolves every path before its root check, so a share path never leaves
    the reader.
    """
    return len(path_text) >= UNC_PREFIX_LENGTH and all(
        char in PATH_SEPARATORS for char in path_text[:UNC_PREFIX_LENGTH]
    )


def _file_url_path(entry: str, playlist_name: str) -> str:
    """Return the local path a file URL names.

    No file call reads a URL, so the import service would never resolve one.
    The percent escapes decode strictly. A decoded control character marks
    the file malformed, because an escape such as %0A hides a line break.
    """
    body = entry[len(FILE_URL_PREFIX) :]
    if body.casefold().startswith(LOCAL_HOST_PREFIX):
        body = body[len(LOCAL_HOST_PREFIX) - 1 :]
    try:
        decoded = unquote(body, errors="strict")
    except UnicodeDecodeError as exc:
        raise PlaylistReadError(
            f"The playlist {playlist_name} holds a file URL that is not UTF-8. "
            "Save the playlist again from the program that wrote it."
        ) from exc
    if not decoded.strip("/"):
        raise PlaylistReadError(
            f"The playlist {playlist_name} holds a file URL that names no file. "
            "Save the playlist again from the program that wrote it."
        )
    if not CONTROL_CHARACTERS.isdisjoint(decoded):
        raise PlaylistReadError(
            f"The playlist {playlist_name} holds a control character in a file URL. "
            "Save the playlist again from the program that wrote it."
        )
    if not decoded.startswith("/"):
        # A URL with a host names a network share. The caller skips it.
        return UNC_PREFIX + decoded
    if detect_path_style(decoded[1:]) is PathStyle.WINDOWS:
        # file:///C:/Music names the drive path C:/Music.
        return decoded[1:]
    return decoded


def _is_stream(entry: str) -> bool:
    """Return True when the entry is a URL of any scheme other than a file URL."""
    scheme, separator, _rest = entry.partition(SCHEME_SEPARATOR)
    if not separator or not scheme or not scheme[0].isalpha():
        return False
    if not all(char.isalnum() or char in SCHEME_PUNCTUATION for char in scheme):
        return False
    # A drive path written as C://Music has the shape of a URL and is a path.
    return detect_path_style(entry) not in (PathStyle.FILE_URL, PathStyle.WINDOWS)


def _entry_path(entry: str, playlist_dir: str) -> str:
    """Return an absolute path entry as written, or a relative entry joined to its folder.

    A file URL never reaches this function. The result is path text only. An
    entry can name any place, above the playlist folder included. The import
    service refuses every path outside the root the DJ chose before it opens
    a file.
    """
    if detect_path_style(entry) is PathStyle.WINDOWS or entry.startswith(("/", "\\")):
        return entry
    # A playlist written on Windows separates folders with a backslash.
    return os.path.normpath(os.path.join(playlist_dir, entry.replace("\\", "/")))
