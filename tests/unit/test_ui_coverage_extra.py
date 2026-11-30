"""Behavioral tests for uncovered storage, technical detail, and theme paths."""

from __future__ import annotations

import importlib.util
import logging
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock

import pytest
from PySide6.QtWidgets import QComboBox

from infiniteprep.domain.enums import AudioFormat, OperationStatus
from infiniteprep.domain.models import ChangeRecord, FileAsset
from infiniteprep.ui import theme as theme_module
from infiniteprep.ui.storage_prompt import (
    QUIT_LABEL,
    RESTORE_LABEL,
    USE_PER_USER_LABEL,
    build_fallback_prompt,
    build_restore_prompt,
    confirm_library_restore,
    confirm_storage_fallback,
    show_storage_error,
)
from infiniteprep.ui.technical_details import (
    BACKUP_LABEL,
    CONTENT_HASH_LABEL,
    DECODER_LABEL,
    NO_BACKUP_TEXT,
    tag_frame_names,
    technical_detail_rows,
)
from infiniteprep.ui.theme import (
    DEFAULT_DARK_THEME,
    DEFAULT_LIGHT_THEME,
    NATIVE_THEME,
    SYSTEM_THEME,
    ThemeApplication,
    apply_application_theme,
    fill_theme_picker,
    get_applicable_themes,
    get_theme_choices,
    resolve_theme,
    select_theme,
    switch_application_theme,
    theme_label,
)


def make_asset(audio_format: AudioFormat, error_message: str | None = None) -> FileAsset:
    """Return a file asset for the technical detail rows."""
    return FileAsset(
        id="track-id",
        current_path="track.wav",
        original_path="track.wav",
        file_size=10,
        content_hash="abc123",
        format=audio_format,
        duration=1.0,
        original_tags={},
        import_batch_id="batch-id",
        source_group_id=None,
        error_message=error_message,
    )


def make_change_record(backup_reference: str) -> ChangeRecord:
    """Return a change record with the given backup reference."""
    return ChangeRecord(
        operation_id="operation-id",
        file_id="track-id",
        previous_path="old.wav",
        new_path="track.wav",
        previous_tags={},
        written_tags={},
        backup_reference=backup_reference,
        operation_status=OperationStatus.COMPLETED,
        timestamp="2026-11-26T00:00:00Z",
    )


def test_storage_error_box_runs_to(monkeypatch: pytest.MonkeyPatch) -> None:
    """The storage error helper waits for the message box to close."""
    box = MagicMock()
    monkeypatch.setattr(
        "infiniteprep.ui.storage_prompt.build_storage_error_box",
        lambda _message: box,
    )

    show_storage_error("The folder is unavailable.")

    box.exec.assert_called_once_with()


def test_restore_confirmation_returns_the_button(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The restore helper runs the prompt and reports its answer."""
    prompt = SimpleNamespace(box=MagicMock(), confirmed=lambda: True)
    monkeypatch.setattr(
        "infiniteprep.ui.storage_prompt.build_restore_prompt",
        lambda _message: prompt,
    )

    assert confirm_library_restore("The library is newer.") is True
    prompt.box.exec.assert_called_once_with()


def test_fallback_confirmation_returns_the_prompt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The fallback helper runs the prompt and returns its answer."""
    answer = SimpleNamespace(use_per_user=True, remember=True)
    prompt = SimpleNamespace(box=MagicMock(), answer=lambda: answer)
    monkeypatch.setattr(
        "infiniteprep.ui.storage_prompt.build_fallback_prompt",
        lambda _folder: prompt,
    )

    assert confirm_storage_fallback(Path("stick")).use_per_user is True
    prompt.box.exec.assert_called_once_with()


def test_restore_prompt_uses_plain_text(qtbot: Any) -> None:
    """The restore prompt names Restore and keeps Quit as the default."""
    prompt = build_restore_prompt("The library is newer.")
    qtbot.addWidget(prompt.box)

    buttons = {button.text(): button for button in prompt.box.buttons()}
    assert RESTORE_LABEL in buttons
    assert prompt.box.defaultButton().text() != RESTORE_LABEL


def test_fallback_prompt_uses_plain_text(qtbot: Any) -> None:
    """The fallback prompt names both choices and keeps Quit as the default."""
    prompt = build_fallback_prompt(Path("stick"))
    qtbot.addWidget(prompt.box)

    buttons = {button.text(): button for button in prompt.box.buttons()}
    assert USE_PER_USER_LABEL in buttons
    assert QUIT_LABEL in buttons
    assert prompt.box.defaultButton().text() == QUIT_LABEL


def label_with_marker(field: str) -> str:
    """Return a distinctive label that marks the label callback output."""
    return f"X-{field}"


EXPECTED_VORBIS_FRAMES = [
    ("X-artist", "ARTIST"),
    ("X-title", "TITLE"),
    ("X-mix_name", "SUBTITLE"),
    ("X-remixer", "REMIXER"),
    ("X-release_title", "ALBUM"),
    ("X-label", "LABEL"),
    ("X-catalog_number", "CATALOGNUMBER"),
    ("X-track_number", "TRACKNUMBER"),
    ("X-disc_number", "DISCNUMBER"),
    ("X-vinyl_position", "VINYLTRACK"),
    ("X-genre", "GENRE"),
    ("X-style", "STYLE"),
    ("X-bpm", "BPM"),
    ("X-key", "INITIALKEY"),
    ("X-year", "DATE"),
    ("X-acoustid_id", "ACOUSTID_ID"),
    ("X-mb_recording_id", "MUSICBRAINZ_TRACKID"),
    ("X-mb_release_id", "MUSICBRAINZ_ALBUMID"),
    ("X-discogs_release_id", "DISCOGS_RELEASE_ID"),
]
EXPECTED_ID3_FRAMES = [
    ("X-artist", "TPE1"),
    ("X-title", "TIT2"),
    ("X-mix_name", "TIT3"),
    ("X-remixer", "TPE4"),
    ("X-release_title", "TALB"),
    ("X-label", "TPUB"),
    ("X-track_number", "TRCK"),
    ("X-disc_number", "TPOS"),
    ("X-genre", "TCON"),
    ("X-bpm", "TBPM"),
    ("X-key", "TKEY"),
    ("X-year", "TDRC"),
]


def test_tag_frame_names_cover_vorbiss() -> None:
    """Each tagged format lists its exact frames with labels. Unknown formats list none."""
    for vorbis_format in (AudioFormat.FLAC, AudioFormat.OGG):
        assert tag_frame_names(vorbis_format, label_with_marker) == EXPECTED_VORBIS_FRAMES
    for id3_format in (AudioFormat.MP3, AudioFormat.WAV, AudioFormat.AIFF):
        assert tag_frame_names(id3_format, label_with_marker) == EXPECTED_ID3_FRAMES
    assert tag_frame_names(AudioFormat.UNSUPPORTED, str) == []


def test_technical_rows_include_backup_and() -> None:
    """The rows show the latest backup and a decoder error when present."""
    asset = make_asset(AudioFormat.MP3, "The decoder failed.")
    rows = technical_detail_rows(
        asset,
        [make_change_record("backup-one.zip")],
        lambda field: field,
    )
    labels = dict(rows)

    assert labels[CONTENT_HASH_LABEL] == "abc123"
    assert labels[BACKUP_LABEL] == "backup-one.zip"
    assert labels[DECODER_LABEL] == "The decoder failed."


def test_technical_rows_name_the_missing() -> None:
    """A track with no backup names that fact in the backup row."""
    rows = technical_detail_rows(make_asset(AudioFormat.FLAC), [], lambda field: field)
    labels = dict(rows)

    assert labels[BACKUP_LABEL] == NO_BACKUP_TEXT
    assert DECODER_LABEL not in labels


def test_theme_label_keeps_an_unknown() -> None:
    """An unknown theme identifier stays visible in the picker."""
    assert theme_label("custom-theme") == "custom-theme"


def test_theme_picker_uses_labels_and(qtbot: Any) -> None:
    """The picker shows readable labels and keeps the theme identifiers."""
    combo = QComboBox()
    qtbot.addWidget(combo)
    fill_theme_picker(combo, [DEFAULT_DARK_THEME, DEFAULT_LIGHT_THEME])

    assert combo.itemText(0) == "Dark"
    assert combo.itemData(0) == DEFAULT_DARK_THEME


def test_select_theme_maps_legacy_values(
    qtbot: Any,
) -> None:
    """A legacy theme selects its project theme and an unknown theme fails."""
    combo = QComboBox()
    qtbot.addWidget(combo)
    fill_theme_picker(combo, [DEFAULT_DARK_THEME, DEFAULT_LIGHT_THEME])

    assert select_theme(combo, "dark_teal.xml") is True
    assert combo.currentData() == DEFAULT_DARK_THEME
    assert select_theme(combo, "missing-theme") is False


QT_MATERIAL_MODULE = "qt_material"
THEME_LOGGER_NAME = "infiniteprep.ui.theme"
REAL_FIND_SPEC = importlib.util.find_spec
REAL_IMPORT_MODULE = importlib.import_module


def patch_qt_material_lookup(monkeypatch: pytest.MonkeyPatch, lookup: Callable[[], Any]) -> None:
    """Answer the package lookup for qt_material with lookup and leave other lookups real."""

    def find_spec(name: str, package: str | None = None) -> Any:
        if name == QT_MATERIAL_MODULE:
            return lookup()
        return REAL_FIND_SPEC(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", find_spec)


def install_fake_qt_material(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Make the package lookup report an installed qt_material package under tmp_path."""
    package_origin = SimpleNamespace(origin=str(tmp_path / QT_MATERIAL_MODULE / "__init__.py"))
    patch_qt_material_lookup(monkeypatch, lambda: package_origin)


def fail_qt_material_import(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make the qt_material import fail and leave other imports real."""

    def import_module(name: str, package: str | None = None) -> Any:
        if name == QT_MATERIAL_MODULE:
            raise ImportError("qt-material is missing")
        return REAL_IMPORT_MODULE(name, package)

    monkeypatch.setattr(importlib, "import_module", import_module)


def test_qt_material_package_case_2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A package spec without an origin leaves the native theme as the only choice."""
    patch_qt_material_lookup(monkeypatch, lambda: SimpleNamespace(origin=None))
    app = MagicMock()

    result = apply_application_theme(app, DEFAULT_DARK_THEME)

    assert get_applicable_themes() == [NATIVE_THEME]
    assert get_theme_choices() == [NATIVE_THEME]
    assert result.applied is False
    assert result.theme == NATIVE_THEME
    assert result.reason == f"the theme file for '{DEFAULT_DARK_THEME}' is missing"
    app.setStyleSheet.assert_called_once_with("")


def test_qt_material_package_directory_handles(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed package lookup leaves the native theme as the only choice."""

    def fail_lookup() -> None:
        raise ImportError("package lookup failed")

    patch_qt_material_lookup(monkeypatch, fail_lookup)

    assert get_applicable_themes() == [NATIVE_THEME]
    assert get_theme_choices() == [NATIVE_THEME]


def test_system_theme_detection_case_3(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A build without Qt objects resolves the system choice to the dark theme."""
    monkeypatch.setattr(theme_module, "QGuiApplication", None)
    monkeypatch.setattr(theme_module, "Qt", None)

    assert resolve_theme(SYSTEM_THEME) == DEFAULT_DARK_THEME
    assert resolve_theme(None) == DEFAULT_DARK_THEME


def test_system_theme_detection_handles_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A missing GUI application resolves the system choice to the dark theme."""
    fake_gui = type("FakeGuiApplication", (), {"instance": staticmethod(lambda: None)})
    monkeypatch.setattr(theme_module, "QGuiApplication", fake_gui)

    assert resolve_theme(SYSTEM_THEME) == DEFAULT_DARK_THEME
    assert resolve_theme(None) == DEFAULT_DARK_THEME


def test_system_theme_detection_case_2(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An application without style hints resolves the system choice to the dark theme."""
    app = SimpleNamespace(styleHints=lambda: None)
    fake_gui = type("FakeGuiApplication", (), {"instance": staticmethod(lambda: app)})
    monkeypatch.setattr(theme_module, "QGuiApplication", fake_gui)

    assert resolve_theme(SYSTEM_THEME) == DEFAULT_DARK_THEME
    assert resolve_theme(None) == DEFAULT_DARK_THEME


def test_load_qt_material_handles_import(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A failed theme package import logs a warning and clears the style sheet."""
    install_fake_qt_material(monkeypatch, tmp_path)
    fail_qt_material_import(monkeypatch)
    app = MagicMock()

    with caplog.at_level(logging.WARNING, logger=THEME_LOGGER_NAME):
        result = apply_application_theme(app, DEFAULT_DARK_THEME)

    assert result.applied is False
    assert "could not be imported" in caplog.text
    app.setStyleSheet.assert_called_once_with("")


def test_clear_stylesheet_accepts_missing_application(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Theme application accepts an absent application on success and on failure."""
    native = apply_application_theme(None, NATIVE_THEME)
    patch_qt_material_lookup(monkeypatch, lambda: SimpleNamespace(origin=None))
    failed = apply_application_theme(None, DEFAULT_DARK_THEME)

    assert native == ThemeApplication(applied=True, theme=NATIVE_THEME)
    assert failed.applied is False
    assert failed.theme == NATIVE_THEME


def test_applicable_themes_include_only_real(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A theme with no file stays out of the applicable list."""
    themes = tmp_path / "themes"
    themes.mkdir()
    (themes / DEFAULT_DARK_THEME).write_text("<resources/>", encoding="utf-8")
    monkeypatch.setattr(theme_module, "_has_qt_material", lambda: True)
    monkeypatch.setattr(theme_module, "_qt_material_package_dir", lambda: tmp_path)
    monkeypatch.setattr(theme_module, "PROJECT_THEMES_DIR", themes)

    assert get_applicable_themes() == [DEFAULT_DARK_THEME, NATIVE_THEME]


def test_missing_theme_file_has_a(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A project theme without its file reports the missing file and leaves the native theme."""
    install_fake_qt_material(monkeypatch, tmp_path)
    empty_themes = tmp_path / "empty-themes"
    empty_themes.mkdir()
    monkeypatch.setattr(theme_module, "PROJECT_THEMES_DIR", empty_themes)
    app = MagicMock()

    result = apply_application_theme(app, DEFAULT_LIGHT_THEME)

    assert result.applied is False
    assert result.theme == NATIVE_THEME
    assert result.reason == f"the theme file for '{DEFAULT_LIGHT_THEME}' is missing"
    app.setStyleSheet.assert_called_once_with("")


def test_missing_theme_engine_leaves_native(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A theme engine that cannot load leaves the native theme in effect."""
    app = MagicMock()
    install_fake_qt_material(monkeypatch, tmp_path)
    fail_qt_material_import(monkeypatch)

    result = apply_application_theme(app, DEFAULT_DARK_THEME)

    assert result.applied is False
    assert result.theme == NATIVE_THEME
    assert "cannot be imported" in result.reason


def test_switch_without_current_theme_falls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failed theme switch with no current theme leaves the native theme."""
    monkeypatch.setattr(theme_module, "_theme_failure_reason", lambda _theme: "failed")

    result = switch_application_theme(MagicMock(), DEFAULT_DARK_THEME, "")

    assert result.applied is False
    assert result.theme == NATIVE_THEME


def test_system_theme_resolves_to_a(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The system choice resolves to a concrete project theme."""
    monkeypatch.setattr(theme_module, "_is_system_in_dark_mode", lambda: False)

    assert resolve_theme(SYSTEM_THEME) == DEFAULT_LIGHT_THEME
    assert resolve_theme(None) == DEFAULT_LIGHT_THEME
