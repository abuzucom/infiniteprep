"""Wrapped warning rows for the track detail panel."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QPalette, QResizeEvent
from PySide6.QtWidgets import QGridLayout, QLabel, QWidget

from infiniteprep.ui.contrast import warning_text_color
from infiniteprep.ui.icon_loader import cached_themed_icon
from infiniteprep.ui.library_columns import WARNING_ICON
from infiniteprep.ui.stylesheet import ISSUE_TEXT_ROLE, TEXT_ROLE_PROPERTY

WARNING_ICON_SIZE = 16
RIP_WARNING_COPY = {
    "Rip Quality Warning: DC offset detected (": (
        "This track has a DC offset. Use a DC removal or high-pass filter."
    ),
    "Rip Quality Warning: Digital clipping detected (": (
        "This track has digital clipping. Check the recording gain."
    ),
    "Rip Quality Warning: Excessive silence detected (": (
        "This track has excessive silence at the start or end. Consider trimming it."
    ),
}


def format_issue_warning(warning: str) -> str:
    """Show plain descriptions of known diagnostics and preserve other warnings."""
    for prefix, description in RIP_WARNING_COPY.items():
        if warning.startswith(prefix):
            return description
    return warning


class WarningIcon(QLabel):
    """Redraw the warning glyph against the current section background."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setProperty(TEXT_ROLE_PROPERTY, ISSUE_TEXT_ROLE)
        self.ensurePolished()
        self._draw_icon()

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
            self._draw_icon()

    def _draw_icon(self) -> None:
        background = self.palette().color(QPalette.ColorRole.Window)
        color = warning_text_color(background).name()
        self.setPixmap(cached_themed_icon(WARNING_ICON, color).pixmap(WARNING_ICON_SIZE))


class WarningLabel(QLabel):
    """Reserve the full wrapped height in the scrolling detail panel."""

    def __init__(self, warning: str, parent: QWidget) -> None:
        super().__init__(format_issue_warning(warning), parent)
        self.setProperty(TEXT_ROLE_PROPERTY, ISSUE_TEXT_ROLE)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setWordWrap(True)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        # The scroll area sizes the panel from minimum heights during a short resize.
        self.setMinimumHeight(self.heightForWidth(event.size().width()))


class IssueWarnings(QWidget):
    """Keep each issue on a separate row so its text can wrap beside the icon."""

    def __init__(self, summary_label: QLabel, parent: QWidget) -> None:
        super().__init__(parent)
        self._summary_label = summary_label
        summary_label.setProperty(TEXT_ROLE_PROPERTY, ISSUE_TEXT_ROLE)
        self._rows = QGridLayout(self)
        self._rows.setContentsMargins(0, 0, 0, 0)
        self._rows.setColumnStretch(1, 1)
        self._rows.addWidget(summary_label, 0, 0, 1, 2)

    def set_warnings(self, warnings: list[str], empty_text: str = "") -> None:
        """Update the plain-text summary and replace the visible warning rows."""
        summary = "\n".join(warnings) if warnings else empty_text
        while self._rows.count() > 1:
            item = self._rows.takeAt(1)
            widget = item.widget()
            widget.hide()
            widget.deleteLater()
        self._summary_label.setText(summary)
        self._summary_label.setVisible(not warnings)
        for row, warning in enumerate(warnings, start=1):
            self._rows.addWidget(WarningIcon(self), row, 0, Qt.AlignmentFlag.AlignTop)
            self._rows.addWidget(WarningLabel(warning, self), row, 1)
