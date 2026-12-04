"""Analysis settings tab, including the batch stop rule and the worker count."""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QCheckBox, QComboBox, QSpinBox, QWidget

from infiniteprep.config.settings import (
    MAX_ANALYSIS_WORKERS,
    MIN_ANALYSIS_WORKERS,
    AppSettings,
)
from infiniteprep.domain.enums import KeyDetectionMode
from infiniteprep.services.fake_lossless import FakeLosslessMethod, available_methods
from infiniteprep.ui.settings.base import FormSettingsTab

STOP_ON_FAILURE_LABEL: Final[str] = "Stop when a file fails"
WORKER_COUNT_LABEL: Final[str] = "Analysis workers:"
WORKER_COUNT_TOOLTIP: Final[str] = (
    "How many tracks the app analyzes at the same time. The count never passes the "
    "number of processor cores."
)
KEY_DETECTION_LABEL: Final[str] = "Key detection:"
KEY_DETECTION_TOOLTIP: Final[str] = (
    "First 30 seconds is fast. Full track reads the whole track, marks a weak key as "
    "tentative, and warns you when the key changes."
)
KEY_DETECTION_MODE_LABELS: Final[dict[str, str]] = {
    KeyDetectionMode.FIRST_SEGMENT.value: "First 30 seconds",
    KeyDetectionMode.FULL_TRACK.value: "Full track",
}
FAKE_LOSSLESS_METHOD_LABELS: Final[dict[str, str]] = {
    FakeLosslessMethod.SIGNAL_ANALYSIS.value: "Audio signal analysis",
}


class AnalysisTab(FormSettingsTab):
    """Settings tab for analysis and the batch queue."""

    TITLE = "Analysis"
    ICON = "microscope"
    TAKES_EFFECT = (
        "Changes apply to your next Analyze or write batch, and to the next track you pick."
    )

    def __init__(self, settings: AppSettings, parent: QWidget | None = None) -> None:
        """Initialize the tab from the stored settings."""
        super().__init__(parent)
        self.stop_on_failure_checkbox = QCheckBox(STOP_ON_FAILURE_LABEL, self)
        self.stop_on_failure_checkbox.setChecked(settings.stop_batch_on_first_failure)
        self.form.addRow("Queue:", self.stop_on_failure_checkbox)

        self.worker_count_spin = QSpinBox(self)
        self.worker_count_spin.setRange(MIN_ANALYSIS_WORKERS, MAX_ANALYSIS_WORKERS)
        self.worker_count_spin.setValue(settings.analysis_workers)
        self.worker_count_spin.setToolTip(WORKER_COUNT_TOOLTIP)
        self.form.addRow(WORKER_COUNT_LABEL, self.worker_count_spin)

        self.key_detection_combo = QComboBox(self)
        for mode, label in KEY_DETECTION_MODE_LABELS.items():
            self.key_detection_combo.addItem(label, mode)
        self.key_detection_combo.setCurrentIndex(
            max(0, self.key_detection_combo.findData(settings.key_detection_mode))
        )
        self.key_detection_combo.setToolTip(KEY_DETECTION_TOOLTIP)
        self.form.addRow(KEY_DETECTION_LABEL, self.key_detection_combo)

        self.fake_lossless_method_combo = QComboBox(self)
        for method in available_methods():
            self.fake_lossless_method_combo.addItem(FAKE_LOSSLESS_METHOD_LABELS[method], method)
        self.fake_lossless_method_combo.setCurrentIndex(
            max(0, self.fake_lossless_method_combo.findData(settings.fake_lossless_method))
        )
        self.form.addRow("Fake lossless check:", self.fake_lossless_method_combo)

    def apply_to(self, settings: AppSettings) -> None:
        """Copy the batch stop rule, worker count, key mode, and fake-lossless method."""
        settings.stop_batch_on_first_failure = self.stop_on_failure_checkbox.isChecked()
        settings.analysis_workers = self.worker_count_spin.value()
        settings.key_detection_mode = self.key_detection_combo.currentData()
        settings.fake_lossless_method = self.fake_lossless_method_combo.currentData()


TAB_CLASS = AnalysisTab
