"""Exercise warning navigation and rendering through the library row menu."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QDir
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QLabel, QMenu
from qt_material.resources import generate

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui import main_window as main_window_module
from infiniteprep.ui.contrast import TEXT_CONTRAST_MINIMUM, contrast_ratio
from infiniteprep.ui.library_columns import LibraryColumn
from infiniteprep.ui.main_window import MainWindow
from infiniteprep.ui.theme import DEFAULT_DARK_THEME, DEFAULT_LIGHT_THEME, apply_application_theme
from infiniteprep.ui.workflow import MINIMUM_WINDOW_HEIGHT, MINIMUM_WINDOW_WIDTH
from tests.fixtures.audio_factory import create_wav_fixture
from tests.fixtures.memory_settings import MemorySettingsManager

RIP_WARNINGS = (
    "Rip Quality Warning: Digital clipping detected (1500 clipped samples); check recording gain.",
    "Rip Quality Warning: Excessive silence detected "
    "(leading=0.4s, trailing=2.0s); consider trimming.",
)
SIDE_BY_SIDE_WINDOW_WIDTH = 1400
NARROW_DETAIL_WIDTH = 210


@pytest.fixture(params=(DEFAULT_LIGHT_THEME, DEFAULT_DARK_THEME), ids=("light", "dark"))
def warning_theme(
    request: pytest.FixtureRequest,
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[None]:
    """Use the real theme and isolate generated theme icons."""
    monkeypatch.setattr(generate, "RESOURCES_PATH", str(tmp_path / "theme-assets"))
    paths = {prefix: QDir.searchPaths(prefix) for prefix in ("icon", "qt_material")}
    stylesheet, palette, style = qapp.styleSheet(), qapp.palette(), qapp.style().name()
    try:
        result = apply_application_theme(qapp, request.param)
        assert result.applied, result.reason
        yield
    finally:
        for prefix, directories in paths.items():
            QDir.setSearchPaths(prefix, directories)
        qapp.setStyle(style)
        qapp.setPalette(palette)
        qapp.setStyleSheet(stylesheet)


@pytest.fixture
def warning_window(
    warning_theme: None, qtbot: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> MainWindow:
    """Open the smallest supported window on a real library track with two warnings."""
    settings = MemorySettingsManager()
    monkeypatch.setattr(main_window_module, "SettingsManager", lambda: settings)
    repository = Repository(DatabaseManager(":memory:"))
    importer = ImportService(repository, MetadataTagAdapter())
    track = create_wav_fixture(tmp_path / "warning.wav", duration_sec=0.5)
    asset = importer.import_paths([track]).imported_files[0]
    asset.original_tags.setdefault("technical", {})["warnings"] = list(RIP_WARNINGS)
    repository.upsert_file_asset(asset)
    window = MainWindow(repository, importer, ReviewService(repository))
    qtbot.addWidget(window)
    window.resize(MINIMUM_WINDOW_WIDTH, MINIMUM_WINDOW_HEIGHT)
    window.show()
    qtbot.waitExposed(window)
    return window


@pytest.mark.parametrize("width", (MINIMUM_WINDOW_WIDTH, SIDE_BY_SIDE_WINDOW_WIDTH))
def test_view_issues_shows_complete_warnings(
    warning_window: MainWindow, width: int, qtbot: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Open Issues at its heading and fit every line of each warning."""
    window = warning_window
    window.resize(width, MINIMUM_WINDOW_HEIGHT)
    if width == SIDE_BY_SIDE_WINDOW_WIDTH:
        splitter = window.detail_splitter
        splitter.moveSplitter(splitter.width() - NARROW_DETAIL_WIDTH, 1)
    panel = window.detail_panel
    issues = panel.sections["Issues"]
    changes = panel.sections["Changes"]
    issues.set_expanded(False)
    changes.set_expanded(True)
    menus: list[QMenu] = []
    monkeypatch.setattr(window, "_exec_context_menu", lambda menu, _position: menus.append(menu))
    table = window.file_table
    position = table.visualItemRect(table.item(0, LibraryColumn.ARTIST)).center()
    table.customContextMenuRequested.emit(position)
    actions = {action.text(): action for action in menus[0].actions()}
    assert "View issues" in actions
    actions["View issues"].trigger()

    assert issues.is_expanded()
    assert not changes.is_expanded()
    heading = issues.toggle_button
    qtbot.waitUntil(lambda: heading.visibleRegion().contains(heading.rect()))
    assert not panel.technical_section.is_expanded()
    assert all(warning in panel.technical_label.text() for warning in RIP_WARNINGS)
    visible_labels = [label for label in issues.findChildren(QLabel) if label.isVisible()]
    icons = [label.pixmap() for label in visible_labels if not label.pixmap().isNull()]
    assert len(icons) == len(RIP_WARNINGS)
    texts = [label for label in visible_labels if label.text()]
    assert [label.text() for label in texts] == [
        "This track has digital clipping. Check the recording gain.",
        "This track has excessive silence at the start or end. Consider trimming it.",
    ]
    qtbot.waitUntil(
        lambda: all(label.height() >= label.heightForWidth(label.width()) for label in texts)
    )
    for label in texts:
        assert label.wordWrap()
        wrapped_height = label.heightForWidth(label.width())
        if width == SIDE_BY_SIDE_WINDOW_WIDTH:
            assert wrapped_height > label.fontMetrics().height()
        palette = label.palette()
        contrast = contrast_ratio(
            palette.color(QPalette.ColorRole.WindowText), palette.color(QPalette.ColorRole.Window)
        )
        assert contrast >= TEXT_CONTRAST_MINIMUM
