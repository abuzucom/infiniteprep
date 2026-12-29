"""Repeat waveform seeks and stops until a deadline, and report each finished cycle.

The parent process watches the heartbeat file. A frozen cycle writes no heartbeat, and the
fault handler prints the Python stacks to the output of this process.
"""

from __future__ import annotations

import faulthandler
import sys
import time
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from infiniteprep.config.settings import SettingsManager
from infiniteprep.ui.audio_player import AudioPreviewWidget
from tests.fixtures.audio_factory import create_wav_fixture

TRACK_SECONDS = 30.0
WINDOW_WIDTH = 640
WINDOW_HEIGHT = 180
OUTPUT_VOLUME = 0.6
CLICK_FRACTION = 0.75
POLL_MS = 10
WAIT_LIMIT_SEC = 5.0
# The stacks must land in the output before the parent process ends a frozen probe.
STACK_DUMP_SEC = 25.0


def run_event_loop(duration_ms: int) -> None:
    """Handle events for a short time with new Qt objects, as pytest-qt does."""
    loop = QEventLoop()
    timer = QTimer(loop)
    timer.setSingleShot(True)
    timer.timeout.connect(loop.quit)
    timer.start(duration_ms)
    loop.exec()


def wait_until(is_ready: Callable[[], bool]) -> None:
    """Handle events until the condition holds, or fail after the limit."""
    deadline = time.monotonic() + WAIT_LIMIT_SEC
    while not is_ready():
        if time.monotonic() > deadline:
            raise TimeoutError("The player did not reach the expected state in time.")
        run_event_loop(POLL_MS)


def run_cycle(track: Path, settings_path: Path, *, stop_during_fade: bool) -> None:
    """Play a muted track, click the waveform, and stop during or after the fade."""
    widget = AudioPreviewWidget(
        enable_multimedia_backend=True, settings_manager=SettingsManager(settings_path)
    )
    widget.resize(WINDOW_WIDTH, WINDOW_HEIGHT)
    widget.show()
    player, output = widget.player, widget.audio_output
    assert player is not None and output is not None
    output.setMuted(True)
    output.setVolume(OUTPUT_VOLUME)
    widget.load_file(track)
    wait_until(player.isSeekable)
    widget.start_playback()
    wait_until(lambda: widget.is_playing)

    canvas = widget.waveform_bar
    point = QPoint(int(canvas.width() * CLICK_FRACTION), canvas.height() // 2)
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    wait_until(lambda: output.volume() < OUTPUT_VOLUME / 2)
    if not stop_during_fade:
        wait_until(lambda: output.volume() > OUTPUT_VOLUME * 0.99)
    widget.stop_playback()
    run_event_loop(POLL_MS)
    widget.close()
    widget.deleteLater()


def main() -> None:
    """Run cycles until the deadline and add one heartbeat line per finished cycle."""
    work_dir = Path(sys.argv[1])
    deadline = time.monotonic() + float(sys.argv[2])
    application = QApplication([])
    track = create_wav_fixture(work_dir / "track.wav", duration_sec=TRACK_SECONDS)
    cycle = 0
    with (work_dir / "heartbeat.txt").open("w", encoding="utf-8") as heartbeat:
        while time.monotonic() < deadline:
            faulthandler.dump_traceback_later(STACK_DUMP_SEC)
            run_cycle(track, work_dir / "settings.json", stop_during_fade=cycle % 2 == 0)
            cycle += 1
            heartbeat.write(f"{cycle}\n")
            heartbeat.flush()
    faulthandler.cancel_dump_traceback_later()
    application.quit()


if __name__ == "__main__":
    main()
