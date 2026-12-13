"""USB manifest and JSON helpers refuse real symlinks that point outside the export root.

Each case runs on the default open branch and on the path fallback branch.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

from infiniteprep.services.usb import _shared, manifest
from infiniteprep.services.usb.manifest import UsbExportManifest
from tests.unit.usb_manifest_support import build_manifest

IN_PROGRESS_NAME = manifest.IN_PROGRESS_MANIFEST_FILE_NAME
META_DIR_NAME = manifest.USB_METADATA_DIR_NAME
OUTSIDE_BYTES = b'{"secret": true}\n'
JOURNAL_DIR_NAME = "data"
JOURNAL_FILE_NAME = "journal.json"
JOURNAL_PAYLOAD = {"version": 1, "entries": []}
META_FOLDER_LINK_MESSAGE = "USB metadata folder cannot be a symbolic link."
WIN32_LINK_MESSAGE = "USB metadata path cannot be a symbolic link."
BRANCH_DIR_FD = "dir_fd"
BRANCH_PATH = "path"
BRANCH_WIN32 = "win32"
MODE_DEFAULT = "default"
MODE_PATH_FALLBACK = "path_fallback"


@pytest.fixture
def symlinks_available(tmp_path: Path) -> None:
    """Skip on a Windows account that cannot create symlinks."""
    probe_dir = tmp_path / "symlink_probe"
    probe_dir.mkdir()
    try:
        (probe_dir / "link").symlink_to(probe_dir, target_is_directory=True)
    except OSError:
        # Windows needs a privilege or developer mode for os.symlink.
        if sys.platform == "win32":
            pytest.skip("this Windows account cannot create symlinks")
        raise


@pytest.fixture(params=(MODE_DEFAULT, MODE_PATH_FALLBACK))
def active_branch(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Select the open branch and return its name.

    The capability flag only chooses a branch. The confinement code stays real.
    """
    if request.param == MODE_PATH_FALLBACK:
        monkeypatch.setattr(_shared, "supports_dir_fd_nofollow", lambda: False)
    if _shared.supports_dir_fd_nofollow():
        return BRANCH_DIR_FD
    return BRANCH_WIN32 if sys.platform == "win32" else BRANCH_PATH


def exact_message(message: str) -> str:
    """Return a pattern that matches message as the whole exception text."""
    return f"^{re.escape(message)}$"


def refusing_target_message(file_name: str) -> str:
    """Return the shared refusal for a linked target file."""
    return f"Refusing symlink target: {file_name}"


def build_in_progress() -> UsbExportManifest:
    """Return an in-progress manifest for the write cases."""
    return build_manifest(
        export_id="exp-link",
        state=manifest.MANIFEST_STATE_IN_PROGRESS,
        completed_at_utc=None,
    )


def build_outside_layout(tmp_path: Path) -> tuple[Path, Path]:
    """Create the export root and an outside folder holding one file with known bytes."""
    export_root = tmp_path / "usb"
    export_root.mkdir()
    outside_dir = tmp_path / "outside"
    outside_dir.mkdir()
    (outside_dir / IN_PROGRESS_NAME).write_bytes(OUTSIDE_BYTES)
    return export_root, outside_dir


def link_file(folder: Path, file_name: str, outside_dir: Path) -> Path:
    """Create folder and place a file symlink named file_name aimed at the outside file."""
    folder.mkdir()
    link = folder / file_name
    link.symlink_to(outside_dir / IN_PROGRESS_NAME)
    return link


def link_folder(folder: Path, outside_dir: Path) -> None:
    """Make folder a directory symlink aimed at the outside folder."""
    folder.symlink_to(outside_dir, target_is_directory=True)


def assert_outside_unchanged(outside_dir: Path) -> None:
    """Assert the outside folder holds only its original file with its original bytes."""
    assert sorted(path.name for path in outside_dir.iterdir()) == [IN_PROGRESS_NAME]
    assert (outside_dir / IN_PROGRESS_NAME).read_bytes() == OUTSIDE_BYTES


def write_confined_journal(export_root: Path) -> None:
    """Write the journal payload the way the recovery journal store does."""
    with _shared.open_confined_directory_context(
        export_root / JOURNAL_DIR_NAME, export_root, create=True
    ) as opened:
        assert opened is not None
        resolved_dir, dir_fd = opened
        _shared.write_json_atomic(
            resolved_dir,
            JOURNAL_FILE_NAME,
            JOURNAL_PAYLOAD,
            dir_fd=dir_fd,
            create_parent=False,
            reject_target_symlink=True,
        )


def linked_read_message(branch: str) -> str:
    """Return the refusal each branch raises for a linked manifest file on read."""
    if branch == BRANCH_DIR_FD:
        return f"{manifest.MANIFEST_FILE_LINK_MESSAGE}: {IN_PROGRESS_NAME}"
    if branch == BRANCH_WIN32:
        return WIN32_LINK_MESSAGE
    return refusing_target_message(IN_PROGRESS_NAME)


@pytest.mark.usefixtures("symlinks_available")
def test_manifest_read_refuses_linked_file(tmp_path: Path, active_branch: str) -> None:
    """A linked in-progress manifest raises the branch refusal and leaves the target intact."""
    export_root, outside_dir = build_outside_layout(tmp_path)
    link_file(export_root / META_DIR_NAME, IN_PROGRESS_NAME, outside_dir)

    with pytest.raises(ValueError, match=exact_message(linked_read_message(active_branch))):
        manifest.read_in_progress_manifest(export_root)

    assert_outside_unchanged(outside_dir)


@pytest.mark.usefixtures("symlinks_available")
def test_manifest_read_refuses_linked_folder(tmp_path: Path, active_branch: str) -> None:
    """A linked metadata folder raises the folder refusal on read."""
    export_root, outside_dir = build_outside_layout(tmp_path)
    link_folder(export_root / META_DIR_NAME, outside_dir)

    with pytest.raises(ValueError, match=exact_message(META_FOLDER_LINK_MESSAGE)):
        manifest.read_in_progress_manifest(export_root)

    assert_outside_unchanged(outside_dir)


@pytest.mark.usefixtures("symlinks_available")
def test_manifest_write_refuses_linked_file(tmp_path: Path, active_branch: str) -> None:
    """A linked in-progress manifest raises before any byte reaches the outside file."""
    export_root, outside_dir = build_outside_layout(tmp_path)
    meta_dir = export_root / META_DIR_NAME
    link = link_file(meta_dir, IN_PROGRESS_NAME, outside_dir)

    with pytest.raises(ValueError, match=exact_message(refusing_target_message(IN_PROGRESS_NAME))):
        manifest.write_in_progress_manifest(export_root, build_in_progress())

    assert link.is_symlink()
    assert sorted(path.name for path in meta_dir.iterdir()) == [IN_PROGRESS_NAME]
    assert_outside_unchanged(outside_dir)


@pytest.mark.usefixtures("symlinks_available")
def test_manifest_write_refuses_linked_folder(tmp_path: Path, active_branch: str) -> None:
    """A linked metadata folder raises the folder refusal and creates no outside file."""
    export_root, outside_dir = build_outside_layout(tmp_path)
    link_folder(export_root / META_DIR_NAME, outside_dir)

    with pytest.raises(ValueError, match=exact_message(META_FOLDER_LINK_MESSAGE)):
        manifest.write_in_progress_manifest(export_root, build_in_progress())

    assert_outside_unchanged(outside_dir)


@pytest.mark.usefixtures("symlinks_available")
def test_manifest_remove_refuses_linked_file(tmp_path: Path, active_branch: str) -> None:
    """A linked in-progress manifest raises on removal and the link stays in place."""
    export_root, outside_dir = build_outside_layout(tmp_path)
    link = link_file(export_root / META_DIR_NAME, IN_PROGRESS_NAME, outside_dir)

    with pytest.raises(ValueError, match=exact_message(refusing_target_message(IN_PROGRESS_NAME))):
        manifest.remove_in_progress_manifest(export_root)

    assert link.is_symlink()
    assert_outside_unchanged(outside_dir)


@pytest.mark.usefixtures("symlinks_available")
def test_manifest_remove_refuses_linked_folder(tmp_path: Path, active_branch: str) -> None:
    """A linked metadata folder raises the folder refusal and deletes no outside file."""
    export_root, outside_dir = build_outside_layout(tmp_path)
    link_folder(export_root / META_DIR_NAME, outside_dir)

    with pytest.raises(ValueError, match=exact_message(META_FOLDER_LINK_MESSAGE)):
        manifest.remove_in_progress_manifest(export_root)

    assert_outside_unchanged(outside_dir)


@pytest.mark.usefixtures("symlinks_available")
def test_json_write_refuses_linked_file(tmp_path: Path, active_branch: str) -> None:
    """A linked journal file raises the target refusal through the confined write."""
    export_root, outside_dir = build_outside_layout(tmp_path)
    journal_dir = export_root / JOURNAL_DIR_NAME
    link = link_file(journal_dir, JOURNAL_FILE_NAME, outside_dir)

    with pytest.raises(ValueError, match=exact_message(refusing_target_message(JOURNAL_FILE_NAME))):
        write_confined_journal(export_root)

    assert link.is_symlink()
    assert sorted(path.name for path in journal_dir.iterdir()) == [JOURNAL_FILE_NAME]
    assert_outside_unchanged(outside_dir)


@pytest.mark.usefixtures("symlinks_available")
def test_json_write_refuses_linked_folder(tmp_path: Path, active_branch: str) -> None:
    """A linked journal folder raises the component refusal and writes nothing outside."""
    export_root, outside_dir = build_outside_layout(tmp_path)
    link_folder(export_root / JOURNAL_DIR_NAME, outside_dir)
    # The descriptor walk names the bare part. The path walk names the joined path.
    part = JOURNAL_DIR_NAME
    if active_branch != BRANCH_DIR_FD:
        part = str(export_root / JOURNAL_DIR_NAME)

    with pytest.raises(
        ValueError, match=exact_message(f"Path component cannot be a symbolic link: {part}")
    ):
        write_confined_journal(export_root)

    assert_outside_unchanged(outside_dir)


@pytest.mark.usefixtures("symlinks_available")
def test_json_write_refuses_linked_parent(tmp_path: Path) -> None:
    """A direct atomic write into a linked parent raises the metadata folder refusal.

    A direct call with no descriptor never reads the capability flag. One run covers it.
    """
    export_root, outside_dir = build_outside_layout(tmp_path)
    linked_parent = export_root / JOURNAL_DIR_NAME
    link_folder(linked_parent, outside_dir)

    with pytest.raises(
        ValueError,
        match=exact_message(f"Metadata folder cannot be a symbolic link: {linked_parent}"),
    ):
        _shared.write_json_atomic(
            linked_parent, JOURNAL_FILE_NAME, JOURNAL_PAYLOAD, reject_target_symlink=True
        )

    assert linked_parent.is_symlink()
    assert_outside_unchanged(outside_dir)
