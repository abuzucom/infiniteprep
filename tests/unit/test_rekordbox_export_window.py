"""The Export DJ library button asks for a file, shows the report, and then writes (EXPORT-2)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog
from pytestqt.qtbot import QtBot

from infiniteprep.db.repositories import Repository
from infiniteprep.domain.models import CuePoint, CueSet
from infiniteprep.services.cue_edits import CueFeature, encode_cues
from infiniteprep.services.edit_lifecycle import EditLifecycle
from infiniteprep.services.export.report import DestinationReport, ExportStatus
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.library_import import LocatedLibrary
from infiniteprep.services.library_import.locations import FormatId
from infiniteprep.services.review_service import ReviewService
from infiniteprep.ui import library_export, main_window
from infiniteprep.ui.export_report_dialog import (
    CANCEL_LABEL,
    PREVIEW_TITLE,
    WINDOW_TITLE,
    ExportReportDialog,
)
from infiniteprep.ui.main_window import MainWindow
from tests.fixtures.fake_edit_feature import FILE_ID, add_track
from tests.fixtures.memory_repository import build_memory_repository

CUES = CueSet(saved=(CuePoint("cue", 1.5),))


@pytest.fixture
def repo() -> Repository:
    """Return a library with one track that rekordbox can take."""
    repository = build_memory_repository()
    add_track(repository, FILE_ID)
    asset = repository.get_file_by_id(FILE_ID)
    assert asset is not None
    asset.duration = 200.0
    repository.upsert_file_asset(asset)
    repository.replace_cues(FILE_ID, CUES)
    return repository


@pytest.fixture
def messages(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Collect the texts of the message boxes."""
    shown: list[str] = []
    monkeypatch.setattr(library_export, "show_plain_message", lambda *args: shown.append(args[3]))
    return shown


@pytest.fixture
def dialogs(monkeypatch: pytest.MonkeyPatch) -> list[ExportReportDialog]:
    """Collect the report dialogs and accept each one."""
    opened: list[ExportReportDialog] = []

    def accept(dialog: ExportReportDialog) -> QDialog.DialogCode:
        opened.append(dialog)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ExportReportDialog, "exec", accept)
    return opened


@pytest.fixture
def save_as(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], list[str]]:
    """Answer the save dialog with a path, and collect the start path it got."""

    def answer(path: str) -> list[str]:
        starts: list[str] = []

        def choose(_parent: object, _title: str, start: str, _filter: str) -> tuple[str, str]:
            starts.append(start)
            return path, ""

        monkeypatch.setattr(QFileDialog, "getSaveFileName", choose)
        return starts

    return answer


def make_library(path: Path) -> LocatedLibrary:
    """Return an installed rekordbox library."""
    return LocatedLibrary(FormatId.REKORDBOX, path, path.parent, None, None, False, "", "")


def run(repo: Repository, *libraries: LocatedLibrary) -> DestinationReport | None:
    """Export the one track."""
    return library_export.export_rekordbox_library(None, repo, [FILE_ID], libraries)


def test_export_previews_then_writes(
    qtbot: QtBot,
    repo: Repository,
    dialogs: list[ExportReportDialog],
    save_as: Callable[[str], list[str]],
    tmp_path: Path,
) -> None:
    """The preview comes first, and the final report names the file and the next step."""
    save_as(str(tmp_path / "set.v2"))

    report = run(repo)

    assert report is not None
    assert report.tracks[0].status is ExportStatus.EXPORTED
    assert b'Start="1.500"' in (tmp_path / "set.v2.xml").read_bytes()
    preview, final = dialogs
    assert (preview.windowTitle(), final.windowTitle()) == (PREVIEW_TITLE, WINDOW_TITLE)
    assert str(tmp_path / "set.v2.xml") in final.note_label.text()


def test_cancelled_preview_writes_nothing(
    qtbot: QtBot,
    repo: Repository,
    save_as: Callable[[str], list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Cancel in the preview leaves no file."""
    save_as(str(tmp_path / "out.xml"))
    monkeypatch.setattr(ExportReportDialog, "exec", lambda _self: QDialog.DialogCode.Rejected)

    assert run(repo) is None
    assert list(tmp_path.iterdir()) == []


def test_preview_buttons_decide(qtbot: QtBot, repo: Repository) -> None:
    """Export accepts the preview. Cancel rejects it. A report has only Close."""
    empty = DestinationReport(library_export.RekordboxXmlAdapter.key, "rekordbox", ())
    preview = ExportReportDialog(empty, lambda _key, _items: None, confirm_label="Export")
    qtbot.addWidget(preview)
    report = ExportReportDialog(empty, lambda _key, _items: None)
    qtbot.addWidget(report)

    with qtbot.waitSignal(preview.accepted):
        preview.confirm_btn.click()
    with qtbot.waitSignal(preview.rejected):
        preview.close_btn.click()

    assert preview.close_btn.text() == CANCEL_LABEL
    assert not preview.confirm_btn.isHidden()
    assert report.confirm_btn.isHidden()
    assert report.note_label.isHidden()


def test_unsaved_edit_stops_export(qtbot: QtBot, repo: Repository, messages: list[str]) -> None:
    """An unsaved cue edit names its track and stops before any file dialog."""
    EditLifecycle(repo, CueFeature(repo)).apply(FILE_ID, encode_cues(CueSet()))

    assert run(repo) is None

    (text,) = messages
    assert library_export.UNSAVED_EDITS_TEXT in text
    assert f"{FILE_ID}.wav" in text


def test_missing_track_stops_export(qtbot: QtBot, repo: Repository, messages: list[str]) -> None:
    """A track outside the library stops the export with a next step."""
    assert library_export.export_rekordbox_library(None, repo, ["gone"], []) is None
    assert messages == [library_export.MISSING_TRACKS_TEXT]


@pytest.mark.usefixtures("qtbot")
def test_rekordbox_library_stays_whole(
    repo: Repository,
    messages: list[str],
    save_as: Callable[[str], list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The found folder is offered, and the library file in it is never replaced."""
    library = tmp_path / "rekordbox.xml"
    library.write_bytes(b"library")
    offered: list[object] = []

    def pick(*args: object) -> tuple[str, bool]:
        offered.append(args[3])
        return str(tmp_path), True

    monkeypatch.setattr(QInputDialog, "getItem", pick)
    starts = save_as(str(library))

    assert run(repo, make_library(library)) is None
    assert offered == [[library_export.OTHER_FOLDER_LABEL, str(tmp_path)]]
    assert starts == [str(tmp_path / library_export.DEFAULT_FILE_NAME)]
    assert messages == [library_export.LIBRARY_FILE_TEXT]
    assert library.read_bytes() == b"library"


def test_added_suffix_asks_first(
    qtbot: QtBot,
    repo: Repository,
    save_as: Callable[[str], list[str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """A name without .xml can meet an existing file that the save dialog never named."""
    (tmp_path / "out.xml").write_bytes(b"old")
    save_as(str(tmp_path / "out"))
    monkeypatch.setattr(library_export, "ask_plain_question", lambda *_args: False)

    assert run(repo) is None
    assert (tmp_path / "out.xml").read_bytes() == b"old"


def test_button_passes_visible_tracks(
    qtbot: QtBot, repo: Repository, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The button hands over the visible tracks and the libraries the finder lists."""
    library = make_library(tmp_path / "master.db")
    monkeypatch.setattr(main_window, "find_installed_libraries", lambda *_args: [library])
    calls: list[tuple[object, ...]] = []
    monkeypatch.setattr(main_window, "export_rekordbox_library", lambda *args: calls.append(args))
    window = MainWindow(
        repo,
        ImportService(repo),
        ReviewService(repo),
    )
    qtbot.addWidget(window)

    window.workflow_bar.export_library_btn.click()

    assert calls == [(window, repo, [FILE_ID], [library])]
