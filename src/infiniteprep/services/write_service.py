"""Safe metadata write, rename, journal logging, crash recovery, and backup restore service."""

from __future__ import annotations

import logging
import os
import shutil
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from infiniteprep import storage_paths
from infiniteprep.adapters.metadata_io.audio_payload import AudioPayloadVerificationError
from infiniteprep.adapters.metadata_io.metadata_tag_adapter import (
    MetadataTagAdapter,
    SourceChangedDuringWriteError,
    TagCheckChangedError,
    copy_to_new_verified_file,
    operation_backup_path,
    portable_backup_name,
)
from infiniteprep.adapters.metadata_io.no_clobber_move import (
    FileIdentity,
    discard_if_same_file,
    file_identity,
)
from infiniteprep.db.repositories import Repository
from infiniteprep.domain.cancellation import CancelCheck, ProgressCallback, report_step
from infiniteprep.domain.enums import OperationStatus, ReviewStatus
from infiniteprep.domain.models import ChangeRecord, utc_now_iso
from infiniteprep.domain.ports import FileWritePlan
from infiniteprep.hashing import compute_sha256

logger = logging.getLogger(__name__)

# Each of these failures stops the write before the staged copy reaches the source. A restore
# of the backup then could overwrite a newer file. The record goes to FAILED with no restore.
UNTOUCHED_SOURCE_FAILURES: tuple[type[Exception], ...] = (
    SourceChangedDuringWriteError,
    AudioPayloadVerificationError,
    TagCheckChangedError,
)


class PendingRecoveryError(RuntimeError):
    """Raised when a write starts while an interrupted write still waits for recovery."""


class RestoreConflictError(ValueError):
    """Raised when a restore would overwrite a file that changed after the recorded write."""


@dataclass
class WriteBatchResult:
    """Outcome of a queued write batch that continues past failed files."""

    records: list[ChangeRecord] = field(default_factory=list)
    # One (source path, error text) pair per failed file.
    failures: list[tuple[str, str]] = field(default_factory=list)
    # True when a cancel request or the stop-on-failure rule ended the batch early.
    stopped_early: bool = False


class WriteService:
    """Executes preflight checks, full backups, tag writes, renames, and verified restores."""

    def __init__(
        self,
        repository: Repository,
        tag_adapter: MetadataTagAdapter | None = None,
        backup_dir: Path | None = None,
        allowed_library_root: Path | None = None,
        *,
        now_iso: Callable[[], str] = utc_now_iso,
    ) -> None:
        """Initialize WriteService with Repository, MetadataTagAdapter, and backup directory.

        now_iso supplies the journal timestamp of each write. A test passes a fixed clock.
        """
        self._now_iso = now_iso
        self.repo = repository
        self.tag_adapter = tag_adapter or MetadataTagAdapter()
        self.backup_dir = backup_dir or storage_paths.current().backup_dir
        self.allowed_library_root = allowed_library_root

    def build_batch_preview(
        self,
        file_ids: list[str],
        rename_template: str | None = None,
        enable_rename: bool = False,
        *,
        progress: ProgressCallback | None = None,
        should_cancel: CancelCheck | None = None,
    ) -> list[FileWritePlan]:
        """Build FileWritePlans for a batch of files and check cross-batch rename collisions.

        Each plan hashes its whole file, so a large batch takes minutes. progress receives
        (file number, total, path) before each file. A true should_cancel raises
        OperationCancelledError before the next file.
        """
        plans: list[FileWritePlan] = []
        seen_destinations: set[Path] = set()
        for number, file_id in enumerate(file_ids, start=1):
            asset = self.repo.get_file_by_id(file_id)
            if asset is None:
                continue
            report_step(progress, should_cancel, number, len(file_ids), asset.current_path)
            approved = self.repo.get_approved_fields_map(file_id)
            plan = self.tag_adapter.preview(
                file_asset=asset,
                approved_fields=approved,
                backup_dir=self.backup_dir,
                rename_template=rename_template,
                enable_rename=enable_rename,
            )
            if plan.rename_enabled:
                if plan.destination_path in seen_destinations:
                    plan.collision_warnings.append(
                        f"Batch rename collision on destination '{plan.destination_path.name}'."
                    )
                seen_destinations.add(plan.destination_path)
            plans.append(plan)
        return plans

    def list_interrupted_operations(self) -> list[ChangeRecord]:
        """Return journal records left IN_PROGRESS by a crash or power loss mid-write."""
        return self.repo.list_change_records_with_status(OperationStatus.IN_PROGRESS)

    def _ensure_no_pending_recovery(self) -> None:
        """Refuse a new write while an interrupted write may have left a half-written file."""
        pending = self.list_interrupted_operations()
        if pending:
            raise PendingRecoveryError(
                f"{len(pending)} interrupted write(s) wait for recovery. Restore or mark each "
                "one as finished in the startup recovery dialog, then retry."
            )

    def restore_interrupted(self, operation_id: str) -> ChangeRecord:
        """Restore an interrupted write from its verified backup and mark it ROLLED_BACK."""
        record = self._get_interrupted(operation_id)
        return self._restore_record(record, OperationStatus.ROLLED_BACK)

    def mark_interrupted_finished(self, operation_id: str) -> ChangeRecord:
        """Accept the file on disk for an interrupted write and mark its record COMPLETED."""
        record = self._get_interrupted(operation_id)
        # The chosen path becomes the asset's write target. Both stored paths must stay in the
        # library root.
        previous_path, current_path = self._resolve_and_verify_restore_paths(record)
        renamed = self._renamed_file(record, previous_path, current_path)
        current = renamed[0] if renamed is not None else previous_path
        record.post_write_hash = compute_sha256(current)
        record.new_path = str(current)
        record.operation_status = OperationStatus.COMPLETED
        self.repo.upsert_change_record(record)
        # The next write preflights against the stored path and hash, so match the file on disk.
        asset = self.repo.get_file_by_id(record.file_id)
        if asset is not None:
            asset.current_path = str(current)
            asset.content_hash = record.post_write_hash
            self.repo.upsert_file_asset(asset)
        return record

    def _get_interrupted(self, operation_id: str) -> ChangeRecord:
        """Return the IN_PROGRESS record for operation_id, or raise ValueError."""
        record = self.repo.get_change_record(operation_id)
        if record is None or record.operation_status != OperationStatus.IN_PROGRESS:
            raise ValueError(f"ChangeRecord {operation_id} is not an interrupted write.")
        return record

    def apply_batch(self, write_plans: list[FileWritePlan]) -> list[ChangeRecord]:
        """Apply all safe FileWritePlans, recording ChangeRecords and updating FileAssets."""
        self._ensure_no_pending_recovery()
        batch_operation_id = str(uuid.uuid4())
        records: list[ChangeRecord] = []
        for plan in write_plans:
            record = self.apply_single_plan(plan, batch_operation_id=batch_operation_id)
            records.append(record)
        return records

    def ensure_no_pending_recovery(self) -> None:
        """Raise PendingRecoveryError while an interrupted write waits for recovery."""
        self._ensure_no_pending_recovery()

    def apply_batch_continuing(
        self,
        write_plans: list[FileWritePlan],
        *,
        should_cancel: Callable[[], bool] | None = None,
        stop_on_failure: bool = False,
        progress: Callable[[int, int, str], None] | None = None,
    ) -> WriteBatchResult:
        """Apply each plan for a queued batch, recording a failed file and moving on.

        A true should_cancel stops before the next file and keeps the finished writes.
        stop_on_failure ends the batch after the first failed file. progress receives
        (file number, total, path) before each file. PendingRecoveryError propagates
        before any file changes.
        """
        self._ensure_no_pending_recovery()
        batch_operation_id = str(uuid.uuid4())
        result = WriteBatchResult()
        total = len(write_plans)
        for index, plan in enumerate(write_plans):
            if should_cancel is not None and should_cancel():
                result.stopped_early = True
                return result
            if progress is not None:
                progress(index + 1, total, str(plan.source_path))
            succeeded = self._apply_plan_recording_failure(plan, batch_operation_id, result)
            if not succeeded and stop_on_failure:
                result.stopped_early = True
                return result
        return result

    def _apply_plan_recording_failure(
        self, plan: FileWritePlan, batch_operation_id: str, result: WriteBatchResult
    ) -> bool:
        """Apply one plan. Record its ChangeRecord or its failure in result. Return success."""
        try:
            record = self.apply_single_plan(plan, batch_operation_id=batch_operation_id)
        # apply_single_plan already rolled the file back and journaled the failure. Any
        # error type counts as one failed file, so the rest of the batch still runs.
        except Exception as exc:
            logger.warning(
                "Queued write failed for one file after %s.", type(exc).__name__, exc_info=True
            )
            result.failures.append((str(plan.source_path), f"{type(exc).__name__}: {exc}"))
            return False
        result.records.append(record)
        return True

    def apply_single_plan(
        self, plan: FileWritePlan, batch_operation_id: str | None = None
    ) -> ChangeRecord:
        """Journal the plan as IN_PROGRESS, apply it, then complete the record or roll back."""
        self._ensure_no_pending_recovery()
        if not plan.is_safe_to_apply:
            # The adapter raises the preflight error before it touches the file.
            return self.tag_adapter.apply(plan, operation_id=str(uuid.uuid4()))
        pending = self._journal_in_progress(plan, batch_operation_id)
        try:
            record = self.tag_adapter.apply(
                plan,
                operation_id=pending.operation_id,
                backup_path=Path(pending.backup_reference),
            )
        except Exception as exc:
            # Any failure after the journal entry may leave a partial write. Roll back, re-raise.
            self._roll_back_failed_write(pending, exc)
            raise
        record.batch_operation_id = batch_operation_id
        self.repo.upsert_change_record(record)
        self._update_asset_after_write(plan, record)
        return record

    def _journal_in_progress(
        self, plan: FileWritePlan, batch_operation_id: str | None
    ) -> ChangeRecord:
        """Persist an IN_PROGRESS ChangeRecord that names the backup before any file change."""
        operation_id = str(uuid.uuid4())
        # apply receives this path, so the journal always names the backup the adapter writes.
        backup_path = operation_backup_path(
            plan.backup_destination_path.parent,
            plan.file_id,
            operation_id,
            portable_backup_name(plan.source_path.name),
        )
        pending = ChangeRecord(
            operation_id=operation_id,
            file_id=plan.file_id,
            previous_path=str(plan.source_path),
            new_path=str(plan.destination_path),
            previous_tags=plan.existing_tags,
            written_tags=plan.proposed_tags_to_write,
            backup_reference=str(backup_path),
            operation_status=OperationStatus.IN_PROGRESS,
            timestamp=self._now_iso(),
            batch_operation_id=batch_operation_id,
            pre_write_hash=plan.expected_content_hash,
        )
        self.repo.upsert_change_record(pending)
        return pending

    def _roll_back_failed_write(self, pending: ChangeRecord, failure: Exception) -> None:
        """Record a failed write as FAILED or ROLLED_BACK, or keep it pending for recovery."""
        pending.error_message = f"{failure.__class__.__name__}: {failure}"
        if isinstance(failure, UNTOUCHED_SOURCE_FAILURES):
            # The staged write never reached the source. Restoring could overwrite a newer file.
            pending.operation_status = OperationStatus.FAILED
            self.repo.upsert_change_record(pending)
            return
        try:
            pending.operation_status = self._restore_after_failure(pending)
        except Exception as rollback_error:
            # The file may be half-written. IN_PROGRESS keeps it in startup recovery and blocks
            # new writes. The caller still re-raises the original failure.
            logger.error("Rollback of %s failed: %r", pending.operation_id, rollback_error)
            pending.error_message += f"; rollback failed ({rollback_error})"
            pending.operation_status = OperationStatus.IN_PROGRESS
        self.repo.upsert_change_record(pending)

    def _restore_after_failure(self, pending: ChangeRecord) -> OperationStatus:
        """Swap the verified backup back in, or report FAILED when no backup was taken.

        Another program can save the source while the write runs. The rollback then would
        discard that version, so a source that differs from the backup is copied first.
        """
        backup_path = Path(pending.backup_reference)
        if not backup_path.is_file() or compute_sha256(backup_path) != pending.pre_write_hash:
            # The adapter verifies the backup before it writes, so the file is still untouched.
            return OperationStatus.FAILED
        source = Path(pending.previous_path)
        if source.is_file() and compute_sha256(source) != pending.pre_write_hash:
            self._preserve_files_before_restore(pending, source, source)
            pending.error_message = (
                f"{pending.error_message}; the replaced version is saved in the backup folder"
            )
        self._restore_into_place(backup_path, pending)
        return OperationStatus.ROLLED_BACK

    def _restore_into_place(self, backup_path: Path, record: ChangeRecord) -> str:
        """Swap the backup into previous_path through a verified staging copy, then clean up."""
        previous_path = Path(record.previous_path)
        renamed = self._renamed_file(record, previous_path, Path(record.new_path))
        self._preserve_renamed_file(record, renamed)
        restored_hash = self._replace_with_staged_copy(
            backup_path, previous_path, record.pre_write_hash
        )
        self._remove_written_rename(record, renamed)
        return restored_hash

    def _preserve_renamed_file(
        self, record: ChangeRecord, renamed: tuple[Path, FileIdentity] | None
    ) -> None:
        """Copy the renamed file into the backup directory before the restore runs."""
        if renamed is not None:
            self._preserve_files_before_restore(record, renamed[0], renamed[0])

    @staticmethod
    def _remove_written_rename(
        record: ChangeRecord, renamed: tuple[Path, FileIdentity] | None
    ) -> None:
        """Remove the renamed file only when it still holds the bytes this write produced.

        A finished write recorded the hash of its output. An unfinished write recorded none,
        so nothing proves that the file at the new name came from this write. That file
        then stays where it is, and the person removes it after checking it.
        """
        if renamed is None or record.operation_status == OperationStatus.IN_PROGRESS:
            return
        if not record.post_write_hash:
            return
        # Both checks run after the move to a private name, so a replacement or an in-place
        # edit made by another program during the restore keeps the file.
        discard_if_same_file(*renamed, expected_sha256=record.post_write_hash)

    @staticmethod
    def _renamed_file(
        record: ChangeRecord, previous_path: Path, current_path: Path
    ) -> tuple[Path, FileIdentity] | None:
        """Return the file the write renamed with its identity, or None without a rename.

        Call this before a restore recreates previous_path. The rename is the last step of a
        write. For an unfinished write, a source that still exists means the rename never ran.
        A file at the planned name then belongs to another program and stays. The identity
        lets the cleanup skip a file that another program puts at that name later.
        """
        if current_path.resolve() == previous_path.resolve() or not current_path.is_file():
            return None
        if record.operation_status == OperationStatus.IN_PROGRESS and previous_path.exists():
            return None
        try:
            return current_path, file_identity(current_path)
        except FileNotFoundError:
            return None

    def _replace_with_staged_copy(
        self, source: Path, target: Path, expected_hash: str | None
    ) -> str:
        """Copy source beside target, verify its SHA-256, then atomically replace target."""
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = target.with_name(f".{target.name}.restore_{uuid.uuid4().hex}")
        try:
            shutil.copy2(source, staging)
            staged_hash = compute_sha256(staging)
            if expected_hash and staged_hash != expected_hash:
                raise ValueError(
                    "Staged restore copy failed SHA-256 verification; the current file is "
                    "unchanged. Check the backup disk and retry."
                )
            os.replace(staging, target)
        finally:
            staging.unlink(missing_ok=True)
        return staged_hash

    def _update_asset_after_write(self, plan: FileWritePlan, record: ChangeRecord) -> None:
        """Point the FileAsset at the written file and merge the written tags."""
        asset = self.repo.get_file_by_id(plan.file_id)
        if asset is not None:
            asset.current_path = record.new_path
            asset.content_hash = record.post_write_hash or compute_sha256(Path(record.new_path))
            asset.review_status = ReviewStatus.WRITTEN
            standard_tags = dict(asset.original_tags.get("standard_tags", {}))
            standard_tags.update(plan.proposed_tags_to_write)
            asset.original_tags["standard_tags"] = standard_tags
            self.repo.upsert_file_asset(asset)

    def restore_operation(
        self,
        operation_id: str,
        *,
        allowed_library_root: Path | None = None,
        allow_modified: bool = False,
    ) -> ChangeRecord:
        """Restore a file from its backup_reference through a SHA-256 verified staging copy.

        Raises RestoreConflictError when the file changed after the recorded write, unless
        allow_modified is True. Every file the restore replaces or removes is first copied to
        the backup directory.
        """
        record = self.repo.get_change_record(operation_id)
        if record is None:
            raise ValueError(f"ChangeRecord {operation_id} not found.")
        return self._restore_record(
            record,
            OperationStatus.RESTORED,
            allowed_library_root=allowed_library_root,
            guard_later_edits=True,
            allow_modified=allow_modified,
        )

    def _restore_record(
        self,
        record: ChangeRecord,
        final_status: OperationStatus,
        *,
        allowed_library_root: Path | None = None,
        guard_later_edits: bool = False,
        allow_modified: bool = False,
    ) -> ChangeRecord:
        """Swap the verified backup in for the record, then store final_status and the asset."""
        backup_path = self._verify_backup_file(record, record.operation_id)
        previous_path, current_path = self._resolve_and_verify_restore_paths(
            record, allowed_library_root=allowed_library_root
        )
        if guard_later_edits:
            if not allow_modified:
                self._refuse_restore_over_later_edits(record, previous_path, current_path)
            self._preserve_files_before_restore(record, previous_path, current_path)
        renamed = self._renamed_file(record, previous_path, current_path)
        if not guard_later_edits:
            self._preserve_renamed_file(record, renamed)
        restored_hash = self._replace_with_staged_copy(
            backup_path, previous_path, record.pre_write_hash
        )
        self._remove_written_rename(record, renamed)

        record.operation_status = final_status
        self.repo.upsert_change_record(record)

        asset = self.repo.get_file_by_id(record.file_id)
        if asset is not None:
            asset.current_path = str(previous_path)
            asset.content_hash = restored_hash
            # A format-changing transcode stored the output's format and size on the row.
            # The restored file is the original, so the row must describe it again.
            asset.file_size = previous_path.stat().st_size
            asset.format = self.tag_adapter.detect_format(previous_path)
            asset.review_status = ReviewStatus.APPROVED
            asset.original_tags["standard_tags"] = dict(record.previous_tags)
            self.repo.upsert_file_asset(asset)
        return record

    def _verify_backup_file(self, record: ChangeRecord, operation_id: str) -> Path:
        """Verify backup_reference is within backup_dir, exists, and matches pre_write_hash."""
        backup_path = Path(record.backup_reference).resolve()
        allowed_backup_root = self.backup_dir.resolve()
        if not backup_path.is_relative_to(allowed_backup_root):
            raise ValueError(
                f"Backup path '{backup_path}' escapes backup directory '{allowed_backup_root}'."
            )
        if not backup_path.exists():
            raise FileNotFoundError(
                f"Backup file missing at {backup_path}; cannot restore operation {operation_id}."
            )
        if record.pre_write_hash and compute_sha256(backup_path) != record.pre_write_hash:
            raise ValueError("Backup file SHA-256 mismatch; backup may be corrupted.")
        return backup_path

    @staticmethod
    def _refuse_restore_over_later_edits(
        record: ChangeRecord, previous_path: Path, current_path: Path
    ) -> None:
        """Raise RestoreConflictError when a restore would overwrite edits made after the write."""
        changed: list[str] = []
        if (
            current_path.exists()
            and record.post_write_hash
            and compute_sha256(current_path) != record.post_write_hash
        ):
            changed.append(f"'{current_path.name}' changed after this write")
        if current_path != previous_path and previous_path.exists():
            changed.append(f"a new file now exists at '{previous_path.name}'")
        if changed:
            raise RestoreConflictError(
                f"Restore would overwrite later edits: {'; '.join(changed)}. Confirm to restore "
                "anyway. The current file is copied to the backup folder first."
            )

    def _preserve_files_before_restore(
        self, record: ChangeRecord, previous_path: Path, current_path: Path
    ) -> None:
        """Copy each file the restore replaces or removes into the backup directory, verified."""
        for path in dict.fromkeys((current_path, previous_path)):
            if not path.is_file():
                continue
            destination = operation_backup_path(
                self.backup_dir,
                record.file_id,
                uuid.uuid4().hex,
                portable_backup_name(path.name),
                kind="pre_restore",
            )
            copy_to_new_verified_file(path, destination, compute_sha256(path))
            logger.info("Saved %s before restore of %s", destination.name, record.operation_id)

    def _resolve_and_verify_restore_paths(
        self,
        record: ChangeRecord,
        *,
        allowed_library_root: Path | None = None,
    ) -> tuple[Path, Path]:
        """Resolve previous_path and new_path and verify both stay within library root."""
        raw_previous = Path(record.previous_path)
        raw_current = Path(record.new_path)
        if ".." in raw_previous.parts or ".." in raw_current.parts:
            raise ValueError("Path traversal '..' is not permitted in ChangeRecord restore paths.")
        previous_path = raw_previous.resolve()
        current_path = raw_current.resolve()
        chosen_root = allowed_library_root or self.allowed_library_root
        roots = (
            [chosen_root.resolve()]
            if chosen_root is not None
            else self._default_restore_roots(record, previous_path)
        )
        if not any(
            previous_path.is_relative_to(root) and current_path.is_relative_to(root)
            for root in roots
        ):
            names = ", ".join(f"'{root}'" for root in roots)
            raise ValueError(
                f"Restore paths '{previous_path}' / '{current_path}' escape allowed library root "
                f"{names}."
            )
        return previous_path, current_path

    def _default_restore_roots(self, record: ChangeRecord, previous_path: Path) -> list[Path]:
        """Return the folders a restore may write to when no library root is set.

        A library import can point a file at a new folder and keep its original path. The
        folder the library row names now then counts next to the original folder.
        """
        asset = self.repo.get_file_by_id(record.file_id)
        if asset is None:
            return [previous_path.parent]
        paths = (asset.original_path, asset.current_path)
        return list(dict.fromkeys(Path(path).resolve().parent for path in paths))
