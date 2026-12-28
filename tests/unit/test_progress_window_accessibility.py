"""The progress window tells a screen reader about its start, its file, and a cancel."""

from __future__ import annotations

from typing import Any

import pytest

from infiniteprep.ui import accessible_names as accessible_names_module
from infiniteprep.ui.background_task import CANCELLING_TEXT, TaskProgressDialog

TITLE = "Checking files"


@pytest.fixture
def announcements(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Record every announcement message instead of sending it to the platform."""
    spoken: list[str] = []

    def record_announcement(event: Any) -> None:
        """Keep the message text of one accessibility announcement."""
        spoken.append(event.message())

    monkeypatch.setattr(
        accessible_names_module.QAccessible, "updateAccessibility", record_announcement
    )
    return spoken


@pytest.fixture
def dialog(qtbot: Any) -> TaskProgressDialog:
    """Return a progress window that is not open yet."""
    window = TaskProgressDialog(TITLE)
    qtbot.addWidget(window)
    return window


def test_window_announces_start(dialog: TaskProgressDialog, announcements: list[str]) -> None:
    """Opening the window announces the work once."""
    dialog.show()

    assert announcements == [TITLE]


def test_window_announces_cancel(dialog: TaskProgressDialog, announcements: list[str]) -> None:
    """Cancel announces that the work stops, and a second request stays silent."""
    dialog.show()
    announcements.clear()

    dialog.cancel_btn.click()
    dialog.reject()

    assert announcements == [CANCELLING_TEXT]


def test_cancel_keeps_current_file(dialog: TaskProgressDialog) -> None:
    """The window still names the file that the job reads after a cancel."""
    dialog.show_file(1, 3, "/music/a.wav")

    dialog.reject()

    assert dialog.message_label.text() == f"{CANCELLING_TEXT}\nFile 1 of 3:\na.wav"


def test_bar_describes_current_file(dialog: TaskProgressDialog) -> None:
    """The bar has a name of its own and describes the current file."""
    dialog.show_file(2, 3, "/music/b.wav")

    assert dialog.progress_bar.accessibleName() == "Finished files"
    assert dialog.progress_bar.accessibleDescription() == "File 2 of 3:\nb.wav"
