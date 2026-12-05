"""Analysis settings tab, including the batch stop rule and the worker count."""

from __future__ import annotations

from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QComboBox, QLabel, QSpinBox, QWidget

from infiniteprep.config.settings import (
    MAX_ANALYSIS_WORKERS,
    MIN_ANALYSIS_WORKERS,
    AppSettings,
)
from infiniteprep.domain.enums import KeyDetectionMode
from infiniteprep.services.fake_lossless import FakeLosslessMethod, available_methods
from infiniteprep.ui.accessible_names import name_combo_box
from infiniteprep.ui.settings.base import FormSettingsTab

STOP_ON_FAILURE_LABEL: Final[str] = "Stop when a file fails"
WORKER_COUNT_LABEL: Final[str] = "Analysis workers:"
WORKER_COUNT_TOOLTIP: Final[str] = (
    "How many tracks the app analyzes at the same time. The count never passes the "
    "number of processor cores."
)
KEY_DETECTION_LABEL: Final[str] = "Key detection:"
# The name a screen reader announces. The form label text ends with a colon.
KEY_DETECTION_NAME: Final[str] = "Key detection"
KEY_DETECTION_TOOLTIP: Final[str] = (
    "First 30 seconds is fast. Full track reads the whole track, marks a weak key as "
    "tentative, and warns you when the key changes."
)
# Shown under the combo, so the mode costs and outcomes need no hover.
KEY_DETECTION_DESCRIPTION: Final[str] = (
    "First 30 seconds is fast. Full track is slower. It reads up to 30 minutes of each "
    "track, or less above 48 kHz. Full track marks a weak key as tentative, so you accept it "
    "yourself. It warns you when the key changes. Full track gives no key to a track with no clear "
    "pitch."
)
KEY_DETECTION_MODE_LABELS: Final[dict[str, str]] = {
    KeyDetectionMode.FIRST_SEGMENT.value: "First 30 seconds",
    KeyDetectionMode.FULL_TRACK.value: "Full track",
}
KEY_DETECTION_MODE_DESCRIPTIONS: Final[dict[str, str]] = {
    KeyDetectionMode.FIRST_SEGMENT.value: "Default. Fast. Reads the first 30 seconds.",
    KeyDetectionMode.FULL_TRACK.value: (
        "Slower. Reads the whole track, marks weak keys as tentative, and warns on key changes."
    ),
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

        self.key_detection_combo = self._build_key_detection_combo(settings)
        self.form.addRow(KEY_DETECTION_LABEL, self.key_detection_combo)
        self.key_detection_description = QLabel(KEY_DETECTION_DESCRIPTION, self)
        self.key_detection_description.setWordWrap(True)
        self.form.addRow(self.key_detection_description)

        self.fake_lossless_method_combo = QComboBox(self)
        for method in available_methods():
            self.fake_lossless_method_combo.addItem(FAKE_LOSSLESS_METHOD_LABELS[method], method)
        self.fake_lossless_method_combo.setCurrentIndex(
            max(0, self.fake_lossless_method_combo.findData(settings.fake_lossless_method))
        )
        self.form.addRow("Fake lossless check:", self.fake_lossless_method_combo)

    def _build_key_detection_combo(self, settings: AppSettings) -> QComboBox:
        """Return the key mode combo with its names, descriptions, and stored choice."""
        combo = QComboBox(self)
        for mode, label in KEY_DETECTION_MODE_LABELS.items():
            combo.addItem(label, mode)
            index = combo.count() - 1
            description = KEY_DETECTION_MODE_DESCRIPTIONS[mode]
            combo.setItemData(index, description, Qt.ItemDataRole.ToolTipRole)
            combo.setItemData(index, description, Qt.ItemDataRole.AccessibleDescriptionRole)
        combo.setCurrentIndex(max(0, combo.findData(settings.key_detection_mode)))
        combo.setToolTip(KEY_DETECTION_TOOLTIP)
        name_combo_box(combo, KEY_DETECTION_NAME)
        combo.setAccessibleDescription(KEY_DETECTION_DESCRIPTION)
        return combo

    def apply_to(self, settings: AppSettings) -> None:
        """Copy the batch stop rule, worker count, key mode, and fake-lossless method."""
        settings.stop_batch_on_first_failure = self.stop_on_failure_checkbox.isChecked()
        settings.analysis_workers = self.worker_count_spin.value()
        settings.key_detection_mode = self.key_detection_combo.currentData()
        settings.fake_lossless_method = self.fake_lossless_method_combo.currentData()


TAB_CLASS = AnalysisTab
