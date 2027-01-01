"""Confirmation and result dialogs for the batch transcode and playlist export actions."""

from __future__ import annotations

import logging
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget

from infiniteprep.adapters.transcoder.safe_transcoder import (
    SafeTranscoderAdapter,
    TranscodeMode,
    TranscodePreset,
)
from infiniteprep.config.settings import SettingsManager
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.models import AnalysisResult
from infiniteprep.services.job_orchestrator import BatchKind, QueuedBatch
from infiniteprep.services.playlist_exporter import UNSAFE_PATH_CHARACTERS, PlaylistExporter
from infiniteprep.services.transcode_batch import (
    TranscodeBatchSummary,
    resolve_transcode_options,
    transcode_files,
)
from infiniteprep.ui.conversion_dialogs import (
    SAVED_LEFT_OUT_TEXT,
    ConversionPlan,
    describe_safe_format,
    format_name_list,
    plan_conversion,
    store_answers,
)

logger = logging.getLogger(__name__)

# Adds a batch to the queue: kind, label, and a body that takes a cancel check and a
# progress report. MainWindow.queue_batch has this shape.
QueueBatch = Callable[
    [BatchKind, str, Callable[[Callable[[], bool], Callable[[int, int, str], None]], object]],
    QueuedBatch,
]

TRANSCODE_DIALOG_TITLE: Final[str] = "Transcode to XDJ"
EXPORT_DIALOG_TITLE: Final[str] = "Export Playlist (.m3u8)"
MAX_LISTED_FAILURES: Final[int] = 10
SIBLING_EXPORT_NOTE: Final[str] = (
    "Each file gets a new '<name>_XDJ' copy next to the original. The originals stay unchanged."
)
IN_PLACE_WARNING: Final[str] = (
    "WARNING: in-place mode replaces each original file. Each replacement first takes a "
    "SHA-256 verified backup and records a Change Journal entry."
)


def show_plain_message(
    parent: QWidget | None, icon: QMessageBox.Icon, title: str, text: str
) -> None:
    """Show a modal message that renders file names as literal text, never as rich text."""
    box = QMessageBox(icon, title, text, QMessageBox.StandardButton.Ok, parent)
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.exec()


def ask_plain_question(parent: QWidget | None, title: str, text: str) -> bool:
    """Ask a Yes/No question in plain text, defaulting to No, and return True on Yes."""
    box = QMessageBox(
        QMessageBox.Icon.Question,
        title,
        text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        parent,
    )
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setDefaultButton(QMessageBox.StandardButton.No)
    return box.exec() == QMessageBox.StandardButton.Yes


def _format_fake_lossless_warnings(name: str, analyses: list[AnalysisResult]) -> list[str]:
    """Return the fake-lossless warnings of one file, each with the file name."""
    notices: list[str] = []
    for analysis in analyses:
        if analysis.analyzer_name == "fake_lossless":
            notices.extend(f"{name}: {warning}" for warning in analysis.warnings)
    return notices


def collect_transcode_preflight_warnings(repo: Repository, file_ids: list[str]) -> list[str]:
    """Return non-blocking fake-lossless or analysis warnings for queued transcode files."""
    assets = repo.files_by_id(file_ids)
    analyses = repo.analysis_results_by_file(file_ids)
    notices: list[str] = []
    for file_id in file_ids:
        asset = assets.get(file_id)
        name = Path(asset.current_path).name if asset is not None else file_id
        notices.extend(_format_fake_lossless_warnings(name, analyses.get(file_id, [])))
    return notices


def build_transcode_confirmation_text(
    file_count: int,
    mode: TranscodeMode,
    preset: TranscodePreset,
    preflight_warnings: list[str] | None = None,
    plan: ConversionPlan | None = None,
) -> str:
    """Return the confirmation prompt naming the file count, mode, and output format."""
    target = f"with preset {preset.value}"
    advice = "Change the mode and preset in Settings > Transcode."
    if plan is not None and plan.safe_format is not None:
        target = f"to {describe_safe_format(plan.safe_format)},"
        advice = "Change the mode and format in Settings > Transcode."
    note = IN_PLACE_WARNING if mode == TranscodeMode.IN_PLACE_BACKED_UP else SIBLING_EXPORT_NOTE
    base = (
        f"Transcode {file_count} visible file(s) {target} "
        f"in mode {mode.value}?\n\n{note}\n\n{advice}"
    )
    if plan is not None and plan.left_out_names:
        names = plan.left_out_names
        base += f"\n\n{len(names)} file(s) stay as they are:\n{format_name_list(names)}"
        if plan.saved_left_out:
            base += f"\n\n{SAVED_LEFT_OUT_TEXT}"
    if not preflight_warnings:
        return base
    listed = "\n".join(f"- {item}" for item in preflight_warnings[:MAX_LISTED_FAILURES])
    extra = len(preflight_warnings) - MAX_LISTED_FAILURES
    suffix = f"\n- ...and {extra} more warning(s)." if extra > 0 else ""
    return f"{base}\n\nPreflight notices (non-blocking):\n{listed}{suffix}"


def build_transcode_summary_text(repo: Repository, summary: TranscodeBatchSummary) -> str:
    """Return a result message listing successes and up to MAX_LISTED_FAILURES failures."""
    total = len(summary.results) + len(summary.failures)
    lines = [f"Transcoded {len(summary.results)} of {total} file(s)."]
    lines.extend(f"Output: {result.output_path.name}" for result in summary.results)
    for file_id, message in list(summary.failures.items())[:MAX_LISTED_FAILURES]:
        asset = repo.get_file_by_id(file_id)
        name = Path(asset.current_path).name if asset is not None else file_id
        lines.append(f"Failed: {name} ({message})")
    hidden_failures = len(summary.failures) - MAX_LISTED_FAILURES
    if hidden_failures > 0:
        lines.append(f"{hidden_failures} more failure(s) appear in the application log.")
    return "\n".join(lines)


def _confirm_plan(
    parent: QWidget | None,
    settings_manager: SettingsManager,
    plan: ConversionPlan,
    confirmation: str,
) -> bool:
    """Ask the last question. Only Yes stores the answers that the user chose to remember."""
    title = TRANSCODE_DIALOG_TITLE
    # The confirmation and the summary both list file names from imported files.
    if not ask_plain_question(parent, title, confirmation):
        return False
    store_answers(parent, settings_manager, plan.remembered, title, show_plain_message)
    return True


def run_transcode_with_confirmation(
    parent: QWidget | None,
    repo: Repository,
    transcoder: SafeTranscoderAdapter,
    file_ids: list[str],
    settings_manager: SettingsManager,
    *,
    queue_batch: QueueBatch | None = None,
) -> TranscodeBatchSummary | QueuedBatch | None:
    """Confirm the batch with the user, then transcode on Yes.

    With queue_batch, the transcode joins the batch queue and runs on a worker thread
    with progress and cancel, and the queued batch returns. The batch dock shows its
    result. Without queue_batch, the transcode runs on the calling thread, shows the
    result summary, and returns it.
    """
    if not file_ids:
        return None
    settings = settings_manager.load()
    mode, preset = resolve_transcode_options(settings.transcode_mode, settings.transcode_preset)
    plan = plan_conversion(
        parent,
        repo,
        file_ids,
        settings_manager,
        preset,
        title=TRANSCODE_DIALOG_TITLE,
        show_message=show_plain_message,
    )
    if plan is None:
        return None
    preflight_warnings = collect_transcode_preflight_warnings(repo, plan.file_ids)
    confirmation = build_transcode_confirmation_text(
        len(plan.file_ids), mode, preset, preflight_warnings=preflight_warnings, plan=plan
    )
    if not _confirm_plan(parent, settings_manager, plan, confirmation):
        return None
    run_batch = partial(
        transcode_files,
        transcoder,
        list(plan.file_ids),
        preset=preset,
        mode=mode,
        safe_format=plan.safe_format,
    )
    if queue_batch is not None:
        target = "XDJ" if plan.safe_format is None else describe_safe_format(plan.safe_format)
        return queue_batch(
            BatchKind.TRANSCODE,
            f"Transcode {len(plan.file_ids)} file(s) to {target}",
            lambda should_cancel, progress: run_batch(
                should_cancel=should_cancel, progress=progress
            ),
        )
    summary = run_batch()
    message = build_transcode_summary_text(repo, summary)
    icon = QMessageBox.Icon.Warning if summary.failures else QMessageBox.Icon.Information
    show_plain_message(parent, icon, TRANSCODE_DIALOG_TITLE, message)
    return summary


def export_playlist_with_feedback(
    parent: QWidget | None,
    exporter: PlaylistExporter,
    file_ids: list[str],
    destination: Path,
    *,
    relative_paths: bool = False,
) -> Path | None:
    """Write the playlist and report the destination, or report the failure and return None.

    Only OSError gets a dialog. It covers the expected failures of a user-chosen destination,
    such as a missing permission, a full disk, a directory, or a refused symlink. Any other
    exception is a defect and propagates to the application error handler.
    """
    try:
        report = exporter.export_m3u8_report(file_ids, destination, relative_paths=relative_paths)
    except OSError as exc:
        logger.warning("Playlist export to %s failed: %s", destination, exc.__class__.__name__)
        show_plain_message(
            parent,
            QMessageBox.Icon.Warning,
            EXPORT_DIALOG_TITLE,
            f"Playlist export failed ({exc}). Choose a writable location and retry.",
        )
        return None
    message = f"Exported {report.written_count} track(s) to {report.path}."
    if report.skipped_file_ids:
        message += "\n\n" + build_skipped_tracks_text(exporter.repo, report.skipped_file_ids)
    show_plain_message(parent, QMessageBox.Icon.Information, EXPORT_DIALOG_TITLE, message)
    return report.path


def build_skipped_tracks_text(repo: Repository, skipped_file_ids: list[str]) -> str:
    """Name each track left out because its file path holds a control character."""
    lines = [
        f"Skipped {len(skipped_file_ids)} track(s) with a line break or other control "
        "character in the file name:"
    ]
    for file_id in skipped_file_ids[:MAX_LISTED_FAILURES]:
        asset = repo.get_file_by_id(file_id)
        if asset is None:
            lines.append(f"<unknown track {file_id}>")
            continue
        raw_name = Path(asset.current_path).name
        lines.append("".join(" " if char in UNSAFE_PATH_CHARACTERS else char for char in raw_name))
    return "\n".join(lines)
