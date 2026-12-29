"""An import walks the folder for moved files once, however many tracks moved."""

from __future__ import annotations

from pathlib import Path

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.library_import import relocation
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_repository import build_memory_repository
from tests.unit.test_library_import_shared_files import run_import

TRACK_NAMES = ("a.wav", "b.wav", "c.wav")


def count_folder_walks(monkeypatch: pytest.MonkeyPatch) -> list[Path]:
    """Record the root of each folder walk, and still run the walk."""
    walks: list[Path] = []
    real_walk = relocation._walk_bounded

    def record_walk(root: Path) -> list[Path]:
        walks.append(root)
        return real_walk(root)

    monkeypatch.setattr(relocation, "_walk_bounded", record_walk)
    return walks


def move_known_tracks(repo: Repository, root: Path) -> tuple[list[str], list[str]]:
    """Import tracks, move each file, and return the sorted old and new paths."""
    old_paths = [create_wav_fixture(root / name, duration_sec=0.5) for name in TRACK_NAMES]
    ImportService(repo).import_paths(old_paths)
    moved_root = root / "moved"
    moved_root.mkdir()
    new_paths = [old.rename(moved_root / old.name) for old in old_paths]
    return [str(path) for path in old_paths], [str(path) for path in new_paths]


def test_moved_tracks_share_one_walk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Three moved tracks are all found through one walk of the folder."""
    repo = build_memory_repository()
    old_paths, new_paths = move_known_tracks(repo, tmp_path)
    walks = count_folder_walks(monkeypatch)

    result = run_import(repo, tmp_path, old_paths, relocation_root=tmp_path / "moved")

    assert result.unresolved_paths == []
    assert sorted(asset.current_path for asset in repo.list_files()) == new_paths
    assert len(walks) == 1


def test_present_tracks_need_no_walk(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An import whose files all sit in place never walks the folder."""
    repo = build_memory_repository()
    track = create_wav_fixture(tmp_path / "a.wav", duration_sec=0.5)
    ImportService(repo).import_paths([track])
    walks = count_folder_walks(monkeypatch)

    result = run_import(repo, tmp_path, [str(track)], relocation_root=tmp_path)

    assert result.unresolved_paths == []
    assert walks == []


def test_hash_limit_applies_per_track(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The hash limit covers one track, so a long list of moved tracks is still found."""
    repo = build_memory_repository()
    old_paths, new_paths = move_known_tracks(repo, tmp_path)
    monkeypatch.setattr(relocation, "MAX_HASH_OPERATIONS", 1)

    result = run_import(repo, tmp_path, old_paths, relocation_root=tmp_path / "moved")

    assert result.unresolved_paths == []
    assert sorted(asset.current_path for asset in repo.list_files()) == new_paths
