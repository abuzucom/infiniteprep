"""Error type and message checks for the USB metadata confinement helpers."""

from __future__ import annotations

import errno
import os
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path

import pytest

from infiniteprep.services.usb import _shared, manifest
from tests.unit.usb_manifest_support import build_manifest

POSIX_DIR_FD_SUPPORT = (
    hasattr(os, "O_NOFOLLOW")
    and hasattr(os, "O_DIRECTORY")
    and os.open in os.supports_dir_fd
    and os.replace in os.supports_dir_fd
    and os.unlink in os.supports_dir_fd
    and os.lstat in os.supports_dir_fd
)
MOUNT_ROOT_LINK_MESSAGE = "Mount root cannot be a symbolic link"
MOUNT_ROOT_MISSING_MESSAGE = "Mount root is missing or not a directory"
META_FOLDER_LINK_MESSAGE = "USB metadata folder cannot be a symbolic link."
MANIFEST_FILE_LINK_MESSAGE = f"{manifest.MANIFEST_FILE_LINK_MESSAGE}: manifest.json"
WIN32_METADATA_LINK_MESSAGE = "USB metadata path cannot be a symbolic link."


def set_posix_constants(monkeypatch: pytest.MonkeyPatch) -> None:
    """Provide POSIX descriptor flags on a host without them."""
    monkeypatch.setattr(_shared.os, "O_DIRECTORY", 0x10000, raising=False)
    monkeypatch.setattr(_shared.os, "O_NOFOLLOW", 0x20000, raising=False)


def confined_context(root: Path, mount_root: Path | None = None) -> AbstractContextManager[object]:
    """Return the manifest-configured confined directory context for root."""
    return _shared.open_confined_directory_context(
        root / manifest.USB_METADATA_DIR_NAME,
        root if mount_root is None else mount_root,
        create=False,
        messages=manifest.USB_CONFINEMENT_MESSAGES,
    )


def make_directory_link(link: Path, target: Path) -> None:
    """Create a directory symbolic link or skip the test on a platform without one."""
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("this platform cannot create a directory symbolic link")


def make_file_link(link: Path, target: Path) -> None:
    """Create a file symbolic link or skip the test on a platform without one."""
    try:
        link.symlink_to(target)
    except OSError:
        pytest.skip("this platform cannot create a file symbolic link")


def raise_on_open(error: OSError) -> Callable[..., int]:
    """Return an os.open replacement that raises error on every call."""

    def fake_open(path: object, flags: int, dir_fd: int | None = None) -> int:
        raise error

    return fake_open


def raise_after_one_open(descriptor: int) -> Callable[..., int]:
    """Return an os.open replacement that returns descriptor once and then raises ELOOP."""
    calls = 0

    def fake_open(path: object, flags: int, dir_fd: int | None = None) -> int:
        nonlocal calls
        calls += 1
        if calls == 1:
            return descriptor
        raise OSError(errno.ELOOP, "loop")

    return fake_open


def fake_close(closed: list[int]) -> Callable[[int], None]:
    """Return an os.close replacement that records each descriptor."""

    def close(descriptor: int) -> None:
        closed.append(descriptor)

    return close


def test_manifest_rejects_linked_mount_root(tmp_path: Path) -> None:
    """A linked mount root raises ValueError before any open."""
    root = tmp_path / "usb"
    root.mkdir()
    link = tmp_path / "linked-usb"
    make_directory_link(link, root)
    with pytest.raises(ValueError, match=MOUNT_ROOT_LINK_MESSAGE):
        manifest.metadata_dir_path(link)


def test_manifest_rejects_missing_mount_root(tmp_path: Path) -> None:
    """A missing mount root raises ValueError for the root, not for the metadata folder."""
    with pytest.raises(ValueError, match=MOUNT_ROOT_MISSING_MESSAGE):
        manifest.metadata_dir_path(tmp_path / "absent")


def test_manifest_rejects_linked_metadata_folder(tmp_path: Path) -> None:
    """A linked metadata folder raises ValueError on read and on write."""
    root = tmp_path / "usb"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    make_directory_link(root / manifest.USB_METADATA_DIR_NAME, outside)
    with pytest.raises(ValueError, match=META_FOLDER_LINK_MESSAGE):
        manifest.read_completed_manifest(root)
    in_progress = build_manifest(
        export_id="exp-link", state=manifest.MANIFEST_STATE_IN_PROGRESS, completed_at_utc=None
    )
    with pytest.raises(ValueError, match=META_FOLDER_LINK_MESSAGE):
        manifest.write_in_progress_manifest(root, in_progress)


def test_manifest_read_rejects_linked_file(tmp_path: Path) -> None:
    """A linked manifest file raises ValueError with the message of the active open path."""
    root = tmp_path / "usb"
    root.mkdir()
    meta_dir = root / manifest.USB_METADATA_DIR_NAME
    meta_dir.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    make_file_link(meta_dir / manifest.COMPLETED_MANIFEST_FILE_NAME, outside)
    if POSIX_DIR_FD_SUPPORT:
        expected = MANIFEST_FILE_LINK_MESSAGE
    elif sys.platform == "win32":
        expected = WIN32_METADATA_LINK_MESSAGE
    else:
        pytest.skip("this platform has neither dir_fd support nor Win32 handles")
    with pytest.raises(ValueError, match=expected):
        manifest.read_completed_manifest(root)


def test_shared_context_uses_caller_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller message replaces the shared root message on a linked root."""
    set_posix_constants(monkeypatch)
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(_shared, "supports_dir_fd_nofollow", lambda: True)
    monkeypatch.setattr(_shared.os, "open", raise_on_open(OSError(errno.ELOOP, "loop")))
    with pytest.raises(ValueError, match=MOUNT_ROOT_LINK_MESSAGE), confined_context(root):
        pass


def test_shared_context_uses_component_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A caller message replaces the shared component message on a linked child."""
    set_posix_constants(monkeypatch)
    root = tmp_path / "root"
    root.mkdir()
    closed: list[int] = []
    monkeypatch.setattr(_shared, "supports_dir_fd_nofollow", lambda: True)
    monkeypatch.setattr(_shared.os, "open", raise_after_one_open(30))
    monkeypatch.setattr(_shared.os, "close", fake_close(closed))
    with pytest.raises(ValueError, match=META_FOLDER_LINK_MESSAGE), confined_context(root):
        pass
    assert closed == [30]


def test_shared_context_raises_missing_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A missing root raises the caller message and a missing child still yields None."""
    set_posix_constants(monkeypatch)
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(_shared, "supports_dir_fd_nofollow", lambda: False)
    with (
        pytest.raises(ValueError, match=MOUNT_ROOT_MISSING_MESSAGE),
        confined_context(root, tmp_path / "absent"),
    ):
        pass
    with confined_context(root) as opened:
        assert opened is None


def test_shared_read_translates_eloop_message(monkeypatch: pytest.MonkeyPatch) -> None:
    """A symlinked manifest file raises the caller message instead of OSError."""
    set_posix_constants(monkeypatch)
    monkeypatch.setattr(_shared.os, "open", raise_on_open(OSError(errno.ELOOP, "loop")))
    with pytest.raises(ValueError, match=MANIFEST_FILE_LINK_MESSAGE):
        _shared.read_confined_dir_json_text(
            Path("parent"),
            manifest.COMPLETED_MANIFEST_FILE_NAME,
            dir_fd=4,
            symlink_message=MANIFEST_FILE_LINK_MESSAGE,
        )


def test_shared_read_reports_missing_file(monkeypatch: pytest.MonkeyPatch) -> None:
    """A missing manifest file still reports absence rather than a link."""
    set_posix_constants(monkeypatch)
    monkeypatch.setattr(_shared.os, "open", raise_on_open(FileNotFoundError()))
    assert (
        _shared.read_confined_dir_json_text(
            Path("parent"),
            manifest.COMPLETED_MANIFEST_FILE_NAME,
            dir_fd=4,
            symlink_message=MANIFEST_FILE_LINK_MESSAGE,
        )
        is None
    )


def test_manifest_root_guard_runs_first(monkeypatch: pytest.MonkeyPatch) -> None:
    """The missing root guard fires without touching the directory open call."""
    opens: list[object] = []

    def record_open(path: object, flags: int, dir_fd: int | None = None) -> int:
        opens.append(path)
        return 30

    monkeypatch.setattr(_shared.os, "open", record_open)
    with (
        pytest.raises(ValueError, match=MOUNT_ROOT_MISSING_MESSAGE),
        manifest._open_confined_meta_dir(Path("absent-root"), create=False),
    ):
        pass
    assert opens == []


def test_confinement_messages_default_text() -> None:
    """The shared default messages keep their current text."""
    default = _shared.DEFAULT_CONFINEMENT_MESSAGES
    assert default.root_symlink(Path("root")) == "Storage root cannot be a symbolic link: root"
    assert default.component_symlink("part") == "Path component cannot be a symbolic link: part"
    assert default.missing_root is None


def test_confinement_messages_render_manifest_text() -> None:
    """The manifest messages keep the reviewed text for each path."""
    messages = manifest.USB_CONFINEMENT_MESSAGES
    assert messages.root_symlink(Path("usb")) == "Mount root cannot be a symbolic link: usb"
    assert messages.component_symlink("x") == "USB metadata folder cannot be a symbolic link."
    assert messages.missing_root is not None
    assert messages.missing_root(Path("usb")) == "Mount root is missing or not a directory: usb"


def test_context_yields_metadata_folder(tmp_path: Path) -> None:
    """The context yields the metadata folder, plus a descriptor where the host supplies one."""
    root = tmp_path / "root"
    root.mkdir()
    meta_dir = root / manifest.USB_METADATA_DIR_NAME
    meta_dir.mkdir()
    with manifest._open_confined_meta_dir(root, create=False) as opened:
        assert opened is not None
        confined_dir, descriptor = opened
        assert confined_dir == meta_dir
        assert (descriptor is not None) == POSIX_DIR_FD_SUPPORT
