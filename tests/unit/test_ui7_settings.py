"""Exercise applying settings and reading themed dropdowns in the real dialog."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QDir
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QStyleOptionComboBox
from qt_material.resources import generate

from infiniteprep.adapters.transcoder.safe_transcoder import LEGACY_LOSSLESS_AUTO_VALUE
from infiniteprep.config.credentials import CredentialStore
from infiniteprep.config.settings import AppSettings, SettingsManager
from infiniteprep.ui.contrast import TEXT_CONTRAST_MINIMUM, contrast_ratio
from infiniteprep.ui.settings_dialog import SettingsDialog
from infiniteprep.ui.theme import (
    DEFAULT_DARK_THEME,
    DEFAULT_LIGHT_THEME,
    NATIVE_THEME,
    apply_application_theme,
)


@pytest.fixture
def theme_assets(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    """Generate theme icons in the test directory and restore the application style."""
    monkeypatch.setattr(generate, "RESOURCES_PATH", str(tmp_path / "theme-assets"))
    paths = {prefix: QDir.searchPaths(prefix) for prefix in ("icon", "qt_material")}
    stylesheet, palette, style = qapp.styleSheet(), qapp.palette(), qapp.style().name()
    try:
        yield
    finally:
        for prefix, directories in paths.items():
            QDir.setSearchPaths(prefix, directories)
        qapp.setStyle(style)
        qapp.setPalette(palette)
        qapp.setStyleSheet(stylesheet)


def test_apply_preserves_saved_changes(qtbot: Any, tmp_path: Path, theme_assets: None) -> None:
    """Apply persists edits in the current section. Cancel drops the next edit."""
    manager = SettingsManager(tmp_path / "settings.json")
    manager.save(AppSettings(theme=NATIVE_THEME))
    credentials = CredentialStore(use_memory_backend=True)
    applied: list[AppSettings] = []
    dialog = SettingsDialog(manager, credentials, on_applied=lambda: applied.append(manager.load()))
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.tabs.setCurrentIndex(1)
    assert not dialog.apply_btn.isEnabled()
    dialog.stop_on_failure_checkbox.click()
    assert dialog.apply_btn.isEnabled()
    dialog.stop_on_failure_checkbox.click()
    assert not dialog.apply_btn.isEnabled()
    dialog.stop_on_failure_checkbox.click()
    dialog.apply_btn.click()
    assert dialog.isVisible()
    assert dialog.tabs.currentIndex() == 1
    assert not dialog.apply_btn.isEnabled()
    assert len(applied) == 1
    assert applied[0].stop_batch_on_first_failure

    dialog.ollama_model_combo.setEditText("custom-model")
    assert dialog.apply_btn.isEnabled()
    dialog.stop_on_failure_checkbox.click()
    dialog.cancel_btn.click()
    assert not dialog.isVisible()
    reopened = SettingsDialog(manager, credentials)
    qtbot.addWidget(reopened)
    assert reopened.stop_on_failure_checkbox.isChecked()
    assert reopened.ollama_model_combo.currentText() == applied[0].ollama_model


def test_apply_refreshes_section_icons(qtbot: Any, tmp_path: Path, theme_assets: None) -> None:
    """Apply updates the icon colors in the Settings window it keeps open."""
    manager = SettingsManager(tmp_path / "settings.json")
    manager.save(AppSettings(theme=DEFAULT_DARK_THEME))
    dialog = SettingsDialog(manager, CredentialStore(use_memory_backend=True))
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.tabs.setCurrentIndex(1)
    section = dialog.tabs.section_list.item(1)
    dark_icon = section.icon().pixmap(20, 20).toImage()
    dialog.theme_combo.setCurrentIndex(dialog.theme_combo.findData(DEFAULT_LIGHT_THEME))
    dialog.apply_btn.click()
    assert manager.load().theme == DEFAULT_LIGHT_THEME
    assert dialog.isVisible()
    assert dialog.tabs.currentIndex() == 1
    assert section.icon().pixmap(20, 20).toImage() != dark_icon


@pytest.mark.parametrize(
    ("stored_preset", "selected_label"),
    [
        (LEGACY_LOSSLESS_AUTO_VALUE, "Automatic lossless format for XDJ"),
        ("XDJ_LOSSLESS_AUTO", "Automatic lossless format for XDJ"),
        ("FORCE_WAV_48K_24B", "WAV, 48 kHz, 24-bit"),
        ("FORCE_WAV_44K_16B", "WAV, 44.1 kHz, 16-bit"),
        ("MP3_320_CBR", "MP3, 320 kbps"),
    ],
)
def test_transcode_labels_round_trip(
    qtbot: Any, tmp_path: Path, theme_assets: None, stored_preset: str, selected_label: str
) -> None:
    """Display the approved labels and persist the same stored values on Save."""
    manager = SettingsManager(tmp_path / "settings.json")
    manager.save(AppSettings(theme=NATIVE_THEME, transcode_preset=stored_preset))
    dialog = SettingsDialog(manager, CredentialStore(use_memory_backend=True))
    qtbot.addWidget(dialog)
    assert dialog.transcode_preset_combo.currentText() == selected_label
    assert dialog.transcode_mode_combo.currentText() == "Save a copy next to the original"
    assert dialog.fake_lossless_method_combo.currentText() == "Audio signal analysis"
    dialog.transcode_mode_combo.setCurrentText("Replace the original and keep a backup")
    dialog.save_btn.click()
    saved = manager.load()
    assert saved.transcode_mode == "in_place_backed_up"
    assert saved.transcode_preset == stored_preset
    assert saved.fake_lossless_method == "signal_analysis"


@pytest.mark.parametrize("theme", [DEFAULT_DARK_THEME, DEFAULT_LIGHT_THEME])
def test_settings_dropdown_contrast(
    qtbot: Any, qapp: QApplication, tmp_path: Path, theme_assets: None, theme: str
) -> None:
    """Check the closed field and the selected list row against their actual colors."""
    dialog = SettingsDialog(
        SettingsManager(tmp_path / "settings.json"), CredentialStore(use_memory_backend=True)
    )
    qtbot.addWidget(dialog)
    assert apply_application_theme(qapp, theme).applied
    dialog.show()
    combo = dialog.theme_combo
    assert combo.currentText()
    combo.setFocus()
    option = QStyleOptionComboBox()
    combo.initStyleOption(option)
    roles = QPalette.ColorRole
    field = option.palette
    assert contrast_ratio(field.color(roles.ButtonText), field.color(roles.Button)) >= (
        TEXT_CONTRAST_MINIMUM
    )
    combo.showPopup()
    dropdown = combo.view().palette()
    assert contrast_ratio(dropdown.color(roles.Text), dropdown.color(roles.Base)) >= (
        TEXT_CONTRAST_MINIMUM
    )
    selected_contrast = contrast_ratio(
        dropdown.color(roles.HighlightedText), dropdown.color(roles.Highlight)
    )
    assert selected_contrast >= TEXT_CONTRAST_MINIMUM
    combo.hidePopup()
