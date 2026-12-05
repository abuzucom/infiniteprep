"""Behavioral tests for the names, descriptions, and keyboard reach of the key modes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QListWidgetItem, QPushButton

from infiniteprep.adapters.analyzers.local_dsp import LocalDspAnalyzer
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.config.settings import AppSettings
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, KeyDetectionMode, KeyMode, PitchClass
from infiniteprep.domain.models import (
    KEY_DETECTION_MODE_FIELD,
    KEY_TENTATIVE_FIELD,
    AnalysisResult,
)
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.reconciliation import ReconciliationService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui.detail_panel import (
    COLUMN_ACTIONS,
    COLUMN_APPROVED_EDIT,
    COLUMN_PROPOSAL_SOURCE,
    ROW_FIELD_PROPERTY,
    TENTATIVE_ACCEPT_NOTE,
    DetailPanel,
    format_analysis_row,
)
from infiniteprep.ui.settings.analysis import KEY_DETECTION_DESCRIPTION, AnalysisTab
from tests.fixtures.audio_factory import create_wav_fixture

KEY_DETECTION_NAME = "Key detection"
WEAK_STRENGTH = 0.34
DETECTED_BPM = 128.0


def import_track(repository: Repository, path: Path) -> str:
    """Write one tagged WAV at path, import it, and return its file id."""
    track = create_wav_fixture(path, tags={"artist": "Artist A", "title": "Track A"})
    report = ImportService(repository, MetadataTagAdapter()).import_paths([track])
    return report.imported_files[0].id


@pytest.fixture
def analysis_tab(qtbot: Any) -> AnalysisTab:
    """Show the Analysis tab as an active window."""
    tab = AnalysisTab(AppSettings())
    qtbot.addWidget(tab)
    tab.show()
    qtbot.waitExposed(tab)
    tab.activateWindow()
    qtbot.waitUntil(tab.isActiveWindow)
    return tab


@pytest.fixture
def tentative_panel(qtbot: Any, tmp_path: Path) -> DetailPanel:
    """Show a detail panel for a track with a stored tentative full-track key."""
    repository = Repository(DatabaseManager(":memory:"))
    file_id = import_track(repository, tmp_path / "crate" / "a.wav")
    repository.upsert_analysis_result(
        AnalysisResult(
            id="analysis-1",
            file_id=file_id,
            analyzer_name=LocalDspAnalyzer.analyzer_name,
            analyzer_version=LocalDspAnalyzer.analyzer_version,
            configuration={
                KEY_DETECTION_MODE_FIELD: KeyDetectionMode.FULL_TRACK.value,
                KEY_TENTATIVE_FIELD: True,
            },
            bpm=DETECTED_BPM,
            key_tonic=PitchClass.C,
            key_mode=KeyMode.MAJOR,
            analysis_strength=WEAK_STRENGTH,
        )
    )
    ReconciliationService(repository).reconcile_file(file_id)
    panel = DetailPanel(repository, ReviewService(repository))
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitExposed(panel)
    panel.activateWindow()
    qtbot.waitUntil(panel.isActiveWindow)
    panel.load_file_asset(file_id)
    return panel


def find_field_row(panel: DetailPanel, field_name: str) -> int:
    """Return the table row of one field. Changed rows sort first."""
    for row in range(panel.fields_table.rowCount()):
        edit = panel.fields_table.cellWidget(row, COLUMN_APPROVED_EDIT)
        if edit is not None and edit.property(ROW_FIELD_PROPERTY) == field_name:
            return row
    raise AssertionError(f"no row for {field_name}")


def find_analysis_item(panel: DetailPanel) -> QListWidgetItem:
    """Return the one evidence list row that reports a detected key."""
    items = [panel.candidates_list.item(index) for index in range(panel.candidates_list.count())]
    matches = [item for item in items if item.text().startswith("Detected:")]
    assert len(matches) == 1
    return matches[0]


def test_key_combo_names_its_setting(analysis_tab: AnalysisTab) -> None:
    """The combo, its open list, and its form label all name the key setting."""
    combo = analysis_tab.key_detection_combo
    label = analysis_tab.form.labelForField(combo)

    assert combo.accessibleName() == KEY_DETECTION_NAME
    assert combo.view().accessibleName() == KEY_DETECTION_NAME
    assert isinstance(label, QLabel)
    assert label.buddy() is combo


def test_key_description_stays_visible(analysis_tab: AnalysisTab) -> None:
    """A wrapped label under the combo states the mode consequences without hover."""
    description = analysis_tab.key_detection_description
    combo = analysis_tab.key_detection_combo

    assert description.isVisible()
    assert description.wordWrap()
    assert description.text() == KEY_DETECTION_DESCRIPTION
    assert combo.accessibleDescription() == KEY_DETECTION_DESCRIPTION
    for phrase in ("30 minutes", "tentative", "no key"):
        assert phrase in KEY_DETECTION_DESCRIPTION


def test_key_items_describe_effect(analysis_tab: AnalysisTab) -> None:
    """Each mode item carries its own description, and the default item says so."""
    combo = analysis_tab.key_detection_combo
    descriptions = [
        combo.itemData(index, Qt.ItemDataRole.ToolTipRole) for index in range(combo.count())
    ]
    spoken = [
        combo.itemData(index, Qt.ItemDataRole.AccessibleDescriptionRole)
        for index in range(combo.count())
    ]

    assert all(descriptions)
    assert spoken == descriptions
    assert combo.itemData(0) == KeyDetectionMode.FIRST_SEGMENT.value
    assert "Default" in descriptions[0]
    assert "Default" not in descriptions[1]


def test_keyboard_selects_full_track(qtbot: Any, analysis_tab: AnalysisTab) -> None:
    """Tab reaches the combo from the worker count, and Down picks the full-track mode."""
    combo = analysis_tab.key_detection_combo
    analysis_tab.worker_count_spin.setFocus()
    qtbot.waitUntil(analysis_tab.worker_count_spin.hasFocus)
    settings = AppSettings()

    qtbot.keyClick(analysis_tab.worker_count_spin, Qt.Key.Key_Tab)
    qtbot.waitUntil(combo.hasFocus)
    qtbot.keyClick(combo, Qt.Key.Key_Down)
    analysis_tab.apply_to(settings)

    assert settings.key_detection_mode == KeyDetectionMode.FULL_TRACK.value


def test_no_key_row_names_mode() -> None:
    """A full-track result without a key still names the mode that ran."""
    assert format_analysis_row("128.0", None, full_track=True) == (
        "Detected: 128.0 BPM, no key (full track)"
    )
    assert format_analysis_row(None, None, full_track=True) == "Detected: no key (full track)"
    assert format_analysis_row("128.0", None) == "Detected: 128.0 BPM"
    assert format_analysis_row("128.0", "8B", full_track=True) == (
        "Detected: 128.0 BPM, key 8B (full track)"
    )


def test_stored_result_renders_notes(tentative_panel: DetailPanel) -> None:
    """A stored tentative full-track result renders both notes and the Accept rule."""
    item = find_analysis_item(tentative_panel)

    assert item.text().endswith("(full track, tentative)")
    assert item.toolTip() == TENTATIVE_ACCEPT_NOTE
    assert item.data(Qt.ItemDataRole.AccessibleDescriptionRole) == TENTATIVE_ACCEPT_NOTE


def test_tentative_source_explains_accept(tentative_panel: DetailPanel) -> None:
    """The tentative Source cell states the Accept rule as a tooltip and a description."""
    key_row = find_field_row(tentative_panel, FieldName.KEY.value)
    source = tentative_panel.fields_table.item(key_row, COLUMN_PROPOSAL_SOURCE)

    assert source is not None
    assert source.text().endswith("(tentative)")
    assert source.toolTip() == TENTATIVE_ACCEPT_NOTE
    assert source.data(Qt.ItemDataRole.AccessibleDescriptionRole) == TENTATIVE_ACCEPT_NOTE


def test_tentative_accept_is_reachable(qtbot: Any, tentative_panel: DetailPanel) -> None:
    """The key row Accept is named, describes the rule, takes focus, and approves."""
    key_row = find_field_row(tentative_panel, FieldName.KEY.value)
    actions = tentative_panel.fields_table.cellWidget(key_row, COLUMN_ACTIONS)
    accept = [button for button in actions.findChildren(QPushButton) if button.text() == "Accept"]
    assert len(accept) == 1
    # Accept rebuilds the rows and deletes this button, so its names are read first.
    assert accept[0].accessibleName() == "Accept suggestion for key"
    assert accept[0].accessibleDescription() == TENTATIVE_ACCEPT_NOTE

    accept[0].setFocus()
    qtbot.waitUntil(accept[0].hasFocus)
    qtbot.keyClick(accept[0], Qt.Key.Key_Space)

    approved = tentative_panel.repo.get_approved_field(
        tentative_panel.current_file_id, FieldName.KEY.value
    )
    assert approved is not None
    assert approved.approved_value == "C"


def test_stored_configuration_round_trips(tmp_path: Path) -> None:
    """The mode and tentative fields survive a write and a read of the library."""
    repository = Repository(DatabaseManager(":memory:"))
    file_id = import_track(repository, tmp_path / "b.wav")
    configuration = {
        KEY_DETECTION_MODE_FIELD: KeyDetectionMode.FULL_TRACK.value,
        KEY_TENTATIVE_FIELD: True,
    }
    repository.upsert_analysis_result(
        AnalysisResult(
            id="analysis-2",
            file_id=file_id,
            analyzer_name=LocalDspAnalyzer.analyzer_name,
            analyzer_version=LocalDspAnalyzer.analyzer_version,
            configuration=dict(configuration),
            bpm=None,
            key_tonic=None,
            key_mode=None,
            analysis_strength=None,
        )
    )

    stored = repository.list_analysis_results(file_id)

    assert len(stored) == 1
    assert stored[0].configuration == configuration
