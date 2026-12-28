"""Behavioral tests for a job that runs on a worker thread behind a progress window."""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from infiniteprep.domain.cancellation import (
    CancelCheck,
    OperationCancelledError,
    ProgressCallback,
)
from infiniteprep.ui.background_task import (
    CANCELLING_TEXT,
    TaskProgressDialog,
    run_with_progress,
)

TITLE = "Checking files"
# A job gives up after this many seconds. A failed test then leaves no blocked thread.
JOB_TIMEOUT_SEC = 10.0
POLL_SEC = 0.01


def press_cancel() -> None:
    """Press Cancel in the open progress window."""
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, TaskProgressDialog)
    dialog.cancel_btn.click()


def wait_for_cancel(should_cancel: CancelCheck) -> None:
    """Block the worker thread until a cancel request arrives."""
    deadline = time.monotonic() + JOB_TIMEOUT_SEC
    while not should_cancel():
        if time.monotonic() > deadline:
            raise TimeoutError("No cancel request reached the job in time.")
        time.sleep(POLL_SEC)


def test_job_leaves_ui_responsive(qtbot: Any) -> None:
    """The UI thread handles a timer while the job blocks its own thread."""
    ui_ran = threading.Event()
    QTimer.singleShot(0, ui_ran.set)

    def wait_for_ui(_should_cancel: CancelCheck, _progress: ProgressCallback) -> bool:
        return ui_ran.wait(JOB_TIMEOUT_SEC)

    assert run_with_progress(None, TITLE, wait_for_ui) is True


def test_job_runs_off_ui_thread(qtbot: Any) -> None:
    """The job and the connection close both run on the worker thread."""
    closed_on: list[int] = []

    def read_thread(_should_cancel: CancelCheck, _progress: ProgressCallback) -> int:
        return threading.get_ident()

    worker = run_with_progress(
        None, TITLE, read_thread, lambda: closed_on.append(threading.get_ident())
    )

    assert worker != threading.get_ident()
    assert closed_on == [worker]


def test_job_error_reaches_caller(qtbot: Any) -> None:
    """An error of the job rises on the calling thread with its own type."""

    def fail(_should_cancel: CancelCheck, _progress: ProgressCallback) -> None:
        raise LookupError("no reader")

    with pytest.raises(LookupError, match="no reader"):
        run_with_progress(None, TITLE, fail)


def test_cancel_stops_running_job(qtbot: Any) -> None:
    """Cancel reaches the job, and the caller gets no result."""
    QTimer.singleShot(0, press_cancel)

    def run_until_cancel(should_cancel: CancelCheck, _progress: ProgressCallback) -> str:
        wait_for_cancel(should_cancel)
        raise OperationCancelledError

    assert run_with_progress(None, TITLE, run_until_cancel) is None


def test_late_cancel_drops_result(qtbot: Any) -> None:
    """A job that finishes its last file after Cancel still counts as canceled."""
    QTimer.singleShot(0, press_cancel)

    def finish_after_cancel(should_cancel: CancelCheck, _progress: ProgressCallback) -> str:
        wait_for_cancel(should_cancel)
        return "finished"

    assert run_with_progress(None, TITLE, finish_after_cancel) is None


def test_window_waits_after_cancel(qtbot: Any) -> None:
    """Closing the window requests one cancel and keeps the window until the job ends."""
    dialog = TaskProgressDialog(TITLE)
    qtbot.addWidget(dialog)
    requests: list[bool] = []
    dialog.cancel_requested.connect(lambda: requests.append(True))
    dialog.show()

    dialog.close()
    dialog.reject()
    dialog.show_file(2, 3, "/music/b.wav")

    assert requests == [True]
    assert dialog.isVisible()
    assert dialog.message_label.text() == f"{CANCELLING_TEXT}\nFile 2 of 3:\nb.wav"
    dialog.finish()
    assert not dialog.isVisible()


def test_window_shows_current_file(qtbot: Any) -> None:
    """The window names the current file and counts the finished files."""
    dialog = TaskProgressDialog(TITLE)
    qtbot.addWidget(dialog)

    dialog.show_file(2, 3, "/music/b.wav")

    assert dialog.message_label.text() == "File 2 of 3:\nb.wav"
    assert (dialog.progress_bar.value(), dialog.progress_bar.maximum()) == (1, 3)
