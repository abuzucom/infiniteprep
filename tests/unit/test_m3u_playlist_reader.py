"""Behavioral tests for the reader of one M3U or M3U8 playlist file (IMPORT-7)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.services.library_import.importer import LibraryImporter, production_registry
from infiniteprep.services.library_import.m3u_reader import (
    M3U_FORMAT_ID,
    MAX_PLAYLIST_BYTES,
    M3uImporter,
    PlaylistReadError,
    read_m3u_file,
)
from infiniteprep.services.library_import.service import (
    LibraryImportRequest,
    LibraryImportService,
)


def write_playlist(folder: Path, name: str, lines: list[str]) -> Path:
    """Write one UTF-8 playlist file and return its path."""
    playlist_path = folder / name
    playlist_path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return playlist_path


def joined(folder: Path, *parts: str) -> str:
    """Return the path text the reader builds for a relative entry."""
    return os.path.normpath(os.path.join(str(folder), *parts))


def test_extended_file_lists_tracks(tmp_path: Path) -> None:
    """An extended file yields its path lines in order and no directive line."""
    playlist_path = write_playlist(
        tmp_path,
        "Warmup.m3u8",
        [
            "#EXTM3U",
            "#EXTENC:UTF-8",
            "#EXTINF:215,Artist - One",
            "one.mp3",
            "",
            "#EXTINF:-1,Two",
            "two.flac",
        ],
    )

    result = read_m3u_file(playlist_path)

    assert result.playlist.name == "Warmup"
    assert result.playlist.track_paths == (
        joined(tmp_path, "one.mp3"),
        joined(tmp_path, "two.flac"),
    )
    assert result.skipped_streams == ()


def test_plain_file_lists_tracks(tmp_path: Path) -> None:
    """A plain file with CRLF line ends and a byte order mark yields every path line."""
    playlist_path = tmp_path / "Plain.m3u"
    playlist_path.write_bytes(b"\xef\xbb\xbfone.mp3\r\ntwo.mp3\r\n")

    result = read_m3u_file(playlist_path)

    assert result.playlist.track_paths == (joined(tmp_path, "one.mp3"), joined(tmp_path, "two.mp3"))


def test_relative_path_joins_playlist_folder(tmp_path: Path) -> None:
    """A relative entry resolves against the folder of the playlist in either slash style."""
    crates = tmp_path / "crates"
    crates.mkdir()
    playlist_path = write_playlist(
        crates, "Set.m3u8", ["../music/a.mp3", "..\\music\\b.mp3", "./#hash.mp3"]
    )

    result = read_m3u_file(playlist_path)

    assert result.playlist.track_paths == (
        joined(tmp_path, "music", "a.mp3"),
        joined(tmp_path, "music", "b.mp3"),
        joined(crates, "#hash.mp3"),
    )


def test_absolute_path_stays_given(tmp_path: Path) -> None:
    """An absolute path entry keeps its text, and a file URL becomes its local path."""
    entries = [
        "/music/a.mp3",
        "C:\\Music\\b.mp3",
        "file:///music/c%20d.mp3",
        "\\\\nas\\share\\e.mp3",
    ]
    playlist_path = write_playlist(tmp_path, "Abs.m3u8", entries)

    result = read_m3u_file(playlist_path)

    assert result.playlist.track_paths == (
        "/music/a.mp3",
        "C:\\Music\\b.mp3",
        "/music/c d.mp3",
    )
    assert result.skipped_shares == ("\\\\nas\\share\\e.mp3",)


def test_file_url_forms_decode(tmp_path: Path) -> None:
    """A drive, local host, and network share file URL each become a local path."""
    entries = [
        "file:///C:/Music/x%23y.mp3",
        "file://localhost/music/a.mp3",
        "file://nas/share/e.mp3",
    ]
    playlist_path = write_playlist(tmp_path, "Urls.m3u8", entries)

    result = read_m3u_file(playlist_path)

    assert result.playlist.track_paths == (
        "C:/Music/x#y.mp3",
        "/music/a.mp3",
    )
    assert result.skipped_shares == ("file://nas/share/e.mp3",)


def test_share_entries_are_skipped(tmp_path: Path) -> None:
    """Every spelling of a network share path is reported and left out of the playlist."""
    entries = ["//nas/a.mp3", "\\/nas/b.mp3", "file:////nas/c.mp3", "one.mp3"]
    playlist_path = write_playlist(tmp_path, "Shares.m3u8", entries)

    result = read_m3u_file(playlist_path)

    assert result.playlist.track_paths == (joined(tmp_path, "one.mp3"),)
    assert result.skipped_shares == tuple(entries[:3])
    assert result.skipped_streams == ()


def test_escaped_line_break_is_refused(tmp_path: Path) -> None:
    """A file URL whose escape decodes to a line break marks the file malformed."""
    playlist_path = write_playlist(tmp_path, "Hidden.m3u8", ["file:///music/a%0Ab.mp3"])

    with pytest.raises(PlaylistReadError, match="control character"):
        read_m3u_file(playlist_path)


def test_invalid_url_escape_is_refused(tmp_path: Path) -> None:
    """A file URL whose escapes are not UTF-8 marks the file malformed."""
    playlist_path = write_playlist(tmp_path, "Bytes.m3u8", ["file:///music/caf%E9.mp3"])

    with pytest.raises(PlaylistReadError, match="not UTF-8"):
        read_m3u_file(playlist_path)


def test_stream_entries_are_skipped(tmp_path: Path) -> None:
    """A URL entry is reported and left out of the playlist."""
    playlist_path = write_playlist(
        tmp_path,
        "Radio.m3u8",
        ["#EXTM3U", "http://radio.example/stream", "one.mp3", "rtsp://cam.example/live"],
    )

    result = read_m3u_file(playlist_path)

    assert result.playlist.track_paths == (joined(tmp_path, "one.mp3"),)
    assert result.skipped_streams == ("http://radio.example/stream", "rtsp://cam.example/live")


def test_binary_file_is_refused(tmp_path: Path) -> None:
    """A file that holds NUL bytes is malformed and raises instead of yielding entries."""
    playlist_path = tmp_path / "Broken.m3u"
    playlist_path.write_bytes(b"#EXTM3U\n\x00\x01\x02track.mp3\n")

    with pytest.raises(PlaylistReadError, match=r"Broken\.m3u"):
        read_m3u_file(playlist_path)


def test_m3u8_requires_utf8(tmp_path: Path) -> None:
    """An .m3u8 file that is not UTF-8 is malformed."""
    playlist_path = tmp_path / "Latin.m3u8"
    playlist_path.write_bytes(b"caf\xe9.mp3\n")

    with pytest.raises(PlaylistReadError, match="UTF-8"):
        read_m3u_file(playlist_path)


def test_m3u_falls_back_to_cp1252(tmp_path: Path) -> None:
    """An .m3u file that is not UTF-8 reads as Windows-1252."""
    playlist_path = tmp_path / "Latin.m3u"
    playlist_path.write_bytes(b"caf\xe9.mp3\n")

    result = read_m3u_file(playlist_path)

    assert result.playlist.track_paths == (joined(tmp_path, "caf\u00e9.mp3"),)


def test_control_character_entry_is_refused(tmp_path: Path) -> None:
    """An entry that holds a control character marks the file malformed."""
    playlist_path = tmp_path / "Control.m3u8"
    playlist_path.write_bytes(b"one\x1b[2Jtwo.mp3\n")

    with pytest.raises(PlaylistReadError, match="control character"):
        read_m3u_file(playlist_path)


def test_trailing_control_character_is_refused(tmp_path: Path) -> None:
    """A control character at the end of an entry is not trimmed away."""
    playlist_path = tmp_path / "Edge.m3u8"
    playlist_path.write_bytes(b"one.mp3\x1f\n")

    with pytest.raises(PlaylistReadError, match="control character"):
        read_m3u_file(playlist_path)


def test_undefined_cp1252_byte_is_refused(tmp_path: Path) -> None:
    """An .m3u file with a byte Windows-1252 leaves undefined is malformed."""
    playlist_path = tmp_path / "Odd.m3u"
    playlist_path.write_bytes(b"caf\x81.mp3\n")

    with pytest.raises(PlaylistReadError, match="Windows-1252"):
        read_m3u_file(playlist_path)


def test_other_suffix_is_refused(tmp_path: Path) -> None:
    """A file without a playlist suffix is refused before it opens."""
    notes_path = write_playlist(tmp_path, "notes.txt", ["one.mp3"])

    with pytest.raises(PlaylistReadError, match=r"notes\.txt"):
        read_m3u_file(notes_path)


def test_line_separator_entry_is_refused(tmp_path: Path) -> None:
    """An entry that holds a Unicode line separator marks the file malformed."""
    playlist_path = write_playlist(tmp_path, "Split.m3u8", ["one\u2028two.mp3"])

    with pytest.raises(PlaylistReadError, match="control character"):
        read_m3u_file(playlist_path)


def test_doubled_drive_slash_stays_path(tmp_path: Path) -> None:
    """A drive path with two slashes after the colon is a path, not a stream."""
    playlist_path = write_playlist(tmp_path, "Drive.m3u8", ["C://Music/a.mp3"])

    result = read_m3u_file(playlist_path)

    assert result.playlist.track_paths == ("C://Music/a.mp3",)
    assert result.skipped_streams == ()


def test_escaping_entry_stays_unresolved(tmp_path: Path) -> None:
    """An entry that climbs out of the import root is never read by the service."""
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.mp3").write_bytes(b"not for import")
    playlist_path = write_playlist(root, "Escape.m3u8", ["../outside/secret.mp3"])
    service = LibraryImportService(
        Repository(DatabaseManager(":memory:")), production_registry([M3uImporter()])
    )

    result = service.build_plan(
        LibraryImportRequest(source_path=playlist_path, format_id=M3U_FORMAT_ID, root=root)
    )

    assert result.unresolved_paths == [joined(tmp_path, "outside", "secret.mp3")]
    assert result.plan.assets == []


def test_oversized_file_is_refused(tmp_path: Path) -> None:
    """A file one byte over the size limit raises before any entry is read."""
    playlist_path = tmp_path / "Huge.m3u8"
    line = b"track.mp3\n"
    repeats = MAX_PLAYLIST_BYTES // len(line) + 1
    playlist_path.write_bytes(line * repeats)

    with pytest.raises(PlaylistReadError, match="larger than"):
        read_m3u_file(playlist_path)


def test_linked_playlist_is_refused(tmp_path: Path) -> None:
    """A playlist path that is a symbolic link is never read."""
    outside = tmp_path / "outside"
    outside.mkdir()
    target = write_playlist(outside, "Real.m3u8", ["one.mp3"])
    chosen = tmp_path / "chosen"
    chosen.mkdir()
    link = chosen / "Link.m3u8"
    try:
        link.symlink_to(target)
    except (OSError, NotImplementedError):
        pytest.skip("the platform does not allow a symbolic link")

    with pytest.raises(PlaylistReadError, match=r"Link\.m3u8"):
        read_m3u_file(link)


def test_importer_returns_one_playlist(tmp_path: Path) -> None:
    """The importer returns a library with one playlist and each track once."""
    playlist_path = write_playlist(tmp_path, "Set.m3u8", ["one.mp3", "two.mp3", "one.mp3"])
    importer = M3uImporter()

    library = importer.read_library(playlist_path)

    one = joined(tmp_path, "one.mp3")
    two = joined(tmp_path, "two.mp3")
    assert isinstance(importer, LibraryImporter)
    assert library.source_format == M3U_FORMAT_ID
    assert [track.source_path for track in library.tracks] == [one, two]
    assert library.playlists[0].track_paths == (one, two, one)
    assert library.playlists[0].folder_path == ()


def test_missing_track_stays_unresolved(tmp_path: Path) -> None:
    """An entry whose file does not exist reaches the import plan as unresolved."""
    playlist_path = write_playlist(tmp_path, "Set.m3u8", ["gone.mp3"])
    service = LibraryImportService(
        Repository(DatabaseManager(":memory:")), production_registry([M3uImporter()])
    )

    result = service.build_plan(
        LibraryImportRequest(source_path=playlist_path, format_id=M3U_FORMAT_ID, root=tmp_path)
    )

    assert result.error == ""
    assert result.unresolved_paths == [joined(tmp_path, "gone.mp3")]
    assert result.plan.assets == []
