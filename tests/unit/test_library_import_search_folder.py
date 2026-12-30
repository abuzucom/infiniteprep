"""The DJ library import looks for moved files in the folder that the DJ chooses."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtWidgets import QDialog, QMessageBox

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.library_import import (
    FormatId,
    ImportedTrack,
    ImporterRegistry,
    LibraryImportRequest,
    LibraryImportService,
    LocatedLibrary,
)
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui import library_import_dialog as dialog_module
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui.library_import_dialog import STEP_MAP, STEP_REVIEW, LibraryImportDialog
from infiniteprep.ui.main_window import MainWindow
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_settings import MemorySettingsManager
from tests.unit.test_library_import_service import FakeImporter


@pytest.fixture
def music(tmp_path: Path) -> Path:
    """Return an empty music folder."""
    folder = tmp_path / "music"
    folder.mkdir()
    return folder


@pytest.fixture
def library(tmp_path: Path) -> LocatedLibrary:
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
def warnings(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record the text of each warning in place of a message window."""
    shown: list[str] = []

    def record_warning(_parent: Any, _icon: QMessageBox.Icon, _title: str, text: str) -> None:
        shown.append(text)

    monkeypatch.setattr(dialog_module, "show_plain_message", record_warning)
    return shown


def open_map_step(
    qtbot: Any, library: LocatedLibrary, music: Path, plan_builder: Callable[..., Any]
) -> LibraryImportDialog:
    """Open the dialog on the Map step with the music folder filled in."""
    dialog = LibraryImportDialog(
        [library], readable_formats=[FormatId.TRAKTOR], plan_builder=plan_builder
    )
    qtbot.addWidget(dialog)
    dialog.found_list.setCurrentRow(0)
    dialog.next_btn.click()
    dialog.root_edit.setText(str(music))
    return dialog


def refuse_plan(*_args: object) -> None:
    """Fail the test when the dialog builds a plan."""
    raise AssertionError("The dialog must not build a plan.")


def move_known_track(repository: Repository, music: Path) -> tuple[Path, Path]:
    """Import one track, move its file to a subfolder, and return both paths."""
    old_path = create_wav_fixture(music / "song.wav", duration_sec=0.5)
    ImportService(repository, MetadataTagAdapter()).import_paths([old_path])
    moved_folder = music / "sorted"
    moved_folder.mkdir()
    return old_path, old_path.rename(moved_folder / "song.wav")


def build_service(repository: Repository, source_paths: list[Path]) -> LibraryImportService:
    """Return an import service whose Traktor library names the source paths."""
    tracks = tuple(ImportedTrack(source_path=str(path)) for path in source_paths)
    registry = ImporterRegistry()
    registry.register(FakeImporter(tracks, FormatId.TRAKTOR))
    return LibraryImportService(repository, registry=registry)


def open_review_step(
    qtbot: Any, library: LocatedLibrary, music: Path, service: LibraryImportService
) -> LibraryImportDialog:
    """Search the whole music folder and open the dialog on the Review step."""

    def build_plan(_library: LocatedLibrary, _mappings: object, root_text: str) -> Any:
        return service.build_plan(
            LibraryImportRequest(
                source_path=library.file_path,
                format_id=library.format_id,
                root=Path(root_text),
                relocation_root=dialog.search_folder(),
            )
        )

    dialog = open_map_step(qtbot, library, music, build_plan)
    dialog.search_edit.setText(str(music))
    dialog.next_btn.click()
    assert dialog.steps.currentIndex() == STEP_REVIEW
    return dialog


def test_review_lists_found_files(qtbot: Any, music: Path, library: LocatedLibrary) -> None:
    """The Review step names the old and the new path. A repeated track adds no second line."""
    repository = Repository(DatabaseManager(":memory:"))
    old_path, new_path = move_known_track(repository, music)
    service = build_service(repository, [old_path, old_path])

    dialog = open_review_step(qtbot, library, music, service)

    lines = [dialog.moved_list.item(row).text() for row in range(dialog.moved_list.count())]
    assert lines == [f"{old_path} is now at {new_path}"]
    assert not dialog.moved_group.isHidden()
    assert dialog.unresolved_list.count() == 0


def test_review_hides_empty_moved_list(qtbot: Any, music: Path, library: LocatedLibrary) -> None:
    """The Review step shows no list of moved files when every file sits in place."""
    repository = Repository(DatabaseManager(":memory:"))
    track = create_wav_fixture(music / "song.wav", duration_sec=0.5)
    service = build_service(repository, [track])

    dialog = open_review_step(qtbot, library, music, service)

    assert dialog.moved_list.count() == 0
    assert dialog.moved_group.isHidden()


def test_import_finds_moved_file(
    qtbot: Any, music: Path, library: LocatedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The main window finds a moved track in the chosen folder and updates its path."""
    repository = Repository(DatabaseManager(":memory:"))
    old_path, new_path = move_known_track(repository, music)
    settings = MemorySettingsManager()
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: settings)
    monkeypatch.setattr(main_window_module, "find_installed_libraries", lambda *_args: [library])
    window = MainWindow(
        repository=repository,
        import_service=ImportService(repository, MetadataTagAdapter()),
        review_service=ReviewService(repository),
        library_import_service=build_service(repository, [old_path]),
    )
    qtbot.addWidget(window)

    def drive_dialog(dialog: LibraryImportDialog) -> int:
        dialog.found_list.setCurrentRow(0)
        dialog.next_btn.click()
        dialog.root_edit.setText(str(music))
        dialog.search_edit.setText(str(new_path.parent))
        dialog.next_btn.click()
        dialog.commit_btn.click()
        return int(QDialog.DialogCode.Accepted)

    monkeypatch.setattr(LibraryImportDialog, "exec", drive_dialog)

    window.import_library_btn.click()

    assert [asset.current_path for asset in repository.list_files()] == [str(new_path)]


@pytest.mark.parametrize(
    "case", [("elsewhere", "outside the music folder"), ("music/missing", "does not exist")]
)
def test_unusable_search_folder_warns(
    qtbot: Any, music: Path, library: LocatedLibrary, warnings: list[str], case: tuple[str, str]
) -> None:
    """A folder that the search cannot use keeps the dialog on the Map step."""
    folder_name, reason = case
    (music.parent / "elsewhere").mkdir()
    dialog = open_map_step(qtbot, library, music, refuse_plan)
    dialog.search_edit.setText(str(music.parent / folder_name))

    dialog.next_btn.click()

    assert dialog.steps.currentIndex() == STEP_MAP
    assert len(warnings) == 1
    assert reason in warnings[0]


def test_folder_picker_fills_search_field(
    qtbot: Any, music: Path, library: LocatedLibrary, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The picker fills the field. A canceled picker keeps the folder."""
    dialog = open_map_step(qtbot, library, music, refuse_plan)
    answers = [str(music), ""]
    monkeypatch.setattr(
        dialog_module.QFileDialog, "getExistingDirectory", lambda *_args: answers.pop(0)
    )

    dialog.choose_search_btn.click()
    assert Path(dialog.search_edit.text()) == music
    dialog.choose_search_btn.click()

    assert Path(dialog.search_edit.text()) == music


def test_search_field_has_accessible_name(qtbot: Any, music: Path, library: LocatedLibrary) -> None:
    """Screen readers name the optional search field and its button."""
    dialog = open_map_step(qtbot, library, music, refuse_plan)

    assert dialog.search_edit.accessibleName() == "Look for moved files in"
    assert dialog.choose_search_btn.accessibleName() == "Choose the folder for moved files"
