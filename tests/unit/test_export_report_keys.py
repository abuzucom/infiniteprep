"""The export report dialog works from the keyboard alone."""

from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import QRect, Qt
from PySide6.QtGui import QScreen
from PySide6.QtWidgets import QApplication, QWidget

from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping
from infiniteprep.services.export.report import DestinationReport, ExportStatus, TrackReport
from infiniteprep.ui.export_report_dialog import ExportReportDialog

KEY = ExporterKey("fake-exporter", "1.0", "fake-profile")
RED = ValueMapping("hot_cue_color", "Color 9", "Red")
BLUE = ValueMapping("hot_cue_color", "Color 1", "Blue")


def open_dialog(
    qtbot: Any,
    approvals: list[tuple[ValueMapping, ...]],
    matches: tuple[ValueMapping, ...] = (RED,),
) -> ExportReportDialog:
    """Show a report of one track with its open matches."""
    track = TrackReport("1", "/a.wav", ExportStatus.EXPORTED_WITH_OMISSIONS, unapproved=matches)
    dialog = ExportReportDialog(
        DestinationReport(KEY, "Fake DJ", (track,)),
        lambda _key, mappings: approvals.append(mappings),
    )
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.activateWindow()
    qtbot.waitUntil(dialog.isActiveWindow)
    return dialog


def test_tab_reaches_each_control(qtbot: Any) -> None:
    """Tab visits both tables, the match list, and every button that is on."""
    dialog = open_dialog(qtbot, [])
    controls: list[QWidget] = [
        dialog.track_table,
        dialog.detail_table,
        dialog.match_list,
        dialog.check_all_btn,
        dialog.close_btn,
    ]
    dialog.track_table.setFocus()

    for control in controls:
        assert QApplication.focusWidget() is control
        qtbot.keyClick(control, Qt.Key.Key_Tab)


def test_keys_approve_a_match(qtbot: Any) -> None:
    """Space checks a match and presses Approve. Escape closes the dialog."""
    approvals: list[tuple[ValueMapping, ...]] = []
    dialog = open_dialog(qtbot, approvals)
    dialog.match_list.setFocus()
    dialog.match_list.setCurrentRow(0)

    qtbot.keyClick(dialog.match_list, Qt.Key.Key_Space)
    dialog.approve_btn.setFocus()
    qtbot.keyClick(dialog.approve_btn, Qt.Key.Key_Space)

    assert approvals == [(RED,)]
    qtbot.keyClick(dialog, Qt.Key.Key_Escape)
    assert not dialog.isVisible()


def test_enter_keeps_checked_matches(qtbot: Any) -> None:
    """Enter in the match list never closes the report, so a check mark stays."""
    dialog = open_dialog(qtbot, [])
    dialog.match_list.setFocus()
    dialog.match_list.item(0).setCheckState(Qt.CheckState.Checked)

    qtbot.keyClick(dialog.match_list, Qt.Key.Key_Return)

    assert dialog.isVisible()
    assert dialog.match_list.item(0).checkState() == Qt.CheckState.Checked


def test_focus_returns_to_matches(qtbot: Any) -> None:
    """After an approval the focus goes to the matches that still wait, then to Close."""
    dialog = open_dialog(qtbot, [], matches=(RED, BLUE))

    for expected in (dialog.match_list, dialog.close_btn):
        dialog.match_list.item(0).setCheckState(Qt.CheckState.Checked)
        dialog.approve_btn.setFocus()
        qtbot.keyClick(dialog.approve_btn, Qt.Key.Key_Space)
        assert QApplication.focusWidget() is expected


def test_dialog_fits_small_screen(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The report never opens larger than the free area of the screen."""
    small_area = QRect(0, 0, 911, 480)
    monkeypatch.setattr(QScreen, "availableGeometry", lambda _screen: small_area)

    dialog = open_dialog(qtbot, [])

    assert dialog.width() <= small_area.width()
    assert dialog.height() <= small_area.height()
