"""Write preview and batch execution dialog (Section 9)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Final

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from infiniteprep.domain.ports import FileWritePlan
from infiniteprep.services.write_service import PendingRecoveryError, WriteService
from infiniteprep.ui.accessible_names import announce
from infiniteprep.ui.background_task import run_with_progress
from infiniteprep.ui.detail_panel import field_display_name
from infiniteprep.ui.write_preview_model import (
    BACKUP_NOTE,
    NO_FILES_BUTTON_LABEL,
    count_plans,
    format_apply_label,
    format_count,
    format_summary_badges,
    plan_field_diff,
    plan_status_label,
    plan_status_reasons,
    plan_will_write,
    should_expand_rows,
)

logger = logging.getLogger(__name__)

WRITE_PLAN_DIALOG_WIDTH: Final[int] = 980
WRITE_PLAN_DIALOG_HEIGHT: Final[int] = 560
PLAN_TREE_HEADERS: Final[tuple[str, ...]] = ("File", "Current", "New", "Status")
COLUMN_PLAN_FILE: Final[int] = 0
COLUMN_PLAN_OLD: Final[int] = 1
COLUMN_PLAN_NEW: Final[int] = 2
COLUMN_PLAN_STATUS: Final[int] = 3
RENAME_ARROW: Final[str] = " -> "
NO_SAFE_PLANS_TEXT: Final[str] = "Nothing to save. Fix the skipped files or close this window."
WINDOW_TITLE: Final[str] = "Review changes"
RENAME_LABEL: Final[str] = "Rename files:"
REFRESH_LABEL: Final[str] = "Refresh"
PLAN_TREE_NAME: Final[str] = "Changes"
SAVE_BLOCKED_TITLE: Final[str] = "Can't save yet"
PREVIEW_PROGRESS_TITLE: Final[str] = "Checking files"
PREVIEW_CANCELED_TEXT: Final[str] = "Check canceled. Choose Refresh to check the files again."
PREVIEW_FAILED_TEXT: Final[str] = "Couldn't check the files. Choose Refresh to try again."


def format_saved_count(saved: int, total: int) -> str:
    """Return the preview status line, such as "3 of 5 files will be saved."."""
    return f"{saved} of {format_count(total, 'file', 'files')} will be saved."


def format_plan_status(plan: FileWritePlan) -> str:
    """Return the Safety Status cell text, with any tag data loss after READY."""
    if not plan.is_safe_to_apply:
        issues = plan.validation_errors + plan.collision_warnings
        return f"BLOCKED: {'; '.join(issues)}"
    if plan.tag_data_warnings:
        return f"READY WITH DATA LOSS: {'; '.join(plan.tag_data_warnings)}"
    return "READY"


class WritePlanDialog(QDialog):
    """Modal dialog displaying exact tag changes, rename preview, and backup paths."""

    def __init__(
        self,
        write_service: WriteService,
        file_ids: list[str],
        default_template: str = "{artist} - {title} ({mix_name})",
        parent: QWidget | None = None,
        submit_plans: Callable[[list[FileWritePlan]], None] | None = None,
    ) -> None:
        """Initialize WritePlanDialog and generate initial preview plans.

        submit_plans receives the safe plans when the person applies them, for a caller
        that queues the write. Without it, the dialog applies the plans itself.
        """
        super().__init__(parent)
        self.write_service = write_service
        self.file_ids = file_ids
        self.submit_plans = submit_plans
        self.current_plans: list[FileWritePlan] = []

        self.setWindowTitle(WINDOW_TITLE)
        self.resize(WRITE_PLAN_DIALOG_WIDTH, WRITE_PLAN_DIALOG_HEIGHT)

        self.rename_checkbox = QCheckBox(RENAME_LABEL, self)
        self.template_input = QLineEdit(default_template, self)
        self.change_badge = QLabel("", self)
        self.loss_badge = QLabel("", self)
        self.skipped_badge = QLabel("", self)
        self.backup_note = QLabel(BACKUP_NOTE, self)
        self.plan_tree = QTreeWidget(self)
        self.status_label = QLabel("", self)
        self.refresh_btn = QPushButton(REFRESH_LABEL, self)
        self.apply_btn = QPushButton(NO_FILES_BUTTON_LABEL, self)
        self.close_btn = QPushButton("Cancel", self)

        self._build_layout()
        self.refresh_preview()

    def _build_layout(self) -> None:
        """Assemble the dialog layout."""
        root = QVBoxLayout(self)
        top_row = QHBoxLayout()
        top_row.addWidget(self.rename_checkbox)
        top_row.addWidget(self.template_input, stretch=1)
        self.refresh_btn.clicked.connect(self.refresh_preview)
        # Enter activates the default button of a dialog. Refresh holds that role, so
        # Enter in the template field updates the preview and never writes a file.
        self.refresh_btn.setDefault(True)
        self.apply_btn.setAutoDefault(False)
        self.close_btn.setAutoDefault(False)
        top_row.addWidget(self.refresh_btn)
        root.addLayout(top_row)

        summary = QHBoxLayout()
        for badge in (self.change_badge, self.loss_badge, self.skipped_badge):
            summary.addWidget(badge)
        summary.addStretch()
        summary.addWidget(self.backup_note)
        root.addLayout(summary)

        self.plan_tree.setColumnCount(len(PLAN_TREE_HEADERS))
        self.plan_tree.setHeaderLabels(list(PLAN_TREE_HEADERS))
        header = self.plan_tree.header()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        # The rows preview computed plans. An edit in a cell changed nothing and was lost.
        self.plan_tree.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.plan_tree.setTabKeyNavigation(False)
        self.plan_tree.setAccessibleName(PLAN_TREE_NAME)
        self.template_input.setAccessibleName("Rename template")
        root.addWidget(self.plan_tree, stretch=1)

        bottom = QHBoxLayout()
        bottom.addWidget(self.status_label, stretch=1)
        bottom.addWidget(self.apply_btn)
        bottom.addWidget(self.close_btn)
        root.addLayout(bottom)

        self.rename_checkbox.toggled.connect(self.refresh_preview)
        self.apply_btn.clicked.connect(self.execute_safe_writes)
        self.close_btn.clicked.connect(self.reject)

    def refresh_preview(self) -> None:
        """Recompute FileWritePlans and populate the preview table.

        A canceled or failed preview shows no plan. An earlier plan could name rename
        options that the dialog no longer shows. An error of the check goes to the log,
        because the constructor runs the first check and an error there opens no window.
        """
        try:
            plans = self._build_plans()
        except Exception:
            logger.exception("Write preview failed.")
            self._show_plans([])
            self._show_status(PREVIEW_FAILED_TEXT)
            return
        self._show_plans(plans or [])
        if plans is None:
            self._show_status(PREVIEW_CANCELED_TEXT)
            return
        saved = count_plans(plans).will_change
        self._show_status(format_saved_count(saved, len(plans)))

    def _show_plans(self, plans: list[FileWritePlan]) -> None:
        """Replace the plans, their rows, the summary badges, and the Save button text."""
        self.current_plans = plans
        self.plan_tree.clear()
        for plan in self.current_plans:
            self.plan_tree.addTopLevelItem(self._build_plan_item(plan))
        if should_expand_rows(len(self.current_plans)):
            self.plan_tree.expandAll()
        counts = count_plans(self.current_plans)
        change_text, loss_text, skipped_text = format_summary_badges(counts)
        self.change_badge.setText(change_text)
        self.loss_badge.setText(loss_text)
        self.loss_badge.setVisible(counts.removes_tag_data > 0)
        self.skipped_badge.setText(skipped_text)
        self.skipped_badge.setVisible(counts.skipped > 0)
        self.apply_btn.setText(format_apply_label(counts))

    def _build_plans(self) -> list[FileWritePlan] | None:
        """Build the plans on a worker thread. Return None after a cancel.

        Each plan hashes its whole file. The widgets are read here, on the UI thread.
        """
        template = self.template_input.text().strip()
        enable_rename = self.rename_checkbox.isChecked()
        if not self.file_ids:
            return self.write_service.build_batch_preview(
                self.file_ids, rename_template=template, enable_rename=enable_rename
            )
        return run_with_progress(
            self,
            PREVIEW_PROGRESS_TITLE,
            lambda should_cancel, progress: self.write_service.build_batch_preview(
                self.file_ids,
                rename_template=template,
                enable_rename=enable_rename,
                progress=progress,
                should_cancel=should_cancel,
            ),
            self.write_service.repo.db.close,
        )

    @staticmethod
    def _build_plan_item(plan: FileWritePlan) -> QTreeWidgetItem:
        """Return one file row with a child row per changed field."""
        name = plan.source_path.name
        if plan.rename_enabled:
            name = f"{name}{RENAME_ARROW}{plan.destination_path.name}"
        item = QTreeWidgetItem([name, "", "", plan_status_label(plan)])
        reasons = plan_status_reasons(plan)
        if reasons:
            item.setToolTip(COLUMN_PLAN_STATUS, reasons)
        item.setData(COLUMN_PLAN_FILE, Qt.ItemDataRole.UserRole, plan.file_id)
        for label, old_value, new_value in plan_field_diff(plan, field_display_name):
            item.addChild(QTreeWidgetItem([label, old_value, new_value, ""]))
        return item

    def _apply_or_submit(self, safe_plans: list[FileWritePlan]) -> None:
        """Hand the plans to submit_plans, or apply them here without one.

        Either path raises PendingRecoveryError before any file changes.
        """
        if self.submit_plans is None:
            self.write_service.apply_batch(safe_plans)
            return
        self.write_service.ensure_no_pending_recovery()
        self.submit_plans(safe_plans)

    def _show_status(self, text: str) -> None:
        """Show and announce the preview status, so a screen reader hears each change."""
        self.status_label.setText(text)
        announce(self.status_label, text)

    def execute_safe_writes(self) -> None:
        """Apply or submit all safe plans in current_plans and accept the dialog.

        Without a safe plan, the dialog stays open and says why nothing was applied.
        """
        safe_plans = [
            write_plan for write_plan in self.current_plans if plan_will_write(write_plan)
        ]
        if not safe_plans:
            self._show_status(NO_SAFE_PLANS_TEXT)
            return
        try:
            self._apply_or_submit(safe_plans)
        except PendingRecoveryError as exc:
            # The dialog stays open, because no file changed.
            QMessageBox.warning(self, SAVE_BLOCKED_TITLE, str(exc))
            return
        self.accept()
