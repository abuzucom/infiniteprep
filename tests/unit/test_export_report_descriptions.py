"""The export report describes its parts to a screen reader and shows long text in full (#148)."""

from __future__ import annotations

from typing import Any

from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping
from infiniteprep.services.export.preparation import Omission, OmissionReason
from infiniteprep.services.export.report import DestinationReport, ExportStatus, TrackReport
from infiniteprep.ui.export_report_dialog import ExportReportDialog
from infiniteprep.ui.export_report_model import spoken_summary, track_message

KEY = ExporterKey("fake-exporter", "1.0", "fake-profile")
RED = ValueMapping("hot_cue_color", "Color 9", "Red")
MARKUP_NAME = "<b>Intro</b>" + "x" * 300


def make_track(path: str) -> TrackReport:
    """Return a track with a long cue name and an open match."""
    cue = Omission("cue", OmissionReason.UNSUPPORTED, MARKUP_NAME)
    return TrackReport(
        path, path, ExportStatus.EXPORTED_WITH_OMISSIONS, omissions=(cue,), unapproved=(RED,)
    )


def open_dialog(qtbot: Any) -> ExportReportDialog:
    """Open the dialog over two tracks."""
    report = DestinationReport(KEY, "Fake DJ", (make_track("/music/a.wav"), make_track("/b.wav")))
    dialog = ExportReportDialog(report, lambda _key, _mappings: None)
    qtbot.addWidget(dialog)
    return dialog


def test_dialog_describes_its_summary(qtbot: Any) -> None:
    """A screen reader hears the destination and the counts on opening."""
    dialog = open_dialog(qtbot)

    assert dialog.accessibleDescription() == dialog.summary_label.text()
    assert "Fake DJ" in dialog.accessibleDescription()


def test_details_describe_their_file(qtbot: Any) -> None:
    """The value table names the file that its values belong to."""
    dialog = open_dialog(qtbot)
    assert dialog.detail_table.accessibleDescription() == "/music/a.wav"

    dialog.track_table.selectRow(1)

    assert dialog.detail_table.accessibleDescription() == "/b.wav"


def test_approval_controls_are_described(qtbot: Any) -> None:
    """The match list states the reach, and the button states what turns it on."""
    dialog = open_dialog(qtbot)

    assert dialog.match_list.accessibleDescription() == dialog.reach_label.text()
    assert dialog.approve_btn.accessibleDescription() == "Check a match to approve it."


def test_tooltip_shows_plain_text(qtbot: Any) -> None:
    """A cut value shows in full, and markup in a cue name stays plain."""
    dialog = open_dialog(qtbot)

    tooltip = dialog.detail_table.item(0, 1).toolTip()

    assert "&lt;b&gt;Intro&lt;/b&gt;" in tooltip
    assert "<b>" not in tooltip


def test_clean_preview_is_not_silent() -> None:
    """A planned track without omissions says so, on the screen and to a screen reader."""
    track = TrackReport("1", "/a.wav", ExportStatus.PLANNED)

    assert track_message(track) == "Nothing will be left out of this track."
    assert spoken_summary(track, 0) == track_message(track)
