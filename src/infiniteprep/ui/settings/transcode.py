"""Transcode settings tab for XDJ output and playlist export paths."""

from __future__ import annotations

from typing import Final

from PySide6.QtWidgets import QCheckBox, QComboBox, QGridLayout, QGroupBox, QLabel, QWidget

from infiniteprep.adapters.transcoder.safe_transcoder import (
    LEGACY_LOSSLESS_AUTO_VALUE,
    TranscodeMode,
    TranscodePreset,
)
from infiniteprep.config.settings import (
    LOSS_ANSWER_ASK,
    LOSS_ANSWER_CONVERT,
    LOSS_ANSWER_LEAVE_OUT,
    SAFE_FORMAT_CHOICE,
    TARGET_SEPARATOR,
    AppSettings,
    split_transcode_targets,
)
from infiniteprep.domain.conversion_choice import list_format_choices, pick_preferred_format
from infiniteprep.domain.device_profiles import (
    DEVICE_PROFILES,
    DeviceTarget,
    resolve_safe_file_policy,
)
from infiniteprep.ui.accessible_names import announce, name_combo_box
from infiniteprep.ui.conversion_dialogs import describe_blocked_targets, describe_safe_format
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
TARGETS_LABEL: Final[str] = "Players and apps"
# Two columns leave room for a note of two lines at the smallest window size.
TARGET_COLUMNS: Final[int] = 2
SAFE_FORMAT_LABEL: Final[str] = "Safe format for your players and apps"
ANSWER_LABELS: Final[dict[str, str]] = {
    LOSS_ANSWER_ASK: "Ask each time",
    LOSS_ANSWER_CONVERT: "Convert without asking",
    LOSS_ANSWER_LEAVE_OUT: "Leave these files out",
}
# The settings field and the row label of each quality warning.
WARNING_ROWS: Final[dict[str, str]] = {
    "lossless_to_lossy_answer": "Lossless to MP3",
    "lossy_to_lossy_answer": "MP3, M4A, or Ogg to MP3",
    "lossy_to_lossless_answer": "MP3, M4A, or Ogg to lossless",
}


def _read_stored_format(stored: str) -> str:
    """Return the list entry of a stored format. An unknown value selects the default."""
    if stored == SAFE_FORMAT_CHOICE:
        return stored
    try:
        return TranscodePreset(stored).value
    except ValueError:
        return TranscodePreset.XDJ_LOSSLESS_AUTO.value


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
        self.transcode_preset_combo.addItem(SAFE_FORMAT_LABEL, SAFE_FORMAT_CHOICE)
        self.transcode_preset_combo.setCurrentIndex(
            self.transcode_preset_combo.findData(_read_stored_format(settings.transcode_preset))
        )
        self.form.addRow("Transcode format:", self.transcode_preset_combo)
        self._add_target_rows(settings)
        self._add_warning_rows(settings)

        self.playlist_relative_checkbox = QCheckBox("Write paths relative to the playlist", self)
        self.playlist_relative_checkbox.setChecked(settings.playlist_relative_paths)
        self.form.addRow("Playlists:", self.playlist_relative_checkbox)

    def _add_target_rows(self, settings: AppSettings) -> None:
        """Add one checkbox per player or app, and the note that names the safe format."""
        stored = split_transcode_targets(settings.transcode_targets)
        self.target_group = QGroupBox(TARGETS_LABEL, self)
        self.target_group.setAccessibleName(TARGETS_LABEL)
        layout = QGridLayout(self.target_group)
        self.target_checkboxes: dict[DeviceTarget, QCheckBox] = {}
        for index, (target, profile) in enumerate(DEVICE_PROFILES.items()):
            checkbox = QCheckBox(profile.display_name, self.target_group)
            checkbox.setChecked(target.value in stored)
            checkbox.toggled.connect(self._announce_safe_format_note)
            layout.addWidget(checkbox, *divmod(index, TARGET_COLUMNS))
            self.target_checkboxes[target] = checkbox
        self.safe_format_note = QLabel(self.target_group)
        self.safe_format_note.setWordWrap(True)
        layout.addWidget(self.safe_format_note, layout.rowCount(), 0, 1, TARGET_COLUMNS)
        self.transcode_preset_combo.currentIndexChanged.connect(self._announce_safe_format_note)
        self.form.addRow(self.target_group)
        self._refresh_safe_format_note()

    def _add_warning_rows(self, settings: AppSettings) -> None:
        """Add one answer list per quality warning."""
        self.answer_combos: dict[str, QComboBox] = {}
        for name, row_label in WARNING_ROWS.items():
            combo = QComboBox(self)
            for answer, label in ANSWER_LABELS.items():
                combo.addItem(label, answer)
            combo.setCurrentIndex(max(0, combo.findData(getattr(settings, name))))
            name_combo_box(combo, row_label)
            self.form.addRow(f"{row_label}:", combo)
            self.answer_combos[name] = combo

    def _list_ticked_targets(self) -> list[str]:
        """Return the value of each ticked player or app, in profile order."""
        return [target.value for target, box in self.target_checkboxes.items() if box.isChecked()]

    def _announce_safe_format_note(self) -> None:
        """Refresh the note after a tick or a format change and let a screen reader speak it."""
        self._refresh_safe_format_note()
        announce(self.safe_format_note, self.safe_format_note.text())

    def _refresh_safe_format_note(self) -> None:
        """Name the safe format of the ticked players, or the reason why none remains."""
        targets = self._list_ticked_targets()
        policy = resolve_safe_file_policy(targets)
        preferred = pick_preferred_format(policy)
        if preferred is not None:
            text = f"Safe format: {describe_safe_format(preferred)}."
        elif list_format_choices(policy):
            text = "These don't all play FLAC. You pick a format when you transcode."
        else:
            text = describe_blocked_targets(targets)
        if self.transcode_preset_combo.currentData() != SAFE_FORMAT_CHOICE:
            text += " Your selected format ignores this list."
        self.safe_format_note.setText(text)
        # A screen reader reads the group and its description once on entry to the list.
        self.target_group.setAccessibleDescription(text)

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
        settings.transcode_targets = TARGET_SEPARATOR.join(self._list_ticked_targets())
        for name, combo in self.answer_combos.items():
            setattr(settings, name, combo.currentData())
        settings.playlist_relative_paths = self.playlist_relative_checkbox.isChecked()


TAB_CLASS = TranscodeTab
