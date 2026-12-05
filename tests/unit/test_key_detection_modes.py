"""Both key detection modes, the tentative key review path, and the key change warning."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from infiniteprep import main as main_module
from infiniteprep.adapters.analyzers.local_dsp import LocalDspAnalyzer
from infiniteprep.adapters.analyzers.windowed_key import (
    ALTERNATIVE_COUNT,
    MIN_FIRM_KEY_CONFIDENCE,
    WINDOW_SEC,
    FullTrackDspAnalyzer,
    select_dsp_analyzer,
)
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.config.credentials import CredentialStore
from infiniteprep.config.settings import AppSettings, SettingsManager
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, KeyDetectionMode, KeyMode, PitchClass
from infiniteprep.domain.models import (
    KEY_ALTERNATIVES_FIELD,
    KEY_DETECTION_MODE_FIELD,
    KEY_TENTATIVE_FIELD,
    TENTATIVE_EVIDENCE_FIELD,
    FieldProposal,
)
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.reconciliation import ReconciliationService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui.detail_panel import format_analysis_row, format_source_cell
from infiniteprep.ui.settings.analysis import KEY_DETECTION_LABEL
from infiniteprep.ui.settings_dialog import SettingsDialog
from tests.fixtures.key_profile_audio import (
    SAMPLE_RATE_HZ,
    SHORT_SIGNAL_SEC,
    build_profile_signal,
)
from tests.fixtures.synthetic_audio import synthesize_chord, write_wav_fixture

# C4 and F#4 sit a tritone apart. No key profile fits the pair well, so the tonal
# evidence stays weak.
TRITONE_FREQUENCIES_HZ = (261.63, 369.99)
# Bulk approval takes every agreeing proposal at this floor, so only the tentative
# flag can hold a key back.
NO_SCORE_FLOOR = 0.0
WEAK_MATCH_SCORE = 0.34
# A chroma of only C and F# fits the keys with the largest profile weight sum on that
# pair. In the major profile the tonic (6.35) and the raised fourth (2.52) give 8.87.
# C major and F# major both place that pair on C and F#. The minor profile reaches the
# same sum with less spread. Its correlation stays lower. The two major keys tie. Either
# one is correct.
TRITONE_KEYS: frozenset[tuple[PitchClass, KeyMode]] = frozenset(
    {(PitchClass.C, KeyMode.MAJOR), (PitchClass.F_SHARP, KeyMode.MAJOR)}
)


@pytest.fixture
def repo() -> Repository:
    """Return a repository over an in-memory library that closes after the test."""
    database = DatabaseManager(":memory:")
    yield Repository(database)
    database.close()


def write_firm_track(folder: Path) -> Path:
    """Write a short track whose pitch class levels follow the C major profile."""
    signal = build_profile_signal(PitchClass.C, KeyMode.MAJOR, SHORT_SIGNAL_SEC)
    return write_wav_fixture(folder / "firm.wav", signal, sample_rate=SAMPLE_RATE_HZ)


def write_weak_track(folder: Path) -> Path:
    """Write a short track that holds only a tritone."""
    signal = synthesize_chord(
        TRITONE_FREQUENCIES_HZ, duration_sec=SHORT_SIGNAL_SEC, sample_rate=SAMPLE_RATE_HZ
    )
    return write_wav_fixture(folder / "weak.wav", signal, sample_rate=SAMPLE_RATE_HZ)


def write_two_key_track(folder: Path) -> Path:
    """Write a track with two windows in C major and two windows in F# major."""
    section_sec = 2 * WINDOW_SEC
    signal = np.concatenate(
        [
            build_profile_signal(PitchClass.C, KeyMode.MAJOR, section_sec),
            build_profile_signal(PitchClass.F_SHARP, KeyMode.MAJOR, section_sec),
        ]
    )
    return write_wav_fixture(folder / "two_keys.wav", signal, sample_rate=SAMPLE_RATE_HZ)


def reconcile_full_track_key(repo: Repository, path: Path) -> tuple[str, list[FieldProposal]]:
    """Import one track, analyze it in full-track mode, and return its key proposals."""
    report = ImportService(repo, MetadataTagAdapter()).import_paths([path])
    file_id = report.imported_files[0].id
    repo.upsert_analysis_result(FullTrackDspAnalyzer().analyze(path, file_id))
    ReconciliationService(repo).reconcile_file(file_id)
    return file_id, repo.list_field_proposals(file_id, FieldName.KEY.value)


def test_first_segment_mode_stays_default(tmp_path: Path) -> None:
    """The default analyzer names the key and writes no full-track details."""
    result = LocalDspAnalyzer().analyze(write_firm_track(tmp_path), "file-1")

    assert (result.key_tonic, result.key_mode) == (PitchClass.C, KeyMode.MAJOR)
    assert KEY_DETECTION_MODE_FIELD not in result.configuration
    assert KEY_TENTATIVE_FIELD not in result.configuration
    assert AppSettings().key_detection_mode == KeyDetectionMode.FIRST_SEGMENT.value


def test_full_track_names_firm_key(tmp_path: Path) -> None:
    """The full-track analyzer names a clear key as firm and lists the runners-up."""
    result = FullTrackDspAnalyzer().analyze(write_firm_track(tmp_path), "file-1")

    assert (result.key_tonic, result.key_mode) == (PitchClass.C, KeyMode.MAJOR)
    assert result.analyzer_name == LocalDspAnalyzer.analyzer_name
    assert result.configuration[KEY_DETECTION_MODE_FIELD] == KeyDetectionMode.FULL_TRACK.value
    assert result.configuration[KEY_TENTATIVE_FIELD] is False
    assert len(result.configuration[KEY_ALTERNATIVES_FIELD]) == ALTERNATIVE_COUNT


def test_weak_evidence_marks_key_tentative(tmp_path: Path) -> None:
    """A track with weak tonal evidence still names one key, marked tentative."""
    result = FullTrackDspAnalyzer().analyze(write_weak_track(tmp_path), "file-1")

    assert result.key_tonic is not None
    assert (result.key_tonic, result.key_mode) in TRITONE_KEYS
    assert result.configuration[KEY_TENTATIVE_FIELD] is True
    assert result.analysis_strength is not None
    assert result.analysis_strength < MIN_FIRM_KEY_CONFIDENCE


def test_tentative_key_needs_acceptance(repo: Repository, tmp_path: Path) -> None:
    """Bulk approval skips a tentative key, and a per-proposal accept approves it."""
    file_id, proposals = reconcile_full_track_key(repo, write_weak_track(tmp_path))
    review = ReviewService(repo)

    review.bulk_approve_non_conflicting([file_id], min_score=NO_SCORE_FLOOR)

    assert len(proposals) == 1
    assert proposals[0].evidence[TENTATIVE_EVIDENCE_FIELD] is True
    assert repo.get_approved_field(file_id, FieldName.KEY.value) is None
    assert review.accept_proposal(proposals[0].id) is True
    approved = repo.get_approved_field(file_id, FieldName.KEY.value)
    assert approved is not None
    assert approved.approved_value == proposals[0].proposed_value


def test_firm_key_bulk_approves(repo: Repository, tmp_path: Path) -> None:
    """A firm full-track key carries no tentative flag and bulk approves."""
    file_id, proposals = reconcile_full_track_key(repo, write_firm_track(tmp_path))

    ReviewService(repo).bulk_approve_non_conflicting([file_id], min_score=NO_SCORE_FLOOR)

    assert TENTATIVE_EVIDENCE_FIELD not in proposals[0].evidence
    approved = repo.get_approved_field(file_id, FieldName.KEY.value)
    assert approved is not None
    assert approved.approved_value == "C"


def test_section_keys_raise_warning(repo: Repository, tmp_path: Path) -> None:
    """Sections in two keys give one key proposal and one key change warning."""
    file_id, proposals = reconcile_full_track_key(repo, write_two_key_track(tmp_path))

    warnings = [
        warning
        for analysis in repo.list_analysis_results(file_id)
        for warning in analysis.warnings
        if warning.startswith("Key Change Warning:")
    ]

    assert len(proposals) == 1
    assert len(warnings) == 1
    assert "(C and F#)" in warnings[0] or "(F# and C)" in warnings[0]


def test_mode_setting_selects_analyzer() -> None:
    """The full-track setting selects the full-track analyzer class."""
    assert select_dsp_analyzer(KeyDetectionMode.FULL_TRACK.value) is FullTrackDspAnalyzer
    assert select_dsp_analyzer(KeyDetectionMode.FIRST_SEGMENT.value) is LocalDspAnalyzer


def test_analyze_runner_passes_full_track(monkeypatch: pytest.MonkeyPatch) -> None:
    """A batch started with the full-track setting builds its pool with that analyzer."""
    pool_options: list[dict[str, Any]] = []

    class RecordingPool:
        """Context-managed stand-in for the process pool that records its options."""

        def __init__(self, **options: Any) -> None:
            pool_options.append(options)

        def __enter__(self) -> RecordingPool:
            return self

        def __exit__(self, *_exc_info: object) -> None:
            return None

    saved_settings = AppSettings(key_detection_mode=KeyDetectionMode.FULL_TRACK.value)
    monkeypatch.setattr(
        main_module, "SettingsManager", lambda: SimpleNamespace(load=lambda: saved_settings)
    )
    monkeypatch.setattr(main_module, "AnalysisPool", RecordingPool)
    runner = main_module.build_analyze_runner(
        SimpleNamespace(process_files_continuing=lambda _file_ids, **_options: None),
        SimpleNamespace(reconcile_file=lambda _file_id: None),
    )

    runner(["file-1"], lambda: False, object())

    assert pool_options[0]["analyzer_factory"] is FullTrackDspAnalyzer


def test_mode_setting_rejects_unknown(tmp_path: Path) -> None:
    """The settings store keeps a supported mode and rejects an unknown one."""
    manager = SettingsManager(tmp_path / "settings.json")
    manager.update(key_detection_mode=KeyDetectionMode.FULL_TRACK.value)

    with pytest.raises(ValueError, match="key_detection_mode"):
        manager.update(key_detection_mode="whole_album")

    assert manager.load().key_detection_mode == KeyDetectionMode.FULL_TRACK.value


def test_settings_tab_saves_mode(qtbot: Any, tmp_path: Path) -> None:
    """The Analysis tab offers both modes and copies the chosen one into the settings."""
    dialog = SettingsDialog(
        SettingsManager(tmp_path / "settings.json"), CredentialStore(use_memory_backend=True)
    )
    qtbot.addWidget(dialog)
    tab = dialog.analysis_tab
    combo = tab.key_detection_combo
    label = tab.form.labelForField(combo)
    settings = AppSettings()

    combo.setCurrentIndex(combo.findData(KeyDetectionMode.FULL_TRACK.value))
    tab.apply_to(settings)

    assert label is not None
    assert label.text() == KEY_DETECTION_LABEL == "Key detection:"
    assert [combo.itemText(index) for index in range(combo.count())] == [
        "First 30 seconds",
        "Full track",
    ]
    assert settings.key_detection_mode == KeyDetectionMode.FULL_TRACK.value


def test_detail_rows_mark_tentative() -> None:
    """The Source cell and the analysis row carry the tentative note."""
    assert (
        format_source_cell("local_dsp", WEAK_MATCH_SCORE, tentative=True)
        == "local_dsp, 34% match (tentative)"
    )
    assert format_source_cell("local_dsp", WEAK_MATCH_SCORE) == "local_dsp, 34% match"
    assert (
        format_analysis_row("128.0", "8B", key_tentative=True)
        == "Detected: 128.0 BPM, key 8B (tentative)"
    )
