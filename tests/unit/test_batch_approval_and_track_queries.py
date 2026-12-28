"""Bulk approve commits once, and track lists load in a fixed number of queries."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import (
    AudioFormat,
    FieldName,
    ProposalReviewStatus,
    ReviewStatus,
)
from infiniteprep.domain.models import AnalysisResult, FieldProposal, FileAsset
from infiniteprep.services.playlist_exporter import PlaylistExporter
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui.action_handlers import collect_transcode_preflight_warnings
from infiniteprep.ui.collection_pane import CollectionPane

SMALL_LIBRARY = 2
LARGE_LIBRARY = 6
HIGH_SCORE = 0.99
PROPOSED_FIELDS = (FieldName.ARTIST.value, FieldName.TITLE.value, FieldName.LABEL.value)
COMMIT_STATEMENT = "COMMIT"


@contextmanager
def record_statements(repo: Repository) -> Iterator[list[str]]:
    """Record every SQL statement the repository connection runs inside the block."""
    statements: list[str] = []
    conn: sqlite3.Connection = repo.db.connect()
    conn.set_trace_callback(statements.append)
    try:
        yield statements
    finally:
        conn.set_trace_callback(None)


def build_library(root: Path, count: int) -> tuple[Repository, list[str]]:
    """Store count tracks, each with one pending proposal per field and one warning."""
    repo = Repository(DatabaseManager(":memory:"))
    file_ids = [f"file-{index}" for index in range(count)]
    for file_id in file_ids:
        path = str(root / f"{file_id}.wav")
        repo.upsert_file_asset(
            FileAsset(
                id=file_id,
                current_path=path,
                original_path=path,
                file_size=1,
                content_hash=file_id,
                format=AudioFormat.WAV,
                duration=None,
                original_tags={"standard_tags": {"artist": "Tagged", "title": file_id}},
                import_batch_id="batch-1",
                source_group_id=None,
            )
        )
        for field_name in PROPOSED_FIELDS:
            store_proposal(repo, file_id, field_name)
        store_warning(repo, file_id)
    return repo, file_ids


def proposed_value(file_id: str, field_name: str) -> str:
    """Return the value that build_library proposes for one field of one track."""
    return f"{field_name} of {file_id}"


def store_proposal(repo: Repository, file_id: str, field_name: str) -> None:
    """Store one pending proposal with a high score."""
    repo.upsert_field_proposal(
        FieldProposal(
            id=f"{file_id}:{field_name}",
            file_id=file_id,
            field_name=field_name,
            proposed_value=proposed_value(file_id, field_name),
            provider="provider_a",
            provider_entity_id="entity",
            application_match_score=HIGH_SCORE,
        )
    )


def store_warning(repo: Repository, file_id: str) -> None:
    """Store one fake-lossless result with a warning that names the track."""
    repo.upsert_analysis_result(
        AnalysisResult(
            id=f"analysis-{file_id}",
            file_id=file_id,
            analyzer_name="fake_lossless",
            analyzer_version="1",
            configuration={},
            bpm=None,
            key_tonic=None,
            key_mode=None,
            analysis_strength=None,
            warnings=[f"warning for {file_id}"],
        )
    )


def count_statements(
    root: Path, count: int, action: Callable[[Repository, list[str]], object]
) -> int:
    """Return how many SQL statements the action runs over a library of count tracks."""
    repo, file_ids = build_library(root, count)
    with record_statements(repo) as statements:
        action(repo, file_ids)
    return len(statements)


def test_bulk_approve_commits_once(tmp_path: Path) -> None:
    """One transaction holds every approval, however many fields it covers."""
    repo, file_ids = build_library(tmp_path, LARGE_LIBRARY)

    with record_statements(repo) as statements:
        approved_count = ReviewService(repo).bulk_approve_non_conflicting(file_ids)

    assert approved_count == LARGE_LIBRARY * len(PROPOSED_FIELDS)
    assert statements.count(COMMIT_STATEMENT) == 1


def test_bulk_approve_stores_each_value(tmp_path: Path) -> None:
    """Each track gets its own values, accepted proposals, and the ready status."""
    repo, file_ids = build_library(tmp_path, SMALL_LIBRARY)

    ReviewService(repo).bulk_approve_non_conflicting(file_ids)

    for file_id in file_ids:
        approved = repo.get_approved_fields_map(file_id)
        assert {name: field.approved_value for name, field in approved.items()} == {
            name: proposed_value(file_id, name) for name in PROPOSED_FIELDS
        }
        statuses = {proposal.review_status for proposal in repo.list_field_proposals(file_id)}
        assert statuses == {ProposalReviewStatus.ACCEPTED}
        asset = repo.get_file_by_id(file_id)
        assert asset is not None
        assert asset.review_status == ReviewStatus.READY_TO_WRITE


def test_failed_bulk_approve_stores_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An error on the last track rolls back the approvals of every earlier track."""
    repo, file_ids = build_library(tmp_path, SMALL_LIBRARY)
    update_status = repo.update_proposal_status

    def fail_on_last_track(proposal_id: str, status: ProposalReviewStatus) -> None:
        if proposal_id.startswith(file_ids[-1]):
            raise sqlite3.OperationalError("disk I/O error")
        update_status(proposal_id, status)

    monkeypatch.setattr(repo, "update_proposal_status", fail_on_last_track)

    with pytest.raises(sqlite3.OperationalError):
        ReviewService(repo).bulk_approve_non_conflicting(file_ids)

    assert repo.approved_fields_by_file() == {}


def test_repeated_track_approves_once(tmp_path: Path) -> None:
    """A track that the list names twice counts each approved field once."""
    repo, file_ids = build_library(tmp_path, 1)

    count = ReviewService(repo).bulk_approve_non_conflicting([*file_ids, *file_ids])

    assert count == len(PROPOSED_FIELDS)


def test_saved_track_keeps_status(tmp_path: Path) -> None:
    """A saved track stays Saved when every approval repeats the stored value."""
    repo, [file_id] = build_library(tmp_path, 1)
    service = ReviewService(repo)
    service.bulk_approve_non_conflicting([file_id])
    repo.update_file_status(file_id, review_status=ReviewStatus.WRITTEN)
    for proposal in repo.list_field_proposals(file_id):
        repo.update_proposal_status(proposal.id, ProposalReviewStatus.PENDING)

    count = service.bulk_approve_non_conflicting([file_id])

    asset = repo.get_file_by_id(file_id)
    assert count == len(PROPOSED_FIELDS)
    assert asset is not None
    assert asset.review_status == ReviewStatus.WRITTEN


def test_playlist_export_queries_stay_flat(tmp_path: Path) -> None:
    """A playlist export runs a fixed number of queries, however many tracks it writes."""

    def export(repo: Repository, file_ids: list[str]) -> None:
        PlaylistExporter(repo).export_m3u8_report(file_ids, tmp_path / "out.m3u8")

    small = count_statements(tmp_path, SMALL_LIBRARY, export)

    assert count_statements(tmp_path, LARGE_LIBRARY, export) == small


def test_playlist_export_keeps_order(tmp_path: Path) -> None:
    """The export keeps the given order, a repeated track, and each approved title."""
    repo, [first, second] = build_library(tmp_path, SMALL_LIBRARY)
    ReviewService(repo).bulk_approve_non_conflicting([second])
    destination = tmp_path / "out.m3u8"

    PlaylistExporter(repo).export_m3u8_report([second, first, second, "missing"], destination)

    titles = [
        line.partition(",")[2]
        for line in destination.read_text(encoding="utf-8").splitlines()
        if line.startswith("#EXTINF")
    ]
    approved_title = f"{proposed_value(second, 'artist')} - {proposed_value(second, 'title')}"
    assert titles == [approved_title, f"Tagged - {first}", approved_title]


def test_transcode_warning_queries_stay_flat(tmp_path: Path) -> None:
    """The transcode check runs a fixed number of queries and keeps the track order."""
    small = count_statements(tmp_path, SMALL_LIBRARY, collect_transcode_preflight_warnings)
    large = count_statements(tmp_path, LARGE_LIBRARY, collect_transcode_preflight_warnings)
    repo, [first, second] = build_library(tmp_path, SMALL_LIBRARY)

    assert large == small
    assert collect_transcode_preflight_warnings(repo, [second, first]) == [
        f"{second}.wav: warning for {second}",
        f"{first}.wav: warning for {first}",
    ]


def test_pane_track_queries_stay_flat(qtbot: Any, tmp_path: Path) -> None:
    """Opening a playlist runs a fixed number of queries and labels each track."""

    def open_playlist(count: int) -> tuple[int, list[str]]:
        repo, file_ids = build_library(tmp_path, count)
        playlist = repo.collections.create_playlist("Set")
        repo.collections.set_playlist_tracks(playlist.id, file_ids)
        pane = CollectionPane(repo)
        qtbot.addWidget(pane)
        pane.refresh()
        with record_statements(repo) as statements:
            pane.select_item(playlist.id)
        labels = [pane.tracks.item(row).text() for row in range(pane.tracks.count())]
        return len(statements), labels

    small, labels = open_playlist(SMALL_LIBRARY)
    large, _labels = open_playlist(LARGE_LIBRARY)

    assert labels == ["Tagged - file-0", "Tagged - file-1"]
    assert large == small
