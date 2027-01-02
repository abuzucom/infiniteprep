"""The export report: tracks on the left, the chosen track's omissions on the right.

Closest matches that wait for an approval sit below. An approval applies to later exports with
the same exporter version and destination profile (D168 to D170). With a confirm label, the
dialog shows a preview and returns Accepted only after a press of that button.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from infiniteprep.domain.export_mappings import ExporterKey, ValueMapping
from infiniteprep.services.export.report import (
    DestinationReport,
    TrackReport,
    list_unapproved_mappings,
)
from infiniteprep.ui.accessible_names import announce
from infiniteprep.ui.detail_panel import plain_text_tooltip
from infiniteprep.ui.export_report_model import (
    APPROVAL_REACH_FORMAT,
    APPROVE_FAILED_TEXT,
    APPROVE_HINT_TEXT,
    APPROVED_TEXT,
    NO_SELECTION_TEXT,
    STATUS_LABELS,
    audio_text,
    detail_rows,
    match_text,
    spoken_summary,
    summary_text,
    track_message,
    track_names,
)

logger = logging.getLogger(__name__)

WINDOW_TITLE: Final[str] = "Export report"
PREVIEW_TITLE: Final[str] = "Check before export"
CLOSE_LABEL: Final[str] = "Close"
CANCEL_LABEL: Final[str] = "Cancel"
CONFIRM_HINT_FORMAT: Final[str] = "Press {label} to write the file. Cancel writes nothing."
DIALOG_WIDTH: Final[int] = 960
DIALOG_HEIGHT: Final[int] = 600
TRACK_HEADERS: Final[tuple[str, ...]] = ("Track", "Status", "Audio file")
DETAIL_HEADERS: Final[tuple[str, ...]] = ("Field", "Value", "Result")
TRACK_TABLE_NAME: Final[str] = "Tracks"
DETAIL_TABLE_NAME: Final[str] = "Values of the chosen track"
MATCHES_TITLE: Final[str] = "Closest matches to approve"
CHECK_ALL_LABEL: Final[str] = "Check all"
APPROVE_LABEL: Final[str] = "Approve checked"
# The track side takes the left share of the dialog. The value side takes the rest.
TRACK_STRETCH: Final[int] = 2
DETAIL_STRETCH: Final[int] = 3
# A longer text wraps in its cell, so the last column stays in view.
MAX_COLUMN_WIDTH: Final[int] = 240

ApproveMappings = Callable[[ExporterKey, tuple[ValueMapping, ...]], None]


class ExportReportDialog(QDialog):
    """Show what one destination got from each track, and take approvals of closest matches."""

    def __init__(
        self,
        report: DestinationReport,
        approve: ApproveMappings,
        parent: QWidget | None = None,
        *,
        confirm_label: str = "",
        note: str = "",
    ) -> None:
        """Build the dialog. approve stores the matches, such as export_mappings.approve.

        confirm_label names the button that starts the export, such as "Export". note adds one
        line below the summary.
        """
        super().__init__(parent)
        self._report = report
        self._approve = approve
        self._just_approved: set[ValueMapping] = set()
        self._was_shown = False
        self.setWindowTitle(PREVIEW_TITLE if confirm_label else WINDOW_TITLE)
        # A scaled laptop screen can be smaller than the usual size.
        self.resize(
            QSize(DIALOG_WIDTH, DIALOG_HEIGHT).boundedTo(self.screen().availableGeometry().size())
        )
        root = QVBoxLayout(self)
        self.summary_label = _plain_label(self)
        self.summary_label.setText(summary_text(report))
        self.setAccessibleDescription(f"{self.summary_label.text()} {note}".strip())
        root.addWidget(self.summary_label)
        self.note_label = _plain_label(self)
        self.note_label.setText(note)
        self.note_label.setVisible(bool(note))
        root.addWidget(self.note_label)
        root.addWidget(self._build_tables(), stretch=1)
        root.addWidget(self._build_match_section())
        root.addLayout(self._build_end_buttons(confirm_label))
        self._fill_tracks()
        self._fill_matches()

    def _build_end_buttons(self, confirm_label: str) -> QHBoxLayout:
        """Build Close for a report, or Cancel and the confirm button for a preview."""
        self.close_btn = QPushButton(CANCEL_LABEL if confirm_label else CLOSE_LABEL, self)
        self.confirm_btn = QPushButton(confirm_label, self)
        self.confirm_btn.setVisible(bool(confirm_label))
        if confirm_label:
            hint = CONFIRM_HINT_FORMAT.format(label=confirm_label)
            self.confirm_btn.setAccessibleDescription(hint)
            self.setAccessibleDescription(f"{self.accessibleDescription()} {hint}")
        row = QHBoxLayout()
        row.addStretch()
        for button in (self.close_btn, self.confirm_btn):
            # Enter must not close the report, because the check marks would be lost.
            button.setAutoDefault(False)
            row.addWidget(button)
        self.close_btn.clicked.connect(self.reject if confirm_label else self.accept)
        self.confirm_btn.clicked.connect(self.accept)
        return row

    def _build_tables(self) -> QSplitter:
        """Place the track table beside the message and the values of the chosen track."""
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.track_table = _build_table(TRACK_HEADERS, TRACK_TABLE_NAME, splitter)
        self.track_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.track_table.itemSelectionChanged.connect(self._show_selected_track)
        detail = QWidget(splitter)
        layout = QVBoxLayout(detail)
        layout.setContentsMargins(0, 0, 0, 0)
        self.path_label = _plain_label(detail)
        self.message_label = _plain_label(detail)
        self.detail_table = _build_table(DETAIL_HEADERS, DETAIL_TABLE_NAME, detail)
        layout.addWidget(self.path_label)
        layout.addWidget(self.message_label)
        layout.addWidget(self.detail_table, stretch=1)
        splitter.setStretchFactor(0, TRACK_STRETCH)
        splitter.setStretchFactor(1, DETAIL_STRETCH)
        return splitter

    def _build_match_section(self) -> QWidget:
        """Build the list of closest matches and its two buttons."""
        self.match_section = QWidget(self)
        layout = QVBoxLayout(self.match_section)
        layout.setContentsMargins(0, 0, 0, 0)
        self.match_list = QListWidget(self.match_section)
        self.match_list.setAccessibleName(MATCHES_TITLE)
        self.approval_label = _plain_label(self.match_section)
        self.check_all_btn = QPushButton(CHECK_ALL_LABEL, self.match_section)
        self.approve_btn = QPushButton(APPROVE_LABEL, self.match_section)
        buttons = QHBoxLayout()
        buttons.addWidget(self.approval_label, stretch=1)
        for button in (self.check_all_btn, self.approve_btn):
            # An approval takes an explicit press of its button.
            button.setAutoDefault(False)
            buttons.addWidget(button)
        layout.addWidget(QLabel(MATCHES_TITLE, self.match_section))
        self.reach_label = _plain_label(self.match_section)
        self.reach_label.setText(
            APPROVAL_REACH_FORMAT.format(destination=self._report.destination_name)
        )
        self.match_list.setAccessibleDescription(self.reach_label.text())
        layout.addWidget(self.reach_label)
        layout.addWidget(self.match_list)
        layout.addLayout(buttons)
        self.match_list.itemChanged.connect(self._update_match_buttons)
        self.check_all_btn.clicked.connect(self._check_all)
        self.approve_btn.clicked.connect(self._approve_checked)
        return self.match_section

    def _fill_tracks(self) -> None:
        """Add one row per track and choose the first."""
        rows = [
            (name, STATUS_LABELS[track.status], audio_text(track))
            for name, track in zip(
                track_names(self._report.tracks), self._report.tracks, strict=True
            )
        ]
        _fill_table(self.track_table, rows)
        if rows:
            self.track_table.selectRow(0)
        else:
            self._show_selected_track()

    def _selected_track(self) -> TrackReport | None:
        """Return the chosen track, or None after a click cleared the selection."""
        rows = self.track_table.selectionModel().selectedRows()
        return self._report.tracks[rows[0].row()] if rows else None

    def _show_selected_track(self) -> None:
        """Show the message and the values of the chosen track."""
        track = self._selected_track()
        if track is None:
            self.path_label.clear()
            self.detail_table.setAccessibleDescription("")
            self.message_label.setText(NO_SELECTION_TEXT if self._report.tracks else "")
            _fill_table(self.detail_table, [])
            return
        self.path_label.setText(track.path)
        self.detail_table.setAccessibleDescription(track.path)
        self.message_label.setText(track_message(track))
        self._fill_details(track)
        if self._was_shown:
            self._speak_selected_track()

    def _speak_selected_track(self) -> None:
        """Speak the message and the value count of the chosen track."""
        track = self._selected_track()
        if track is not None:
            announce(self.message_label, spoken_summary(track, self.detail_table.rowCount()))

    def showEvent(self, event: QShowEvent) -> None:
        """Speak the note and the first track on opening. A hidden dialog cannot speak."""
        super().showEvent(event)
        if not self._was_shown:
            self._was_shown = True
            if self.note_label.text():
                announce(self.note_label, self.note_label.text())
            self._speak_selected_track()

    def _fill_details(self, track: TrackReport) -> None:
        """Show the reported values of a track with the approvals given so far."""
        rows = detail_rows(track, self._report.destination_name, self._just_approved)
        _fill_table(self.detail_table, rows)

    def _fill_matches(self) -> None:
        """Add one unchecked row per closest match, or hide the section without any."""
        matches = list_unapproved_mappings(self._report)
        for mapping, track_count in matches.items():
            item = QListWidgetItem(match_text(mapping, track_count))
            item.setData(Qt.ItemDataRole.UserRole, mapping)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.match_list.addItem(item)
        self.approval_label.setText(APPROVE_HINT_TEXT)
        self.approve_btn.setAccessibleDescription(APPROVE_HINT_TEXT)
        self.match_section.setVisible(bool(matches))
        self._update_match_buttons()

    def _match_items(self) -> list[QListWidgetItem]:
        """Return the matches that still wait."""
        return [self.match_list.item(row) for row in range(self.match_list.count())]

    def _checked_items(self) -> list[QListWidgetItem]:
        """Return the matches with a check mark."""
        return [item for item in self._match_items() if item.checkState() == Qt.CheckState.Checked]

    def _update_match_buttons(self) -> None:
        """Turn Approve on only while a match is checked."""
        self.approve_btn.setEnabled(bool(self._checked_items()))
        self.check_all_btn.setEnabled(self.match_list.count() > 0)

    def _check_all(self) -> None:
        """Check every match that still waits."""
        for item in self._match_items():
            item.setCheckState(Qt.CheckState.Checked)

    def _approve_checked(self) -> None:
        """Store the checked matches, then take their rows out of the list."""
        items = self._checked_items()
        if not items:
            return
        mappings = tuple(item.data(Qt.ItemDataRole.UserRole) for item in items)
        try:
            self._approve(self._report.key, mappings)
        except (sqlite3.Error, RuntimeError) as error:
            # An open library batch refuses the write with a RuntimeError.
            logger.warning("Export mapping approval failed: %s", type(error).__name__)
            self._show_approval_result(APPROVE_FAILED_TEXT)
            return
        for item in items:
            self.match_list.takeItem(self.match_list.row(item))
        self._update_match_buttons()
        self._just_approved.update(mappings)
        track = self._selected_track()
        if track is not None:
            self._fill_details(track)
        # Approve is off now, so the focus needs a new place.
        (self.match_list if self.match_list.count() else self.close_btn).setFocus()
        self._show_approval_result(APPROVED_TEXT)

    def _show_approval_result(self, text: str) -> None:
        """Show and speak the result of an approval."""
        self.approval_label.setText(text)
        announce(self.approval_label, text)


def _plain_label(parent: QWidget) -> QLabel:
    """Return a wrapped label that shows markup as plain characters."""
    label = QLabel(parent)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _build_table(headers: tuple[str, ...], name: str, parent: QWidget) -> QTableWidget:
    """Return a read-only table that Tab leaves in one press."""
    table = QTableWidget(0, len(headers), parent)
    table.setHorizontalHeaderLabels(list(headers))
    header = table.horizontalHeader()
    header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    header.setStretchLastSection(True)
    table.verticalHeader().setVisible(False)
    table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
    table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
    table.setTabKeyNavigation(False)
    table.setAccessibleName(name)
    return table


def _fill_table(table: QTableWidget, rows: list[tuple[str, ...]]) -> None:
    """Replace the rows of a table."""
    table.setRowCount(len(rows))
    for row_index, row in enumerate(rows):
        for column_index, text in enumerate(row):
            item = QTableWidgetItem(text)
            # A long word cannot wrap, so the cell can cut it.
            item.setToolTip(plain_text_tooltip(text))
            table.setItem(row_index, column_index, item)
    table.resizeColumnsToContents()
    for column_index in range(table.columnCount() - 1):
        if table.columnWidth(column_index) > MAX_COLUMN_WIDTH:
            table.setColumnWidth(column_index, MAX_COLUMN_WIDTH)
    table.resizeRowsToContents()
