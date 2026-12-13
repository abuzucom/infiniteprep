"""Reconnect recovery refuses a mount root outside the matched partition before any handler runs.

Each case keeps every later check passable, so only the mount root guard can refuse the call.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from infiniteprep.services.usb.manifest import (
    MANIFEST_STATE_IN_PROGRESS,
    UsbExportManifest,
    read_in_progress_manifest,
    write_in_progress_manifest,
)
from infiniteprep.services.usb.recovery import (
    ReconnectChoice,
    UsbJournalEntry,
    UsbReconnectMatch,
    UsbRecoveryJournalStore,
)
from infiniteprep.services.usb.targets import TargetCandidate
from tests.fixtures.call_recorder import CallRecorder
from tests.unit.usb_manifest_support import build_journal_entry, build_manifest
from tests.unit.usb_preflight_support import build_inspection, build_partition

JOURNAL_NAME = "usb_recovery_journal.json"
WRONG_MOUNT_MESSAGE = "Target mount path does not match the reconnected candidate drive."
LINKED_MOUNT_MESSAGE = "Target mount root cannot be a symbolic link."
MISSING_MOUNT_PREFIX = "Target mount root is missing or inaccessible: "
FILE_MOUNT_PREFIX = "Target mount root is not a directory: "
PLAIN_FILE_BYTES = b"not a mounted volume\n"


def exact_message(message: str) -> str:
    """Return a pattern that matches message as the whole exception text."""
    return f"^{re.escape(message)}$"


def seed_journal_store(tmp_path: Path) -> tuple[UsbRecoveryJournalStore, Path, UsbJournalEntry]:
    """Start one export on a real mount root and return the store, root, and entry."""
    mount_root = tmp_path / "usb"
    mount_root.mkdir()
    store = UsbRecoveryJournalStore(tmp_path / JOURNAL_NAME)
    entry = build_journal_entry(str(mount_root))
    store.start_export(entry, mount_root, build_in_progress(entry.export_id))
    return store, mount_root, entry


def build_in_progress(export_id: str) -> UsbExportManifest:
    """Return an in-progress manifest for export_id."""
    return build_manifest(
        export_id=export_id,
        state=MANIFEST_STATE_IN_PROGRESS,
        completed_at_utc=None,
    )


def match_exact_target(
    store: UsbRecoveryJournalStore, mount_root: Path, entry: UsbJournalEntry
) -> UsbReconnectMatch:
    """Match the entry against a candidate whose only partition mounts at mount_root."""
    partition = build_partition(uuid=entry.volume_uuid, mount_points=(str(mount_root),))
    inspection = build_inspection(drive=entry.drive_identity, partitions=(partition,))
    match = store.match_reconnected_target(
        TargetCandidate(name="sdb", inspection=inspection, error=None)
    )
    assert match is not None
    assert match.requires_confirmation is False
    return match


def snapshot_files(root: Path) -> dict[str, bytes]:
    """Return the bytes of every regular file below root keyed by relative path."""
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def assert_journal_unresolved(store: UsbRecoveryJournalStore) -> None:
    """Assert the journal still holds one entry with no recorded recovery action."""
    entries = store.load_entries()
    assert len(entries) == 1
    assert entries[0].last_recovery_action == ""


def test_reconnect_refuses_foreign_mount_root(tmp_path: Path) -> None:
    """A second mount holding the same export marker raises the mount mismatch message."""
    store, mount_root, entry = seed_journal_store(tmp_path)
    wrong_mount = tmp_path / "wrong_usb"
    wrong_mount.mkdir()
    write_in_progress_manifest(wrong_mount, build_in_progress(entry.export_id))
    foreign_marker = read_in_progress_manifest(wrong_mount)
    assert foreign_marker is not None
    assert foreign_marker.export_id == entry.export_id
    match = match_exact_target(store, mount_root, entry)
    before = (snapshot_files(mount_root), snapshot_files(wrong_mount))
    calls = CallRecorder()

    with pytest.raises(ValueError, match=exact_message(WRONG_MOUNT_MESSAGE)):
        store.apply_reconnect_choice(
            match, ReconnectChoice.RESUME, wrong_mount, resume_callback=calls
        )

    assert calls == []
    assert (snapshot_files(mount_root), snapshot_files(wrong_mount)) == before
    assert_journal_unresolved(store)


def test_reconnect_refuses_linked_mount_root(tmp_path: Path) -> None:
    """A symlink to the matched mount raises the link message before the marker check."""
    store, mount_root, entry = seed_journal_store(tmp_path)
    match = match_exact_target(store, mount_root, entry)
    linked_root = tmp_path / "usb_link"
    try:
        linked_root.symlink_to(mount_root, target_is_directory=True)
    except OSError:
        # Windows without the symlink privilege cannot create the link this case needs.
        if sys.platform == "win32":
            pytest.skip("this Windows account cannot create a directory symlink")
        raise
    before = snapshot_files(mount_root)
    calls = CallRecorder()

    with pytest.raises(ValueError, match=exact_message(LINKED_MOUNT_MESSAGE)):
        store.apply_reconnect_choice(
            match, ReconnectChoice.RESUME, linked_root, resume_callback=calls
        )

    assert calls == []
    assert snapshot_files(mount_root) == before
    assert read_in_progress_manifest(mount_root) is not None
    assert_journal_unresolved(store)


def test_reconnect_refuses_missing_mount_root(tmp_path: Path) -> None:
    """An absent mount root raises the missing root message and runs no handler."""
    store, mount_root, entry = seed_journal_store(tmp_path)
    match = match_exact_target(store, mount_root, entry)
    absent_root = tmp_path / "absent_usb"
    before = snapshot_files(mount_root)
    calls = CallRecorder()

    with pytest.raises(ValueError, match=exact_message(f"{MISSING_MOUNT_PREFIX}{absent_root}")):
        store.apply_reconnect_choice(
            match, ReconnectChoice.RESUME, absent_root, resume_callback=calls
        )

    assert calls == []
    assert not absent_root.exists()
    assert snapshot_files(mount_root) == before
    assert_journal_unresolved(store)


def test_reconnect_refuses_file_mount_root(tmp_path: Path) -> None:
    """A regular file given as the mount root raises the not a directory message."""
    store, mount_root, entry = seed_journal_store(tmp_path)
    match = match_exact_target(store, mount_root, entry)
    file_root = tmp_path / "usb_file"
    file_root.write_bytes(PLAIN_FILE_BYTES)
    before = snapshot_files(mount_root)
    calls = CallRecorder()

    with pytest.raises(ValueError, match=exact_message(f"{FILE_MOUNT_PREFIX}{file_root}")):
        store.apply_reconnect_choice(
            match, ReconnectChoice.RESUME, file_root, resume_callback=calls
        )

    assert calls == []
    assert file_root.read_bytes() == PLAIN_FILE_BYTES
    assert snapshot_files(mount_root) == before
    assert_journal_unresolved(store)
