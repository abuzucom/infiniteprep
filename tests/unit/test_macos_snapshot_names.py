"""Tests for macOS disk lists that hold a mounted APFS snapshot.

A Mac with a sealed system volume mounts a snapshot of that volume at the root.
diskutil lists the snapshot under APFSVolumes with a second suffix (disk3s1s1).
"""

from __future__ import annotations

import plistlib
import subprocess
from pathlib import Path
from typing import Any

import pytest

from infiniteprep.services.library_import.locations import Platform
from infiniteprep.services.library_import.locator import find_installed_libraries
from infiniteprep.services.usb.macos import (
    DISKUTIL_INFO_COMMAND,
    DISKUTIL_LIST_COMMAND,
    MacOSDriveInspector,
)
from infiniteprep.services.usb.macos_probe import MacOSPreflightProbe
from infiniteprep.services.usb.models import (
    CommandExecutionError,
    DriveInspection,
    InspectionParseError,
    PartitionInfo,
)
from infiniteprep.services.usb.preflight import RefusalCode, evaluate_preflight
from infiniteprep.services.usb.targets import load_removable_targets
from tests.unit.usb_preflight_support import build_drive, build_request

SNAPSHOT_NAME = "disk3s1s1"
SYSTEM_VOLUME_INDEX = 1
DISK_BYTES = 500_000_000_000
FREE_BYTES = 200_000_000_000
COLLECTION_NML = '<HEAD PROGRAM="Traktor" VERSION="3.5.1"/>'


def build_volume(name: str, **fields: Any) -> dict[str, Any]:
    """Return one APFS volume entry of a diskutil list reply."""
    return {"DeviceIdentifier": name, "Size": DISK_BYTES, **fields}


def build_disk_list(
    volumes: list[dict[str, Any]], partition_name: str = "disk0s2"
) -> list[dict[str, Any]]:
    """Return an internal disk, its APFS container, and one FAT32 stick."""
    return [
        {
            "DeviceIdentifier": "disk0",
            "Content": "GUID_partition_scheme",
            "Size": DISK_BYTES,
            "Partitions": [{"DeviceIdentifier": partition_name, "Content": "Apple_APFS"}],
        },
        {
            "DeviceIdentifier": "disk3",
            "APFSPhysicalStores": [{"DeviceIdentifier": "disk0s2"}],
            "APFSVolumes": volumes,
        },
        {
            "DeviceIdentifier": "disk4",
            "Content": "FDisk_partition_scheme",
            "Size": DISK_BYTES,
            "Partitions": [
                {
                    "DeviceIdentifier": "disk4s1",
                    "FilesystemType": "msdos",
                    "MountPoint": "/Volumes/DJSTICK",
                }
            ],
        },
    ]


def build_sealed_mac_list() -> list[dict[str, Any]]:
    """Return the disk list of a Mac that runs from a sealed snapshot."""
    return build_disk_list(
        [
            build_volume(SNAPSHOT_NAME, MountPoint="/", VolumeName="Macintosh HD"),
            build_volume("disk3s5", MountPoint="/System/Volumes/Data", VolumeName="Data"),
        ]
    )


class DiskutilReplies:
    """Command runner that replays a disk list and records each command."""

    def __init__(self, disks: list[dict[str, Any]]) -> None:
        self.disks = disks
        self.commands: list[list[str]] = []

    def __call__(
        self, command: list[str], timeout_seconds: float | None = None
    ) -> subprocess.CompletedProcess[str]:
        """Return the reply of one fixed diskutil command."""
        self.commands.append(list(command))
        if command == list(DISKUTIL_LIST_COMMAND):
            reply: dict[str, Any] = {"AllDisksAndPartitions": self.disks}
        else:
            bus = "USB" if command[-1].startswith("disk4") else "PCI-Express"
            reply = {
                "BusProtocol": bus,
                "TotalSize": DISK_BYTES,
                "VolumeFreeSpace": FREE_BYTES,
            }
        return subprocess.CompletedProcess(command, 0, plistlib.dumps(reply).decode("utf-8"), "")


@pytest.fixture(autouse=True)
def macos_platform(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let the macOS inspector start on every test platform."""
    monkeypatch.setattr("sys.platform", "darwin")


def inspect_disks(disks: list[dict[str, Any]]) -> tuple[DriveInspection, ...]:
    """Inspect a replayed disk list."""
    return MacOSDriveInspector(command_runner=DiskutilReplies(disks)).inspect_all()


def find_partition(inspection: DriveInspection, name: str) -> PartitionInfo:
    """Return the partition with the given device name."""
    return next(part for part in inspection.partitions if part.name == name)


def test_library_search_accepts_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The search behind Import DJ Library finishes on a Mac with a sealed volume."""
    root = tmp_path / "Documents" / "Native Instruments" / "Traktor 3.5.1"
    root.mkdir(parents=True)
    (root / "collection.nml").write_text(COLLECTION_NML, encoding="utf-8")
    monkeypatch.setattr(
        "infiniteprep.services.usb.macos.bounded_command_runner",
        DiskutilReplies(build_sealed_mac_list()),
    )
    found = find_installed_libraries(tmp_path, Platform.MACOS)
    assert root / "collection.nml" in [library.file_path for library in found]


def test_usb_targets_exclude_snapshot_disk() -> None:
    """The target list holds the stick and never the disk with the snapshot."""
    inspector = MacOSDriveInspector(command_runner=DiskutilReplies(build_sealed_mac_list()))
    targets = load_removable_targets(inspector, MacOSPreflightProbe(lambda _name: {}))
    assert [target.name for target in targets] == ["disk4"]


def test_snapshot_keeps_root_mount() -> None:
    """The root mount stays on the drive, so the probe marks a system drive."""
    internal = inspect_disks(build_sealed_mac_list())[0]
    snapshot = find_partition(internal, SNAPSHOT_NAME)
    assert snapshot.mount_points == ("/",)
    assert snapshot.partition_number == SYSTEM_VOLUME_INDEX
    assert MacOSPreflightProbe(lambda _name: {}).probe(internal).drive.is_system is True


@pytest.mark.parametrize(
    ("name", "expected_number"),
    [("disk3s3s1", 3), ("disk3s12s2", 12), ("disk3s5", 5)],
)
def test_snapshot_number_names_volume(name: str, expected_number: int) -> None:
    """A snapshot carries the number of its volume, not its own suffix."""
    internal = inspect_disks(build_disk_list([build_volume(name)]))[0]
    assert find_partition(internal, name).partition_number == expected_number


def test_snapshot_never_passes_preflight() -> None:
    """A snapshot is read-only, so a drive that holds only a snapshot gets a refusal."""
    disks = [
        {
            "DeviceIdentifier": "disk4",
            "Content": "FDisk_partition_scheme",
            "APFSVolumes": [
                build_volume("disk4s1s1", FilesystemType="MS-DOS FAT32", MountPoint="/Volumes/COPY")
            ],
        }
    ]
    inspection = inspect_disks(disks)[0]
    target = DriveInspection(
        drive=build_drive(name="disk4"),
        partitions=inspection.partitions,
        space_by_mount=inspection.space_by_mount,
    )
    codes = {refusal.code for refusal in evaluate_preflight(target, build_request()).refusals}
    assert codes == {RefusalCode.READ_ONLY_MEDIA}


@pytest.mark.parametrize(
    "name",
    ["disk3s1s1s1", "disk3s1s", "disk3s1s1/x", "disk3s1s1;ls", "-disk3s1s1", "disk3s1s1 disk0"],
)
def test_unsafe_volume_names_refused(name: str) -> None:
    """Only the exact snapshot shape passes. No command sees another name."""
    replies = DiskutilReplies(build_disk_list([build_volume(name, MountPoint="/")]))
    with pytest.raises(InspectionParseError):
        MacOSDriveInspector(command_runner=replies).inspect_all()
    assert replies.commands == [list(DISKUTIL_LIST_COMMAND)]


def test_snapshot_refused_outside_volumes() -> None:
    """A partition, a whole disk, and a physical store keep the strict name check."""
    partition_list = build_disk_list([], partition_name="disk0s2s1")
    disk_list = [{"DeviceIdentifier": "disk0s2s1"}]
    store_list = build_disk_list([build_volume("disk3s1")])
    store_list[1]["APFSPhysicalStores"] = [{"DeviceIdentifier": "disk0s2s1"}]
    for disks in (partition_list, disk_list, store_list):
        with pytest.raises(InspectionParseError):
            inspect_disks(disks)


def test_device_lookup_refuses_snapshot() -> None:
    """A lookup by name refuses a listed snapshot before any command runs."""
    replies = DiskutilReplies(build_sealed_mac_list())
    for name in (SNAPSHOT_NAME, f"/dev/{SNAPSHOT_NAME}"):
        with pytest.raises(CommandExecutionError, match="invalid or unsafe"):
            MacOSDriveInspector(command_runner=replies).inspect_device(name)
    assert replies.commands == []


def test_snapshot_commands_stay_fixed() -> None:
    """The inspection runs only the fixed read-only list and info commands."""
    replies = DiskutilReplies(build_sealed_mac_list())
    MacOSDriveInspector(command_runner=replies).inspect_all()
    assert [*DISKUTIL_INFO_COMMAND, SNAPSHOT_NAME] in replies.commands
    for command in replies.commands:
        assert command[:3] in (list(DISKUTIL_LIST_COMMAND), list(DISKUTIL_INFO_COMMAND))
