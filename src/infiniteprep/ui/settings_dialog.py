"""Tabbed Settings dialog for provider credentials, transcode, storage, and app options."""

from __future__ import annotations

from collections.abc import Callable
from copy import copy
from typing import Final

from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QHBoxLayout,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from infiniteprep import storage_paths
from infiniteprep.config.credentials import CredentialStore
from infiniteprep.config.settings import (
    TEXT_SIZE_STANDARD,
    UNSORTED_PLACEMENT_FIRST,
    AppSettings,
    SettingsManager,
)
from infiniteprep.data_cleanup import CleanupChoice, data_folders
from infiniteprep.storage_paths import StorageLocations
from infiniteprep.ui.cleanup_dialog import CleanupDialog
from infiniteprep.ui.icon_loader import themed_icon
from infiniteprep.ui.settings.analysis import STOP_ON_FAILURE_LABEL, AnalysisTab
from infiniteprep.ui.settings.base import SettingsTab
from infiniteprep.ui.settings.general import GeneralTab
from infiniteprep.ui.settings.identification import IdentificationTab
from infiniteprep.ui.settings.playback import PlaybackTab
from infiniteprep.ui.settings.storage import (
    CLEANUP_BUTTON_LABEL,
    USB_RESERVE_PERCENT_DECIMALS,
    StorageTab,
)
from infiniteprep.ui.settings.transcode import TranscodeTab
from infiniteprep.ui.settings.updates import UpdatesTab
from infiniteprep.ui.settings_sections import SettingsSectionView
from infiniteprep.ui.theme import (
    DEFAULT_DARK_THEME,
    THEME_PALETTES,
    resolve_theme,
    switch_application_theme,
)
from infiniteprep.ui.tokens import DARK_PALETTE

__all__ = [
    "CLEANUP_BUTTON_LABEL",
    "SETTINGS_DIALOG_HEIGHT",
    "SETTINGS_DIALOG_WIDTH",
    "STOP_ON_FAILURE_LABEL",
    "USB_RESERVE_PERCENT_DECIMALS",
    "SettingsDialog",
]

# The section list takes 180 px, so the pages keep the width they had as tabs.
SETTINGS_DIALOG_WIDTH: Final[int] = 800
SETTINGS_DIALOG_HEIGHT: Final[int] = 480


class SettingsDialog(QDialog):
    """Modal tabbed dialog for every user setting, one tab per area (D351).

    The widget attributes from the single-form dialog stay on the dialog as
    references to the widgets on each tab.
    """

    def __init__(
        self,
        settings_manager: SettingsManager,
        credential_store: CredentialStore,
        parent: QWidget | None = None,
        storage_locations: StorageLocations | None = None,
        cleanup_enabled: bool = True,
        *,
        on_applied: Callable[[], None] | None = None,
    ) -> None:
        """Initialize SettingsDialog with SettingsManager and CredentialStore.

        storage_locations names the folders the cleanup action lists. It defaults to the
        locations chosen at startup. A false cleanup_enabled disables the cleanup
        button, for use while a batch runs or waits.
        on_applied updates the caller after Apply saves changes with Settings open.
        """
        super().__init__(parent)
        self.settings_mgr = settings_manager
        self.creds = credential_store
        self.storage_locations = storage_locations or storage_paths.current()
        # Set when the person confirms the cleanup. The caller then runs it (D295).
        self.cleanup_choice: CleanupChoice | None = None
        self.current_settings: AppSettings = self.settings_mgr.load()
        self._on_applied = on_applied

        self.setWindowTitle("Settings")
        self.resize(SETTINGS_DIALOG_WIDTH, SETTINGS_DIALOG_HEIGHT)

        self.tabs = SettingsSectionView(self)
        self.setting_tabs: list[SettingsTab] = self._create_tabs(cleanup_enabled)
        icon_color = self._icon_color()
        for tab in self.setting_tabs:
            if tab.SHOWN:
                icon = themed_icon(tab.ICON, icon_color) if tab.ICON else None
                self.tabs.addTab(tab, tab.TITLE, icon, tab.TAKES_EFFECT)
            else:
                # The dialog still owns a hidden tab, so the tab never shows as a window.
                tab.setParent(self)
                tab.hide()
        self._expose_tab_widgets()

        self.save_btn = QPushButton("Save", self)
        self.apply_btn = QPushButton("Apply", self)
        self.cancel_btn = QPushButton("Cancel", self)
        self._saved_inputs = self._read_editable_inputs()
        self.apply_btn.setEnabled(False)
        self._build_layout()
        self._connect_editable_inputs()

    def _icon_color(self) -> str:
        """Return the text color of the stored theme, which the section icons take."""
        stored_theme = getattr(self.current_settings, "theme", DEFAULT_DARK_THEME)
        return THEME_PALETTES.get(resolve_theme(stored_theme), DARK_PALETTE).text

    def _refresh_section_icons(self) -> None:
        """Retint bundled icons after a theme change in the open dialog."""
        color = self._icon_color()
        visible_tabs = (tab for tab in self.setting_tabs if tab.SHOWN)
        for index, tab in enumerate(visible_tabs):
            if tab.ICON:
                self.tabs.section_list.item(index).setIcon(themed_icon(tab.ICON, color))

    def _create_tabs(self, cleanup_enabled: bool) -> list[SettingsTab]:
        """Create every tab in display order. A new area adds one entry here."""
        settings = self.current_settings
        # Settings from an older file can lack a theme. This module resolves the
        # fallback theme and passes the result to the General tab.
        theme = getattr(settings, "theme", DEFAULT_DARK_THEME)
        placement = getattr(settings, "unsorted_rows_placement", UNSORTED_PLACEMENT_FIRST)
        self.general_tab = GeneralTab(theme, unsorted_placement=placement, settings=settings)
        self.playback_tab = PlaybackTab()
        self.analysis_tab = AnalysisTab(settings)
        self.transcode_tab = TranscodeTab(settings)
        self.identification_tab = IdentificationTab(settings, self.creds)
        self.updates_tab = UpdatesTab()
        self.storage_tab = StorageTab(settings, cleanup_enabled)
        return [
            self.general_tab,
            self.playback_tab,
            self.analysis_tab,
            self.transcode_tab,
            self.identification_tab,
            self.updates_tab,
            self.storage_tab,
        ]

    def _expose_tab_widgets(self) -> None:
        """Keep the single-form widget attributes as references to the tab widgets."""
        self.theme_combo = self.general_tab.theme_combo
        self.unsorted_rows_placement_combo = self.general_tab.unsorted_rows_placement_combo
        self.stop_on_failure_checkbox = self.analysis_tab.stop_on_failure_checkbox
        self.analysis_worker_count_spin = self.analysis_tab.worker_count_spin
        self.fake_lossless_method_combo = self.analysis_tab.fake_lossless_method_combo
        self.transcode_mode_combo = self.transcode_tab.transcode_mode_combo
        self.transcode_preset_combo = self.transcode_tab.transcode_preset_combo
        self.playlist_relative_checkbox = self.transcode_tab.playlist_relative_checkbox
        self.acoustid_key_input = self.identification_tab.acoustid_key_input
        self.discogs_token_input = self.identification_tab.discogs_token_input
        self.enable_llm_checkbox = self.identification_tab.enable_llm_checkbox
        self.ollama_url_input = self.identification_tab.ollama_url_input
        self.ollama_model_combo = self.identification_tab.ollama_model_combo
        self.usb_reserve_percent_spin = self.storage_tab.usb_reserve_percent_spin
        self.usb_reserve_mib_spin = self.storage_tab.usb_reserve_mib_spin
        self.cleanup_btn = self.storage_tab.cleanup_btn

    def _build_layout(self) -> None:
        """Place the tabs above the dialog actions."""
        root = QVBoxLayout(self)
        root.addWidget(self.tabs)
        buttons = QHBoxLayout()
        buttons.addStretch()
        buttons.addWidget(self.save_btn)
        buttons.addWidget(self.apply_btn)
        buttons.addWidget(self.cancel_btn)
        root.addLayout(buttons)

        self.save_btn.clicked.connect(self.save_settings)
        self.apply_btn.clicked.connect(self.apply_settings)
        self.cancel_btn.clicked.connect(self.reject)
        self.cleanup_btn.clicked.connect(self.open_cleanup_dialog)

    def _connect_editable_inputs(self) -> None:
        """Watch form edits without treating section changes as settings changes."""
        for tab in self.setting_tabs:
            for checkbox in tab.findChildren(QCheckBox):
                checkbox.toggled.connect(self._refresh_apply_button)
            for combo in tab.findChildren(QComboBox):
                combo.currentIndexChanged.connect(self._refresh_apply_button)
            for editor in tab.findChildren(QLineEdit):
                editor.textChanged.connect(self._refresh_apply_button)
            for spin_type in (QSpinBox, QDoubleSpinBox):
                for spin in tab.findChildren(spin_type):
                    spin.valueChanged.connect(self._refresh_apply_button)

    def _read_setting_inputs(self, base: AppSettings) -> AppSettings:
        """Read the values managed by the dialog over a copy of the supplied settings."""
        pending = copy(base)
        for tab in self.setting_tabs:
            tab.apply_to(pending)
        return pending

    def _read_editable_inputs(self) -> tuple[AppSettings, str, str]:
        """Capture the saved form baseline, including the masked credential inputs."""
        return (
            self._read_setting_inputs(self.current_settings),
            self.acoustid_key_input.text().strip(),
            self.discogs_token_input.text().strip(),
        )

    def _refresh_apply_button(self) -> None:
        """Enable Apply only while the form differs from its last saved state."""
        self.apply_btn.setEnabled(self._read_editable_inputs() != self._saved_inputs)

    def open_cleanup_dialog(self) -> None:
        """Open the cleanup dialog. A confirmed choice closes Settings without saving."""
        dialog = CleanupDialog(data_folders(self.storage_locations), parent=self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        self.cleanup_choice = dialog.choice()
        self.reject()

    def save_settings(self) -> None:
        """Save the current form and close Settings."""
        self._persist_settings()
        self.accept()

    def apply_settings(self) -> None:
        """Save the current form and keep the selected section open."""
        self._persist_settings()
        if self._on_applied is not None:
            self._on_applied()

    def _persist_settings(self) -> None:
        """Persist the form over current settings and reset the Apply baseline."""
        previous = self.current_settings
        previous_theme = getattr(previous, "theme", DEFAULT_DARK_THEME)
        # The main window can persist geometry and playback preferences while Settings is open.
        pending = self._read_setting_inputs(self.settings_mgr.load())
        self.identification_tab.store_secrets()
        app = QApplication.instance()
        result = switch_application_theme(app, pending.theme, previous_theme, pending.text_size)
        pending.theme = result.theme
        try:
            self.settings_mgr.save(pending)
        except OSError:
            previous_size = getattr(previous, "text_size", TEXT_SIZE_STANDARD)
            switch_application_theme(app, previous_theme, result.theme, previous_size)
            raise
        self.current_settings = pending
        self.general_tab.set_theme(result.theme)
        if pending.theme != previous_theme:
            self._refresh_section_icons()
        self._saved_inputs = self._read_editable_inputs()
        self.apply_btn.setEnabled(False)
