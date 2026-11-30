"""Cover the batch tree export that mirrors a folder tree of playlists."""

from __future__ import annotations

from pathlib import Path

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat
from infiniteprep.domain.models import FileAsset
from infiniteprep.services.playlist_tree_exporter import PlaylistTreeExporter


def add_track(repo: Repository, file_id: str, path: str | None = None) -> None:
    """Add one library track with a known path."""
    stored = path or f"/music/{file_id}.mp3"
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


@pytest.fixture
def repo() -> Repository:
    """Return an in-memory library."""
    return Repository(DatabaseManager(":memory:"))


def test_export_mirrors_folder_tree(repo: Repository, tmp_path: Path) -> None:
    """The export writes one file per playlist inside folders that mirror the tree."""
    add_track(repo, "one")
    collections = repo.collections
    outer = collections.create_folder("Outer")
    inner = collections.create_folder("Inner", outer.id)
    top = collections.create_playlist("Top")
    nested = collections.create_playlist("Nested", inner.id)
    collections.set_playlist_tracks(top.id, ["one"])
    collections.set_playlist_tracks(nested.id, ["one"])

    result = PlaylistTreeExporter(repo).export_tree(tmp_path / "tree")

    assert (tmp_path / "tree" / "Top.m3u8").is_file()
    assert (tmp_path / "tree" / "Outer" / "Inner" / "Nested.m3u8").is_file()
    assert [item.playlist_name for item in result.items] == ["Top", "Nested"]
    assert all(item.written_count == 1 for item in result.items)


def test_export_writes_chosen_folder(repo: Repository, tmp_path: Path) -> None:
    """A chosen folder exports its own subtree and leaves the rest of the tree out."""
    add_track(repo, "one")
    collections = repo.collections
    outer = collections.create_folder("Outer")
    other = collections.create_folder("Other")
    inside = collections.create_playlist("Inside", outer.id)
    outside = collections.create_playlist("Outside", other.id)
    collections.set_playlist_tracks(inside.id, ["one"])
    collections.set_playlist_tracks(outside.id, ["one"])

    result = PlaylistTreeExporter(repo).export_tree(tmp_path / "tree", root_folder_id=outer.id)

    assert (tmp_path / "tree" / "Inside.m3u8").is_file()
    assert not (tmp_path / "tree" / "Outside.m3u8").exists()
    assert [item.playlist_name for item in result.items] == ["Inside"]


def test_export_sanitizes_names(repo: Repository, tmp_path: Path) -> None:
    """An unsafe folder or playlist name is changed on disk and marked in the report."""
    add_track(repo, "one")
    collections = repo.collections
    folder = collections.create_folder("Bad:Name")
    playlist = collections.create_playlist("CON", folder.id)
    collections.set_playlist_tracks(playlist.id, ["one"])

    result = PlaylistTreeExporter(repo).export_tree(tmp_path / "tree")

    assert (tmp_path / "tree" / "Bad-Name" / "_CON.m3u8").is_file()
    item = result.items[0]
    assert item.renamed is True
    assert item.written_name == "_CON.m3u8"
    assert item.playlist_name == "CON"


def test_export_keeps_paths_inside(repo: Repository, tmp_path: Path) -> None:
    """A playlist name that points outside the destination cannot escape it."""
    add_track(repo, "one")
    collections = repo.collections
    playlist = collections.create_playlist("../escape")
    collections.set_playlist_tracks(playlist.id, ["one"])
    destination = tmp_path / "tree"

    result = PlaylistTreeExporter(repo).export_tree(destination)

    written = [item.path for item in result.items]
    assert written
    for path in written:
        assert path.resolve().is_relative_to(destination.resolve())
    assert not (tmp_path / "escape.m3u8").exists()


def test_export_reports_skipped_tracks(repo: Repository, tmp_path: Path) -> None:
    """A track with an unsafe stored path is left out and named in the report."""
    add_track(repo, "one")
    add_track(repo, "bad", "/music/bad\x01name.mp3")
    collections = repo.collections
    playlist = collections.create_playlist("Set")
    collections.set_playlist_tracks(playlist.id, ["one", "bad"])

    result = PlaylistTreeExporter(repo).export_tree(tmp_path / "tree")

    item = result.items[0]
    assert item.written_count == 1
    assert item.skipped_file_ids == ["bad"]


def test_export_skips_duplicate_names(repo: Repository, tmp_path: Path) -> None:
    """Two playlists that sanitize to one file name leave the second one out."""
    add_track(repo, "one")
    collections = repo.collections
    collections.create_playlist("A:B")
    collections.create_playlist("A*B")
    destination = tmp_path / "tree"

    result = PlaylistTreeExporter(repo).export_tree(destination)

    assert len(result.items) == 1
    assert result.skipped[0][0] == "A:B"
    assert "already uses" in result.skipped[0][1].lower()
