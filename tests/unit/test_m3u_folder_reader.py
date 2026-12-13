"""Behavioral tests for the import of a folder tree of M3U playlists (IMPORT-7)."""

from __future__ import annotations

from pathlib import Path

import pytest

from infiniteprep.db.collections import MAX_FOLDER_DEPTH
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat
from infiniteprep.domain.models import FileAsset
from infiniteprep.services.library_import import m3u_folder_reader
from infiniteprep.services.library_import.importer import LibraryImporter
from infiniteprep.services.library_import.m3u_folder_reader import (
    MAX_PLAYLIST_FILES,
    M3uFolderImporter,
    PlaylistFolderError,
    read_playlist_folder,
)
from infiniteprep.services.playlist_tree_exporter import PlaylistTreeExporter


def write_playlist(folder: Path, name: str, lines: list[str]) -> Path:
    """Write one UTF-8 playlist file, creating its folder, and return its path."""
    folder.mkdir(parents=True, exist_ok=True)
    playlist_path = folder / name
    playlist_path.write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
    return playlist_path


def link_or_skip(link: Path, target: Path) -> None:
    """Create a symbolic link, or skip the test where the platform refuses one."""
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except (OSError, NotImplementedError):
        pytest.skip("the platform does not allow a symbolic link")


def resolved(path_text: str) -> Path:
    """Return the resolved form of a path, so two spellings of one file compare equal."""
    return Path(path_text).resolve()


def test_tree_becomes_playlist_folders(tmp_path: Path) -> None:
    """Each playlist file becomes a playlist, and each subfolder above one becomes a folder."""
    root = tmp_path / "crates"
    write_playlist(root, "Top.m3u8", ["/music/a.mp3"])
    write_playlist(root / "Outer" / "Inner", "Nested.m3u", ["/music/b.mp3"])
    (root / "Empty").mkdir()
    (root / "Art").mkdir()
    (root / "Art" / "cover.jpg").write_bytes(b"not a playlist")

    result = read_playlist_folder(root)

    placed = [(playlist.folder_path, playlist.name) for playlist in result.playlists]
    assert placed == [((), "Top"), (("Outer", "Inner"), "Nested")]
    assert result.folders == (("Outer",), ("Outer", "Inner"))
    assert result.skipped_files == ()


def test_deep_folder_is_skipped(tmp_path: Path) -> None:
    """A folder below the depth limit is reported, and the deepest allowed folder imports."""
    root = tmp_path / "crates"
    deepest = root.joinpath(*[f"L{level}" for level in range(1, MAX_FOLDER_DEPTH + 1)])
    write_playlist(deepest, "Kept.m3u8", ["/music/a.mp3"])
    too_deep = deepest / "Below"
    write_playlist(too_deep, "Lost.m3u8", ["/music/b.mp3"])

    result = read_playlist_folder(root)

    assert [playlist.name for playlist in result.playlists] == ["Kept"]
    assert len(result.playlists[0].folder_path) == MAX_FOLDER_DEPTH
    assert result.skipped_folders == (str(too_deep),)


def test_file_count_limit_stops(tmp_path: Path) -> None:
    """A folder with more playlist files than the limit stops the import with an error."""
    root = tmp_path / "crates"
    root.mkdir()
    for index in range(MAX_PLAYLIST_FILES + 1):
        (root / f"P{index}.m3u8").write_bytes(b"/music/a.mp3\n")

    with pytest.raises(PlaylistFolderError, match=str(MAX_PLAYLIST_FILES)):
        read_playlist_folder(root)


def test_skipped_folders_count_toward_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Folders skipped at the depth limit count toward the folder limit."""
    root = tmp_path / "crates"
    deepest = root.joinpath(*[f"L{level}" for level in range(1, MAX_FOLDER_DEPTH + 1)])
    for index in range(4):
        (deepest / f"Below{index}").mkdir(parents=True)
    walked_folders = MAX_FOLDER_DEPTH + 1
    # A low limit keeps the tree small. The walk enters nine folders and skips four.
    monkeypatch.setattr(m3u_folder_reader, "MAX_SCANNED_FOLDERS", walked_folders + 3)

    with pytest.raises(PlaylistFolderError, match="folders"):
        read_playlist_folder(root)


def test_linked_folder_stays_outside(tmp_path: Path) -> None:
    """A linked folder that points outside the chosen folder is never walked."""
    outside = tmp_path / "outside"
    write_playlist(outside, "Secret.m3u8", ["/music/a.mp3"])
    root = tmp_path / "crates"
    write_playlist(root, "Real.m3u8", ["/music/b.mp3"])
    link_or_skip(root / "Escape", outside)

    result = read_playlist_folder(root)

    assert [playlist.name for playlist in result.playlists] == ["Real"]
    assert result.folders == ()


def test_linked_playlist_is_reported(tmp_path: Path) -> None:
    """A playlist file that is a link to a file outside the folder is reported and skipped."""
    outside = write_playlist(tmp_path / "outside", "Secret.m3u8", ["/music/a.mp3"])
    root = tmp_path / "crates"
    write_playlist(root, "Real.m3u8", ["/music/b.mp3"])
    link_or_skip(root / "Link.m3u8", outside)

    result = read_playlist_folder(root)

    assert [playlist.name for playlist in result.playlists] == ["Real"]
    assert [item.path for item in result.skipped_files] == [str(root / "Link.m3u8")]


def test_malformed_file_is_reported(tmp_path: Path) -> None:
    """A malformed playlist is reported with its reason, and the rest of the tree imports."""
    root = tmp_path / "crates"
    write_playlist(root, "Good.m3u8", ["/music/a.mp3"])
    (root / "Bad.m3u8").write_bytes(b"caf\xe9.mp3\n")

    result = read_playlist_folder(root)

    assert [playlist.name for playlist in result.playlists] == ["Good"]
    skipped = result.skipped_files[0]
    assert skipped.path == str(root / "Bad.m3u8")
    assert "UTF-8" in skipped.reason


def test_streams_and_shares_reach_result(tmp_path: Path) -> None:
    """The stream and share entries of every playlist file reach the folder result."""
    root = tmp_path / "crates"
    write_playlist(root, "A.m3u8", ["http://radio.example/live", "/music/a.mp3"])
    write_playlist(root / "Sub", "B.m3u8", ["//nas/share/b.mp3", "rtsp://cam.example/x"])

    result = read_playlist_folder(root)

    assert result.skipped_streams == ("http://radio.example/live", "rtsp://cam.example/x")
    assert result.skipped_shares == ("//nas/share/b.mp3",)
    assert [playlist.track_paths for playlist in result.playlists] == [("/music/a.mp3",), ()]


def test_linked_root_is_refused(tmp_path: Path) -> None:
    """A chosen folder that is itself a link is refused."""
    real = tmp_path / "real"
    write_playlist(real, "One.m3u8", ["/music/a.mp3"])
    link = tmp_path / "link"
    link_or_skip(link, real)

    with pytest.raises(PlaylistFolderError, match="link"):
        read_playlist_folder(link)


def test_importer_returns_folder_library(tmp_path: Path) -> None:
    """The importer returns every playlist, every folder, and each track once."""
    root = tmp_path / "crates"
    write_playlist(root, "A.m3u8", ["/music/one.mp3", "/music/two.mp3"])
    write_playlist(root / "Sub", "B.m3u8", ["/music/two.mp3"])
    importer = M3uFolderImporter()

    library = importer.read_library(root)

    assert isinstance(importer, LibraryImporter)
    assert [track.source_path for track in library.tracks] == ["/music/one.mp3", "/music/two.mp3"]
    assert [playlist.name for playlist in library.playlists] == ["A", "B"]
    assert library.folders == (("Sub",),)


def add_track(repo: Repository, file_id: str, path: Path) -> None:
    """Add one library track stored at the given path."""
    stored = str(path)
    repo.upsert_file_asset(
        FileAsset(
            file_id,
            stored,
            stored,
            1,
            file_id,
            AudioFormat.MP3,
            None,
            {"standard_tags": {"artist": "Artist", "title": file_id}},
            "batch",
            None,
        )
    )


def test_export_tree_round_trip(tmp_path: Path) -> None:
    """A tree the batch export wrote reads back with its folders, order, and entries."""
    repo = Repository(DatabaseManager(":memory:"))
    music = tmp_path / "music"
    for file_id in ("one", "two", "three"):
        add_track(repo, file_id, music / f"{file_id}.mp3")
    collections = repo.collections
    outer = collections.create_folder("Outer")
    inner = collections.create_folder("Inner", outer.id)
    top = collections.create_playlist("Top")
    nested = collections.create_playlist("Nested", inner.id)
    collections.set_playlist_tracks(top.id, ["three", "one"])
    collections.set_playlist_tracks(nested.id, ["two", "three", "one"])
    tree = tmp_path / "tree"
    PlaylistTreeExporter(repo).export_tree(tree)

    result = read_playlist_folder(tree)

    read_back = {
        (playlist.folder_path, playlist.name): [resolved(path) for path in playlist.track_paths]
        for playlist in result.playlists
    }
    assert read_back == {
        ((), "Top"): [resolved(str(music / "three.mp3")), resolved(str(music / "one.mp3"))],
        (("Outer", "Inner"), "Nested"): [
            resolved(str(music / name)) for name in ("two.mp3", "three.mp3", "one.mp3")
        ],
    }
    assert result.folders == (("Outer",), ("Outer", "Inner"))
