"""The import service refuses a search folder that it cannot trust (D333)."""

from __future__ import annotations

from pathlib import Path

import pytest

from infiniteprep.services.library_import.importer import ImporterRegistry
from infiniteprep.services.library_import.models import ImportedTrack
from infiniteprep.services.library_import.service import (
    LibraryImportRequest,
    LibraryImportResult,
    LibraryImportService,
)
from tests.fixtures.memory_repository import build_memory_repository
from tests.unit.test_library_import_service import FakeImporter, write_library


@pytest.fixture
def music(tmp_path: Path) -> Path:
    """Return a music folder that holds the library file."""
    folder = tmp_path / "music"
    folder.mkdir()
    write_library(folder)
    return folder


def build_refused_plan(music: Path, search_folder: Path) -> LibraryImportResult:
    """Build a plan with the search folder, and check that the service read no library."""
    importer = FakeImporter((ImportedTrack(source_path=str(music / "song.wav")),))
    registry = ImporterRegistry()
    registry.register(importer)
    result = LibraryImportService(build_memory_repository(), registry).build_plan(
        LibraryImportRequest(
            source_path=music / "collection.nml",
            format_id="fake",
            root=music,
            relocation_root=search_folder,
        )
    )
    assert importer.read_paths == []
    assert not result.has_changes
    return result


def test_service_refuses_outside_folder(music: Path, tmp_path: Path) -> None:
    """A search folder outside the music folder stops the import."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()

    assert "outside the music folder" in build_refused_plan(music, outside).error


def test_service_refuses_relative_folder(music: Path) -> None:
    """A relative search folder stops the import."""
    assert "not an absolute path" in build_refused_plan(music, Path("music")).error


def test_service_refuses_linked_folder(music: Path, tmp_path: Path) -> None:
    """A link inside the music folder cannot carry the search out of it."""
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    link = music / "linked"
    try:
        link.symlink_to(outside, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("the platform does not allow a symbolic link")

    assert "is a link" in build_refused_plan(music, link).error
