"""The cue strip works in the main window and with the real player."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QDir, QPoint, QRect
from PySide6.QtWidgets import QApplication, QPushButton
from pytestqt.qtbot import QtBot
from qt_material.resources import generate

from infiniteprep.config.settings import TEXT_SIZE_LARGE, TEXT_SIZE_STANDARD
from infiniteprep.domain.enums import ApprovalOrigin, CueKind, FieldName
from infiniteprep.domain.models import ApprovedField, CuePoint, CueSet
from infiniteprep.services.job_orchestrator import BatchKind
from infiniteprep.ui import detail_panel as detail_panel_module
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui.theme import DEFAULT_DARK_THEME, apply_application_theme
from tests.fixtures.batch_jobs import GatedJobs
from tests.fixtures.cue_strip import SAVED_A, build_cue_strip, select_cue
from tests.fixtures.memory_settings import MemorySettingsManager
from tests.unit.test_ui2_main_window_shell import build_window

CUE = CuePoint(id="cue", position_seconds=0.25)


def test_play_starts_at_cue(qtbot: QtBot, tmp_path: Path) -> None:
    """Play from cue starts a stopped player at the cue, not at the track start."""
    strip, player, _repository = build_cue_strip(qtbot, tmp_path, enable_multimedia_backend=True)
    assert player.player is not None and player.audio_output is not None
    player.audio_output.setMuted(True)
    qtbot.waitUntil(player.player.isSeekable)
    select_cue(strip, SAVED_A.id)
    strip.play_button.click()
    try:
        qtbot.waitUntil(lambda: player.is_playing)
        start_ms = int(SAVED_A.position_seconds * 1000)
        qtbot.waitUntil(lambda: player.player.position() > start_ms)
        assert player.player.position() < start_ms + 3000
    finally:
        player.stop_playback()


@pytest.mark.parametrize(("width", "height"), [(960, 600), (1920, 1080), (2560, 1440)])
def test_open_strip_fits_deck(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, width: int, height: int
) -> None:
    """The deck grows by the strip. The waveform keeps its height, and each button fits."""
    manager = MemorySettingsManager()
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: manager)
    monkeypatch.setattr(detail_panel_module, "SettingsManager", lambda: manager)
    window, repository = build_window(qtbot, tmp_path, ("one.wav", "two.wav"))
    file_ids = [asset.id for asset in repository.list_files()]
    repository.replace_cues(file_ids[0], CueSet((CUE,)))
    window.show()
    window.resize(width, height)
    panel = window.detail_panel
    player, strip = panel.audio_player, window.cue_review
    panel.load_track_paused(file_ids[0])
    qtbot.waitUntil(lambda: player.width() > width - 40)
    closed_deck, closed_waveform = player.height(), player.waveform_bar.height()

    player.cue_review_button.click()
    qtbot.waitUntil(lambda: strip.isVisible() and player.height() > closed_deck)
    qtbot.waitUntil(lambda: player.waveform_bar.height() >= closed_waveform)
    assert window.width() == width
    assert strip.cues == CueSet((CUE,))
    for button in (strip.delete_button, strip.discard_button, player.cue_review_button):
        bounds = QRect(button.mapTo(player, QPoint()), button.size())
        assert player.rect().contains(bounds)
        assert button.width() >= button.sizeHint().width()

    panel.load_track_paused(file_ids[1])
    assert strip.cues == CueSet()
    player.cue_review_button.click()
    qtbot.waitUntil(lambda: player.height() == closed_deck)


def test_running_batch_locks_strip(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The cue edits wait for an idle queue, as the field edits do (D387)."""
    manager = MemorySettingsManager()
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: manager)
    monkeypatch.setattr(detail_panel_module, "SettingsManager", lambda: manager)
    window, repository = build_window(qtbot, tmp_path, ("one.wav",))
    window.detail_panel.load_track_paused(repository.list_files()[0].id)
    strip = window.cue_review
    assert strip.add_button.isEnabled()
    jobs = GatedJobs()
    try:
        window.queue_batch(BatchKind.ANALYZE, "Analyze tracks", jobs.make("analyze"))
        qtbot.waitUntil(lambda: not strip.add_button.isEnabled())
    finally:
        jobs.gate.set()
    qtbot.waitUntil(strip.add_button.isEnabled)


@pytest.fixture
def themed_app(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[QApplication]:
    """Let a test apply the real theme, and return the application to its first look."""
    monkeypatch.setattr(generate, "RESOURCES_PATH", str(tmp_path / "theme-assets"))
    paths = {prefix: QDir.searchPaths(prefix) for prefix in ("icon", "qt_material")}
    stylesheet, palette, style = qapp.styleSheet(), qapp.palette(), qapp.style().name()
    try:
        yield qapp
    finally:
        for prefix, directories in paths.items():
            QDir.setSearchPaths(prefix, directories)
        qapp.setStyle(style)
        qapp.setPalette(palette)
        qapp.setStyleSheet(stylesheet)


@pytest.mark.parametrize(
    ("text_size", "width", "height"),
    [(TEXT_SIZE_STANDARD, 960, 600), (TEXT_SIZE_LARGE, 1280, 800)],
)
def test_themed_strip_shows_labels(
    qtbot: QtBot,
    themed_app: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    text_size: str,
    width: int,
    height: int,
) -> None:
    """No label is cut in the real theme, at the smallest window and with large text."""
    manager = MemorySettingsManager()
    manager.settings.text_size = text_size
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: manager)
    monkeypatch.setattr(detail_panel_module, "SettingsManager", lambda: manager)
    assert apply_application_theme(themed_app, DEFAULT_DARK_THEME, text_size).applied
    window, repository = build_window(qtbot, tmp_path, ("one.wav",))
    file_id = repository.list_files()[0].id
    hot = CuePoint(id="hot", position_seconds=0.25, kind=CueKind.HOT, slot=0)
    repository.replace_cues(file_id, CueSet(candidates=(hot,)))
    window.show()
    window.reload_settings()
    window.resize(width, height)
    player, strip = window.detail_panel.audio_player, window.cue_review
    window.detail_panel.load_track_paused(file_id)
    player.cue_review_button.click()
    qtbot.waitUntil(lambda: strip.isVisible() and strip.width() > width - 40)
    assert window.width() == width
    assert strip.kind_button.text() == "Make memory cue"
    for button in (*strip.findChildren(QPushButton), player.cue_review_button):
        qtbot.waitUntil(lambda button=button: button.width() >= button.sizeHint().width())
    assert strip.cue_list.width() >= strip.cue_list.minimumSizeHint().width()


def test_approved_bpm_enables_nudge(
    qtbot: QtBot, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A BPM that arrives for the loaded track turns the beat buttons on and keeps the cue."""
    manager = MemorySettingsManager()
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: manager)
    monkeypatch.setattr(detail_panel_module, "SettingsManager", lambda: manager)
    window, repository = build_window(qtbot, tmp_path, ("one.wav",))
    file_id = repository.list_files()[0].id
    repository.remove_approved_field(file_id, FieldName.BPM.value)
    later = CuePoint(id="later", position_seconds=0.4)
    repository.replace_cues(file_id, CueSet((CUE, later)))
    window.detail_panel.load_track_paused(file_id)
    select_cue(window.cue_review, later.id)
    assert not window.cue_review.later_button.isEnabled()

    repository.upsert_approved_field(
        ApprovedField(
            file_id,
            FieldName.BPM.value,
            "120",
            ApprovalOrigin.USER_EDITED,
            "2026-12-31T00:00:00+00:00",
        )
    )
    window.detail_panel.select_file_asset(file_id)
    assert window.cue_review.later_button.isEnabled()
    assert window.cue_review.cue_list.currentData() == later.id
