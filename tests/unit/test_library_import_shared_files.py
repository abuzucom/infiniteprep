"""Tests for library imports whose tracks share a file, and for header detection."""

from __future__ import annotations

from pathlib import Path
from typing import IO

import pytest

from infiniteprep.db.migrations import backup
from infiniteprep.db.repositories import Repository
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.library_import import relocation
from infiniteprep.services.library_import.format_detection import detect_format
from infiniteprep.services.library_import.locations import FormatId
from infiniteprep.services.library_import.locator import read_library_version
from infiniteprep.services.library_import.models import ImportedTrack
from infiniteprep.services.library_import.relocation import MissingReference, find_relocated_files
from infiniteprep.services.library_import.service import LibraryImportRequest, LibraryImportResult
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_repository import build_memory_repository
from tests.unit.test_library_import_service import make_service, write_library

XML_DECLARATION = b'<?xml version="1.0" encoding="UTF-8"?>\n'


def run_import(
    repo: Repository, root: Path, sources: list[str], relocation_root: Path | None = None
) -> LibraryImportResult:
    """Build and commit an import of the named source paths."""
    service = make_service(repo, tuple(ImportedTrack(source_path=path) for path in sources))
    request = LibraryImportRequest(
        source_path=write_library(root),
        format_id="fake",
        root=root,
        relocation_root=relocation_root,
    )
    result = service.build_plan(request)
    service.commit(result)
    return result


def test_two_spellings_share_one_row(tmp_path: Path) -> None:
    """Two source paths that name one new file import as one row."""
    repo = build_memory_repository()
    track = create_wav_fixture(tmp_path / "a.wav", duration_sec=0.5)
    run_import(repo, tmp_path, [str(track), f"{tmp_path}/./a.wav"])
    assert [asset.current_path for asset in repo.list_files()] == [str(track)]


def test_relocation_reuses_known_row(tmp_path: Path) -> None:
    """A moved file that already has a row at its new path imports into that row."""
    repo = build_memory_repository()
    old = create_wav_fixture(tmp_path / "a.wav", duration_sec=0.5)
    ImportService(repo).import_paths([old])
    new = tmp_path / "new" / "a.wav"
    new.parent.mkdir()
    old.rename(new)
    ImportService(repo).import_paths([new])
    result = run_import(repo, tmp_path, [str(old)], relocation_root=tmp_path)
    assert result.unresolved_paths == []
    assert sorted(asset.current_path for asset in repo.list_files()) == sorted([str(old), str(new)])


def test_commit_keeps_later_row_change(tmp_path: Path) -> None:
    """A row that changes while the review step is open keeps the change."""
    repo = build_memory_repository()
    track = create_wav_fixture(tmp_path / "a.wav", duration_sec=0.5)
    ImportService(repo).import_paths([track])
    service = make_service(repo, (ImportedTrack(source_path=str(track)),))
    result = service.build_plan(
        LibraryImportRequest(source_path=write_library(tmp_path), format_id="fake", root=tmp_path)
    )
    [asset] = repo.list_files()
    asset.content_hash = "written-by-a-later-save"
    repo.upsert_file_asset(asset)
    service.commit(result)
    assert repo.list_files()[0].content_hash == "written-by-a-later-save"


def test_empty_root_names_the_problem(tmp_path: Path) -> None:
    """An empty root says that the root is empty."""
    service = make_service(build_memory_repository(), ())
    request = LibraryImportRequest(
        source_path=write_library(tmp_path), format_id="fake", root=Path("")
    )
    assert "root is empty" in service.build_plan(request).error


def test_declared_xml_detects_rekordbox(tmp_path: Path) -> None:
    """A rekordbox export with an XML declaration names the rekordbox format."""
    path = tmp_path / "export.xml"
    path.write_bytes(XML_DECLARATION + b'<DJ_PLAYLISTS Version="1.0.0">')
    assert detect_format(path) is FormatId.REKORDBOX


def test_declared_nml_detects_traktor(tmp_path: Path) -> None:
    """A renamed Traktor collection with an XML declaration names the Traktor format."""
    path = tmp_path / "library.txt"
    path.write_bytes(XML_DECLARATION + b'<NML VERSION="19">')
    assert detect_format(path) is FormatId.TRAKTOR


def test_other_xml_stays_manual(tmp_path: Path) -> None:
    """An XML file of another program names no DJ library format."""
    path = tmp_path / "notes.xml"
    path.write_bytes(XML_DECLARATION + b"<notes/>")
    assert detect_format(path) is FormatId.MANUAL


def test_version_skips_xml_declaration(tmp_path: Path) -> None:
    """The library version comes from the library element, not from the XML declaration."""
    path = tmp_path / "library.nml"
    path.write_bytes(b"\xef\xbb\xbf" + XML_DECLARATION + b'<NML VERSION="19">')
    assert read_library_version(path) == "19"
    path.write_bytes(XML_DECLARATION + b"<NML>")
    assert read_library_version(path) is None


def test_failed_hash_read_is_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A read error on one reference does not decide the next reference."""
    track = create_wav_fixture(tmp_path / "a.wav", duration_sec=0.5)
    repo = build_memory_repository()
    [asset] = ImportService(repo).import_paths([track]).imported_files
    real_digest = relocation._digest_of_handle
    failed_reads: list[str] = []

    def fail_first_read(handle: IO[bytes]) -> str:
        if not failed_reads:
            failed_reads.append("read error")
            return ""
        return real_digest(handle)

    monkeypatch.setattr(relocation, "_digest_of_handle", fail_first_read)
    references = [
        MissingReference(f"/gone/{folder}/a.wav", asset.file_size, asset.content_hash)
        for folder in ("one", "two")
    ]
    assert [r.confirmed for r in find_relocated_files(references, tmp_path)] == [False, True]


def test_swap_moves_orphan_side_files(tmp_path: Path) -> None:
    """Side files without a library move away before the backup takes the name."""
    db_path, kept, staged = (tmp_path / name for name in ("library", "kept", "staged"))
    side = tmp_path / "library-wal"
    side.write_bytes(b"old log")
    staged.write_bytes(b"backup")
    assert backup._swap_in_staged_copy(db_path, kept, staged) is None
    assert db_path.read_bytes() == b"backup"
    assert not side.exists()
    assert (tmp_path / "kept-wal").read_bytes() == b"old log"
