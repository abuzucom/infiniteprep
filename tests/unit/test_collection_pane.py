"""Cover the collection pane that shows the playlist and crate tree."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QInputDialog, QMessageBox

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat
from infiniteprep.domain.models import FileAsset
from infiniteprep.ui import collection_pane
from infiniteprep.ui.collection_pane import CollectionPane
from tests.fixtures.qt_dialogs import DialogRecorder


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
            {"standard_tags": {"artist": "Artist", "title": file_id, "key": key, "bpm": bpm}},
            "batch",
            None,
        )
    )


@pytest.fixture
def repo() -> Repository:
    """Return an in-memory library."""
    return Repository(DatabaseManager(":memory:"))


@pytest.fixture
def pane(qtbot, repo: Repository) -> CollectionPane:
    """Return a collection pane over an in-memory library."""
    widget = CollectionPane(repo)
    qtbot.addWidget(widget)
    return widget


def answer_name(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Make the name prompt answer with the given name."""
    monkeypatch.setattr(QInputDialog, "getText", lambda *_args, **_kwargs: (name, True))


def test_pane_lists_the_tree(repo: Repository, pane: CollectionPane) -> None:
    """The tree shows the folders, the playlists, and the crates of the library."""
    collections = repo.collections
    folder = collections.create_folder("Sets")
    collections.create_playlist("Warmup")
    collections.create_playlist("Peak", folder.id)
    collections.create_crate("Favourites")

    pane.refresh()

    labels = [
        pane.tree.topLevelItem(index).text(0) for index in range(pane.tree.topLevelItemCount())
    ]
    assert "Warmup" in labels
    assert "Favourites" in labels
    assert "Sets" in labels


def test_create_folder_playlist_and_crate(
    repo: Repository, pane: CollectionPane, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The create actions add a folder, a playlist, and a crate with the typed name."""
    answer_name(monkeypatch, "New Folder")
    pane.create_folder()
    answer_name(monkeypatch, "New Playlist")
    pane.create_playlist()
    answer_name(monkeypatch, "New Crate")
    pane.create_crate()

    names = {collection.name for collection in repo.collections.list_collections()}
    assert names == {"New Playlist", "New Crate"}
    assert [folder.name for folder in repo.collections.list_folders()] == ["New Folder"]


def test_rename_keeps_the_playlist(
    repo: Repository, pane: CollectionPane, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Renaming a playlist keeps its identifier and its tracks."""
    add_track(repo, "one")
    collections = repo.collections
    playlist = collections.create_playlist("Old")
    collections.set_playlist_tracks(playlist.id, ["one"])
    pane.refresh()
    pane.select_item(playlist.id)

    answer_name(monkeypatch, "New")
    pane.rename_selected()

    assert collections.playlist_tracks(playlist.id) == ["one"]
    assert [c.name for c in repo.collections.list_collections()] == ["New"]


def test_move_playlist_into_a_folder(
    repo: Repository, pane: CollectionPane, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Moving a playlist puts it in the chosen folder.

    The real folder picker opens here. Only its accepted answer is stubbed, so the picker
    receives the collection identifier exactly as the pane sends it.
    """
    collections = repo.collections
    folder = collections.create_folder("Sets")
    playlist = collections.create_playlist("Warmup")
    pane.refresh()
    pane.select_item(playlist.id)

    def accept(_dialog: Any) -> int:
        """Report that the picker was accepted."""
        return 1

    monkeypatch.setattr(collection_pane.FolderPickerDialog, "exec", accept)
    monkeypatch.setattr(
        collection_pane.FolderPickerDialog,
        "selected_folder_id",
        lambda _dialog: folder.id,
    )
    pane.move_selected()

    assert [c.name for c in repo.collections.list_collections(folder.id)] == ["Warmup"]


def test_delete_folder_asks_once(
    repo: Repository, pane: CollectionPane, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder delete asks once and the confirmation names the counts that go."""
    add_track(repo, "one")
    collections = repo.collections
    folder = collections.create_folder("Sets")
    playlist = collections.create_playlist("Warmup", folder.id)
    collections.set_playlist_tracks(playlist.id, ["one"])
    pane.refresh()
    pane.select_item(folder.id)
    dialogs = DialogRecorder(QMessageBox.StandardButton.Yes)
    dialogs.install(monkeypatch)

    pane.delete_selected()

    assert len(dialogs.texts("question")) == 1
    assert "1 playlist(s)" in dialogs.texts("question")[0]
    assert "1 track(s)" in dialogs.texts("question")[0]
    assert repo.collections.list_folders() == []


def test_refused_delete_keeps_items(
    repo: Repository, pane: CollectionPane, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refused confirmation leaves the folder and its playlist in place."""
    collections = repo.collections
    folder = collections.create_folder("Sets")
    collections.create_playlist("Warmup", folder.id)
    pane.refresh()
    pane.select_item(folder.id)
    dialogs = DialogRecorder(QMessageBox.StandardButton.No)
    dialogs.install(monkeypatch)

    pane.delete_selected()

    assert [f.name for f in repo.collections.list_folders()] == ["Sets"]
    assert [c.name for c in repo.collections.list_collections(folder.id)] == ["Warmup"]


def test_order_action_and_undo(repo: Repository, pane: CollectionPane) -> None:
    """The order action sorts the playlist and the undo restores the earlier order."""
    add_track(repo, "one", key="8A", bpm="120")
    add_track(repo, "two", key="9A", bpm="128")
    collections = repo.collections
    playlist = collections.create_playlist("Warmup")
    collections.set_playlist_tracks(playlist.id, ["two", "one"])
    pane.refresh()
    pane.select_item(playlist.id)

    pane.order_selected(False)
    assert collections.playlist_tracks(playlist.id) == ["one", "two"]

    pane.undo_selected_order()
    assert collections.playlist_tracks(playlist.id) == ["two", "one"]


def test_order_leaves_a_crate_alone(repo: Repository, pane: CollectionPane) -> None:
    """Ordering never changes a crate."""
    add_track(repo, "one", key="8A", bpm="120")
    collections = repo.collections
    crate = collections.create_crate("Favourites")
    collections.set_crate_tracks(crate.id, ["one"])
    pane.refresh()
    pane.select_item(crate.id)

    pane.order_selected(False)

    assert collections.crate_tracks(crate.id) == {"one"}


def test_add_and_remove_tracks(repo: Repository, pane: CollectionPane) -> None:
    """The add button adds the library tracks and the remove button takes them out."""
    add_track(repo, "one")
    add_track(repo, "two")
    collections = repo.collections
    playlist = collections.create_playlist("Warmup")
    pane.refresh()
    pane.select_item(playlist.id)
    pane.set_selection_provider(lambda: ["one", "two"])

    pane.add_selected_tracks()
    assert collections.playlist_tracks(playlist.id) == ["one", "two"]

    pane.tracks.item(0).setSelected(True)
    pane.remove_selected_tracks()
    assert collections.playlist_tracks(playlist.id) == ["two"]


def test_repeat_setting_saves(repo: Repository, pane: CollectionPane) -> None:
    """The repeat checkbox saves the setting of the selected playlist."""
    collections = repo.collections
    playlist = collections.create_playlist("Warmup")
    pane.refresh()
    pane.select_item(playlist.id)

    pane.repeat_checkbox.setChecked(True)

    assert [c.allow_repeats for c in repo.collections.list_collections()] == [True]


def test_export_playlist_writes_file(
    repo: Repository,
    pane: CollectionPane,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The export writes the selected playlist as one .m3u8 file and reports it."""
    add_track(repo, "one")
    collections = repo.collections
    playlist = collections.create_playlist("Warmup")
    collections.set_playlist_tracks(playlist.id, ["one"])
    pane.refresh()
    pane.select_item(playlist.id)
    dialogs = DialogRecorder(QMessageBox.StandardButton.Yes)
    dialogs.install(monkeypatch)

    written = pane.export_selected_playlist(tmp_path / "Warmup.m3u8")

    assert written == tmp_path / "Warmup.m3u8"
    assert "#EXTM3U" in (tmp_path / "Warmup.m3u8").read_text(encoding="utf-8")
    assert "Exported 1 track(s)" in dialogs.texts("information")[0]


def test_export_tree_writes_the_folders(
    repo: Repository, pane: CollectionPane, tmp_path: Path
) -> None:
    """The tree export writes one file per playlist inside the mirrored folders."""
    add_track(repo, "one")
    collections = repo.collections
    folder = collections.create_folder("Sets")
    playlist = collections.create_playlist("Warmup", folder.id)
    collections.set_playlist_tracks(playlist.id, ["one"])
    pane.refresh()

    result = pane.export_tree(tmp_path / "tree")

    assert (tmp_path / "tree" / "Sets" / "Warmup.m3u8").is_file()
    assert [item.playlist_name for item in result.items] == ["Warmup"]


def test_export_report_names_the_crate(
    repo: Repository, pane: CollectionPane, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The report names the crate that the tree export left out."""
    add_track(repo, "one")
    collections = repo.collections
    collections.create_playlist("Warmup")
    collections.create_crate("Favourites")
    pane.refresh()
    dialogs = DialogRecorder(QMessageBox.StandardButton.Yes)
    dialogs.install(monkeypatch)

    result = pane.export_tree(tmp_path / "tree")
    pane._report_tree_export(result)

    report = dialogs.texts("information")[0]
    assert "Exported 1 playlist(s)." in report
    assert "Favourites" in report
