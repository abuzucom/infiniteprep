"""Behavioral tests for the dialogs that read audio files on a worker thread."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from infiniteprep.adapters.metadata_io.metadata_tag_adapter import MetadataTagAdapter
from infiniteprep.db.connection import DatabaseManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cancellation import (
    CancelCheck,
    OperationCancelledError,
    ProgressCallback,
)
from infiniteprep.domain.ports import FileWritePlan
from infiniteprep.services.import_service import ImportService
from infiniteprep.services.library_import import (
    FormatId,
    ImportedTrack,
    ImporterRegistry,
    LibraryImportRequest,
    LibraryImportService,
    LocatedLibrary,
    SourceLibrary,
)
from infiniteprep.services.library_import.path_mapping import PathMapping
from infiniteprep.services.library_import.service import LibraryImportResult
from infiniteprep.services.write_service import WriteService
from infiniteprep.ui.background_task import TaskProgressDialog
from infiniteprep.ui.library_import_dialog import STEP_MAP, STEP_REVIEW, LibraryImportDialog
from infiniteprep.ui.write_plan_dialog import WritePlanDialog
from tests.fixtures.audio_factory import create_wav_fixture

TRACK_COUNT = 2
CANCELED_STATUS = "Check canceled. Choose Refresh to check the files again."
JOB_TIMEOUT_SEC = 10.0
POLL_SEC = 0.01


def wait_for_cancel(should_cancel: CancelCheck | None) -> None:
    """Block the worker thread until a cancel request arrives."""
    assert should_cancel is not None
    deadline = time.monotonic() + JOB_TIMEOUT_SEC
    while not should_cancel():
        if time.monotonic() > deadline:
            raise TimeoutError("No cancel request reached the job in time.")
        time.sleep(POLL_SEC)


def press_cancel() -> None:
    """Press Cancel in the open progress window."""
    dialog = QApplication.activeModalWidget()
    assert isinstance(dialog, TaskProgressDialog)
    dialog.cancel_btn.click()


class ThreadRecordingWriteService(WriteService):
    """A real WriteService that records the preview thread and can wait for a cancel."""

    preview_threads: tuple[int, ...] = ()
    hold_for_cancel: bool = False

    def build_batch_preview(
        self,
        file_ids: list[str],
        rename_template: str | None = None,
        enable_rename: bool = False,
        *,
        progress: ProgressCallback | None = None,
        should_cancel: CancelCheck | None = None,
    ) -> list[FileWritePlan]:
        """Record the calling thread, then build the preview as usual."""
        self.preview_threads = (*self.preview_threads, threading.get_ident())
        if self.hold_for_cancel:
            wait_for_cancel(should_cancel)
        return super().build_batch_preview(
            file_ids,
            rename_template,
            enable_rename,
            progress=progress,
            should_cancel=should_cancel,
        )


class ListImporter:
    """An importer that names a fixed list of audio files."""

    format_id = FormatId.TRAKTOR

    def __init__(self, paths: list[Path]) -> None:
        """Keep the audio files that the library names."""
        self._paths = paths

    def read_library(self, source_path: Path) -> SourceLibrary:
        """Return a library with one track per audio file."""
        tracks = tuple(ImportedTrack(source_path=str(path), values=()) for path in self._paths)
        return SourceLibrary(
            source_format=self.format_id,
            source_path=str(source_path),
            version="3.11.0",
            tracks=tracks,
        )


@pytest.fixture
def tracks(tmp_path: Path) -> list[Path]:
    """Create the audio files of one crate."""
    return [
        create_wav_fixture(tmp_path / "crate" / f"t{index}.wav") for index in range(TRACK_COUNT)
    ]


@pytest.fixture
def write_service(tmp_path: Path, tracks: list[Path]) -> ThreadRecordingWriteService:
    """Return a write service over a library that holds the tracks."""
    repository = Repository(DatabaseManager(":memory:"))
    ImportService(repository, MetadataTagAdapter()).import_paths(list(tracks))
    return ThreadRecordingWriteService(
        repository, MetadataTagAdapter(), backup_dir=tmp_path / "backups"
    )


@pytest.fixture
def import_service(tracks: list[Path]) -> LibraryImportService:
    """Return an import service whose library names the tracks."""
    registry = ImporterRegistry()
    registry.register(ListImporter(tracks))
    return LibraryImportService(Repository(DatabaseManager(":memory:")), registry=registry)


def list_file_ids(service: WriteService) -> list[str]:
    """Return the IDs of every library file."""
    return [asset.id for asset in service.repo.list_files()]


def build_request(tmp_path: Path) -> LibraryImportRequest:
    """Return a request for the crate folder."""
    return LibraryImportRequest(
        source_path=tmp_path / "collection.nml",
        format_id=FormatId.TRAKTOR,
        root=tmp_path / "crate",
    )


def open_map_step(
    qtbot: Any, service: LibraryImportService, tmp_path: Path, threads: list[int], *, hold: bool
) -> LibraryImportDialog:
    """Open the import dialog on the Map step. The plan builder records its thread."""

    def build_plan(
        _library: LocatedLibrary,
        _mappings: list[PathMapping],
        _root_text: str,
        should_cancel: CancelCheck,
        progress: ProgressCallback,
    ) -> LibraryImportResult:
        threads.append(threading.get_ident())
        if hold:
            wait_for_cancel(should_cancel)
        return service.build_plan(
            build_request(tmp_path), progress=progress, should_cancel=should_cancel
        )

    library = LocatedLibrary(
        format_id=FormatId.TRAKTOR,
        file_path=tmp_path / "collection.nml",
        folder_path=tmp_path,
        version="3.11.0",
        modified_at=None,
        observed=False,
        citation_url="",
        citation_note="",
    )
    dialog = LibraryImportDialog(
        [library],
        readable_formats=[FormatId.TRAKTOR],
        cancellable_plan_builder=build_plan,
        close_connection=service.repo.db.close,
    )
    qtbot.addWidget(dialog)
    dialog.found_list.setCurrentRow(0)
    dialog.next_btn.click()
    dialog.root_edit.setText(str(tmp_path / "crate"))
    return dialog


def test_preview_runs_off_ui_thread(qtbot: Any, write_service: ThreadRecordingWriteService) -> None:
    """The preview hashes the files on a worker thread and shows every plan."""
    dialog = WritePlanDialog(write_service, list_file_ids(write_service))
    qtbot.addWidget(dialog)

    assert len(write_service.preview_threads) == 1
    assert threading.get_ident() not in write_service.preview_threads
    assert dialog.plan_tree.topLevelItemCount() == TRACK_COUNT


def test_canceled_preview_holds_no_plans(
    qtbot: Any, write_service: ThreadRecordingWriteService
) -> None:
    """Cancel during Refresh clears the earlier plans, so no outdated plan can be saved."""
    dialog = WritePlanDialog(write_service, list_file_ids(write_service))
    qtbot.addWidget(dialog)
    assert len(dialog.current_plans) == TRACK_COUNT
    write_service.hold_for_cancel = True
    QTimer.singleShot(0, press_cancel)

    dialog.refresh_preview()

    assert dialog.current_plans == []
    assert dialog.plan_tree.topLevelItemCount() == 0
    assert dialog.status_label.text() == CANCELED_STATUS


def test_preview_reports_each_file(write_service: ThreadRecordingWriteService) -> None:
    """The service reports the number, the total, and the path before each file."""
    reports: list[tuple[int, int, str]] = []
    assets = write_service.repo.list_files()

    write_service.build_batch_preview(
        [asset.id for asset in assets], progress=lambda *report: reports.append(report)
    )

    assert reports == [
        (number, TRACK_COUNT, asset.current_path) for number, asset in enumerate(assets, start=1)
    ]


def test_preview_cancel_raises(write_service: ThreadRecordingWriteService) -> None:
    """A cancel request stops the preview before its next file."""
    with pytest.raises(OperationCancelledError):
        write_service.build_batch_preview(list_file_ids(write_service), should_cancel=lambda: True)


def test_import_plan_off_ui_thread(
    qtbot: Any, tmp_path: Path, import_service: LibraryImportService
) -> None:
    """Next on the Map step builds the plan on a worker thread and opens Review."""
    threads: list[int] = []
    dialog = open_map_step(qtbot, import_service, tmp_path, threads, hold=False)

    dialog.next_btn.click()

    assert len(threads) == 1
    assert threading.get_ident() not in threads
    assert dialog.steps.currentIndex() == STEP_REVIEW
    result = dialog.pending_result()
    assert result is not None
    assert len(result.plan.assets) == TRACK_COUNT


def test_canceled_import_stays_on_map(
    qtbot: Any, tmp_path: Path, import_service: LibraryImportService
) -> None:
    """Cancel keeps the dialog on the Map step without a pending plan."""
    dialog = open_map_step(qtbot, import_service, tmp_path, [], hold=True)
    QTimer.singleShot(0, press_cancel)

    dialog.next_btn.click()

    assert dialog.steps.currentIndex() == STEP_MAP
    assert dialog.pending_result() is None


def test_import_plan_reports_tracks(
    tmp_path: Path, tracks: list[Path], import_service: LibraryImportService
) -> None:
    """The service reports each track, and a cancel request stops the plan."""
    reports: list[tuple[int, int, str]] = []
    request = build_request(tmp_path)

    import_service.build_plan(request, progress=lambda *report: reports.append(report))

    assert reports == [
        (number, TRACK_COUNT, str(path)) for number, path in enumerate(tracks, start=1)
    ]
    with pytest.raises(OperationCancelledError):
        import_service.build_plan(request, should_cancel=lambda: True)
