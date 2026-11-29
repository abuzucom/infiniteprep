"""Transcode settings tab for XDJ output and playlist export paths."""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QCheckBox, QComboBox, QWidget

from infiniteprep.adapters.transcoder.safe_transcoder import (
    LEGACY_LOSSLESS_AUTO_VALUE,
    TranscodeMode,
    TranscodePreset,
)
from infiniteprep.config.settings import AppSettings
from infiniteprep.ui.settings.base import FormSettingsTab

MODE_LABELS: Final[dict[TranscodeMode, str]] = {
    TranscodeMode.SIBLING_EXPORT: "Save a copy next to the original",
    TranscodeMode.IN_PLACE_BACKED_UP: "Replace the original and keep a backup",
}
PRESET_LABELS: Final[dict[TranscodePreset, str]] = {
    TranscodePreset.XDJ_LOSSLESS_AUTO: "Automatic lossless format for XDJ",
    TranscodePreset.FORCE_WAV_48K_24B: "WAV, 48 kHz, 24-bit",
    TranscodePreset.FORCE_WAV_44K_16B: "WAV, 44.1 kHz, 16-bit",
    TranscodePreset.MP3_320_CBR: "MP3, 320 kbps",
}


class TranscodeTab(FormSettingsTab):
    """Settings tab for the transcode mode, the preset, and playlist path style."""

    TITLE = "Transcode"
    ICON = "arrows-exchange"
    TAKES_EFFECT = "Changes apply to your next transcode and your next playlist export."

    def __init__(self, settings: AppSettings, parent: QWidget | None = None) -> None:
        """Initialize the tab from the stored settings."""
        super().__init__(parent)
        self.transcode_mode_combo = QComboBox(self)
        for mode, label in MODE_LABELS.items():
            self.transcode_mode_combo.addItem(label, mode.value)
        self.transcode_mode_combo.setCurrentIndex(
            max(0, self.transcode_mode_combo.findData(settings.transcode_mode))
        )
        self.form.addRow("Transcode mode:", self.transcode_mode_combo)

        self.transcode_preset_combo = QComboBox(self)
        for preset, label in PRESET_LABELS.items():
            self.transcode_preset_combo.addItem(label, preset.value)
        try:
            selected_preset = TranscodePreset(settings.transcode_preset)
        except ValueError:
            selected_preset = TranscodePreset.XDJ_LOSSLESS_AUTO
        self.transcode_preset_combo.setCurrentIndex(
            self.transcode_preset_combo.findData(selected_preset.value)
        )
        self.form.addRow("Transcode format:", self.transcode_preset_combo)

        self.playlist_relative_checkbox = QCheckBox("Write paths relative to the playlist", self)
        self.playlist_relative_checkbox.setChecked(settings.playlist_relative_paths)
        self.form.addRow("Playlists:", self.playlist_relative_checkbox)

    def apply_to(self, settings: AppSettings) -> None:
        """Copy the transcode and playlist export inputs into settings."""
        settings.transcode_mode = self.transcode_mode_combo.currentData()
        preset = self.transcode_preset_combo.currentData()
        keep_legacy_preset = (
            settings.transcode_preset == LEGACY_LOSSLESS_AUTO_VALUE
            and preset == TranscodePreset.XDJ_LOSSLESS_AUTO.value
        )
        if not keep_legacy_preset:
            settings.transcode_preset = preset
        settings.playlist_relative_paths = self.playlist_relative_checkbox.isChecked()


TAB_CLASS = TranscodeTab
