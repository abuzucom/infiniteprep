"""Export the visible tracks to rekordbox: pick a file, check the report, then write."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QInputDialog,
    QMessageBox,
    QWidget,
)

from infiniteprep.db.repositories import Repository
from infiniteprep.services.export.preparation import (
    OpenDraftsError,
    PreparationModel,
    UnknownTracksError,
    build_preparation_model,
)
from infiniteprep.services.export.rekordbox_xml import RekordboxXmlAdapter
from infiniteprep.services.export.report import DestinationReport, ExportStatus
from infiniteprep.services.export.runner import preview_export, run_export
from infiniteprep.services.library_import import LocatedLibrary
from infiniteprep.services.library_import.locations import FormatId
from infiniteprep.ui.action_handlers import ask_plain_question, show_plain_message
from infiniteprep.ui.export_report_dialog import ExportReportDialog

logger = logging.getLogger(__name__)

EXPORT_TITLE: Final[str] = "Export to rekordbox"
CONFIRM_LABEL: Final[str] = "Export"
TARGET_PROMPT: Final[str] = "Save the file in:"
OTHER_FOLDER_LABEL: Final[str] = "Another folder..."
FILE_FILTER: Final[str] = "rekordbox XML (*.xml)"
FILE_SUFFIX: Final[str] = ".xml"
DEFAULT_FILE_NAME: Final[str] = "InfinitePrep.xml"
MAX_LISTED_TRACKS: Final[int] = 10
LIBRARY_FILE_TEXT: Final[str] = (
    "rekordbox keeps its own library in that file. Choose another name, so nothing in "
    "rekordbox gets lost."
)
REPLACE_FORMAT: Final[str] = (
    "{chosen} will be saved as {name}. That file already exists. Replace it?"
)
UNSAVED_EDITS_TEXT: Final[str] = (
    "Some tracks have unsaved edits. Save or discard them, then export again."
)
MISSING_TRACKS_TEXT: Final[str] = (
    "Some of these tracks are no longer in your library. Clear the search to reload the list, "
    "then export again."
)
READ_FAILED_TEXT: Final[str] = (
    "Couldn't read your library. Close other copies of InfinitePrep, then export again."
)
WRITE_NOTE_FORMAT: Final[str] = "Export writes {path}."
REPLACE_NOTE_FORMAT: Final[str] = "Export replaces {path}."
NEXT_STEP_FORMAT: Final[str] = (
    "Saved to {path}. In rekordbox, open Preferences, choose Bridge, and pick this file under "
    "Imported Library."
)
WRITTEN_STATES: Final[frozenset[ExportStatus]] = frozenset(
    {ExportStatus.EXPORTED, ExportStatus.EXPORTED_WITH_OMISSIONS}
)


def export_rekordbox_library(
    parent: QWidget | None,
    repository: Repository,
    file_ids: Sequence[str],
    libraries: Sequence[LocatedLibrary],
) -> DestinationReport | None:
    """Ask for a file, show what stays out, and export after a press of Export.

    Returns the report, or None when the DJ cancels or the tracks are not ready.
    """
    model = _read_tracks(parent, repository, file_ids)
    if model is None:
        return None
    rekordbox = [item for item in libraries if item.format_id is FormatId.REKORDBOX]
    destination = _ask_destination(parent, rekordbox)
    if destination is None:
        return None
    adapter = RekordboxXmlAdapter(destination)
    approve = repository.export_mappings.approve
    with _busy_cursor():
        planned = preview_export(repository, model, adapter)
    preview = ExportReportDialog(
        planned,
        approve,
        parent,
        confirm_label=CONFIRM_LABEL,
        note=_describe_target(destination),
    )
    if preview.exec() != QDialog.DialogCode.Accepted:
        return None
    with _busy_cursor():
        report = run_export(repository, model, adapter)
    was_written = any(track.status in WRITTEN_STATES for track in report.tracks)
    note = NEXT_STEP_FORMAT.format(path=destination) if was_written else ""
    ExportReportDialog(report, approve, parent, note=note).exec()
    return report


def _describe_target(destination: Path) -> str:
    """Return which file the export writes or replaces."""
    note = REPLACE_NOTE_FORMAT if destination.exists() else WRITE_NOTE_FORMAT
    return note.format(path=destination)


@contextmanager
def _busy_cursor() -> Iterator[None]:
    """Show the busy cursor, because a large library takes several seconds."""
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


def _read_tracks(
    parent: QWidget | None, repository: Repository, file_ids: Sequence[str]
) -> PreparationModel | None:
    """Return the reviewed tracks, or explain why the export cannot start."""
    try:
        with _busy_cursor():
            return build_preparation_model(repository, file_ids)
    except OpenDraftsError as error:
        drafts = dict.fromkeys(draft.file_id for draft in error.drafts)
        text = f"{UNSAVED_EDITS_TEXT}\n\n{_list_tracks(repository, list(drafts))}"
    except UnknownTracksError:
        text = MISSING_TRACKS_TEXT
    except (sqlite3.Error, RuntimeError) as error:
        # An open library batch refuses the read with a RuntimeError.
        logger.warning("The export could not read the library: %s", type(error).__name__)
        text = READ_FAILED_TEXT
    show_plain_message(parent, QMessageBox.Icon.Warning, EXPORT_TITLE, text)
    return None


def _list_tracks(repository: Repository, file_ids: list[str]) -> str:
    """Return the file name of each track on its own line, up to a limit."""
    assets = repository.files_by_id(file_ids[:MAX_LISTED_TRACKS])
    names = [Path(asset.current_path).name for asset in assets.values()]
    hidden = len(file_ids) - len(names)
    return "\n".join([*names, f"and {hidden} more"] if hidden > 0 else names)


def _ask_destination(parent: QWidget | None, libraries: list[LocatedLibrary]) -> Path | None:
    """Return the file to write, or None after a cancel or a refused library file.

    The folders of the installed rekordbox libraries come as a start, beside any other folder.
    """
    start = Path.home()
    folders = list(dict.fromkeys(str(library.folder_path) for library in libraries))
    if folders:
        choice, accepted = QInputDialog.getItem(
            parent, EXPORT_TITLE, TARGET_PROMPT, [OTHER_FOLDER_LABEL, *folders], 0, False
        )
        if not accepted:
            return None
        start = Path(choice) if choice in folders else start
    chosen, _filter = QFileDialog.getSaveFileName(
        parent, EXPORT_TITLE, str(start / DEFAULT_FILE_NAME), FILE_FILTER
    )
    if not chosen:
        return None
    destination = Path(chosen)
    # Append rather than replace, so a name like "set.v2" keeps its full stem.
    chosen_name = destination.name
    if destination.suffix.lower() != FILE_SUFFIX:
        destination = destination.with_name(chosen_name + FILE_SUFFIX)
    if _is_library_file(destination, libraries):
        show_plain_message(parent, QMessageBox.Icon.Warning, EXPORT_TITLE, LIBRARY_FILE_TEXT)
        return None
    if destination.name != chosen_name and destination.exists():
        # The save dialog asked about the shorter name only.
        question = REPLACE_FORMAT.format(chosen=chosen_name, name=destination.name)
        if not ask_plain_question(parent, EXPORT_TITLE, question):
            return None
    return destination


def _is_library_file(destination: Path, libraries: list[LocatedLibrary]) -> bool:
    """Return True when the file is one that rekordbox manages itself."""
    if not destination.exists():
        return False
    return any(
        library.file_path.exists() and destination.samefile(library.file_path)
        for library in libraries
    )
