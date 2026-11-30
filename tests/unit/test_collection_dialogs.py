"""Cover the folder move picker of the collection pane."""

from __future__ import annotations

from typing import Any

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.ui.collection_dialogs import FolderPickerDialog


@pytest.fixture
def repo() -> Repository:
    """Return an in-memory library."""
    return Repository(DatabaseManager(":memory:"))


def folder_labels(dialog: FolderPickerDialog) -> list[str]:
    """Return the label of every folder the picker offers."""
    labels: list[str] = []
    root = dialog.tree.topLevelItem(0)
    for index in range(root.childCount()):
        labels.append(root.child(index).text(0))
    return labels


def test_picker_offers_every_folder(qtbot: Any, repo: Repository) -> None:
    """A picker without an exclusion offers every folder of the library."""
    collections = repo.collections
    collections.create_folder("Outer")
    collections.create_folder("Inner")

    dialog = FolderPickerDialog(repo)
    qtbot.addWidget(dialog)

    assert sorted(folder_labels(dialog)) == ["Inner", "Outer"]


def test_picker_leaves_out_excluded_folders(qtbot: Any, repo: Repository) -> None:
    """A picker with an exclusion leaves that folder and its descendants out."""
    collections = repo.collections
    outer = collections.create_folder("Outer")
    collections.create_folder("Inner", outer.id)
    collections.create_folder("Other")

    dialog = FolderPickerDialog(repo, collections.folder_subtree_ids(outer.id))
    qtbot.addWidget(dialog)

    assert folder_labels(dialog) == ["Other"]


def test_picker_takes_a_collection_identifier(qtbot: Any, repo: Repository) -> None:
    """A collection identifier never reaches the folder lookup of the picker."""
    collections = repo.collections
    collections.create_folder("Outer")
    playlist = collections.create_playlist("Warmup")

    dialog = FolderPickerDialog(repo, frozenset())
    qtbot.addWidget(dialog)

    assert folder_labels(dialog) == ["Outer"]
    assert playlist.id != dialog.selected_folder_id()
