"""The playhead ignores an old position that the player reports after a waveform seek."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from pytestqt.qtbot import QtBot

from infiniteprep.config.settings import SettingsManager
from infiniteprep.ui.audio_player import MS_PER_SECOND, AudioPreviewWidget
from tests.fixtures.audio_factory import create_wav_fixture

TRACK_SECONDS = 30.0
WINDOW_WIDTH = 640
WINDOW_HEIGHT = 180
OUTPUT_VOLUME = 0.6
CLICK_FRACTION = 0.75
OLD_POSITION_MS = 5_000
LATER_POSITION_MS = 12_000

PlayingPreview = tuple[AudioPreviewWidget, QMediaPlayer, QAudioOutput]


@pytest.fixture
def playing_preview(qtbot: QtBot, tmp_path: Path) -> Iterator[PlayingPreview]:
    """Play a muted track in a preview widget."""
    widget = AudioPreviewWidget(
        enable_multimedia_backend=True, settings_manager=SettingsManager(tmp_path / "settings.json")
    )
    qtbot.addWidget(widget)
    widget.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
    widget.show()
    player, output = widget.player, widget.audio_output
    assert player is not None and output is not None
    output.setMuted(True)
    output.setVolume(OUTPUT_VOLUME)
    widget.load_file(create_wav_fixture(tmp_path / "track.wav", duration_sec=TRACK_SECONDS))
    qtbot.waitUntil(player.isSeekable)
    widget.start_playback()
    qtbot.waitUntil(lambda: widget.is_playing)
    yield widget, player, output
    widget.stop_playback()


def click_waveform(qtbot: QtBot, widget: AudioPreviewWidget) -> int:
    """Click the waveform and return the requested position in milliseconds."""
    canvas = widget.waveform_bar
    point = QPoint(int(canvas.width() * CLICK_FRACTION), canvas.height() // 2)
    qtbot.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    return int(point.x() / canvas.width() * widget.duration_sec * MS_PER_SECOND)


def test_late_report_keeps_playhead(qtbot: QtBot, playing_preview: PlayingPreview) -> None:
    """An old position right after the seek leaves the playhead at the target."""
    widget, player, _output = playing_preview
    shown_ms: list[int] = []

    def report_old_position(position_ms: int) -> None:
        """Repeat the macOS report order: the target first, then the old position."""
        if position_ms != target_ms or shown_ms:
            return
        shown_ms.append(int(widget.current_position_sec * MS_PER_SECOND))
        player.positionChanged.emit(OLD_POSITION_MS)
        shown_ms.append(int(widget.current_position_sec * MS_PER_SECOND))

    target_ms = click_waveform(qtbot, widget)
    player.positionChanged.connect(report_old_position)

    qtbot.waitUntil(lambda: len(shown_ms) == 2)
    assert shown_ms == [target_ms, target_ms]


def test_reports_resume_after_seek(qtbot: QtBot, playing_preview: PlayingPreview) -> None:
    """The playhead follows every report again once the seek is over."""
    widget, player, output = playing_preview
    target_ms = click_waveform(qtbot, widget)
    reported: list[int] = []
    player.positionChanged.connect(reported.append)
    qtbot.waitUntil(lambda: target_ms in reported)
    qtbot.waitUntil(lambda: output.volume() == pytest.approx(OUTPUT_VOLUME))

    player.positionChanged.emit(LATER_POSITION_MS)

    assert widget.current_position_sec == pytest.approx(LATER_POSITION_MS / MS_PER_SECOND)
