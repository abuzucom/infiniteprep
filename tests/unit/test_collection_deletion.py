"""Cover collection deletion and the folder rename that keeps playlist state."""

from __future__ import annotations

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat
from infiniteprep.domain.models import FileAsset


def add_track(repo: Repository, file_id: str, *, key: str = "", bpm: str = "") -> None:
    """Add a library track with optional sortable metadata."""
    path = f"/music/{file_id}.mp3"
    repo.upsert_file_asset(
        FileAsset(
            file_id,
            path,
            path,
            1,
            file_id,
            AudioFormat.MP3,
            None,
            {"standard_tags": {"key": key, "bpm": bpm}},
            "batch",
            None,
        )
    )


@pytest.fixture
def repo() -> Repository:
    """Return an in-memory library."""
    return Repository(DatabaseManager(":memory:"))


def test_folder_delete_removes_subtree(repo: Repository) -> None:
    """Deleting a folder removes its descendants, their playlists, and their crates."""
    add_track(repo, "one")
    add_track(repo, "two")
    collections = repo.collections
    outer = collections.create_folder("Outer")
    inner = collections.create_folder("Inner", outer.id)
    playlist = collections.create_playlist("Set", outer.id)
    crate = collections.create_crate("Crate", inner.id)
    collections.set_playlist_tracks(playlist.id, ["one", "two"])
    collections.set_crate_tracks(crate.id, ["one"])

    counts = collections.delete_folder(outer.id)

    assert counts.folders == 2
    assert counts.playlists == 1
    assert counts.crates == 1
    assert counts.tracks == 3
    assert collections.list_folders() == []
    assert collections.list_collections() == []


def test_folder_delete_keeps_other_trees(repo: Repository) -> None:
    """A folder delete leaves the folders and collections outside the subtree in place."""
    add_track(repo, "one")
    collections = repo.collections
    outer = collections.create_folder("Outer")
    inner = collections.create_folder("Inner", outer.id)
    sibling = collections.create_folder("Sibling")
    kept = collections.create_playlist("Kept", sibling.id)
    collections.set_playlist_tracks(kept.id, ["one"])

    collections.delete_folder(outer.id)

    assert [folder.name for folder in collections.list_folders()] == ["Sibling"]
    assert [playlist.name for playlist in collections.list_collections(sibling.id)] == ["Kept"]
    assert collections.playlist_tracks(kept.id) == ["one"]
    assert collections.list_folders(inner.id) == []


def test_delete_collection_removes_its_membership(repo: Repository) -> None:
    """Deleting a playlist removes its membership rows with the collection."""
    add_track(repo, "one")
    collections = repo.collections
    playlist = collections.create_playlist("Set")
    collections.set_playlist_tracks(playlist.id, ["one"])

    collections.delete_collection(playlist.id)

    with pytest.raises(ValueError, match="existing playlist"):
        collections.playlist_tracks(playlist.id)


def test_delete_collection_removes_a_crate(repo: Repository) -> None:
    """Deleting a crate removes it and leaves the library tracks in place."""
    add_track(repo, "one")
    collections = repo.collections
    crate = collections.create_crate("Crate")
    collections.set_crate_tracks(crate.id, ["one"])

    collections.delete_collection(crate.id)

    assert collections.list_collections() == []
    assert repo.get_file_by_id("one") is not None


def test_folder_rename_keeps_order(repo: Repository) -> None:
    """A folder rename keeps every playlist, its order, and its stored undo."""
    add_track(repo, "one", key="8A", bpm="120")
    add_track(repo, "two", key="9A", bpm="128")
    collections = repo.collections
    folder = collections.create_folder("Sets")
    playlist = collections.create_playlist("Warmup", folder.id)
    collections.set_playlist_tracks(playlist.id, ["two", "one"])

    collections.rename_folder(folder.id, "Renamed")

    assert collections.list_folders()[0].name == "Renamed"
    assert collections.playlist_tracks(playlist.id) == ["two", "one"]
    collections.sort_playlist(playlist.id)
    assert collections.playlist_tracks(playlist.id) == ["one", "two"]
    assert collections.undo_playlist_sort(playlist.id) is True
    assert collections.playlist_tracks(playlist.id) == ["two", "one"]


def test_delete_counts_ignore_other_tracks(repo: Repository) -> None:
    """The delete counts cover the subtree and leave the other playlists alone."""
    add_track(repo, "one")
    add_track(repo, "two")
    collections = repo.collections
    folder = collections.create_folder("Sets")
    inside = collections.create_playlist("Inside", folder.id)
    outside = collections.create_playlist("Outside")
    collections.set_playlist_tracks(inside.id, ["one"])
    collections.set_playlist_tracks(outside.id, ["one", "two"])

    counts = collections.delete_folder(folder.id)

    assert counts.tracks == 1
    assert collections.playlist_tracks(outside.id) == ["one", "two"]


def test_delete_missing_folder_reports(repo: Repository) -> None:
    """Deleting a folder that is gone raises a readable error."""
    with pytest.raises(ValueError, match="Folder does not exist"):
        repo.collections.delete_folder("missing")
