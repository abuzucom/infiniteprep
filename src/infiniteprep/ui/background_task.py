"""Run one job on a worker thread while a modal window shows progress and Cancel."""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Final, Generic, TypeVar

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from infiniteprep.domain.cancellation import (
    CancelCheck,
    OperationCancelledError,
    ProgressCallback,
)
from infiniteprep.ui.accessible_names import announce

ResultT = TypeVar("ResultT")
TaskJob = Callable[[CancelCheck, ProgressCallback], ResultT]

# A job that ends within this time shows no window, so a short job causes no flicker.
SHOW_DELAY_MS: Final[int] = 150
PROGRESS_WINDOW_WIDTH: Final[int] = 420
STARTING_TEXT: Final[str] = "Starting..."
CANCELLING_TEXT: Final[str] = "Stopping after the current file."
FILE_TEMPLATE: Final[str] = "File {number} of {total}:\n{name}"
PROGRESS_BAR_NAME: Final[str] = "Finished files"


class _TaskThread(QThread, Generic[ResultT]):
    """Run the job and keep its result or its error for the calling thread."""

    file_started = Signal(int, int, str)

    def __init__(
        self, job: TaskJob[ResultT], close_connection: Callable[[], object] | None
    ) -> None:
        """Hold the job and the call that closes the database connection of this thread."""
        super().__init__()
        self._job = job
        self._close_connection = close_connection
        self._cancel_requested = threading.Event()
        self.result: ResultT | None = None
        self.error: Exception | None = None

    def request_cancel(self) -> None:
        """Ask the job to stop before its next file."""
        self._cancel_requested.set()

    def is_cancelled(self) -> bool:
        """Return True after a cancel request."""
        return self._cancel_requested.is_set()

    def run(self) -> None:
        """Run the job. An error waits for the calling thread, which raises it again."""
        try:
            self.result = self._run_job()
        except Exception as error:
            self.error = error

    def _run_job(self) -> ResultT:
        """Return the result of the job and close the connection this thread opened."""
        try:
            return self._job(self.is_cancelled, self.file_started.emit)
        finally:
            if self._close_connection is not None:
                self._close_connection()


class TaskProgressDialog(QDialog):
    """Show the current file and a Cancel button until the job ends.

    A cancel request keeps the window open. The job still reads its current file, and
    the modal window blocks a second job until then.
    """

    cancel_requested = Signal()

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        """Build the window with a busy bar. The total is unknown before the first file."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(PROGRESS_WINDOW_WIDTH)
        self._cancelling = False
        self._file_text = ""
        self.message_label = QLabel(STARTING_TEXT, self)
        # The label shows file names, so it stays plain text.
        self.message_label.setTextFormat(Qt.TextFormat.PlainText)
        self.message_label.setWordWrap(True)
        self.progress_bar = QProgressBar(self)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setAccessibleName(PROGRESS_BAR_NAME)
        self.cancel_btn = QPushButton("Cancel", self)
        self.cancel_btn.clicked.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.message_label)
        layout.addWidget(self.progress_bar)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.cancel_btn)
        layout.addLayout(buttons)

    def showEvent(self, event: QShowEvent) -> None:
        """Announce the work, because focus lands on Cancel and not on the message."""
        super().showEvent(event)
        announce(self, self.windowTitle())

    @Slot(int, int, str)
    def show_file(self, number: int, total: int, path: str) -> None:
        """Name the file that starts now and count the finished files."""
        name = Path(path).name or path
        self._file_text = FILE_TEMPLATE.format(number=number, total=total, name=name)
        self.progress_bar.setAccessibleDescription(self._file_text)
        self.progress_bar.setRange(0, total)
        self.progress_bar.setValue(max(0, number - 1))
        self._show_message()

    def _show_message(self) -> None:
        """Show the current file, below the cancel notice after a cancel request."""
        lines = [CANCELLING_TEXT] if self._cancelling else []
        if self._file_text:
            lines.append(self._file_text)
        self.message_label.setText("\n".join(lines) or STARTING_TEXT)

    def reject(self) -> None:
        """Request a cancel once. Escape and the title bar button arrive here too."""
        if self._cancelling:
            return
        self._cancelling = True
        self.cancel_btn.setEnabled(False)
        self._show_message()
        announce(self.message_label, CANCELLING_TEXT)
        self.cancel_requested.emit()

    @Slot()
    def finish(self) -> None:
        """Close the window after the job ended."""
        self.accept()


def run_with_progress(
    parent: QWidget | None,
    title: str,
    job: TaskJob[ResultT],
    close_connection: Callable[[], object] | None = None,
) -> ResultT | None:
    """Run the job on a worker thread and return its result, or None after a cancel.

    The call returns when the job ended. The UI keeps painting and handles events
    meanwhile. An error of the job rises here. close_connection runs on the worker thread
    and closes the database connection that the job opened there.
    """
    thread = _TaskThread(job, close_connection)
    dialog = TaskProgressDialog(title, parent)
    dialog.cancel_requested.connect(thread.request_cancel)
    thread.file_started.connect(dialog.show_file)
    thread.finished.connect(dialog.finish)
    thread.start()
    if not thread.wait(SHOW_DELAY_MS):
        # The finished signal is queued, so the event loop of the window always receives it.
        dialog.exec()
        thread.wait()
    dialog.deleteLater()
    if isinstance(thread.error, OperationCancelledError):
        return None
    if thread.error is not None:
        raise thread.error
    return None if thread.is_cancelled() else thread.result
