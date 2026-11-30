"""Vinyl speed mismatch detection and drift warnings stored on the analysis result."""

from __future__ import annotations

import pytest

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import AudioFormat, EntityType
from infiniteprep.domain.models import AnalysisResult, CandidateMatch, FileAsset
from infiniteprep.services.reconciliation import (
    MIN_DURATION_FOR_PITCH_DRIFT_SEC,
    RPM_33_3,
    RPM_45,
    ReconciliationService,
    detect_vinyl_pitch_drift,
)
from tests.fixtures.memory_repository import build_memory_repository

SPEED_MISMATCH_PREFIX = "Vinyl Speed Mismatch Warning"
PITCH_DRIFT_PREFIX = "Vinyl Pitch Drift Warning"
# A 45 RPM record played at 33 1/3 runs longer by the ratio of the two speeds.
SLOW_RIP_SEC = 400.0
FAST_RIP_SEC = 300.0
# A ratio of 1.2 is neither a pitch offset nor a speed mismatch.
UNRELATED_CATALOG_SEC = 360.0
FILE_ID = "drift-file"
# The rip runs about 6 percent fast against the catalog length.
DRIFT_FILE_SEC = 225.8
DRIFT_CATALOG_SEC = 240.0
ANALYZED_BPM = 127.2
ANALYZER_NAME = "local_dsp"
ANALYZER_VERSION = "0.1.0"
CANDIDATE_SCORE = 0.9
# A short clip sits well below the drift minimum.
SHORT_CLIP_SEC = 4.0


def test_slow_rip_reports_speed_mismatch() -> None:
    """A rip longer than the catalog by 45 over 33 1/3 reads as a speed mismatch."""
    catalog_sec = SLOW_RIP_SEC * (RPM_33_3 / RPM_45)

    warning = detect_vinyl_pitch_drift(
        file_duration_sec=SLOW_RIP_SEC, catalog_duration_sec=catalog_sec
    )

    assert warning is not None
    assert warning.startswith(SPEED_MISMATCH_PREFIX)
    assert "33 1/3 vs 45 RPM" in warning


def test_fast_rip_reports_speed_mismatch() -> None:
    """A rip shorter than the catalog by 33 1/3 over 45 reads as a speed mismatch."""
    catalog_sec = FAST_RIP_SEC * (RPM_45 / RPM_33_3)

    warning = detect_vinyl_pitch_drift(
        file_duration_sec=FAST_RIP_SEC, catalog_duration_sec=catalog_sec, analyzed_bpm=ANALYZED_BPM
    )

    assert warning is not None
    assert warning.startswith(SPEED_MISMATCH_PREFIX)
    assert "BPM" not in warning


def test_unrelated_ratio_reports_nothing() -> None:
    """A ratio outside the pitch range and the RPM ratios gives no warning."""
    assert (
        detect_vinyl_pitch_drift(
            file_duration_sec=FAST_RIP_SEC, catalog_duration_sec=UNRELATED_CATALOG_SEC
        )
        is None
    )


def _store_drifted_track(repository: Repository, file_sec: float, catalog_sec: float) -> None:
    """Store one file, one recording candidate, and one analysis result for FILE_ID."""
    repository.upsert_file_asset(
        FileAsset(
            id=FILE_ID,
            current_path="/crate/A1_drifted.wav",
            original_path="/crate/A1_drifted.wav",
            file_size=1024,
            content_hash="b" * 64,
            format=AudioFormat.WAV,
            duration=file_sec,
            original_tags={},
            import_batch_id="batch-drift",
            source_group_id=None,
        )
    )
    repository.upsert_candidate_match(
        CandidateMatch(
            id="drift-candidate",
            file_id=FILE_ID,
            provider="acoustid",
            provider_entity_id="acid-drift",
            entity_type=EntityType.RECORDING,
            artist="Deep Dish",
            title="The Dream",
            duration=catalog_sec,
            match_score=CANDIDATE_SCORE,
        )
    )
    repository.upsert_analysis_result(
        AnalysisResult(
            id="drift-analysis",
            file_id=FILE_ID,
            analyzer_name=ANALYZER_NAME,
            analyzer_version=ANALYZER_VERSION,
            configuration={},
            bpm=ANALYZED_BPM,
            key_tonic=None,
            key_mode=None,
            analysis_strength=None,
        )
    )


def _stored_warnings(repository: Repository) -> list[str]:
    """Return the warnings of the one stored analysis result of FILE_ID."""
    [stored] = repository.list_analysis_results(FILE_ID)
    return stored.warnings


def test_reconcile_stores_drift_warning() -> None:
    """A reconcile over long durations writes the drift warning to the stored result."""
    repository = build_memory_repository()
    _store_drifted_track(repository, DRIFT_FILE_SEC, DRIFT_CATALOG_SEC)
    expected = detect_vinyl_pitch_drift(
        file_duration_sec=DRIFT_FILE_SEC,
        catalog_duration_sec=DRIFT_CATALOG_SEC,
        analyzed_bpm=ANALYZED_BPM,
    )

    ReconciliationService(repository).reconcile_file(FILE_ID)

    assert expected is not None
    assert expected.startswith(PITCH_DRIFT_PREFIX)
    assert "estimated 0% pitch BPM" in expected
    assert _stored_warnings(repository) == [expected]


def test_reconcile_twice_keeps_one_warning() -> None:
    """A second reconcile of the same file adds no duplicate warning."""
    repository = build_memory_repository()
    _store_drifted_track(repository, DRIFT_FILE_SEC, DRIFT_CATALOG_SEC)
    service = ReconciliationService(repository)

    service.reconcile_file(FILE_ID)
    service.reconcile_file(FILE_ID)

    assert len(_stored_warnings(repository)) == 1


def test_reconcile_stores_speed_mismatch() -> None:
    """A reconcile with a 33 1/3 vs 45 RPM ratio stores the speed mismatch warning."""
    repository = build_memory_repository()
    _store_drifted_track(repository, SLOW_RIP_SEC, SLOW_RIP_SEC * (RPM_33_3 / RPM_45))

    ReconciliationService(repository).reconcile_file(FILE_ID)

    [warning] = _stored_warnings(repository)
    assert warning.startswith(SPEED_MISMATCH_PREFIX)


@pytest.mark.parametrize("short_sec", [MIN_DURATION_FOR_PITCH_DRIFT_SEC, SHORT_CLIP_SEC])
def test_short_durations_store_no_warning(short_sec: float) -> None:
    """Durations at or below the minimum leave the stored result without a warning."""
    repository = build_memory_repository()
    _store_drifted_track(repository, short_sec, short_sec * (DRIFT_CATALOG_SEC / DRIFT_FILE_SEC))

    ReconciliationService(repository).reconcile_file(FILE_ID)

    assert _stored_warnings(repository) == []
