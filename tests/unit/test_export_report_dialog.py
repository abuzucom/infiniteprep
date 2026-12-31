"""The export report dialog shows each omission and takes approvals (D100, D102, D168)."""

from __future__ import annotations

import sqlite3
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidget

from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping
from infiniteprep.services.export.preparation import Omission, OmissionReason
from infiniteprep.services.export.report import DestinationReport, ExportStatus, TrackReport
from infiniteprep.ui import export_report_dialog
from infiniteprep.ui.export_report_dialog import ExportReportDialog
from infiniteprep.ui.export_report_model import (
    APPROVE_FAILED_TEXT,
    APPROVED_TEXT,
    REASON_TEXTS,
    STATUS_LABELS,
    UNSURE_GRID_TEXT,
)

KEY = ExporterKey("fake-exporter", "1.0", "fake-profile")
RED = ValueMapping("hot_cue_color", "Color 9", "Red")
BLUE = ValueMapping("hot_cue_color", "Color 1", "Blue")
MARKUP_NAME = "<b>Intro</b>"


def color_omission(mapping: ValueMapping) -> Omission:
    """Return the omission of a color that waits for an approval."""
    return Omission(mapping.field_name, OmissionReason.NEEDS_APPROVAL, mapping.source_value)


FULL_TRACK = TrackReport(
    "1",
    "/music/one.wav",
    ExportStatus.EXPORTED_WITH_OMISSIONS,
    audio_exported=True,
    omissions=(
        Omission("cue", OmissionReason.UNSUPPORTED, MARKUP_NAME),
        color_omission(RED),
    ),
    approximations=(ValueMapping("key", "Ebm", "D#m"),),
    unapproved=(RED,),
    unsure_grid="8 beats, 4 per bar",
)
FAILED_TRACK = TrackReport(
    "2",
    "/music/two.wav",
    ExportStatus.FAILED,
    omissions=(color_omission(RED), color_omission(BLUE)),
    unapproved=(RED, BLUE),
    message="The drive is full.",
)
CLEAN_TRACK = TrackReport("3", "/music/three.wav", ExportStatus.EXPORTED, audio_exported=True)
REPORT = DestinationReport(KEY, "Fake DJ", (FULL_TRACK, FAILED_TRACK, CLEAN_TRACK))


class ApprovalRecorder:
    """Keep each approval call, or fail it."""

    def __init__(self, *, fails: bool = False) -> None:
        """Choose whether the library write fails."""
        self.fails = fails
        self.calls: list[tuple[ExporterKey, tuple[ValueMapping, ...]]] = []

    def __call__(self, key: ExporterKey, mappings: tuple[ValueMapping, ...]) -> None:
        """Record the call."""
        self.calls.append((key, tuple(mappings)))
        if self.fails:
            raise sqlite3.OperationalError("database is locked")


def open_dialog(
    qtbot: Any, report: DestinationReport = REPORT, approve: ApprovalRecorder | None = None
) -> ExportReportDialog:
    """Open the dialog over a fixed report."""
    dialog = ExportReportDialog(report, approve or ApprovalRecorder())
    qtbot.addWidget(dialog)
    return dialog


def table_texts(table: QTableWidget) -> list[tuple[str, ...]]:
    """Return the text of every row of a table."""
    return [
        tuple(table.item(row, column).text() for column in range(table.columnCount()))
        for row in range(table.rowCount())
    ]


def test_table_shows_track_states(qtbot: Any) -> None:
    """Each track shows its file name, status, and audio state."""
    dialog = open_dialog(qtbot)

    assert table_texts(dialog.track_table) == [
        ("one.wav", "Exported with omissions", "Exported"),
        ("two.wav", "Failed", "Not exported"),
        ("three.wav", "Exported", "Exported"),
    ]
    assert dialog.summary_label.text() == (
        "Fake DJ: 1 exported, 1 exported with omissions, 1 failed"
    )


def test_details_list_source_values(qtbot: Any) -> None:
    """The first track shows each value, its reason, its match, and its unsure grid."""
    dialog = open_dialog(qtbot)

    assert table_texts(dialog.detail_table) == [
        ("Cue", MARKUP_NAME, "Left out. Fake DJ has no place for it."),
        ("Hot cue color", "Color 9", "Left out until you approve the closest match: Red"),
        ("Key", "Ebm", "Uses the closest match you approved: D#m"),
        ("Beat grid", "8 beats, 4 per bar", UNSURE_GRID_TEXT),
    ]


def test_failed_track_shows_reason(qtbot: Any) -> None:
    """The message of a failed track shows as plain text above its values."""
    dialog = open_dialog(qtbot)

    dialog.track_table.selectRow(1)

    assert dialog.message_label.text() == "The drive is full."
    assert dialog.message_label.textFormat() is Qt.TextFormat.PlainText
    dialog.track_table.selectRow(2)
    assert dialog.detail_table.rowCount() == 0
    assert dialog.message_label.text() == "Nothing was left out of this track."


def test_checked_match_is_approved(qtbot: Any) -> None:
    """Only a checked match reaches the approval, and its row then leaves the list."""
    approve = ApprovalRecorder()
    dialog = open_dialog(qtbot, approve=approve)
    texts = [dialog.match_list.item(row).text() for row in range(dialog.match_list.count())]
    assert texts == [
        "Hot cue color: Color 9 becomes Red (2 tracks)",
        "Hot cue color: Color 1 becomes Blue (1 track)",
    ]
    assert not dialog.approve_btn.isEnabled()

    dialog.match_list.item(0).setCheckState(Qt.CheckState.Checked)
    dialog.approve_btn.click()

    assert approve.calls == [(KEY, (RED,))]
    assert dialog.match_list.count() == 1
    assert dialog.approval_label.text() == APPROVED_TEXT
    assert not dialog.approve_btn.isEnabled()


def test_check_all_approves_everything(qtbot: Any) -> None:
    """One button checks each match, and the approval clears the list."""
    approve = ApprovalRecorder()
    dialog = open_dialog(qtbot, approve=approve)

    dialog.check_all_btn.click()
    dialog.approve_btn.click()

    assert approve.calls == [(KEY, (RED, BLUE))]
    assert dialog.match_list.count() == 0
    assert not dialog.check_all_btn.isEnabled()


def test_failed_approval_keeps_match(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failed library write keeps the row checked for another try and says so."""
    spoken: list[str] = []
    monkeypatch.setattr(export_report_dialog, "announce", lambda _widget, text: spoken.append(text))
    dialog = open_dialog(qtbot, approve=ApprovalRecorder(fails=True))

    dialog.check_all_btn.click()
    dialog.approve_btn.click()

    assert dialog.match_list.count() == 2
    assert dialog.approve_btn.isEnabled()
    assert dialog.approval_label.text() == APPROVE_FAILED_TEXT
    assert spoken == [APPROVE_FAILED_TEXT]


def test_match_section_hides_when_empty(qtbot: Any) -> None:
    """A report without open matches shows no approval controls."""
    dialog = open_dialog(qtbot, DestinationReport(KEY, "Fake DJ", (CLEAN_TRACK,)))

    assert dialog.match_section.isHidden()


def test_empty_report_opens(qtbot: Any) -> None:
    """A report without tracks opens and says so."""
    dialog = open_dialog(qtbot, DestinationReport(KEY, "Fake DJ", ()))

    assert dialog.summary_label.text() == "Fake DJ: no tracks"
    assert dialog.track_table.rowCount() == 0


def test_every_state_has_text() -> None:
    """A new status or reason cannot ship without its text."""
    assert set(STATUS_LABELS) == set(ExportStatus)
    assert set(REASON_TEXTS) == set(OmissionReason) - {OmissionReason.NEEDS_APPROVAL}


def test_controls_have_accessible_names(qtbot: Any) -> None:
    """A screen reader can name both tables and the list."""
    dialog = open_dialog(qtbot)

    for widget in (dialog.track_table, dialog.detail_table, dialog.match_list):
        assert widget.accessibleName()
