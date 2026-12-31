"""The export report names each track, wraps long text, and speaks a track change (D100)."""

from __future__ import annotations

from pathlib import PurePath
from typing import Any

import pytest

from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping
from infiniteprep.services.export.preparation import Omission, OmissionReason
from infiniteprep.services.export.report import DestinationReport, ExportStatus, TrackReport
from infiniteprep.ui import export_report_dialog
from infiniteprep.ui.export_report_dialog import MAX_COLUMN_WIDTH, ExportReportDialog
from infiniteprep.ui.export_report_model import APPROVE_FAILED_TEXT, detail_rows

KEY = ExporterKey("fake-exporter", "1.0", "fake-profile")
RED = ValueMapping("hot_cue_color", "Color 9", "Red")
LONG_NAME = "A very long cue name " * 30


def make_track(path: str, **values: Any) -> TrackReport:
    """Return the report of one track."""
    return TrackReport(path, path, ExportStatus.EXPORTED_WITH_OMISSIONS, **values)


def open_dialog(qtbot: Any, *tracks: TrackReport) -> ExportReportDialog:
    """Show the dialog over fixed tracks."""
    report = DestinationReport(KEY, "Fake DJ", tracks)
    dialog = ExportReportDialog(report, lambda _key, _mappings: None)
    qtbot.addWidget(dialog)
    dialog.show()
    return dialog


def test_repeated_name_shows_folder(qtbot: Any) -> None:
    """Two files with one name show their folders. A single name stays short."""
    dialog = open_dialog(
        qtbot,
        make_track("/music/a/Intro.wav"),
        make_track("/music/b/Intro.wav"),
        make_track("/music/b/Outro.wav"),
    )

    names = [dialog.track_table.item(row, 0).text() for row in range(3)]
    first, second = PurePath("/music/a"), PurePath("/music/b")
    assert names == [f"Intro.wav ({first})", f"Intro.wav ({second})", "Outro.wav"]


def test_details_name_the_file(qtbot: Any) -> None:
    """The right side states the path of the chosen track."""
    dialog = open_dialog(qtbot, make_track("/music/a.wav"), make_track("/music/b.wav"))
    assert dialog.path_label.text() == "/music/a.wav"

    dialog.track_table.selectRow(1)

    assert dialog.path_label.text() == "/music/b.wav"


def test_track_message_is_spoken(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A screen reader hears the message of the newly chosen track."""
    dialog = open_dialog(
        qtbot, make_track("/a.wav"), make_track("/b.wav", message="The drive is full.")
    )
    spoken: list[str] = []
    monkeypatch.setattr(export_report_dialog, "announce", lambda _widget, text: spoken.append(text))

    dialog.track_table.selectRow(1)

    assert spoken == ["The drive is full."]


def test_long_value_wraps(qtbot: Any) -> None:
    """A long name grows its row in place of its column."""
    long_cue = Omission("cue", OmissionReason.UNSUPPORTED, LONG_NAME)
    short_cue = Omission("cue", OmissionReason.UNSUPPORTED, "Intro")
    dialog = open_dialog(qtbot, make_track("/a.wav", omissions=(long_cue, short_cue)))

    table = dialog.detail_table
    assert table.columnWidth(1) <= MAX_COLUMN_WIDTH
    assert table.rowHeight(0) > table.rowHeight(1)


def test_approval_states_its_reach(qtbot: Any) -> None:
    """The section says that an approval covers more than the listed tracks."""
    dialog = open_dialog(qtbot, make_track("/a.wav", unapproved=(RED,)))

    assert dialog.reach_label.text() == (
        "An approval covers every track, in this and later exports to Fake DJ. "
        "An update of the exporter asks again."
    )


def test_missing_match_has_text() -> None:
    """An omission without a listed match names no approval that the DJ cannot give."""
    omission = Omission("hot_cue_color", OmissionReason.NEEDS_APPROVAL, "Color 9")

    rows = detail_rows(make_track("/a.wav", omissions=(omission,)), "Fake DJ")

    assert rows == [("Hot cue color", "Color 9", "Left out. Fake DJ has no exact match for it.")]


def test_approval_updates_details(qtbot: Any) -> None:
    """An approved match no longer asks for an approval in the chosen track."""
    omission = Omission("hot_cue_color", OmissionReason.NEEDS_APPROVAL, "Color 9")
    dialog = open_dialog(qtbot, make_track("/a.wav", omissions=(omission,), unapproved=(RED,)))

    dialog.check_all_btn.click()
    dialog.approve_btn.click()

    assert dialog.detail_table.item(0, 2).text() == "Approved. Export again to use Red."


def test_busy_library_keeps_match(qtbot: Any) -> None:
    """An open library batch refuses the approval, and the dialog says so."""

    def refuse(_key: ExporterKey, _mappings: tuple[ValueMapping, ...]) -> None:
        raise RuntimeError("A repository batch is already open on this thread.")

    report = DestinationReport(KEY, "Fake DJ", (make_track("/a.wav", unapproved=(RED,)),))
    dialog = ExportReportDialog(report, refuse)
    qtbot.addWidget(dialog)

    dialog.check_all_btn.click()
    dialog.approve_btn.click()

    assert dialog.approval_label.text() == APPROVE_FAILED_TEXT
    assert dialog.match_list.count() == 1


def test_listed_values_are_spoken(qtbot: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A screen reader hears the first track on opening, and the value count of each track."""
    spoken: list[str] = []
    monkeypatch.setattr(export_report_dialog, "announce", lambda _widget, text: spoken.append(text))
    cue = Omission("cue", OmissionReason.UNSUPPORTED, "Intro")
    dialog = open_dialog(
        qtbot, make_track("/a.wav", omissions=(cue,)), make_track("/b.wav", omissions=(cue, cue))
    )
    assert spoken == ["1 value listed"]

    dialog.track_table.selectRow(1)
    dialog.hide()
    dialog.show()

    assert spoken == ["1 value listed", "2 values listed"]


def test_approve_hint_is_visible(qtbot: Any) -> None:
    """The section says how to turn the disabled button on."""
    dialog = open_dialog(qtbot, make_track("/a.wav", unapproved=(RED,)))

    assert not dialog.approve_btn.isEnabled()
    assert dialog.approval_label.text() == "Check a match to approve it."
