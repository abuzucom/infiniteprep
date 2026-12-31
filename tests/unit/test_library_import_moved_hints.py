"""The DJ library import states what its search for moved files covers and finds."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QLabel, QWidget

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.services.library_import import FormatId, LocatedLibrary
from infiniteprep.ui import library_import_dialog as dialog_module
from tests.fixtures.audio_factory import create_wav_fixture
from tests.unit.test_library_import_search_folder import (
    build_service,
    move_known_track,
    open_map_step,
    open_review_step,
    refuse_plan,
)

DEPTH_HINT = "Looks in this folder and three levels below it."
LONG_PATH = "/music/" + "folder" * 60 + "/song.wav"
TRACK_DURATION_SEC = 0.5


@pytest.fixture
def music_folder(tmp_path: Path) -> Path:
    """Return an empty music folder."""
    folder = tmp_path / "music"
    folder.mkdir()
    return folder


@pytest.fixture
def traktor_library(tmp_path: Path) -> LocatedLibrary:
    """Return a Traktor library file outside the music folder."""
    path = tmp_path / "collection.nml"
    path.write_text("<NML/>", encoding="utf-8")
    return LocatedLibrary(
        format_id=FormatId.TRAKTOR,
        file_path=path,
        folder_path=path.parent,
        version="3.11.0",
        modified_at=None,
        observed=False,
        citation_url="",
        citation_note="",
    )


@pytest.fixture
def announcements(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record each announcement in place of a screen reader."""
    spoken: list[str] = []

    def record_announcement(_widget: QWidget, text: str) -> None:
        spoken.append(text)

    monkeypatch.setattr(dialog_module, "announce", record_announcement, raising=False)
    return spoken


def test_search_depth_is_visible(
    qtbot: Any, music_folder: Path, traktor_library: LocatedLibrary
) -> None:
    """The Map step states the search depth without a tooltip."""
    dialog = open_map_step(qtbot, traktor_library, music_folder, refuse_plan)

    visible = [label.text() for label in dialog.findChildren(QLabel) if label.isVisibleTo(dialog)]

    assert DEPTH_HINT in visible


def test_review_announces_found_files(
    qtbot: Any, music_folder: Path, traktor_library: LocatedLibrary, announcements: list[str]
) -> None:
    """A screen reader hears how many moved files the search found."""
    repository = Repository(DatabaseManager(":memory:"))
    old_path, _new_path = move_known_track(repository, music_folder)

    open_review_step(
        qtbot, traktor_library, music_folder, build_service(repository, [old_path, old_path])
    )

    assert announcements == ["1 moved file found"]


def test_review_stays_silent_without_finds(
    qtbot: Any, music_folder: Path, traktor_library: LocatedLibrary, announcements: list[str]
) -> None:
    """The review step announces nothing when every file sits in place."""
    repository = Repository(DatabaseManager(":memory:"))
    track = create_wav_fixture(music_folder / "song.wav", duration_sec=TRACK_DURATION_SEC)

    open_review_step(qtbot, traktor_library, music_folder, build_service(repository, [track]))

    assert announcements == []


def test_long_moved_path_scrolls(
    qtbot: Any, music_folder: Path, traktor_library: LocatedLibrary
) -> None:
    """The list keeps the full width of a long line and scrolls to its end."""
    repository = Repository(DatabaseManager(":memory:"))
    track = create_wav_fixture(music_folder / "song.wav", duration_sec=TRACK_DURATION_SEC)
    dialog = open_review_step(
        qtbot, traktor_library, music_folder, build_service(repository, [track])
    )
    dialog.set_moved([LONG_PATH])
    dialog.show()
    moved_list = dialog.moved_list
    scroll_bar = moved_list.horizontalScrollBar()

    qtbot.waitUntil(lambda: scroll_bar.maximum() > 0)
    scroll_bar.setValue(scroll_bar.maximum())

    line = moved_list.visualItemRect(moved_list.item(0))
    assert line.width() >= moved_list.fontMetrics().horizontalAdvance(LONG_PATH)
    assert line.right() <= moved_list.viewport().width()
