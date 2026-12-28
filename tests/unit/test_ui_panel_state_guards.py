"""Tests that the window, the detail panel, and the player never show a state that is not real."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest
import soundfile as sf
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QLineEdit

from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.enums import FieldName, ProposalReviewStatus, ReviewStatus
from infiniteprep.domain.models import AnalysisResult, FieldProposal
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.services.waveform_analysis import SpectrumWaveform
from infiniteprep.ui import detail_panel as detail_panel_module
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui.audio_player import (
    FALLBACK_ENVELOPE_ERROR,
    AudioPreviewWidget,
    WaveformOverviewBar,
    extract_waveform_envelope,
)
from infiniteprep.ui.detail_panel import COLUMN_TOP_PROPOSAL
from infiniteprep.ui.library_rows import STALE_ANALYSIS_WARNING
from infiniteprep.ui.main_window import MainWindow
from infiniteprep.ui.table_sort import REVIEW_STATUS_ORDER
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.call_recorder import CallRecorder
from tests.fixtures.memory_settings import MemorySettingsManager

BPM = FieldName.BPM.value
GENRE = FieldName.GENRE.value
UNSAVED_TEXT = "Unsaved genre"
BAR_WIDTH, BAR_HEIGHT = 80, 40


@pytest.fixture
def window(qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> MainWindow:
    """Open a window over three tracks. The waveform pool records each submit."""
    manager = MemorySettingsManager()
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: manager)
    monkeypatch.setattr(detail_panel_module, "SettingsManager", lambda: manager)
    repository = Repository(DatabaseManager(":memory:"))
    importer = ImportService(repository)
    for name in ("alpha.wav", "beta.wav", "gamma.wav"):
        create_wav_fixture(tmp_path / "crate" / name, duration_sec=0.5)
    importer.import_paths([tmp_path / "crate"])
    built = MainWindow(repository, importer, ReviewService(repository))
    built.detail_panel.waveform_pool.submit = CallRecorder()
    qtbot.addWidget(built)
    built.refresh_file_table()
    return built


def find_id(window: MainWindow, name: str) -> str:
    """Return the file identifier of the named track."""
    return next(a.id for a in window.repo.list_files() if Path(a.current_path).name == name)


def select_file(window: MainWindow, name: str) -> str:
    """Select the row of the named track and return its identifier."""
    file_id = find_id(window, name)
    window.file_table.selectRow(window.visible_file_ids.index(file_id))
    return file_id


def search(window: MainWindow, text: str) -> None:
    """Apply a search at once."""
    window.search_input.setText(text)
    window.refresh_file_table()


def genre_edit(window: MainWindow) -> QLineEdit:
    """Return the edit box of the genre row."""
    return next(
        control
        for control in window.detail_panel._row_controls()
        if isinstance(control, QLineEdit)
        and control.property(detail_panel_module.ROW_FIELD_PROPERTY) == GENRE
    )


def test_hidden_file_stays_open(window: MainWindow) -> None:
    """A search that hides the selected file keeps the file and its unsaved text."""
    alpha = select_file(window, "alpha.wav")
    genre_edit(window).setText(UNSAVED_TEXT)
    search(window, "beta")
    assert window.detail_panel.current_file_id == alpha
    assert window.file_table.selectionModel().selectedRows() == []
    assert genre_edit(window).text() == UNSAVED_TEXT
    search(window, "")
    [row] = window.file_table.selectionModel().selectedRows()
    assert window.visible_file_ids[row.row()] == alpha
    assert genre_edit(window).text() == UNSAVED_TEXT


def test_reloaded_track_is_analyzed_again(window: MainWindow) -> None:
    """Loading the loaded track again requests a new waveform for the cleared player."""
    alpha = select_file(window, "alpha.wav")
    panel = window.detail_panel
    panel.load_track_paused(alpha)
    panel.load_track_paused(alpha)
    assert len(panel.waveform_pool.submit) == 2


def store_proposal(
    window: MainWindow, file_id: str, value: str, score: float, status: ProposalReviewStatus
) -> None:
    """Store one BPM proposal."""
    window.repo.upsert_field_proposal(
        FieldProposal(
            id=f"proposal-{value}",
            file_id=file_id,
            field_name=BPM,
            proposed_value=value,
            provider="local_dsp",
            provider_entity_id="analysis",
            provider_confidence=score,
            application_match_score=score,
            review_status=status,
        )
    )


def test_panel_skips_superseded_proposal(window: MainWindow) -> None:
    """The panel shows and accepts the active suggestion, not a higher scored old one."""
    alpha = find_id(window, "alpha.wav")
    store_proposal(window, alpha, "120.0", 0.9, ProposalReviewStatus.SUPERSEDED)
    store_proposal(window, alpha, "128.0", 0.7, ProposalReviewStatus.PENDING)
    select_file(window, "alpha.wav")
    table = window.detail_panel.fields_table
    shown = {table.item(row, COLUMN_TOP_PROPOSAL).text() for row in range(table.rowCount())}
    assert any(text.startswith("128") for text in shown)
    assert not any(text.startswith("120") for text in shown)
    assert window.detail_panel.accept_first_proposal_for_field(BPM)
    approved = window.repo.get_approved_field(alpha, BPM)
    assert approved is not None
    assert approved.approved_value == "128.0"


def test_panel_reports_stale_analysis(window: MainWindow) -> None:
    """The panel names a stale analysis and drops the warnings of that analysis."""
    alpha = find_id(window, "alpha.wav")
    window.repo.upsert_analysis_result(
        AnalysisResult(
            id="old",
            file_id=alpha,
            analyzer_name="local_dsp",
            analyzer_version="0.0.1",
            configuration={},
            bpm=120.0,
            key_tonic=None,
            key_mode=None,
            analysis_strength=0.5,
            warnings=["Old warning"],
        )
    )
    window.repo.db.connect().execute("UPDATE analysis_results SET stale = 1")
    select_file(window, "alpha.wav")
    text = window.detail_panel.technical_label.text()
    assert STALE_ANALYSIS_WARNING in text
    assert "Old warning" not in text


def test_missing_file_keeps_panel_file(window: MainWindow) -> None:
    """A request for an unknown file leaves the panel on the file it shows."""
    alpha = select_file(window, "alpha.wav")
    assert window.detail_panel.select_file_asset("missing-id") is None
    assert window.detail_panel.current_file_id == alpha


def test_every_stored_status_has_order() -> None:
    """Every status that a service stores sorts as a value, never as a blank."""
    stored = {
        ReviewStatus.NO_MATCH,
        ReviewStatus.CONFLICTING_CANDIDATES,
        ReviewStatus.READY_FOR_REVIEW,
        ReviewStatus.APPROVED,
    }
    assert stored <= set(REVIEW_STATUS_ORDER)


def test_nonfinite_overview_uses_error_bins(tmp_path: Path) -> None:
    """A nonfinite sample gives the error overview, which the painter can draw."""
    path = tmp_path / "bad.wav"
    samples = np.full(44_100, 0.5)
    samples[100] = np.nan
    sf.write(str(path), samples, 44_100, subtype="FLOAT")
    assert extract_waveform_envelope(path, bins=8) == [FALLBACK_ENVELOPE_ERROR] * 8


def test_zoom_stays_blank_after_end(qtbot: Any) -> None:
    """Zoom draws nothing past the end of a fully analyzed track."""
    bar = WaveformOverviewBar()
    qtbot.addWidget(bar)
    bands = np.full(1_500, 0.5, dtype=np.float32)
    bar.spectrum = SpectrumWaveform(bands, bands, bands, bands, 10.0)
    bar.zoom_seconds = 8
    bar.set_playback(10.0, 10.0)
    image = QImage(BAR_WIDTH, BAR_HEIGHT, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.black)
    painter = QPainter(image)
    bar._paint_zoom(painter, BAR_WIDTH, BAR_HEIGHT)
    painter.end()
    black = image.pixel(0, 0)
    middle = BAR_HEIGHT // 2
    assert image.pixel(BAR_WIDTH // 4, middle) != black
    assert all(image.pixel(x, middle) == black for x in range(BAR_WIDTH * 3 // 4, BAR_WIDTH))


def test_play_without_track_stays_play(qtbot: Any) -> None:
    """The Play button keeps its label when no track is loaded."""
    player = AudioPreviewWidget()
    qtbot.addWidget(player)
    player.toggle_play_pause()
    assert player.play_btn.text() == "Play"
