"""Tests for caller timestamps, the injected clock, and cache rows from a future clock.

SQLite orders and compares the time columns as text. Only one fixed-width UTC form keeps
text order equal to time order, so every caller timestamp converts to that form.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, EntityType
from infiniteprep.domain.models import (
    AnalysisResult,
    CandidateMatch,
    FieldProposal,
    FileAsset,
    ImportedLibrary,
)

FILE_ID = "file-a"
# 13:00 at +05:00 is 08:00 UTC, which comes before 10:00 UTC.
EARLY_WITH_OFFSET = "2026-11-16T13:00:00+05:00"
EARLY_AS_STORED = "2026-11-16T08:00:00.000000+00:00"
LATE_IN_UTC = "2026-11-16T10:00:00Z"
OFFSETLESS = "2026-11-16T12:00:00"
FIXED_NOW = datetime(2026, 11, 16, 12, 0, tzinfo=UTC)
FIXED_NOW_TEXT = "2026-11-16T12:00:00.000000+00:00"
ONE_DAY = timedelta(days=1)
THIRTY_DAYS = timedelta(days=30)


def _build_repo(clock: datetime | None = None) -> Repository:
    """Return a repository on a new in-memory library, with a fixed clock when given."""
    database = DatabaseManager(":memory:")
    if clock is None:
        return Repository(database)
    return Repository(database, clock=lambda: clock)


def _add_file(repo: Repository, imported_at: str = "") -> FileAsset:
    """Store the file row that other rows reference."""
    return repo.upsert_file_asset(
        FileAsset(
            id=FILE_ID,
            current_path="/music/a.wav",
            original_path="/music/a.wav",
            file_size=1,
            content_hash="hash-a",
            format=next(iter(AudioFormat)),
            duration=None,
            original_tags={},
            import_batch_id="batch",
            source_group_id=None,
            imported_at=imported_at,
        )
    )


def _analysis(result_id: str, version: str, analyzed_at: str) -> AnalysisResult:
    """Build one analysis result for FILE_ID."""
    return AnalysisResult(
        id=result_id,
        file_id=FILE_ID,
        analyzer_name="bpm",
        analyzer_version=version,
        configuration={},
        bpm=120.0,
        key_tonic=None,
        key_mode=None,
        analysis_strength=None,
        analyzed_at=analyzed_at,
    )


def test_analysis_order_follows_instant() -> None:
    """A result written with a non-UTC offset sorts by its instant, not its text."""
    repo = _build_repo()
    _add_file(repo)
    repo.upsert_analysis_result(_analysis("ana-early", "1", EARLY_WITH_OFFSET))
    repo.upsert_analysis_result(_analysis("ana-late", "2", LATE_IN_UTC))

    ordered = [item.id for item in repo.list_analysis_results(FILE_ID)]

    assert ordered == ["ana-late", "ana-early"]
    assert repo.list_analysis_results(FILE_ID)[1].analyzed_at == EARLY_AS_STORED


def test_caller_timestamps_are_normalized() -> None:
    """Every time column a caller fills reaches storage as fixed-width UTC text."""
    repo = _build_repo()
    stored_asset = _add_file(repo, imported_at=EARLY_WITH_OFFSET)
    match = repo.upsert_candidate_match(
        CandidateMatch(
            id="cand-1",
            file_id=FILE_ID,
            provider="itunes",
            provider_entity_id="1",
            entity_type=next(iter(EntityType)),
            artist="Artist",
            title="Title",
            retrieved_at=EARLY_WITH_OFFSET,
        )
    )
    proposal = repo.upsert_field_proposal(
        FieldProposal(
            id="prop-1",
            file_id=FILE_ID,
            field_name="genre",
            proposed_value="House",
            provider="itunes",
            provider_entity_id="1",
            retrieved_at=EARLY_WITH_OFFSET,
        )
    )
    library = repo.upsert_imported_library(
        ImportedLibrary(
            id="lib-1", format_id="traktor", source_path="/x", imported_at=EARLY_WITH_OFFSET
        )
    )

    stamps = [stored_asset.imported_at, match.retrieved_at, proposal.retrieved_at]
    assert stamps == [EARLY_AS_STORED] * len(stamps)
    assert library.imported_at == EARLY_AS_STORED


def test_offsetless_caller_timestamp_rejected() -> None:
    """A caller timestamp without an offset names no instant. The repository refuses it."""
    repo = _build_repo()
    _add_file(repo)

    with pytest.raises(ValueError, match="offset"):
        repo.upsert_analysis_result(_analysis("ana-1", "1", OFFSETLESS))

    assert repo.list_analysis_results(FILE_ID) == []


def test_injected_clock_stamps_rows() -> None:
    """A repository built with a clock stamps new rows from that clock."""
    repo = _build_repo(FIXED_NOW)

    stored = _add_file(repo)

    assert stored.imported_at == FIXED_NOW_TEXT


def test_cache_from_future_clock_ignored() -> None:
    """A row written while the clock ran ahead stays unused after the clock returns."""
    ahead = _build_repo(FIXED_NOW + THIRTY_DAYS)
    ahead.set_cached_response("key", "provider", {"v": 1})
    corrected = Repository(ahead.db, clock=lambda: FIXED_NOW)

    assert ahead.get_cached_response("key") == {"v": 1}
    assert corrected.get_cached_response("key") is None


def test_cache_with_injected_clock_expires() -> None:
    """The injected clock drives both the cache write and the expiry check."""
    writer = _build_repo(FIXED_NOW)
    writer.set_cached_response("key", "provider", {"v": 1})
    later = Repository(writer.db, clock=lambda: FIXED_NOW + ONE_DAY)

    assert writer.get_cached_response("key") == {"v": 1}
    assert later.get_cached_response("key") is None
